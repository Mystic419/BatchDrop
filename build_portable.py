"""Build the Windows x64 caption test or full Windows release."""
import argparse
from pathlib import Path
import hashlib
from importlib import metadata
import platform
import shutil
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
APP = """api_settings batchdrop captions desktop discovery discovery_monitor gallery_checks model_setup
offline_caption preparation queue_ui review_ui runtime_setup scheduler startup tray vision""".split()
EXTRA = """BatchDrop.pyw discovery_task.ps1 caption_instructions.txt description_instructions.txt
title_instructions.txt""".split()
NOTES = """BatchDrop | Windows x64 caption test

1. Extract the entire ZIP into a writable folder. Keep all files together.
2. Open Launch BatchDrop.cmd and choose Settings.
3. Choose Download CPU for a laptop without NVIDIA graphics.
4. Choose Download model. Allow about 4 GB free and keep the app open.
5. After setup, run Test offline caption.cmd. Internet can be disconnected for this step.
   The expected image is a red circle beside a blue square. No personal images are used.

No Python installation, admin access or API key needed. This build omits publishing.
Downloads contact GitHub and Hugging Face. Discovery may look up public Civitai model data.
The test journal lives in %LOCALAPPDATA%\\BatchDropTest. Models stay under local-ai.
Skip scheduled discovery for this temporary test. Disable any schedule before moving the folder.
"""


FULL_NOTES = """BatchDrop | 1.0.1 | Windows x64 | Mystic419

Extract the complete folder to a writable location and open Launch BatchDrop.cmd.
No system Python, Node.js, or LM Studio installation is required.
Use Settings for the optional local caption runtime, model and Civitai key.
Only download models if you need them. Test offline caption.cmd uses synthetic shapes.

This version can publish real posts. Inspect the destination, order, text and embedded
metadata before approving. Publishing requires a separate selection and confirmation.
Close any other copy of BatchDrop first. This app uses the same Windows account journal
and optional Credential Manager entry as the desktop source version. Data is saved in
%LOCALAPPDATA%\\BatchDrop. Disable Windows startup and scheduled discovery before moving
the folder. Never share a used app folder containing personal images or account data.

Before upgrading, finish active work, quit from the tray and back up the entire
%LOCALAPPDATA%\\BatchDrop folder, including pilot.sqlite3, to a private location.
The journal preserves captions, receipts and duplicate protection. It cannot
recover original images. After restoring, check Civitai for newer posts and drafts
before scanning or resuming. Older approvals may already have been published.

Use How To or F1 on each tab. Publishing starts in All reviews. Select ready
includes older approved and deferred batches. Check review IDs and account
before confirming. Single-review filtering is available in Publishing.
Use queue times preserves saved dates. Publish now and Schedule selected
replace selected times starting with the oldest review. New approvals require
a new selection. You can browse other reviews during publishing.

See README.md for the full guide and THIRD_PARTY.md for license details.
Third-party notices are under app/python,
app/node and app/civitai-mcp-server. Support is optional at https://ko-fi.com/mystic419.
"""


def build(full=False):
    if sys.platform!="win32" or platform.machine().lower()!="amd64" or sys.version_info[:2]!=(3,14):
        raise RuntimeError("Use Windows x64 CPython 3.14")
    py=Path(sys.base_prefix)
    pillow=metadata.distribution("Pillow")
    if pillow.version!="12.1.1":
        raise RuntimeError("Use the pinned Pillow version")
    out=ROOT/"dist"
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root=Path(tmp)/"BatchDrop"
        pkg=root/"app"
        runtime=pkg/"python"
        runtime.mkdir(parents=True)
        for name in [f"{n}.py" for n in APP]+EXTRA:
            shutil.copyfile(ROOT/name,pkg/name)
        (pkg/("PORTABLE" if full else "CAPTION_TEST")).touch()
        (root/"START HERE.txt").write_text(FULL_NOTES if full else NOTES,encoding="utf-8")
        if full:
            for doc in ("LICENSE","THIRD_PARTY.md","RELEASE_NOTES.md","README.md"):
                shutil.copyfile(ROOT/doc,root/doc)
            import package_publisher
            package_publisher.python_packages(runtime)
            package_publisher.package_server(pkg,Path(tmp))
        for name in ["python.exe","pythonw.exe","python314.dll","python3.dll","vcruntime140.dll","vcruntime140_1.dll","LICENSE.txt"]:
            shutil.copyfile(py/name,runtime/name)
        (runtime/"python314._pth").write_text(".\nDLLs\nLib\n..\n",encoding="ascii")
        windows=metadata.distribution("pywin32")
        if windows.version!="311":
            raise RuntimeError("Use the pinned pywin32 version")
        for file in ("win32/win32gui.pyd","win32/lib/win32con.py","pywin32_system32/pywintypes314.dll"):
            shutil.copyfile(windows.locate_file(file),runtime/Path(file).name)
        shutil.copyfile(windows.locate_file("win32/license.txt"),runtime/"pywin32-license.txt")
        for name in ["DLLs","Lib","tcl/tcl8","tcl/tcl8.6","tcl/tk8.6"]:
            shutil.copytree(py/name,runtime/name,ignore=shutil.ignore_patterns(
                "__pycache__","*.pyc","site-packages","test","tests","ensurepip","idlelib","venv",
                "_test*","turtledemo","demos","sitecustomize.py","usercustomize.py"))
        for file in pillow.files:
            if file.parts[0] not in ("PIL","pillow.libs","pillow-12.1.1.dist-info") or file.suffix==".pyc":
                continue
            if ".." in file.parts or file.name in ("direct_url.json","RECORD"):
                continue
            dest=runtime/str(file)
            dest.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(file.locate(),dest)
        prefix='@echo off\nsetlocal\ncd /d "%~dp0app" || exit /b 1\nset "TCL_LIBRARY=%CD%\\python\\tcl\\tcl8.6"\nset "TK_LIBRARY=%CD%\\python\\tcl\\tk8.6"\n'
        (root/"Launch BatchDrop.cmd").write_text(prefix+'start "" "%CD%\\python\\pythonw.exe" -B "%CD%\\BatchDrop.pyw"\n',encoding="ascii")
        (root/"Test offline caption.cmd").write_text(prefix+'"python\\python.exe" -B offline_caption.py\npause\n',encoding="ascii")
        if full:
            (root/"Recheck gallery.cmd").write_text(prefix+'"python\\python.exe" -B gallery_checks.py\npause\n',encoding="ascii")
        archive=Path(tmp)/("BatchDrop-Windows-x64-1.0.1.zip" if full else "BatchDrop-Windows-x64-Caption-Test.zip")
        with zipfile.ZipFile(archive,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    z.write(p,p.relative_to(tmp))
        dest=out/archive.name
        archive.replace(dest)
        with dest.open("rb") as f:
            print(dest,dest.stat().st_size,hashlib.file_digest(f,"sha256").hexdigest())


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--full",action="store_true",help="include publishing and Windows credentials")
    build(parser.parse_args().full)
