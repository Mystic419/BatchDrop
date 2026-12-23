"""BatchDrop — Intelligent Image Publishing. One supervised batch only."""
import argparse
import preparation
import scheduler
import captions
import vision
from contextlib import asynccontextmanager
import asyncio
import base64
import getpass
import hashlib
import io
import json
import os
import re
from pathlib import Path
import sqlite3
import sys
import time
import uuid
import warnings
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta
from urllib.parse import quote
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.error import HTTPError, URLError
from PIL import Image

SITE = "https://civitai.red"
CAPTION_TEST = Path(__file__).with_name("CAPTION_TEST").is_file()
PORTABLE = Path(__file__).with_name("PORTABLE").is_file()
NODE = Path(__file__).resolve().parent / "node" / "node.exe"
MAX_BYTES = 10 * 1024 * 1024
LIMITS = "me/limits?ids=posts.daily,posts.hourly"


class Stop(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Stop(reason)


def positive(x):
    return type(x) is int and x > 0


def hints(value, found, depth=0):
    if depth > 32:
        return
    if isinstance(value, dict):
        lora = str(value.get("type","")).lower() == "lora"
        if lora:
            versions={str(value[k]) for k in ("versionId","modelVersionId","model_version_id") if k in value}
            parents={str(value[k]) for k in ("modelId","model_id") if k in value}
            if len(versions)==1 and len(parents)<=1 and all(
                    re.fullmatch(r"[1-9][0-9]{0,14}",v) for v in versions|parents):
                version=versions.pop()
                found.setdefault("lora version",set()).add(version)
                if parents:
                    found.setdefault("lora_parent",set()).add(version+"/"+parents.pop())
            else:
                found.setdefault("invalid_lora", set()).add("yes")
        for k, v in value.items():
            if not lora and (k.lower().replace("_","") == "modelhash" or
                    (k.lower()=="versionid" and "type" not in value) or
                    (k.lower().replace("_","") in ("modelid","modelversionid") and not isinstance(v,(int,str)))):
                found.setdefault("resource_present", set()).add("yes")
            if lora and k.lower() in ("modelid","model_id","modelversionid","model_version_id","versionid"):
                continue
            if k.lower() in ("modelversionid", "model_version_id", "modelid", "model_id",
                             "seed", "noise_seed", "ckpt_name", "lora_name", "checkpoint"):
                if isinstance(v, (int, str)):
                    found.setdefault(k, set()).add(str(v)[:200])
            if k == "versionId" and "type" in value:
                found.setdefault(str(value["type"])[:40] + " version", set()).add(str(v)[:32])
            hints(v, found, depth + 1)
    elif isinstance(value, list):
        for item in value:
            hints(item, found, depth + 1)


def parameter_hints(raw):
    """Recognize the final settings line only. Never return prompt text."""
    if not isinstance(raw, str) or not raw.strip():
        return {}
    line = raw.rstrip().rsplit("\n", 1)[-1]
    if not line.startswith("Steps: ") or len(line) > 8192:
        return {}
    fields = {}
    for part in line.split(", "):
        name, _, value = part.partition(": ")
        if name in ("Seed", "Model hash", "Model"):
            if name in fields:
                return {}
            fields[name] = value
    if not (re.fullmatch(r"[0-9]{1,20}", fields.get("Seed", ""))
            and re.fullmatch(r"[a-fA-F0-9]{10}|[a-fA-F0-9]{64}", fields.get("Model hash", ""))
            and re.fullmatch(r"[\w .()+-]{1,180}", fields.get("Model", ""))):
        return {}
    return {"seed": fields["Seed"], "model_hash": fields["Model hash"].lower(),
            "ckpt_name": fields["Model"]}


def lora_hints(raw, found):
    """Only read named settings from the final generation settings line."""
    line = raw.rstrip().rsplit("\n",1)[-1]
    for match in re.finditer(r'(?:^|, )Lora hashes: (?:"([^"]*)"|([^,"]+))',line,re.I):
        for item in (match[1] or match[2] or "").split(","):
            name,sep,digest = item.rpartition(":")
            digest = digest.strip().lower()
            if name.strip() and sep and re.fullmatch(r"[0-9a-f]{10}|[0-9a-f]{12}|[0-9a-f]{64}",digest):
                found.setdefault("lora_hash",set()).add(digest)
    for match in re.finditer(r'(?:^|, )Civitai resources: ',line,re.I):
        encoded=line[match.end():]
        if encoded.startswith('"['):
            encoded=encoded[1:].replace('""','"').replace('\\"','"')
        try:
            resources,_=json.JSONDecoder().raw_decode(encoded)
        except (ValueError,RecursionError):
            continue
        if isinstance(resources,list):
            for resource in resources:
                if isinstance(resource,dict) and str(resource.get("type","")).lower()=="lora":
                    hints(resource,found)


def inspect_image(path):
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES, "Image exceeds the 10 MiB limit.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as im:
            require(im.width * im.height <= 40_000_000 and not getattr(im, "is_animated", False),
                    "Use a still image up to 40 megapixels.")
            im.load()
            fields = dict(im.info)
            fields.update({"exif_" + str(k): v for k, v in im.getexif().items()})
            found = {}
            raw = fields.get("parameters")
            settings = parameter_hints(raw)
            if isinstance(raw, str):
                if raw.strip():
                    lora_hints(raw,found)
                if not settings and re.search(
                        r"(?:^|, )(?:(?:Model|Lora)(?: hash(?:es)?| ID| version)?|Civitai resources|Checkpoint):",
                        raw.rstrip().rsplit("\n",1)[-1], re.I):
                    found["resource_present"] = {"yes"}
            for name, value in settings.items():
                found[name] = {value}
            # Use both native ComfyUI records only as a grouping signal.
            # Keep raw prompts and workflow contents out of the review journal.
            native = {}
            for field, value in fields.items():
                if isinstance(value, bytes):
                    value = value.removeprefix(b"ASCII\\0\\0\\0").decode("utf8", "ignore")
                if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
                    try:
                        parsed = json.loads(value)
                        hints(parsed, found)
                        if field in ("prompt", "workflow") and isinstance(parsed, dict) and parsed:
                            native[field] = hashlib.sha256(value.encode()).hexdigest()
                    except (ValueError, RecursionError):
                        pass
            return dict(path=str(path.resolve()), sha256=hashlib.sha256(data).hexdigest(),
                        parameters_sha256=hashlib.sha256(raw.encode()).hexdigest() if settings else None,
                        comfy_sha256=hashlib.sha256((native["prompt"]+native["workflow"]).encode()).hexdigest()
                                     if len(native)==2 else None,
                        width=im.width, height=im.height, format=im.format,
                        metadata=sorted(fields), hints={k: sorted(v) for k, v in found.items()})


def scan(folder):
    """Suggest groups for review only. Do not reserve files or resolve targets."""
    data = preparation.discover(folder, inspect_image)
    groups, seen = [], set()
    for group in data["groups"]:
        rows = [data["rows"][i-1] for i in group["members"]]
        row = rows[0]
        recognized = bool(row["parameters_sha256"])
        groups.append(dict(files=[r["file"] for r in rows], duplicates=[], recognized=recognized,
                           **{k: row["hints"][k] for k in ("ckpt_name", "model_hash", "seed")
                              if recognized}))
        for r in rows:
            if r["sha256"] in seen:
                groups[-1]["duplicates"].append(r["file"])
            seen.add(r["sha256"])
    for path, reason in data["errors"]:
        print("Skipped", ascii(path), reason, file=sys.stderr)
    return groups


def prepare(paths, model, version, title, description):
    require(1 <= len(paths) <= preparation.MAX_POST_IMAGES, f"Choose 1 to {preparation.MAX_POST_IMAGES} files.")
    require(positive(model) and positive(version) and title.strip(), "Provide IDs and a title.")
    images = [inspect_image(p) for p in paths]
    require(len({i["sha256"] for i in images}) == len(images), "Duplicate image content.")
    return dict(modelId=model, modelVersionId=version, title=title.strip(),
                detail=description, images=images)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read(route, key=None):
    headers = {"Accept": "application/json", "User-Agent": "BatchDrop/0.1"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = Request(SITE + "/api/v1/" + route, headers=headers)
    try:
        with build_opener(NoRedirect).open(req, timeout=20) as response:
            return json.loads(response.read(8_000_000))
    except HTTPError as e:
        retry = e.headers.get("Retry-After", "")
        delay = f" Retry-After {retry} seconds." if re.fullmatch(r"[0-9]{1,10}", retry) else ""
        if retry and not delay:
            try:
                delay = f" Retry after {parsedate_to_datetime(retry).isoformat()}."
            except (ValueError, TypeError, OverflowError):
                pass
        error = Stop(f"Read stopped. HTTP {e.code}." + delay)
        error.status = e.code
        error.retry_after = retry
        error.retry_hint = str(error)
        raise error from None
    except (URLError, TimeoutError):
        raise Stop("Could not connect to civitai.red. Check DNS and network access.") from None


def allowance(data):
    rows = [r for r in data["limits"] if r["id"] in ("posts.daily", "posts.hourly")]
    require(any(r["id"] == "posts.daily" for r in rows), "Daily limit unavailable. Hold.")
    for r in rows:
        require(r.get("window") == "rolling" and positive(r.get("windowSeconds"))
                and positive(r.get("limit")) and type(r.get("used")) is int and r["used"] >= 0
                and type(r.get("remaining")) is int
                and 0 <= r["remaining"] <= max(0, r["limit"] - r["used"]),
                "Unknown limit data. Hold.")
    return min(r["remaining"] for r in rows)


def lookup(model, version, fetch=read):
    require(positive(model) and positive(version), "Provide positive IDs.")
    v = fetch("model-versions/" + str(version))
    require(v["id"] == version and v["modelId"] == model,
            "Model and version do not match.")
    return v


def verify_hash(model, version, digest, fetch=read):
    require(re.fullmatch(r"[0-9a-fA-F]{10}", digest), "Expected a 10-digit hexadecimal AutoV2 hash.")
    v = lookup(model, version, fetch)
    for file in v.get("files") or []:
        hashes = file.get("hashes") or {}
        auto, full = hashes.get("AutoV2"), hashes.get("SHA256")
        if isinstance(full, str) and re.fullmatch(r"[0-9a-fA-F]{64}", full):
            if full[:10].lower() != digest.lower():
                continue
            if auto is None:
                auto = full[:10]
        if isinstance(auto, str) and auto.lower() == digest.lower():
            return
    raise Stop("No matching file hash in the public response. Destination unconfirmed.")


def check(plan, key, fetch=read):
    v = lookup(plan["modelId"], plan["modelVersionId"], fetch)
    print("Target", ascii(v.get("model", {}).get("name")), ascii(v.get("name")))
    return report_limits(key, fetch)


def report_limits(key, fetch):
    data = fetch(LIMITS, key)
    slots = allowance(data)
    for row in data["limits"]:
        if row["id"] not in ("posts.daily", "posts.hourly"):
            continue
        print(f"{row['id']}  used {row['used']} of {row['limit']}  "
              f"remaining {row['remaining']}  rolling window {row['windowSeconds']}s")
        for field in ("nextAt", "resetAt"):
            value = row.get(field)
            if isinstance(value, str):
                try:
                    stamp = datetime.fromisoformat(value)
                except ValueError:
                    continue
                print(field, stamp.isoformat())
    return slots


def prompt_key():
    require(sys.stdin.isatty(), "Use an interactive terminal.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Civitai key (hidden for this run only) > ").strip()
    require(key and key.isascii() and key.isprintable(), "Invalid key.")
    return key


def journal(path):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, state TEXT, plan TEXT, receipt TEXT, updated DEFAULT CURRENT_TIMESTAMP)")
    db.execute("CREATE TABLE IF NOT EXISTS assets(hash TEXT PRIMARY KEY, job TEXT, remote TEXT)")
    return db


def tool_failure(data):
    # Never persist response bodies, signed upload URLs or exception messages.
    error=Stop("MCP operation failed.")
    message=data.get("error") if isinstance(data,dict) else None
    if isinstance(message,str):
        match=re.match(r"(?:API |Upload PUT failed: |[a-zA-Z.]+ failed: )([45][0-9]{2})\b",message)
        if match:
            error.status=int(match[1])
        elif message=="fetch failed":
            return ConnectionError()
    return error


def failure_reason(exc):
    status=getattr(exc,"status",None)
    if type(status) is int and 400<=status<=599:
        return f"HTTP {status}."
    if isinstance(exc,TimeoutError):
        return "Request timed out."
    if isinstance(exc,ConnectionError):
        return "Connection failed."
    if isinstance(exc,sqlite3.Error):
        return "Local storage error."
    if isinstance(exc,(KeyError,ValueError,TypeError)):
        return "Invalid response."
    return "Cause unavailable."


async def submit(db, plan, publish, call, remaining, approved=False, reserved=None):
    require(approved and positive(remaining), "Approval and posting allowance required.")
    require(1 <= len(plan["images"]) <= preparation.MAX_POST_IMAGES, "Invalid image count for one post.")
    general = preparation.is_general(plan)
    blobs = []
    for row in plan["images"]:
        with open(row["path"], "rb") as f:
            data = f.read(MAX_BYTES + 1)
        require(hashlib.sha256(data).hexdigest() == row["sha256"], "File changed. Review again.")
        blobs.append(data)
    job = reserved or uuid.uuid4().hex
    try:
        with db:
            if reserved:
                require(publish is True, "Queued posts must match the approved operation.")
                scheduler.claim(db, job, plan)
            else:
                db.execute("INSERT INTO jobs(id,state,plan) VALUES(?,?,?)",
                           (job, "uploading", json.dumps(dict(plan, publish=publish))))
                db.executemany("INSERT INTO assets(hash,job) VALUES(?,?)",
                               [(i["sha256"], job) for i in plan["images"]])
    except sqlite3.IntegrityError:
        raise Stop("Already reserved. Check history before taking further action.") from None
    images = []
    try:
        for idx, (row, blob) in enumerate(zip(plan["images"], blobs)):
            up = await call("upload_image", {"data": base64.b64encode(blob).decode("ascii")})
            token = str(uuid.UUID(up["uuid"]))
            with db:
                db.execute("UPDATE assets SET remote=? WHERE hash=?", (token, row["sha256"]))
            images.append(dict(uuid=token, width=row["width"], height=row["height"]))
        with db:
            db.execute("UPDATE jobs SET state='creating',updated=CURRENT_TIMESTAMP WHERE id=?", (job,))
        request = dict(images=images, title=plan["title"], detail=plan["detail"], publish=publish)
        if not general:
            request["modelVersionId"] = plan["modelVersionId"]
        result = await call("create_post", request)
        require(positive(result.get("id")), "Missing post ID.")
        ids = result.get("imageIds", [])
        receipt = dict(id=result["id"], url=SITE + "/posts/" + str(result["id"]),
                       imageIds=[i for i in ids if positive(i)] if isinstance(ids, list) else [],
                       **({"destination": preparation.GENERAL} if general else
                          {"modelVersionId": plan["modelVersionId"]}))
        valid = (isinstance(ids, list) and len(ids) == len(set(receipt["imageIds"])) == len(images)
                 and result.get("published") is publish and "publishedAt" in result
                 and (bool(result["publishedAt"]) if publish else result["publishedAt"] is None))
        state = ("processing" if publish else "draft") if valid else "reconcile"
        with db:
            db.execute("UPDATE jobs SET state=?,receipt=?,updated=CURRENT_TIMESTAMP WHERE id=?",
                       (state, json.dumps(receipt), job))
            if reserved:
                scheduler.finish(db,job)
        return dict(receipt, state=state)
    except Exception as exc:
        with db:
            db.execute("UPDATE jobs SET state='uncertain',updated=CURRENT_TIMESTAMP WHERE id=?", (job,))
            if reserved:
                note=(f"Upload interrupted. {len(images)}/{len(blobs)} confirmed. No post requested."
                      if len(images)<len(blobs) else "Post creation unconfirmed. Check Civitai. Do not retry.")
                db.execute("UPDATE releases SET note=? WHERE job=?",(note+" "+failure_reason(exc),job))
        raise Stop("Outcome uncertain. Check history and Civitai. Do not retry.") from None


def gallery_matches(route, wanted, fetch):
    """Return exact (post, image) pairs. Never follow remote nextPage URLs."""
    found = set()
    # X includes the intermediate Soft rating omitted by both legacy filters.
    # Keep the legacy first pages as fallbacks for differing feed behavior.
    for suffix, budget in (("&nsfw=X", 10), ("", 1), ("&nsfw=true", 1)):
        cursor = ""
        seen = set()
        for page in range(budget):
            if found == wanted:
                return found
            if page:
                time.sleep(0.5)
            data = fetch(route + suffix + cursor)
            items = data["items"]
            for item in items:
                pair = (item.get("postId"), item.get("id"))
                if all(map(positive, pair)) and pair in wanted:
                    found.add(pair)
            token = (data.get("metadata") or {}).get("nextCursor")
            if (not items or not isinstance(token,str) or not token or len(token)>512
                    or token in seen):
                break
            seen.add(token)
            cursor = "&cursor=" + quote(token,safe="")
    return found


def gallery(receipt, fetch=read):
    if receipt.get("destination") == preparation.GENERAL:
        ids = receipt["imageIds"]
        post = receipt["id"]
        require(positive(post) and isinstance(ids,list) and ids and all(map(positive,ids))
                and len(ids)==len(set(ids)) and "modelVersionId" not in receipt, "Invalid general receipt.")
        wanted = {(post, i) for i in ids}
        return gallery_matches(f"images?postId={post}&limit=100", wanted, fetch) == wanted
    ids = set(receipt["imageIds"])
    require(ids and all(map(positive, ids)) and positive(receipt["id"])
            and positive(receipt["modelVersionId"]), "Missing post, version or image IDs.")
    def unmatched(route):
        wanted={(receipt["id"],i) for i in ids}
        return ids-{i for _,i in gallery_matches(route,wanted,fetch)}

    missing = unmatched(f"images?modelVersionId={receipt['modelVersionId']}&sort=Newest&limit=100")
    if missing:
        print(f"Version feed matched {len(ids)-len(missing)}/{len(ids)}. Unconfirmed IDs:", sorted(missing))
        try:
            unseen = unmatched(f"images?postId={receipt['id']}&limit=100")
            print(f"Public post feed matched {len(ids)-len(unseen)}/{len(ids)}. Unconfirmed IDs:", sorted(unseen))
        except Exception:
            print("Public post check unavailable.")
        print("Public API verification is incomplete. Check the signed-in view. Do not re-upload.")
    return not missing


def measure_draft(key, before, fetch):
    print("After draft (immediate snapshot)")
    try:
        after = report_limits(key, fetch)
    except Exception:
        print("Draft receipt saved. Allowance unavailable. Do not repeat the upload.")
        return
    print(f"Available slots: {before} -> {after} (change {after-before:+d})")


@asynccontextmanager
async def connection(server, key):
    require(not CAPTION_TEST, "Publishing is disabled in the portable caption test.")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    server = server.resolve(strict=True)
    require(server.name == "index.js" and server.parent.name == "dist", "Expected official dist/index.js.")
    if PORTABLE:
        require(NODE.is_file(), "Bundled Node runtime missing. Extract the complete ZIP again.")
    params = StdioServerParameters(command=str(NODE) if PORTABLE else "node", args=[str(server)],
        env=dict(MCP_TRANSPORT="stdio", CIVITAI_API_URL=SITE, CIVITAI_WEB_URL=SITE, CIVITAI_API_KEY=key))
    with open(os.devnull, "w") as sink:
        async with stdio_client(params, errlog=sink) as (r, w):
            async with ClientSession(r, w, read_timeout_seconds=timedelta(seconds=90)) as client:
                await client.initialize()
                async def call(name, args):
                    result = await client.call_tool(name, args)
                    if result.isError:
                        raise tool_failure(result.structuredContent)
                    require(result.structuredContent, "MCP operation failed.")
                    return result.structuredContent
                yield call


async def live(server, db, plan, publish, key):
    async with connection(server, key) as call:
        print("Before upload")
        slots = check(plan, key)
        receipt = await submit(db, plan, publish, call, slots, approved=True)
        if receipt["state"] == "draft":
            print("Draft receipt saved for post", receipt["id"], flush=True)
            measure_draft(key, slots, read)
        elif receipt["state"] == "reconcile":
            print("Inconsistent receipt. Inspect history and Civitai. Do not retry.")
        return receipt


def stored_draft(db, post):
    require(positive(post), "Invalid post ID.")
    matches = []
    for job, raw in db.execute("SELECT id,receipt FROM jobs WHERE state='draft'"):
        receipt = json.loads(raw)
        if receipt["id"] == post and positive(receipt["id"]):
            matches.append((job, raw))
    require(len(matches) == 1, "Expected one saved draft. Inspect history. Do not re-upload.")
    return matches[0]


async def publish_existing(db, draft, call, slots, approved=False):
    job, raw = draft
    receipt = json.loads(raw)
    post = receipt["id"]
    require(approved and positive(slots) and positive(post), "Approval and allowance required.")
    with db:
        claimed = db.execute("UPDATE jobs SET state='publishing',updated=CURRENT_TIMESTAMP "
                             "WHERE id=? AND state='draft' AND receipt=?", (job, raw))
        require(claimed.rowcount == 1, "Draft already claimed or changed. Check history.")
    try:
        result = await call("publish_post", {"id": post})
        require(result.get("ok") is True and positive(result.get("id")) and result["id"] == post
                and isinstance(result.get("publishedAt"), str) and result["publishedAt"],
                "Incomplete publication response.")
        datetime.fromisoformat(result["publishedAt"])
    except Exception:
        with db:
            db.execute("UPDATE jobs SET state='reconcile',updated=CURRENT_TIMESTAMP WHERE id=?", (job,))
        raise Stop("Publication uncertain. Check Civitai. Do not retry.") from None
    with db:
        db.execute("UPDATE jobs SET state='processing',updated=CURRENT_TIMESTAMP WHERE id=?", (job,))
    return receipt


async def release(server, db, draft, key):
    print("Before publication")
    slots = report_limits(key, read)
    require(positive(slots), "No available slots. Draft unchanged.")
    async with connection(server, key) as call:
        receipt = await publish_existing(db, draft, call, slots, approved=True)
        print("Publication acknowledged:", SITE + "/posts/" + str(receipt["id"]), flush=True)
    print("After publication")
    try:
        after = report_limits(key, read)
        print(f"Available slots: {slots} -> {after} (change {after-slots:+d})")
    except Exception:
        print("Allowance check unavailable. Do not publish again.")
    try:
        matched = gallery(receipt)
    except Exception:
        matched = False
    print("All images matched in version feed." if matched else
          "Gallery unconfirmed. Check later with python batchdrop.py verify " + str(receipt["id"]))


def single(db, files, parser):
    """Stage only the named originals, then require both visual and terminal approval."""
    import review_ui
    require(sys.stdin.isatty(),"Use an interactive terminal.")
    require(1<=len(files)<=preparation.MAX_POST_IMAGES,f"Choose 1 to {preparation.MAX_POST_IMAGES} images.")
    root=files[0].parent.resolve(strict=True)
    require(all(f.parent.resolve(strict=True)==root for f in files),"Choose files in one folder.")
    names=[f.name for f in files]
    require(len(set(n.casefold() for n in names))==len(names),"Duplicate file selection.")
    data=preparation.discover(root,inspect_image,names=names,timestamp_seconds=preparation.timestamp_window(db))
    require(not data["errors"] and len(data["rows"])==len(names) and len(data["groups"])==1,
            "Selection must form one complete recognized batch. No upload attempted.")
    number=preparation.resolve(db,data,read)
    print(f"Saved review {number}. Existing reviews are excluded from this session.")
    group,target,flags=next(preparation.assess(db,data))
    require(target and not flags,"Review blocked: "+", ".join(flags)+". Check history before proceeding.")
    try:
        captions.run(db,parser.parse_args(["caption",str(number)]))
    except (vision.WorkerError,ValueError,OSError):
        print("Local captioning unavailable. Enter the text in the review window.")
    cfg=scheduler.settings(db,number)
    cfg["start"]=int((datetime.now()+timedelta(minutes=4)).replace(second=0,microsecond=0).timestamp())
    scheduler.configure(db,number,cfg)
    print("Check gallery, images, text and release time. Approve and close the window to continue.")
    review_ui.open_review(db,number,single=True)
    batch=group["id"]
    if batch not in scheduler.states(db,number):
        print("No approval. Nothing sent.")
        return
    print(f"To resume only this batch later: python batchdrop.py run-queue --only {number} {batch}")
    scheduler.start(db,sys.modules[__name__],only=(number,batch))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    captions.add_commands(sub)
    sub.add_parser("monitor",help="Watch the latest discovery run without starting a scan")
    discovery_cmd=sub.add_parser("discovery",help="Configure or run local image discovery")
    mode=discovery_cmd.add_mutually_exclusive_group()
    mode.add_argument("--now",action="store_true")
    mode.add_argument("--scheduled",action="store_true")
    for command in ("validate","queue","pause","resume","run-queue"):
        q = sub.add_parser(command)
        if command == "validate":
            q.add_argument("number",type=int)
        elif command=="run-queue":
            q.add_argument("--only",nargs=2,type=int,metavar=("REVIEW","BATCH"))
    single_parser=sub.add_parser("single",help="Review and schedule one named batch with separate publication confirmation")
    single_parser.add_argument("files",nargs="+",type=Path)
    sub.add_parser("history")
    prep = sub.add_parser("prepare", help="Save folder batches for review. Public checkpoint lookups only.")
    prep.add_argument("folder", type=Path)
    prep.add_argument("--recursive", action="store_true")
    prep.add_argument("--offline", action="store_true", help="Use cached targets only")
    prep.add_argument("--seconds", type=int, default=30)
    sub.add_parser("reviews", help="List saved folder reviews")
    review = sub.add_parser("review", help="Inspect or correct a saved review without uploading")
    review.add_argument("number", type=int)
    edits = review.add_mutually_exclusive_group()
    for option in ("split", "cover", "exclude"):
        edits.add_argument("--" + option, nargs=1, type=int, metavar="IMAGE")
    edits.add_argument("--exclude-batch", nargs=1, type=int, metavar="BATCH")
    edits.add_argument("--move", nargs=2, type=int, metavar=("IMAGE","DESTINATION"))
    edits.add_argument("--merge", nargs=2, type=int, metavar=("SOURCE","DESTINATION"))
    existing = sub.add_parser("publish-draft", help="Make an existing saved draft public once.")
    existing.add_argument("post", type=int)
    existing.add_argument("--server", type=Path, default=Path(__file__).resolve().parent /
                          "civitai-mcp-server" / "dist" / "index.js")
    sub.add_parser("limits", help="Read current posting allowance only.")
    target = sub.add_parser("target")
    target.add_argument("model", type=int)
    target.add_argument("version", type=int)
    target.add_argument("digest")
    sub.add_parser("scan").add_argument("folder", type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("post", type=int)
    for action in ["preview", "check", "draft", "publish"]:
        p = sub.add_parser(action)
        p.add_argument("--model", required=True, type=int)
        p.add_argument("--version", required=True, type=int)
        p.add_argument("--title", required=True)
        p.add_argument("--description", default="")
        p.add_argument("files", nargs="+", type=Path)
        if action in ("draft", "publish"):
            p.add_argument("--server", type=Path, required=True)
    a = parser.parse_args()
    if a.action == "limits":
        print("Available slots", report_limits(prompt_key(), read))
        return
    if a.action == "target":
        verify_hash(a.model, a.version, a.digest)
        print("Public model ID, version ID and short file hash match.")
        return
    if a.action == "scan":
        print(json.dumps(scan(a.folder), indent=2))
        print("Offline suggestions only. Review grouping and confirm model version separately.")
        return
    home = Path(os.environ.get("LOCALAPPDATA", Path.home())) / ("BatchDropTest" if CAPTION_TEST else "BatchDrop")
    def database():
        home.mkdir(exist_ok=True)
        return journal(home / "pilot.sqlite3")
    if a.action in ("discovery","monitor"):
        import discovery
        from contextlib import closing
        with closing(database()) as db:
            scheduler.schema(db)
            discovery.schema(db)
            if a.action=="monitor":
                import discovery_monitor
                discovery_monitor.window(db)
            elif a.now or a.scheduled:
                result=discovery.run(db,sys.modules[__name__],parser,a.scheduled)
                print(result)
            else:
                discovery.window(db)
        return
    if a.action in ("validate","queue","pause","resume","run-queue","single"):
        db = database()
        try:
            scheduler.schema(db)
            if a.action == "single":
                single(db,a.files,parser)
            elif a.action == "validate":
                import review_ui
                review_ui.open_review(db, a.number)
            elif a.action == "run-queue":
                scheduler.start(db, sys.modules[__name__],only=a.only)
            elif a.action == "queue":
                scheduler.listing(db)
            else:
                with db:
                    db.execute("UPDATE pacing SET paused=? WHERE id=1",(int(a.action=="pause"),))
                print("Pause requested after current post." if a.action=="pause" else
                      "Pause cleared. Use run-queue to start a new supervised session.")
        except ValueError as exc:
            raise Stop(str(exc)) from None
        finally:
            db.close()
        return
    if a.action in ("caption", "edit-caption"):
        db = database()
        try:
            captions.run(db, a)
        except (ValueError, vision.WorkerError) as exc:
            raise Stop(str(exc)) from None
        except (OSError, sqlite3.Error):
            raise Stop("Check local caption files, runtime and database access. Saved progress is retained.") from None
        except KeyboardInterrupt:
            raise Stop("Captioning stopped. Run the same review again to resume missing captions.") from None
        finally:
            db.close()
        return
    if a.action in ("prepare", "review", "reviews"):
        db = database()
        try:
            if a.action == "reviews":
                preparation.schema(db)
                for number, created, raw in db.execute("SELECT id,created,data FROM reviews ORDER BY id DESC"):
                    saved = json.loads(raw)
                    print(number, created, "UTC", ascii(saved["root"]), len(saved["groups"]), "batches")
                return
            if a.action == "prepare":
                data = preparation.discover(a.folder, inspect_image, a.recursive, a.seconds,
                                            lambda n: print("Inspected", n, "images", file=sys.stderr),
                                            timestamp_seconds=preparation.timestamp_window(db))
                number = preparation.resolve(db, data, None if a.offline else read)
            else:
                number = a.number
                action = next((k for k in ("split","cover","exclude","exclude_batch","merge","move")
                               if getattr(a, k)), None)
                data = preparation.load(db, number, action.replace("_", "-") if action else None,
                                        getattr(a, action) if action else None)
            preparation.show(db, number, data)
        except ValueError as exc:
            raise Stop(str(exc)) from None
        except OSError:
            raise Stop("Cannot access the selected folder or local review storage.") from None
        finally:
            db.close()
        return
    if a.action == "publish-draft":
        db = database()
        draft = stored_draft(db, a.post)
        receipt = json.loads(draft[1])
        print("Make public:", SITE + "/posts/" + str(a.post))
        print("Version and image IDs:", json.dumps([receipt["modelVersionId"], receipt["imageIds"]]))
        print("Local server:", ascii(str(a.server.resolve(strict=True))))
        require(sys.stdin.isatty(), "Use an interactive terminal.")
        phrase = f"PUBLISH {a.post}"
        require(input(f"Type {phrase} to publish this existing draft > ") == phrase, "Cancelled.")
        asyncio.run(release(a.server, db, draft, prompt_key()))
        return
    if a.action == "history":
        for row in database().execute("SELECT id,state,updated,receipt FROM jobs ORDER BY updated DESC"):
            print(json.dumps(row))
        return
    if a.action == "verify":
        for state, raw in database().execute("SELECT state,receipt FROM jobs WHERE receipt IS NOT NULL"):
            receipt = json.loads(raw)
            if receipt["id"] == a.post and state in ("processing", "published", "check gallery", "verified by me", "draft"):
                match = "Matched in public post feed." if receipt.get("destination") == preparation.GENERAL else "Matched in version feed."
                print(match if gallery(receipt) else "Unconfirmed. Check post manually.")
                return
        raise Stop("No matching draft or direct publication receipt.")
    plan = prepare(a.files, a.model, a.version, a.title, a.description)
    print(json.dumps(plan, indent=2))
    if a.action == "preview":
        print("Offline preview only. Verify all resource hints manually.")
        return
    require(sys.stdin.isatty(), "Use an interactive terminal.")
    if a.action in ("draft", "publish"):
        print("Original bytes including private metadata will be sent to Civitai.")
        print("Trusted local MCP build required. It receives your key.", ascii(str(a.server.resolve())))
        phrase = a.action.upper() + " " + str(a.version)
        require(input(f"Type {phrase} to authorize this upload and {a.action} operation > ") == phrase,
                "Cancelled.")
    key = prompt_key()
    if a.action == "check":
        print("Available slots", check(plan, key))
    else:
        print(json.dumps(asyncio.run(live(a.server, database(), plan, a.action == "publish", key)), indent=2))


if __name__ == "__main__":
    # Windows pipes may use a legacy code page. Keep the full Unicode text in SQLite.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        main()
    except Stop as e:
        sys.exit(str(e))
    except (Exception, KeyboardInterrupt):
        sys.exit("Stopped. Check image files, dependencies and connection. Inspect history before retrying.")
