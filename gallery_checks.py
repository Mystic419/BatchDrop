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
    "processing": "Accepted. Waiting for public visibility. Checks run while BatchDrop is open.",
    "check gallery": "Still unconfirmed. Open the post to check it. Daily checks continue. Do not repost.",
    "published": "All images verified at the selected destination.",
    MANUAL: "You confirmed this post. Automatic post checks are off."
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
    if rows and rows[0][2] == "general":
        # Each post has its own public feed. Check one per monitor cycle.
        job, raw, _, count = rows[0]
        receipt = json.loads(raw)
        if (receipt.get("destination") == "general" and len(receipt.get("imageIds") or []) == count
                and api.gallery(receipt, fetch)):
            return {job}
        return set()
    for job, raw, version, count in rows:
        try:
            r = json.loads(raw)
            ids = r["imageIds"]
            if (api.positive(version) and version == rows[0][2] and version == r["modelVersionId"] and api.positive(r["id"])
                    and isinstance(ids, list) and ids and all(map(api.positive, ids))
                    and len(ids) == len(set(ids)) == count):
                expected[job] = {(r["id"], image) for image in ids}
        except (KeyError, TypeError, ValueError):
            continue
    found = set()
    if expected:
        route = f"images?modelVersionId={rows[0][2]}&sort=Newest&limit=100"
        found = api.gallery_matches(route, set().union(*expected.values()), fetch)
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
            WHERE (? IS NULL OR r.review=?) AND state IN ('processing','check gallery')
            AND receipt IS NOT NULL""",(number,number)))

    def due(self, db, now):
        rows = db.execute("""SELECT id,receipt,
            CASE WHEN json_extract(plan,'$.destination')='general' THEN 'general'
                 ELSE json_extract(plan,'$.modelVersionId') END,
                json_array_length(plan,'$.images') FROM jobs LEFT JOIN gallery_checks ON job=id
                WHERE state IN ('processing','check gallery') AND receipt IS NOT NULL
                AND coalesce(due,unixepoch(updated)+120)<=?
                ORDER BY coalesce(due,unixepoch(updated)+120)""", (now,)).fetchall()
        if rows and rows[0][2] == "general":
            return rows[:1]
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

def recheck(db, fetch):
    """One bounded read per pending gallery, preserving unmatched retry schedules."""
    now=int(time.time())
    if db.execute("SELECT 1 FROM gallery_checks WHERE job='' AND due>?",(now,)).fetchone():
        print("Gallery checks are cooling down. Try again later.")
        return
    groups={}
    for row in db.execute("""SELECT id,receipt,
            CASE WHEN json_extract(plan,'$.destination')='general' THEN 'general'
                 ELSE json_extract(plan,'$.modelVersionId') END,
            json_array_length(plan,'$.images') FROM jobs
            WHERE state IN ('processing','check gallery') AND receipt IS NOT NULL"""):
        groups.setdefault(row[0] if row[2]=="general" else row[2],[]).append(row)
    print("Pending posts:",sum(map(len,groups.values())),flush=True)
    total=0
    for version,rows in groups.items():
        try:
            matched=probe(rows,fetch)
        except Exception as error:
            now=int(time.time())
            wait=max(now+300,scheduler.retry_at(error,now))
            with db:
                db.execute("""INSERT INTO gallery_checks VALUES('',0,0,?)
                    ON CONFLICT(job) DO UPDATE SET due=max(due,excluded.due)""",(wait,))
            print("Public lookup unavailable. Unconfirmed posts kept for later.")
            break
        with db:
            for job,raw,_,_ in rows:
                if job in matched:
                    changed=db.execute("""UPDATE jobs SET state='published'
                        WHERE id=? AND receipt=? AND state IN ('processing','check gallery')""",(job,raw))
                    if changed.rowcount:
                        db.execute("DELETE FROM gallery_checks WHERE job=?",(job,))
                        total+=1
        label = "General post" if rows[0][2]=="general" else f"Gallery {version}"
        print(f"{label} matched {len(matched)} of {len(rows)} posts.",flush=True)
    print("Updated to published:",total,"No images uploaded.")
    return total


def main():
    import os
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    path=Path(os.environ["LOCALAPPDATA"])/"BatchDrop"/"pilot.sqlite3"
    try:
        with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=5)) as db:
            recheck(db,api.read)
    except (OSError,sqlite3.Error,ValueError):
        print("Cannot access the BatchDrop journal. Use the same Windows account as BatchDrop.")
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
