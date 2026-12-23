"""Local preparation snapshots. No credentials, reservations or publishing."""
import json
import os
from pathlib import Path
import re
import time

FORMATS = {".png", ".jpg", ".jpeg", ".webp"}
TTL = 7 * 86400


def discover(folder, inspect, recursive=False, seconds=30, progress=None, *, names=None):
    root = folder.resolve(strict=True)
    if not root.is_dir() or not 1 <= seconds <= 3600:
        raise ValueError("Choose a directory and a grouping window of 1 to 3600 seconds.")
    rows, errors = [], []
    def failed(error):
        errors.append([str(error.filename or root), "directory unavailable"])
    if names is not None and any(Path(n).name!=n or n in ("", ".", "..") for n in names):
        raise ValueError("Use file names within one directory.")
    entries = os.walk(root, onerror=failed) if names is None else [(root, [], names)]
    for base, dirs, files in entries:
        dirs[:] = sorted(d for d in dirs if recursive and not (Path(base)/d).is_symlink()
                         and not getattr(Path(base)/d, "is_junction", lambda: False)())
        for name in files:
            p = Path(base)/name
            if p.suffix.lower() not in FORMATS:
                continue
            rel = str(p.relative_to(root))
            try:
                if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(root):
                    errors.append([rel, "link or non-file skipped"])
                    continue
                stat = p.stat()
                row = inspect(p)
                if row is None:  # Incremental discovery already knows this file.
                    continue
                after = p.stat()
                if (stat.st_mtime_ns, stat.st_size, stat.st_ino) != (after.st_mtime_ns, after.st_size, after.st_ino):
                    errors.append([rel, "changed during scan"])
                    continue
            except Exception as exc:
                errors.append([rel, "cannot inspect (" + type(exc).__name__ + ")"])
                continue
            row.update(file=rel, modified=stat.st_mtime_ns, size=stat.st_size,
                       created=getattr(stat, "st_birthtime_ns", None))
            rows.append(row)
            if progress and len(rows) % 50 == 0:
                progress(len(rows))
    rows.sort(key=lambda r: (r["modified"], r["file"].casefold(), r["file"]))
    groups, last = [], {}
    for index, row in enumerate(rows, 1):
        parent = str(Path(row["file"]).parent)
        sig = row["parameters_sha256"]
        group = last.get(parent)
        if (not group or not sig or group["signature"] != sig or
                row["modified"] - group["start"] > seconds * 10**9):
            group = dict(id=len(groups)+1, members=[], representative=index,
                         signature=sig, start=row["modified"])
            groups.append(group)
            last[parent] = group
        group["members"].append(index)
    for g in groups:
        del g["signature"]
        del g["start"]
    return dict(root=str(root), rows=rows, groups=groups, errors=errors, targets={},
                excluded=[], seconds=seconds, recursive=recursive, next_id=len(groups)+1)


def match(value, digest, kind="Checkpoint"):
    """Only trust a matching model file, never the lookup URL alone."""
    if not isinstance(value, dict):
        return None
    model = value.get("model")
    if not isinstance(model, dict) or model.get("type") != kind:
        return None
    if any(type(value.get(k)) is not int or value[k] <= 0 for k in ("id", "modelId")):
        return None
    target = dict(model=value["modelId"], version=value["id"],
                  name=" ".join(str(model.get("name") or "").split())[:120],
                  label=" ".join(str(value.get("name") or "").split())[:120])
    if kind=="LORA" and digest.startswith("v"):
        return target if digest=="v"+str(value["id"]) else None
    if not isinstance(value.get("files"), list):
        return None
    for f in value["files"]:
        if not isinstance(f, dict) or f.get("type") != "Model":
            continue
        h = f.get("hashes")
        if not isinstance(h, dict):
            continue
        full, auto = h.get("SHA256"), h.get("AutoV2")
        if full is not None and (not isinstance(full, str) or not re.fullmatch("[a-fA-F0-9]{64}", full)
                                 or not full.lower().startswith(digest)):
            continue
        if auto is not None and (not isinstance(auto, str) or auto.lower() != digest[:10]):
            continue
        if full is None and (auto is None or len(digest) != 10):
            continue
        return target


def lora_keys(row):
    keys=set()
    for field,values in row["hints"].items():
        if field.lower()=="lora version":
            keys.update("lora:v"+v for v in values if re.fullmatch("[1-9][0-9]{0,14}",v))
        elif field=="lora_hash":
            keys.update("lora:"+v for v in values if re.fullmatch("[a-f0-9]{10}|[a-f0-9]{12}|[a-f0-9]{64}",v))
    return keys


def consistent_parent(row,target):
    prefix=str(target["version"])+"/"
    return all(pair==prefix+str(target["model"]) for pair in row["hints"].get("lora_parent",[])
               if pair.startswith(prefix))


