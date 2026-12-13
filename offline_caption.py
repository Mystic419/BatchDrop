"""Portable smoke test. Generates one in-memory picture, with no account or journal."""
import io
import sys
import time
from PIL import Image, ImageDraw
import vision


def check():
    print("BatchDrop offline caption test", flush=True)
    missing = [p.name for p in (vision.DEFAULT_SERVER, vision.DEFAULT_MODEL, vision.DEFAULT_PROJECTOR)
               if not p.is_file()]
    if missing:
        print("Open Settings and finish runtime and model setup first.")
        print("Missing:", ", ".join(missing))
        return 1
    image = Image.new("RGB", (512, 512), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse((40,170,200,330), fill="red")
    draw.rectangle((290,170,450,330), fill="blue")
    data = io.BytesIO()
    image.save(data, format="JPEG")
    print("Loading the local model. CPU inference can take several minutes.", flush=True)
    start = time.monotonic()
    try:
        with vision.session(vision.DEFAULT_SERVER, vision.DEFAULT_MODEL, vision.DEFAULT_PROJECTOR) as generate:
            result = generate(data.getvalue(), "Describe the shapes and their colors in one sentence.")
        if not isinstance(result,dict) or not all(isinstance(result.get(k),str) and result[k].strip()
                                                  for k in ("title","description")):
            raise ValueError()
    except (OSError, ValueError, vision.WorkerError) as exc:
        print("Test failed.", str(exc) if isinstance(exc,vision.WorkerError) else type(exc).__name__)
        return 1
    print("Caption generated in %.1f seconds." % (time.monotonic()-start))
    print(ascii(result["title"]),ascii(result["description"]),sep="\n")
    print("Check for a red circle on the left and a blue square on the right. Nothing was posted.")
    return 0


if __name__ == "__main__":
    sys.exit(check())
