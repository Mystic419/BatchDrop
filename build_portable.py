"""Build a private Windows x64 caption test ZIP with a standard CPython 3.14 installation."""
from pathlib import Path
import hashlib
from importlib import metadata
import platform
import shutil
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
APP = """api_settings batchdrop captions desktop discovery discovery_monitor model_setup
offline_caption preparation queue_ui review_ui runtime_setup scheduler startup tray vision""".split()
EXTRA = """BatchDrop.pyw discovery_task.ps1 caption_instructions.txt description_instructions.txt
title_instructions.txt""".split()
NOTES = """BatchDrop | Windows x64 caption test

1. Extract the entire ZIP into a writable folder. Keep all files together.
2. Open Launch BatchDrop.cmd and choose Settings.
3. Choose Get runtime, then CPU only for a laptop without NVIDIA graphics.
4. Choose Download model. Allow about 4 GB free and keep the app open.
5. After setup, run Test offline caption.cmd. Internet can be disconnected for this step.
   The expected image is a red circle beside a blue square. No personal images are used.

No Python installation, admin access or API key needed. This build omits publishing.
Downloads contact GitHub and Hugging Face. Discovery may look up public Civitai model data.
The test journal lives in %LOCALAPPDATA%\\BatchDropTest. Models stay under local-ai.
Skip scheduled discovery for this temporary test. Disable any schedule before moving the folder.
"""


def build():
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
        (pkg/"CAPTION_TEST").touch()
        (root/"START HERE.txt").write_text(NOTES,encoding="utf-8")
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
        archive=Path(tmp)/"BatchDrop-Windows-x64-Caption-Test.zip"
        with zipfile.ZipFile(archive,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    z.write(p,p.relative_to(tmp))
        dest=out/archive.name
        archive.replace(dest)
        with dest.open("rb") as f:
            print(dest,dest.stat().st_size,hashlib.file_digest(f,"sha256").hexdigest())


if __name__=="__main__":
    build()
