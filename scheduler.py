"""Durable review approvals and sequential release scheduling. Times are UTC epochs."""
import asyncio
from collections import Counter
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import json
import math
from pathlib import Path
import sys
import time
import uuid

import captions
import preparation


def schema(db):
    preparation.schema(db)
    db.execute("""CREATE TABLE IF NOT EXISTS schedules(
        review INTEGER PRIMARY KEY, config TEXT NOT NULL)""")
    db.execute("CREATE TABLE IF NOT EXISTS release_defaults(id INTEGER PRIMARY KEY, config TEXT NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS releases(
        job TEXT PRIMARY KEY, review INTEGER, batch INTEGER, position INTEGER, wave INTEGER,
        due INTEGER, retry INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0,
        note TEXT DEFAULT '', approved INTEGER, UNIQUE(review,batch))""")
    db.execute("""CREATE TABLE IF NOT EXISTS manual_checks(
        job TEXT PRIMARY KEY, post INTEGER NOT NULL, prior TEXT NOT NULL,
        confirmed_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE IF NOT EXISTS group_clock(
        review INTEGER PRIMARY KEY, wave INTEGER, started INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS pacing(
        id INTEGER PRIMARY KEY, until_at INTEGER DEFAULT 0, sent INTEGER DEFAULT 0,
        paused INTEGER DEFAULT 0, remaining INTEGER, checked INTEGER)""")
    with db:
        db.execute("INSERT OR IGNORE INTO pacing(id) VALUES(1)")


def defaults(db):
    row=db.execute("SELECT config FROM release_defaults WHERE id=1").fetchone()
    return json.loads(row[0]) if row else dict(at="15:00",target=100,interval=15,cycle=10,pause=120,missed="reschedule")


def save_defaults(db,cfg):
    validate(cfg)
    try:
        parsed=datetime.strptime(cfg["at"],"%H:%M")
        if parsed.strftime("%H:%M")!=cfg["at"]:
            raise ValueError
    except ValueError:
        raise ValueError("Enter a local time in HH:MM format, such as 15:00.") from None
    with db:
        db.execute("INSERT OR REPLACE INTO release_defaults VALUES(1,?)",(json.dumps(cfg),))


def settings(db, number):
    found = db.execute("SELECT config FROM schedules WHERE review=?", (number,)).fetchone()
    if found:
        return json.loads(found[0])
    now = datetime.now()
    cfg=defaults(db)
    hour,minute=map(int,cfg.pop("at").split(":"))
    start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if start <= now:
        start += timedelta(days=1)
    return dict(cfg,start=parse_local(start.strftime("%Y-%m-%d %H:%M")))


def local_time(value):
    return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")


def parse_local(text):
    moment = datetime.strptime(text, "%Y-%m-%d %H:%M")
    if datetime.fromtimestamp(moment.timestamp()) != moment:
        raise ValueError("This local time does not exist. Choose a different hour.")
    if moment.replace(fold=1).timestamp() != moment.timestamp():
        raise ValueError("That hour occurs twice. Choose an unambiguous local time.")
    return int(moment.timestamp())


def validate(cfg):
    for field, high in (("target",100000), ("interval",10080), ("cycle",1000), ("pause",86400)):
        if type(cfg[field]) is not int or not 1 <= cfg[field] <= high:
            raise ValueError(f"Choose {field} between 1 and {high}.")
    if cfg["missed"] not in ("reschedule","available","hold"):
        raise ValueError("Unknown missed-release policy.")


def schedule(groups, cfg):
    validate(cfg)
    used, wave = 0, 1
    result = {}
    for position, g in enumerate(groups):
        if "slot" in g:
            position, wave = g["slot"]
        size = len(g["members"])
        if "slot" not in g and used and used + size > cfg["target"]:
            wave += 1
            used = 0
        result[g["id"]] = (position, wave, cfg["start"] + (wave-1)*cfg["interval"]*60)
        used += size
    return result


def configure(db, number, cfg):
    validate(cfg)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM releases WHERE review=?", (number,)).fetchone():
            raise ValueError("Remove pending approvals before changing this schedule.")
        db.execute("INSERT OR REPLACE INTO schedules VALUES(?,?)", (number,json.dumps(cfg)))


def states(db, number):
    return {batch:(state, due, retry, note) for batch,state,due,retry,note in db.execute(
        """SELECT batch,state,due,retry,note FROM releases JOIN jobs ON job=id
           WHERE review=? ORDER BY position""", (number,))}


def snapshot(db, number):
    row = db.execute("SELECT data FROM reviews WHERE id=?", (number,)).fetchone()
    if not row:
        raise ValueError("Unknown review.")
    return json.loads(row[0])


def update(db, number, data):
    db.execute("UPDATE reviews SET data=? WHERE id=?", (json.dumps(data),number))


def thumbnail(db, number, shown, batch, member, target=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        data = snapshot(db, number)
        if data != shown:
            raise ValueError("Review changed. Refresh before editing.")
        group = captions.find(data, batch)
        if member not in group["members"]:
            raise ValueError("Image is no longer in this batch.")
        if target is None:
            # Freeze the original layout, including gaps, until the last unlock.
            if any(g.get("queued") for g in data["groups"]):
                slots = schedule(data["groups"], settings(db, number))
                for g in data["groups"]:
                    g["slot"] = list(slots[g["id"]][:2])
            preparation.edit(data, "remove-thumbnail", [member])
        else:
            preparation.edit(data, "reorder", [member, target])
        update(db, number, data)
    return data


def destination_label(plan):
    if plan.get("destination") == preparation.GENERAL:
        return "General image post"
    kind = "LoRA" if plan.get("gallery") else "Checkpoint"
    return f"{kind} {plan.get('modelId')} version {plan.get('modelVersionId')}"


def approve(db, number, shown, batch, text, cfg):
    # Only the interactive review calls this function. Never trust a stale screen.
    text = captions.clean(text)
    g = captions.find(shown, batch)
    rows = [shown["rows"][i-1] for i in g["members"]]
    if g["representative"] not in g["members"]:
        raise ValueError("Invalid representative.")
    for row in rows:
        captions.pixels(shown["root"], row)
    with db:
        db.execute("BEGIN IMMEDIATE")
        data = snapshot(db, number)
        if data != shown or cfg != settings(db, number):
            raise ValueError("Review or schedule changed. Refresh before approving.")
        group, target, flags = next(entry for entry in preparation.assess(db,data) if entry[0]["id"]==batch)
        if not target or flags or group.get("queued"):
            raise ValueError("Resolve batch warnings and destination before approval.")
        position, wave, due = schedule(data["groups"],cfg)[batch]
        job = uuid.uuid4().hex
        plan = dict(destination="gallery", title=text["title"],
                    detail=text["description"], images=rows, publish=True, root=data["root"],
                    cover=group["members"][0])
        if target == preparation.GENERAL:
            plan["destination"] = preparation.GENERAL
        else:
            plan.update(modelId=target[0], modelVersionId=target[1])
        if target != preparation.GENERAL and group.get("gallery"):
            checkpoint=data["targets"][rows[0]["hints"]["model_hash"][0]]
            plan.update(gallery=group["gallery"],checkpoint=[checkpoint["model"],checkpoint["version"]])
        db.execute("INSERT OR IGNORE INTO schedules VALUES(?,?)", (number,json.dumps(cfg)))
        db.execute("INSERT INTO jobs(id,state,plan) VALUES(?,?,?)", (job,"approved",json.dumps(plan)))
        db.executemany("INSERT INTO assets(hash,job) VALUES(?,?)", [(r["sha256"], job) for r in rows])
        db.execute("""INSERT INTO releases(job,review,batch,position,wave,due,approved)
                      VALUES(?,?,?,?,?,?,?)""",(job,number,batch,position,wave,due,int(time.time())))
        old = group.get("caption",{})
        source = old.get("source","manual") if all(old.get(k)==v for k,v in text.items()) else "manual"
        group["caption"] = dict(text, source=source, stale=False,notes=[])
        group["queued"] = job
        update(db,number,data)
    return job


def unapprove(db,number,batch):
    with db:
        db.execute("BEGIN IMMEDIATE")
        data = snapshot(db,number)
        group = captions.find(data,batch)
        job = group.get("queued")
        row = db.execute("""SELECT state FROM jobs JOIN releases ON id=job
            WHERE id=? AND review=? AND batch=? AND receipt IS NULL""",(job,number,batch)).fetchone()
        if not row or row[0] not in ("approved","deferred","held") or db.execute(
                "SELECT 1 FROM assets WHERE job=? AND remote IS NOT NULL",(job,)).fetchone():
            raise ValueError("Only unstarted posts can be removed. Check history.")
        db.execute("DELETE FROM assets WHERE job=?", (job,))
        db.execute("DELETE FROM releases WHERE job=?", (job,))
        db.execute("DELETE FROM jobs WHERE id=?", (job,))
        del group["queued"]
        if not any(g.get("queued") for g in data["groups"]):
            for g in data["groups"]:
                g.pop("slot",None)
        update(db,number,data)


def partial_upload(db,job,*,inspect_aside=False):
    """Only an intact prefix of upload tokens proves the create step was not reached."""
    row=db.execute("""SELECT plan FROM jobs JOIN releases ON id=job
        WHERE id=? AND state=? AND receipt IS NULL""",(job,"set aside" if inspect_aside else "uncertain")).fetchone()
    if not row:
        return None
    try:
        plan=json.loads(row[0])
        hashes=[item["sha256"] for item in plan["images"]]
        tokens=dict(db.execute("SELECT hash,remote FROM assets WHERE job=?",(job,)))
        if (plan.get("publish") is not True or not hashes or len(hashes)!=len(tokens)
                or set(hashes)!=set(tokens)):
            return None
        count=sum(token is not None for token in tokens.values())
        if count>=len(hashes) or any(tokens[h] is not None for h in hashes[count:]):
            return None
        for h in hashes[:count]:
            uuid.UUID(tokens[h])
        return count,len(hashes)
    except (ValueError,KeyError,TypeError,AttributeError):
        return None


ATTENTION=("uncertain","reconcile","set aside","held")


def recovery(db,review,batch):
    """Use reservations and receipt state, never free-form error text, to decide advice."""
    row=db.execute("""SELECT job,state,note FROM releases JOIN jobs ON id=job
                      WHERE review=? AND batch=?""",(review,batch)).fetchone()
    if not row:
        return ""
    job,state,note=row
    if state=="held":
        return f"{note} Remove approval in Review, fix the issue and approve again."
    if state=="reconcile":
        return "Receipt incomplete. Open the post and compare images. Check Civitai drafts if missing. Do not reupload."
    if state not in ("uncertain","set aside"):
        return ""
    aside=state=="set aside"
    progress=partial_upload(db,job,inspect_aside=aside)
    reason=note.rsplit(". ",1)[-1] if note else ""
    if reason not in ("Request timed out.","Connection failed.","Local storage error.","Invalid response.") and not (
            len(reason)==9 and reason.startswith(("HTTP 4","HTTP 5")) and reason[5:8].isdigit() and reason.endswith(".")):
        reason="Cause unavailable."
    if not progress:
        return (f"Post unconfirmed. {reason} Do not reupload. Check Civitai posts and drafts. "
                "If a matching draft exists, review it before publishing or discarding it.")
    count,total=progress
    action=("Check posts and drafts first. If absent, reupload manually on Civitai. Images stay reserved."
            if aside else "In Publishing, choose Set aside to continue other batches. Keep the originals.")
    return f"Upload interrupted. {count}/{total} confirmed. {reason} No post requested.\n{action}"


def set_aside(db,job,review,batch):
    """Stop blocking other approvals without releasing or replaying any asset."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        progress=partial_upload(db,job)
        if not progress or not db.execute(
            "SELECT 1 FROM releases WHERE job=? AND review=? AND batch=?",
            (job,review,batch)).fetchone():
            raise ValueError("Cannot isolate this batch. Check history and Civitai before retrying.")
        # Preserve the original failure reason across restarts.
        db.execute("UPDATE jobs SET state='set aside' WHERE id=?",(job,))


def queue(db):
    return db.execute("""SELECT review,batch,wave,due,state,retry,note,job,plan
        FROM releases JOIN jobs ON job=id ORDER BY due,review,position""").fetchall()


def listing(db):
    rows = queue(db)
    until,paused,remaining,checked = db.execute(
        "SELECT until_at,paused,remaining,checked FROM pacing WHERE id=1").fetchone()
    print("Paused" if paused else "Ready for supervised start",dict(Counter(r[4] for r in rows)))
    if checked:
        print("Last allowance:",remaining,"at",local_time(checked))
    if until > time.time():
        print("Wait until",local_time(until))
    for number,batch,wave,due,state,retry,note,job,raw in rows:
        plan=json.loads(raw)
        print(f"Review {number} batch {batch} | group {wave} | {local_time(due)} | {state}",
              destination_label(plan),ascii(plan["title"]),note,local_time(retry) if retry else "")


def retry_at(error, now):
    value = getattr(error,"retry_after","")
    if value.isdigit() and len(value)<=10:
        return now+int(value)
    try:
        return math.ceil(parsedate_to_datetime(value).timestamp())
    except (ValueError,TypeError,OverflowError,OSError):
        return 0


def next_slot(data, now):
    waits = []
    for row in data["limits"]:
        if row["id"] in ("posts.daily","posts.hourly") and row["remaining"] == 0:
            try:
                dt = datetime.fromisoformat(row["nextAt"])
                if not dt.tzinfo:
                    raise ValueError
                waits.append(max(now+5,math.ceil(dt.timestamp())))
            except (TypeError,KeyError,ValueError,OverflowError):
                waits.append(now+300)
    return max(waits,default=0)


def mark(db,job,state,note,until=0,attempts=0):
    with db:
        changed = db.execute("""UPDATE jobs SET state=?,updated=CURRENT_TIMESTAMP
            WHERE id=? AND state IN ('approved','deferred')""",(state,job)).rowcount
        if changed:
            db.execute("UPDATE releases SET note=?,retry=?,attempts=? WHERE job=?",
                       (note,until,attempts,job))
            if until:
                db.execute("UPDATE pacing SET until_at=max(until_at,?) WHERE id=1",(until,))


def group_floor(db, number, wave, interval):
    last = db.execute("SELECT wave,started FROM group_clock WHERE review=?", (number,)).fetchone()
    return last[1]+interval if last and last[0]!=wave else 0


def retime(db, number, allowed, start):
    """Inside the selection check transaction. Keep whole groups and all retry gates."""
    if number is None:
        # Preserve review-local waves, even when every review starts with wave 1.
        groups={}
        for review,job in db.execute("""SELECT review,job FROM releases JOIN jobs ON id=job
                WHERE state IN ('approved','deferred') ORDER BY review,position"""):
            if job in allowed:
                groups.setdefault(review,set()).add(job)
        if not groups or sum(map(len,groups.values()))!=len(allowed):
            raise ValueError("Queue changed. Review the selection again.")
        for review,jobs in groups.items():
            last=retime(db,review,jobs,start)
            start=last+settings(db,review)["interval"]*60
        return last
    cfg = settings(db,number)
    validate(cfg)
    interval = cfg["interval"]*60
    rows = [(job,wave,retry) for job,wave,retry in db.execute(
        """SELECT job,wave,retry FROM releases JOIN jobs ON id=job
           WHERE review=? AND state IN ('approved','deferred') ORDER BY wave,position""",
        (number,)) if job in allowed]
    if not rows or len(rows)!=len(allowed):
        raise ValueError("Queue changed. Review the selection again.")
    until,paused = db.execute("SELECT until_at,paused FROM pacing WHERE id=1").fetchone()
    if paused:
        raise ValueError("Publishing is paused.")
    due = max(start,until,group_floor(db,number,rows[0][1],interval))
    waves = {}
    for job,wave,retry in rows:
        waves[wave] = max(waves.get(wave,0),retry)
    for wave,retry in waves.items():
        waves[wave] = max(due,retry)
        due = waves[wave]+interval
    db.executemany("UPDATE releases SET due=? WHERE job=?",
                   [(waves[wave],job) for job,wave,_ in rows])
    return max(waves.values())


def shift(db,number,due,delay,allowed):
    with db:
        db.executemany("""UPDATE releases SET due=due+? WHERE job=? AND review=? AND due>=?
            AND job IN (SELECT id FROM jobs WHERE state IN ('approved','deferred'))""",
            ((delay,job,number,due) for job in allowed))


def head(db, allowed):
    for item in db.execute("""SELECT review,batch,due,state,retry,attempts,job,plan FROM releases
            JOIN jobs ON id=job WHERE state IN ('approved','deferred','uploading','creating','uncertain','reconcile')
            ORDER BY due,review,position"""):
        if item[3] not in ("approved","deferred") or item[6] in allowed:
            return item


async def tick(db, allowed, api, fetch, send, clock=time.time):
    """One sequential attempt. Return seconds to wait or None to stop."""
    now = int(clock())
    item = head(db,allowed)
    if not item:
        return None
    number,batch,due,state,retry,attempts,job,raw = item
    if state not in ("approved","deferred"):
        print("Interrupted or uncertain write. Inspect Civitai and history. No retry.")
        return None
    until,paused = db.execute("SELECT until_at,paused FROM pacing WHERE id=1").fetchone()
    if paused:
        return None
    wave = db.execute("SELECT wave FROM releases WHERE job=?", (job,)).fetchone()[0]
    floor = group_floor(db,number,wave,settings(db,number)["interval"]*60)
    wait = max(due,retry,until,floor)-now
    if wait > 0:
        return wait
    cfg = settings(db,number)
    interval = cfg["interval"]*60
    if now-due >= interval:
        if cfg["missed"]=="hold":
            mark(db,job,"held","Missed release. Review again.")
            return 0
        if cfg["missed"]=="reschedule":
            shift(db,number,due,now-due,allowed)
    plan = json.loads(raw)
    print(f"Review {number}, batch {batch}",flush=True)
    try:
        for row in plan["images"]:
            captions.pixels(plan["root"],row)
    except Exception:
        mark(db,job,"held","Source changed or missing. Review again.")
        return 0
    try:
        general = preparation.is_general(plan)
    except ValueError:
        mark(db,job,"held","Invalid destination. Review again.")
        return 0
    phase = "version"
    try:
        if not general:
            version = fetch("model-versions/"+str(plan["modelVersionId"]))
            expected = (plan["modelId"],plan["modelVersionId"])
            if plan.get("gallery"):
                key=plan["gallery"]
                selected=preparation.verify_resource(version,key)
                if (not selected or (selected["model"],selected["version"])!=expected or
                        any(key not in preparation.lora_keys(row) or not preparation.consistent_parent(row,selected)
                            for row in plan["images"])):
                    mark(db,job,"held","LoRA gallery mismatch. Check destination.")
                    return 0
                expected=tuple(plan["checkpoint"])
                version=fetch("model-versions/"+str(expected[1]))
            for row in plan["images"]:
                target = preparation.match(version,row["hints"]["model_hash"][0])
                if not target or (target["model"],target["version"]) != expected:
                    mark(db,job,"held","Model or file hash mismatch.")
                    return 0
        phase = "limits"
        data = fetch(api.LIMITS)
        slots = api.allowance(data)
    except Exception as exc:
        status = getattr(exc,"status",None)
        if status in (401,403):
            print("Access denied. Check credentials or visibility before restarting.")
            return None
        if phase=="version" and status in (400,404,410,422):
            mark(db,job,"held","Public lookup rejected. Check destination.")
            return 0
        attempts += 1
        now = math.ceil(clock())
        until = max(retry_at(exc,now),now+min(900,30*2**min(attempts-1,5)))
        if attempts >= 5:
            mark(db,job,"held","Read attempts exhausted.",until,attempts)
            return None
        mark(db,job,"deferred","Read unavailable. Recheck after",until,attempts)
        return until-now
    now = int(clock())
    with db:
        db.execute("UPDATE pacing SET remaining=?, checked=? WHERE id=1",(slots,now))
    pending = sum(1 for r in db.execute("""SELECT job FROM releases JOIN jobs ON job=id
                         WHERE state IN ('approved','deferred')""") if r[0] in allowed)
    if pending > slots:
        print(f"{pending} pending, {slots} slots reported. Excess posts will wait.",flush=True)
    if slots == 0:
        until = next_slot(data,now)
        mark(db,job,"deferred","Rolling allowance exhausted. Recheck after",until)
        print("No slots. Recheck at",local_time(until),flush=True)
        return until-now
    if db.execute("SELECT paused FROM pacing WHERE id=1").fetchone()[0]:
        return None
    try:
        result = await api.submit(db,plan,True,send,slots,approved=True,reserved=job)
    except Exception:
        mark(db,job,"held","Preflight failed. Review again.")
        print("Stopped. Inspect history before continuing.")
        return None
    if result["state"]!="processing":
        print("Receipt requires reconciliation. No retry.")
        return None
    print("Acknowledged",result["url"],flush=True)
    return 0


def claim(db, job, plan):
    """Caller commits this transaction before transmitting any bytes."""
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("""SELECT state,plan,due,retry FROM jobs JOIN releases ON id=job
                        WHERE job=?""",(job,)).fetchone()
    now = time.time()
    paused,until = db.execute("SELECT paused,until_at FROM pacing WHERE id=1").fetchone()
    if (not row or row[0] not in ("approved","deferred") or json.loads(row[1]) != plan
            or paused or max(row[2],row[3],until)>now):
        raise ValueError("Queue changed. Refresh.")
    if db.execute("""SELECT 1 FROM jobs JOIN releases ON job=id
                     WHERE state IN ('uploading','creating','uncertain','reconcile')""").fetchone():
        raise ValueError("Another release needs attention.")
    hashes = {r[0] for r in db.execute("SELECT hash FROM assets WHERE job=? AND remote IS NULL",(job,))}
    if not hashes or hashes != {i["sha256"] for i in plan["images"]}:
        raise ValueError("Reservation mismatch.")
    number,wave = db.execute("SELECT review,wave FROM releases WHERE job=?", (job,)).fetchone()
    if group_floor(db,number,wave,settings(db,number)["interval"]*60)>now:
        raise ValueError("Group interval still active.")
    db.execute("""INSERT INTO group_clock VALUES(?,?,?) ON CONFLICT(review)
        DO UPDATE SET wave=excluded.wave,started=excluded.started WHERE wave!=excluded.wave""",
        (number,wave,math.ceil(now)))
    db.execute("UPDATE jobs SET state='uploading',updated=CURRENT_TIMESTAMP WHERE id=?",(job,))
    db.execute("UPDATE releases SET note='',retry=0 WHERE job=?",(job,))


def finish(db,job):
    number = db.execute("SELECT review FROM releases WHERE job=?",(job,)).fetchone()[0]
    cfg = settings(db,number)
    sent = db.execute("SELECT sent FROM pacing WHERE id=1").fetchone()[0]+1
    if sent >= cfg["cycle"]:
        db.execute("UPDATE pacing SET sent=0,until_at=max(until_at,?) WHERE id=1",
                   (math.ceil(time.time())+cfg["pause"],))
    else:
        db.execute("UPDATE pacing SET sent=? WHERE id=1",(sent,))


async def run_session(db,api,allowed,key):
    server = Path(__file__).resolve().parent/"civitai-mcp-server"/"dist"/"index.js"
    def fetch(route):
        return api.read(route,key) if route==api.LIMITS else api.read(route)
    async with api.connection(server,key) as send:
        while True:
            delay = await tick(db,allowed,api,fetch,send)
            if delay is None:
                break
            if delay:
                await asyncio.sleep(min(5,delay))
    print("Session ended. Check queue status.")


def start(db,api,only=None):
    if only is None:
        listing(db)
    if db.execute("SELECT paused FROM pacing WHERE id=1").fetchone()[0]:
        raise ValueError("Queue is paused. Resume before starting.")
    selected = [r for r in queue(db) if r[4] in ("approved","deferred")]
    if only is not None:
        selected=[r for r in selected if r[:2]==tuple(only)]
        if len(selected)!=1:
            raise ValueError("This batch is not approved or has already started. Check queue status.")
        number,batch,_,due,_,_,_,_,raw=selected[0]
        plan=json.loads(raw)
        print(f"Only review {number}, batch {batch} at {local_time(due)} local. Past times may run immediately.")
        print(destination_label(plan))
        print(ascii(plan["title"]),ascii(plan["detail"]))
        for row in plan["images"]:
            print(ascii(row["file"]))
    if not selected:
        raise ValueError("No approved posts.")
    if any(r[4] in ("uploading","creating","uncertain","reconcile") for r in queue(db)):
        raise ValueError("Check interrupted or uncertain writes before starting.")
    if not sys.stdin.isatty():
        raise ValueError("An interactive terminal is required.")
    phrase = f"PUBLISH {len(selected)} POSTS" if only is None else f"PUBLISH {number} {batch}"
    print("This will upload original images with embedded metadata and make approved posts public.")
    print("Only the approved posts listed for this session are included. Keep this window open.")
    if input(f"Type {phrase} to start > ") != phrase:
        raise ValueError("Cancelled.")
    key = api.prompt_key()
    asyncio.run(run_session(db,api,{r[7] for r in selected},key))
