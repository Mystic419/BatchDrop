"""Read-only public gallery checks. Only the desktop thread touches SQLite."""
import json
from queue import SimpleQueue
from threading import Thread
import time

import batchdrop as api
import scheduler

MANUAL = "verified by me"
VERIFIED = ("published", MANUAL)
PENDING = ("processing", "check gallery")
ACK = PENDING + VERIFIED
DAY = 86400
DELAYS = (300, 900, 1800, 3600, 7200, 14400, 21600)
HELP = {
    "processing": "Accepted. Waiting for gallery visibility. Checks run while BatchDrop is open.",
    "check gallery": "Still unconfirmed. Check the gallery manually. Daily checks continue. Do not repost.",
    "published": "All images verified in the target gallery.",
    MANUAL: "You confirmed this post. Automatic gallery checks are off."
}


def set_manual(db, job, post_id, expected_state):
    """Only change local verification. Preserve receipt, retry time and asset locks."""
    if not api.positive(post_id) or expected_state not in (*PENDING, MANUAL):
        raise ValueError("Select one acknowledged post awaiting verification.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if expected_state == MANUAL:
            prior = db.execute("SELECT prior FROM manual_checks WHERE job=? AND post=?",
                               (job,post_id)).fetchone()
            if not prior or prior[0] not in PENDING:
                raise ValueError("Could not restore the previous check status.")
            state = prior[0]
        else:
            state = MANUAL
        changed = db.execute("""UPDATE jobs SET state=? WHERE id=? AND state=?
            AND json_type(receipt,'$.id')='integer' AND json_extract(receipt,'$.id')=?""",
            (state,job,expected_state,post_id))
        if changed.rowcount != 1:
            raise ValueError("Post status changed. Check the selection again.")
        if state == MANUAL:
            db.execute("INSERT INTO manual_checks(job,post,prior) VALUES(?,?,?)",
                       (job,post_id,expected_state))
        else:
            db.execute("DELETE FROM manual_checks WHERE job=?", (job,))
    return state


def probe(rows, fetch):
    """Share each version lookup across all due posts for that gallery."""
    expected = {}
    for job, raw, version, count in rows:
        try:
            r = json.loads(raw)
            ids = r["imageIds"]
            if (api.positive(version) and version == r["modelVersionId"] and api.positive(r["id"])
                    and isinstance(ids, list) and ids and all(map(api.positive, ids))
                    and len(ids) == len(set(ids)) == count):
                expected[job] = {(r["id"], image) for image in ids}
        except (KeyError, TypeError, ValueError):
            continue
    found = set()
    if expected:
        route = f"images?modelVersionId={rows[0][2]}&sort=Newest&limit=100"
        for suffix in ("", "&nsfw=true"):
            for item in fetch(route + suffix)["items"]:
                if api.positive(item.get("postId")) and api.positive(item.get("id")):
                    found.add((item["postId"], item["id"]))
            if all(images <= found for images in expected.values()):
                break
    return {job for job, images in expected.items() if images <= found}


class Monitor:
    def __init__(self, db):
        db.execute("""CREATE TABLE IF NOT EXISTS gallery_checks(
            job TEXT PRIMARY KEY, first_at INTEGER, attempts INTEGER, due INTEGER)""")
        self.results = SimpleQueue()
        self.active = False
        self.next_at = 0

    def check_times(self, db, number):
        """Earliest eligible checks, including a server cooldown shared by galleries."""
        return dict(db.execute("""SELECT id,
            max(coalesce(g.due,unixepoch(updated)+120),
                coalesce((SELECT due FROM gallery_checks WHERE job=''),0))
            FROM jobs JOIN releases r ON r.job=id LEFT JOIN gallery_checks g ON g.job=id
            WHERE r.review=? AND state IN ('processing','check gallery')
            AND receipt IS NOT NULL""",(number,)))

    def due(self, db, now):
        rows = db.execute("""SELECT id,receipt,json_extract(plan,'$.modelVersionId'),
                json_array_length(plan,'$.images') FROM jobs LEFT JOIN gallery_checks ON job=id
                WHERE state IN ('processing','check gallery') AND receipt IS NOT NULL
                AND coalesce(due,unixepoch(updated)+120)<=?
                ORDER BY coalesce(due,unixepoch(updated)+120)""", (now,)).fetchall()
        return [row for row in rows if row[2] == rows[0][2]]

    def worker(self, rows):
        try:
            result = probe(rows, api.read)
        except Exception as error:
            # No HTTP error or incomplete response proves that a post failed.
            now = int(time.time())
            self.results.put((rows, set(), max(now+300, scheduler.retry_at(error, now))))
        else:
            self.results.put((rows, result, 0))

    def record(self, db, rows, matched, cooldown, now):
        with db:
            for job, raw, _, _ in rows:
                first, attempts = db.execute(
                    "SELECT first_at,attempts FROM gallery_checks WHERE job=?", (job,)
                ).fetchone() or (now, 0)
                late = now-first >= DAY
                state = "published" if job in matched else "check gallery" if late else "processing"
                changed = db.execute("""UPDATE jobs SET state=? WHERE id=? AND receipt=?
                    AND state IN ('processing','check gallery')""", (state, job, raw))
                if not changed.rowcount:
                    continue
                if state == "published":
                    db.execute("DELETE FROM gallery_checks WHERE job=?", (job,))
                else:
                    due = now+DAY if late else min(first+DAY, now+DELAYS[min(attempts,len(DELAYS)-1)])
                    db.execute("INSERT OR REPLACE INTO gallery_checks VALUES(?,?,?,?)",
                               (job, first, attempts+1, max(due, cooldown)))
            if cooldown:
                db.execute("INSERT OR REPLACE INTO gallery_checks VALUES('',0,0,?)", (cooldown,))

    def poll(self, db):
        now = int(time.time())
        if self.active:
            if self.results.empty():
                return
            self.active = False
            rows, matched, cooldown = self.results.get()
            self.next_at = max(now+30, cooldown)
            self.record(db, rows, matched, cooldown, now)
        if now < self.next_at:
            return
        self.next_at = now+30
        if db.execute("SELECT 1 FROM gallery_checks WHERE job='' AND due>?", (now,)).fetchone():
            return
        rows = self.due(db, now)
        if rows:
            Thread(target=self.worker, args=(rows,), daemon=True).start()
            self.active = True
