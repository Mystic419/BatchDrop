"""Generate or edit local review text. No publishing or credential access."""
import hashlib
import io
import json
import re
from pathlib import Path
import unicodedata
import warnings

from PIL import Image, ImageOps
import preparation
import vision

DEFAULT_INSTRUCTIONS = vision.ROOT / "caption_instructions.txt"
DESCRIPTION_INSTRUCTIONS = vision.ROOT / "description_instructions.txt"
TITLE_INSTRUCTIONS = vision.ROOT / "title_instructions.txt"


def overlaps_prompt(candidate, instruction):
    def phrases(text):
        words = re.findall(r"[^\W_]+", text.casefold())
        return {tuple(words[i:i+6]) for i in range(len(words)-5)}
    return not phrases(instruction).isdisjoint(phrases(candidate["description"]) | phrases(candidate["title"]))


def title_keys(title):
    """Catch exact repeats and shared phrases without matching filler like 'in the'."""
    words = re.findall(r"[^\W_]+", title.casefold())
    filler = {"a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "the", "to", "with"}
    keys = {tuple(words)}
    stock = {"serenity", "elegance", "ethereal", "elegy", "whispers", "echoes", "dream", "dreams"}
    keys.update(("stock", word.rstrip("s")) for word in stock.intersection(words))
    keys.update((left, right) for left, right in zip(words, words[1:])
                if left not in filler and right not in filler)
    return keys


def add_commands(sub):
    cmd = sub.add_parser("caption", help="Caption missing batches in a local review")
    cmd.add_argument("number", type=int, help="saved review number")
    scope = cmd.add_mutually_exclusive_group()
    scope.add_argument("--batch", type=int, help="one batch number")
    scope.add_argument("--repair", nargs=2, type=int, metavar=("FIRST", "LAST"),
                       help="Regenerate saved AI captions within an inclusive batch ID range; skip manual edits")
    scope.add_argument("--limit", type=int, help="maximum number of missing captions to attempt")
    cmd.add_argument("--regenerate", action="store_true", help="replace text on the specified --batch")
    cmd.add_argument("--instructions", type=Path, default=DEFAULT_INSTRUCTIONS)
    cmd.add_argument("--two-step", action="store_true", help="Extract visual details, then edit title and caption using text only")
    cmd.add_argument("--preview", action="store_true", help="Show candidates without saving them")
    cmd.add_argument("--title-instructions", type=Path, default=TITLE_INSTRUCTIONS)
    cmd.add_argument("--max-words", type=int, help="Description limit (20 by default, 0 with custom instructions)")
    cmd.add_argument("--model", type=Path, default=vision.DEFAULT_MODEL)
    cmd.add_argument("--projector", type=Path, default=vision.DEFAULT_PROJECTOR)
    cmd.add_argument("--server", type=Path, default=vision.DEFAULT_SERVER)
    manual = sub.add_parser("edit-caption", help="Edit the title or description without starting the GPU")
    manual.add_argument("number", type=int)
    manual.add_argument("batch", type=int)
    manual.add_argument("--title")
    manual.add_argument("--description")


def clean(value, fields=("title", "description")):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValueError("Unexpected caption fields.")
    result = {}
    for k in fields:
        maximum = 120 if k == "title" else 600
        text = value[k]
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= maximum:
            raise ValueError(f"Use 1 to {maximum} characters for {k}.")
        if any(unicodedata.category(c) in ("Cc", "Cf", "Cs") or c in "<>" for c in text):
            raise ValueError("Use plain text on one line without markup or control characters.")
        result[k] = " ".join(text.split())
    return result


def instructions(path):
    with path.open(encoding="utf-8-sig") as file:
        prompt = file.read(3001)
    if not prompt.strip() or len(prompt) > 3000:
        raise ValueError("Provide 1 to 3000 characters of caption instructions.")
    return prompt


def describe(generate, image, prompt):
    for suffix in ("", " Give only a literal account of the picture."):
        try:
            result = clean(generate(image, prompt + suffix, field="description"), ("description",))
        except ValueError:
            continue
        if not overlaps_prompt(dict(result, title=""), prompt + suffix):
            return result["description"]
    return None


def pixels(root, row):
    path = Path(row["path"])
    if path.is_symlink() or not path.resolve(strict=True).is_relative_to(Path(root).resolve(strict=True)):
        raise ValueError("Image moved outside the review.")
    with path.open("rb") as stream:
        raw = stream.read(10 * 1024 * 1024 + 1)
    if len(raw) > 10 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise ValueError("Image changed since preparation.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as im:
            if im.width * im.height > 40_000_000 or getattr(im, "is_animated", False):
                raise ValueError("Unsupported image.")
            view = ImageOps.exif_transpose(im)
            view.thumbnail((896, 896), Image.Resampling.LANCZOS)
            rgb = view.convert("RGB")
            rgb.info.clear()
            output = io.BytesIO()
            rgb.save(output, format="JPEG", quality=90)
            return output.getvalue()


def find(data, batch):
    for group in data["groups"]:
        if group["id"] == batch:
            return group
    raise ValueError("No active batch with that number in this review.")


def save(db, number, original, text, source, notes=()):
    # Re-read under lock to preserve edits made while inference was running.
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT data FROM reviews WHERE id=?", (number,)).fetchone()
        if not row:
            raise ValueError("Review no longer exists.")
        data = json.loads(row[0])
        group = find(data, original["id"])
        if group.get("queued"):
            raise ValueError("This batch is locked. Remove its approval first.")
        if group != original:
            raise ValueError("Batch changed during captioning. Current edits preserved.")
        group["caption"] = dict(clean(text), source=source, stale=False, notes=list(notes))
        db.execute("UPDATE reviews SET data=? WHERE id=?", (json.dumps(data), number))


def caption_image(generate, image, args, prompt, title_prompt, maximum, batch, current, descriptions):
    """Validate one image before deciding whether another member is needed."""
    base = prompt
    if args.two_step:
        scene = describe(generate, image, prompt)
        if not scene:
            return None, "invalid scene notes"
        base = title_prompt
    if maximum:
        base += f" Use at most {maximum} words for the description."
    instruction = base
    best = None
    reason = "invalid output"
    for attempt in range(2):
        try:
            if args.two_step:
                candidate = clean(generate(None, instruction, field="editor", description=scene))
            else:
                candidate = clean(generate(image, instruction))
        except ValueError:
            reason = "invalid output"
            instruction = base + " Return only a short plain title and one plain sentence as JSON."
            continue
        desc = candidate["description"]
        if (overlaps_prompt(candidate, instruction) or overlaps_prompt(candidate, base)
                or (args.two_step and overlaps_prompt(candidate, prompt))):
            reason = "copied instruction text"
            instruction = ("Give a fresh title and a ten-word sentence based on the scene." if args.two_step else
                           "Look at the picture. Return a new short English title and a plain description "
                           "of the central subject in one sentence of about ten words.")
            continue
        keys = title_keys(candidate["title"])
        matches = [i for i, (other, _) in current.items() if i != batch and not other.isdisjoint(keys)]
        words = len(desc.split())
        notes = []
        instruction = base
        if words >= 8 and desc.casefold() in descriptions:
            reason = "duplicate description"
            instruction += " Identify a different visible detail and write a fresh sentence."
            continue
        if matches:
            notes.append("similar title to batch " + ", ".join(map(str, matches)))
            instruction += " Choose another concrete detail for the title. Avoid abstract mood words."
        if args.instructions == DEFAULT_INSTRUCTIONS:
            if len(candidate["title"].split()) > 5:
                notes.append("long title")
                instruction += " Keep the title between two and five words."
            if re.match(r"^(woman|man|girl|boy|person)\s+(in|on|with|at)\b", candidate["title"], re.I):
                notes.append("generic title")
                instruction += " Begin the title with a distinctive object or setting."
        if (maximum and words > maximum) or (args.instructions == DEFAULT_INSTRUCTIONS
                                               and re.search(r"[.!?]\s+\S", desc)):
            reason = "description too long or multiple sentences"
            instruction += f" Shorten to {min(maximum or 10, 10)} words. Use one sentence with no extra clauses."
            continue
        score = len(notes)
        if best is None or score < best[0]:
            best = score, candidate, notes
        if not notes:
            break
    return best, reason


def run(db, args, worker=vision.session, *, eligible=None, progress=None):
    data = preparation.load(db, args.number)
    groups = data["groups"] if args.batch is None else [find(data, args.batch)]
    if args.batch is not None and groups[0].get("queued"):
        raise ValueError("This batch is locked. Remove its approval first.")
    groups = [g for g in groups if not g.get("queued")]
    if eligible is not None:
        groups = [g for g in groups if g["id"] in eligible and eligible[g["id"]]==g]
    if args.action == "edit-caption":
        if args.title is None and args.description is None:
            raise ValueError("Specify --title or --description.")
        old = groups[0].get("caption", {})
        text = {k: getattr(args, k) if getattr(args, k) is not None else old.get(k)
                for k in ("title", "description")}
        save(db, args.number, groups[0], text, "manual")
        print("Saved local text for batch", args.batch)
        return
    if args.regenerate and args.batch is None:
        raise ValueError("Use --regenerate with one --batch number.")
    if args.limit is not None and args.limit < 1:
        raise ValueError("Choose a positive limit.")
    maximum = args.max_words
    if maximum is None:
        maximum = 20 if args.instructions == DEFAULT_INSTRUCTIONS else 0
    if maximum < 0:
        raise ValueError("Use zero or a positive word count.")
    if args.repair:
        first, last = args.repair
        if not 1 <= first <= last:
            raise ValueError("Choose a positive, ascending batch range.")
        pending = [g for g in groups if first <= g["id"] <= last
                   and g.get("caption", {}).get("source") == "generated"]
        if not pending:
            print("No saved AI captions in this range. Manual edits and missing captions were skipped.")
            return
    else:
        pending = [g for g in groups if "caption" not in g or args.regenerate][:args.limit]
    if not pending:
        print("No missing captions. Use --batch NUMBER --regenerate to replace one caption.")
        return
    prompt = instructions(DESCRIPTION_INSTRUCTIONS if args.two_step and args.instructions == DEFAULT_INSTRUCTIONS
                          else args.instructions)
    title_prompt=None
    if args.two_step:
        title_prompt = instructions(args.title_instructions)
    elif args.title_instructions != TITLE_INSTRUCTIONS:
        raise ValueError("--title-instructions requires --two-step.")
    # Keep a single current entry per batch. A replacement must not compete
    # with its own old caption or leave obsolete phrases in the index.
    current = {g["id"]: (title_keys(g["caption"]["title"]), g["caption"]["description"].casefold())
               for g in data["groups"] if "caption" in g}
    saved = failed = 0
    print(f"Review {args.number}: loading local model for {len(pending)} batches.", flush=True)
    with worker(args.server, args.model, args.projector) as generate:
        for n, group in enumerate(pending, 1):
            if progress:
                progress(n,len(pending),saved)
            batch = group["id"]
            descriptions = {text for i, (_, text) in current.items() if i != batch}
            prefix = f"[{n}/{len(pending)}] Batch {batch}"
            representative=group["representative"]
            order=[representative]+[i for i in group["members"] if i!=representative]
            for member in order:
                try:
                    image=pixels(data["root"],data["rows"][member-1])
                except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
                    print(prefix,f"image #{member} missing, changed or unreadable.")
                    continue
                best,reason=caption_image(generate,image,args,prompt,title_prompt,maximum,batch,current,descriptions)
                if best is not None:
                    break
                print(prefix,f"image #{member} failed validation:",reason)
            else:
                failed+=1
                print(prefix,"No valid caption from this batch. Existing text preserved.")
                continue
            _, candidate, notes = best
            if member!=representative:
                notes.insert(0,f"Caption from image {group['members'].index(member)+1}. Check against cover.")
            if not args.preview:
                save(db, args.number, group, candidate, "generated", notes)
            current[batch] = title_keys(candidate["title"]), candidate["description"].casefold()
            print(prefix, candidate["title"], *[f"[{note}]" for note in notes], flush=True)
            print(" ", candidate["description"], flush=True)
            saved += 1
    label = "Previewed without saving" if args.preview else "Saved"
    print(f"Worker stopped. {label} {saved}, skipped or failed {failed}. Review only, nothing uploaded.")
    if failed:
        if args.preview:
            raise ValueError("Some previews failed validation. Saved captions are unchanged.")
        raise ValueError("Some captions were not saved. Inspect the batches listed above.")

def title_ideas(description, existing, worker=vision.session):
    """Use only the editable description, without changing the review."""
    scene=clean({"description":description},("description",))["description"]
    used=set().union(*(title_keys(title) for title in existing))
    prompt=("Give the picture three different names like short film titles. Use 2 to 4 words per title. "
            "Title1 is poetic, title2 is a clever pun, title3 sounds like a mystery. "
            "No commas or lists. Do not describe the picture.")
    choices=[]
    with worker(vision.DEFAULT_SERVER,vision.DEFAULT_MODEL,vision.DEFAULT_PROJECTOR) as generate:
        for _ in range(2):
            try:
                result=generate(None,prompt,field="ideas",description=scene)
            except ValueError:
                continue
            if not isinstance(result,dict):
                continue
            for key in ("title1","title2","title3"):
                try:
                    title=clean({"title":result.get(key)},("title",))["title"]
                except ValueError:
                    continue
                keys=title_keys(title)
                if (2<=len(title.split())<=5 and keys.isdisjoint(used) and re.search(r"[a-zA-Z]",title)
                        and all("LATIN" in unicodedata.name(c,"") for c in title if c.isalpha())
                        and "," not in title and not title.endswith(".") and title.casefold()!=scene.strip(".").casefold()):
                    choices.append(title)
                    used.update(keys)
                    if len(choices)==3:
                        return choices
            prompt+=" Try different wording and motifs."
    return choices