def galleries(data, group):
    """Return one entry per verified LoRA version common to the whole batch."""
    rows=[data["rows"][i-1] for i in group["members"]]
    common=set.intersection(*(lora_keys(row) for row in rows))
    options={}
    for key in sorted(common):
        target=data["targets"].get(key)
        if target and all(consistent_parent(row,target) for row in rows):
            options.setdefault((target["model"],target["version"]),key)
    return {key:data["targets"][key] for key in options.values()}


def verify_resource(value, key):
    if key.startswith("lora:"):
        return match(value,key[5:],"LORA")
    return match(value,key)


def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS target_cache(hash TEXT PRIMARY KEY, checked INTEGER, target TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS reviews(id INTEGER PRIMARY KEY, created DEFAULT CURRENT_TIMESTAMP, data TEXT)")


def resolve(db, data, fetch=None, pause=time.sleep):
    schema(db)
    data["lookups"] = data["cached"] = 0
    data["lookup_error"] = None
    digests = sorted({h for row in data["rows"] for h in row["hints"].get("model_hash", [])
                      if re.fullmatch("[a-f0-9]{10}|[a-f0-9]{64}", h)})
    resources=sorted({key for row in data["rows"] for key in lora_keys(row)})
    for digest in digests + resources:
        cached = db.execute("SELECT target FROM target_cache WHERE hash=? AND checked BETWEEN ? AND ?",
                            (digest, time.time()-TTL, time.time())).fetchone()
        if cached:
            data["targets"][digest] = json.loads(cached[0])
            data["cached"] += 1
        elif fetch and not data["lookup_error"]:
            if data["lookups"]:
                pause(1)
            data["lookups"] += 1
            try:
                token=digest.removeprefix("lora:")
                if token.startswith("v"):
                    result=fetch("model-versions/"+token[1:])
                else:
                    result=fetch("model-versions/by-hash/"+(token[:10] if len(token)==12 else token))
            except Exception as exc:
                if getattr(exc, "status", None) == 404:
                    continue
                data["lookup_error"] = ("Public lookups paused. " + getattr(exc, "retry_hint", ""))
                continue
            target = verify_resource(result, digest)
            if target:
                data["targets"][digest] = target
                with db:
                    db.execute("INSERT OR REPLACE INTO target_cache VALUES(?,?,?)",
                               (digest, int(time.time()), json.dumps(target)))
    with db:
        return db.execute("INSERT INTO reviews(data) VALUES(?)", (json.dumps(data),)).lastrowid


def assess(db, data):
    seen, runs = {}, {}
    for g in data["groups"]:
        for i in g["members"]:
            row = data["rows"][i-1]
            seen.setdefault(row["sha256"], []).append(i)
            if row["parameters_sha256"]:
                runs.setdefault(row["parameters_sha256"], set()).add(g["id"])
    for g in data["groups"]:
        flags, targets, signatures = [], set(), set()
        for i in g["members"]:
            row = data["rows"][i-1]
            digest = row["sha256"]
            state = db.execute("SELECT jobs.state FROM assets LEFT JOIN jobs ON jobs.id=assets.job "
                               "WHERE assets.hash=?", (digest,)).fetchone()
            if state:
                flags.append(f"#{i} reserved ({state[0] or 'unknown'})")
            if len(seen[digest]) > 1:
                flags.append(f"#{i} duplicate")
            sig = row["parameters_sha256"]
            signatures.add(sig)
            if not sig:
                flags.append("unknown grouping")
            hints = row["hints"]
            hashes = hints.get("model_hash", [])
            target = data["targets"].get(hashes[0]) if len(hashes) == 1 else None
            if not target:
                flags.append("unresolved checkpoint")
                continue
            targets.add((target["model"], target["version"]))
            for key, values in hints.items():
                key = key.lower().replace("_", "")
                if key in ("modelid", "modelversionid", "checkpoint version"):
                    expected = target["model" if key == "modelid" else "version"]
                    if values != [str(expected)]:
                        flags.append("conflicting model IDs")
                elif key.endswith(" version") and key != "lora version":
                    flags.append("ambiguous resources")
        if len(targets) > 1:
            flags.append("mixed destinations")
        if len(signatures) > 1:
            flags.append("mixed parameters")
        if any(len(runs.get(sig, ())) > 1 for sig in signatures):
            flags.append("parameters repeated in another batch")
        if len(g["members"]) > 5:
            flags.append("more than 5 images")
        destination = next(iter(targets)) if len(targets) == 1 and not any(
            w in flags for w in ("unresolved checkpoint", "conflicting model IDs", "ambiguous resources")) else None
        if g.get("gallery"):
            selected=galleries(data,g).get(g["gallery"])
            if not selected:
                flags.append("Selected LoRA unavailable. Choose a gallery.")
                destination=None
            elif destination:
                destination=(selected["model"],selected["version"])
        yield g, destination, list(dict.fromkeys(flags))


def edit(data, action, numbers):
    if any(g.get("queued") for g in data["groups"]) and action not in ("cover", "reorder", "remove-thumbnail", "gallery"):
        raise ValueError("This review has locked batches. Remove unstarted approvals or prepare a separate review.")
    groups = data["groups"]
    def group(gid):
        for g in groups:
            if g["id"] == gid:
                return g
        raise ValueError("Unknown batch number.")
    if action=="gallery":
        gid,key=numbers
        source=group(gid)
        if source.get("queued"):
            raise ValueError("Remove approval before changing the gallery.")
        if key is None:
            source.pop("gallery",None)
        elif key in galleries(data,source):
            source["gallery"]=key
        else:
            raise ValueError("Choose a verified gallery shared by all images.")
        return
    if action in ("merge", "exclude-batch"):
        source = group(numbers[0])
        moving = source["members"][:]
    else:
        i = numbers[0]
        source = next((g for g in groups if i in g["members"]), None)
        if not source:
            raise ValueError("Unknown active image number.")
        moving = [i]
    if source.get("queued"):
        raise ValueError("This batch is locked. Remove its approval first.")
    if action in ("cover", "reorder"):
        members = source["members"]
        index = 0 if action == "cover" else members.index(numbers[1])
        members.remove(i)
        members.insert(index, i)
        if source["representative"] != members[0] and "caption" in source:
            source["caption"]["stale"] = True
        source["representative"] = members[0]
        return
    if action == "split":
        offset = source["members"].index(i)
        if not offset:
            raise ValueError("Split at the first image of the new batch, after the original first image.")
        moving = source["members"][offset:]
        dest = dict(id=data["next_id"], members=[], representative=i)
        data["next_id"] += 1
        groups.insert(groups.index(source)+1, dest)
    elif action in ("merge", "move"):
        dest = group(numbers[1])
        if source is dest:
            raise ValueError("Select a different destination batch.")
    elif action in ("exclude", "exclude-batch", "remove-thumbnail"):
        dest = None
    else:
        raise ValueError("Unknown edit.")
    (dest["members"] if dest else data["excluded"]).extend(moving)
    for changed in (source, dest):
        if changed and "caption" in changed:
            changed["caption"]["stale"] = True
    removed = set(moving)
    source["members"] = [i for i in source["members"] if i not in removed]
    if not source["members"]:
        groups.remove(source)
    else:
        source["representative"] = source["members"][0]


def load(db, review, action=None, numbers=None, *, shown=None):
    schema(db)
    with db:
        if action:
            db.execute("BEGIN IMMEDIATE")
        saved = db.execute("SELECT data FROM reviews WHERE id=?", (review,)).fetchone()
        if not saved:
            raise ValueError("Unknown review number.")
        data = json.loads(saved[0])
        if action:
            if shown is not None and data!=shown:
                raise ValueError("Review changed. Refresh before editing.")
            edit(data, action, numbers)
            db.execute("UPDATE reviews SET data=? WHERE id=?", (json.dumps(data), review))
    return data


def show(db, review, data):
    groups = list(assess(db, data))
    flagged = sum(bool(flags) for _, _, flags in groups)
    print(f"Review {review} | {len(data['rows'])} images | {len(groups)} batches | "
          f"{flagged} flagged | {len(data['excluded'])} excluded | {len(data['errors'])} skipped")
    print(f"Scan lookups: {data['lookups']} public, {data['cached']} cached. Local review only.")
    captions = [g["caption"] for g in data["groups"] if "caption" in g]
    print(f"Captions: {len(captions)}/{len(groups)} saved, {sum(c['stale'] for c in captions)} need review after changes.")
    if not db.execute("SELECT 1 FROM assets LIMIT 1").fetchone():
        print("No upload history in this local database. Only within-review duplicates can be detected.")
    if data["lookup_error"]:
        print(data["lookup_error"])
    for h, t in data["targets"].items():
        print(h, ascii(t["name"]), ascii(t["label"]), t["model"], t["version"])
    for group, target, flags in groups:
        label = f"{target[0]}/{target[1]}" if target else "unresolved"
        print(f"Batch {group['id']} | {label} | " + ("; ".join(flags) or "suggested"))
        if "caption" in group:
            text = group["caption"]
            print(" ", "[review changes]" if text["stale"] else text["source"], text["title"])
            if text.get("notes"):
                print("  Caption check:", ", ".join(text["notes"]))
            print(" ", text["description"])
        for i in group["members"]:
            mark = "*" if group["representative"] == i else " "
            print(f" {mark} #{i} " + ascii(data["rows"][i-1]["file"]))
    for path, reason in data["errors"]:
        print("Skipped", ascii(path), reason)
