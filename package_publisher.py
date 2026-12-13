"""Build-time dependencies for the private Windows publishing preview."""
import base64
import hashlib
from importlib import metadata
import json
from pathlib import Path
import shutil
import subprocess
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parent
SERVER=ROOT/"civitai-mcp-server"
NODE_SHA="d14ba95cdce1ef7dc9ad3ac74949ca5db38b27378ee30f30a23cf26f9e875a11"
LICENSE_SHA="537308465103a306d0e3eecf42632b4ff1b48aaaec044e9fc10a78c81fd00b34"
BUNDLE_SHA="2b5a48e9c76917e47f525e53b2f10652906c295e03748b7a87873b9012bed8dc"
ESBUILD_SHA="2ccfd6d5292493a810d21c0b40f9de3ff5252a0a24eb5dea3df07f33dcea0c0e"


def verify(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=expected:
            raise RuntimeError(f"Unexpected checksum for {path.name}")


def python_packages(runtime):
    for line in (ROOT/"portable-requirements.txt").read_text().splitlines():
        name,version=line.split("==")
        dist=metadata.distribution(name)
        if dist.version!=version or not dist.files:
            raise RuntimeError(f"Install {line} in the build environment")
        for file in dist.files:
            if ".." in file.parts or file.is_absolute() or file.suffix==".pyc" or file.name in (
                    "RECORD","direct_url.json","INSTALLER","REQUESTED"):
                continue
            target=runtime/file
            if target.exists() or not file.hash or file.hash.mode!="sha256":
                raise RuntimeError(f"Unexpected package file {file}")
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(file.locate(),target)
            verify(target,base64.urlsafe_b64decode(file.hash.value+"==").hex())
    windows=metadata.distribution("pywin32")
    # CredRead converts LastWritten from FILETIME, which lazily imports win32timezone.
    for file in ("win32cred.pyd","_win32sysloader.pyd","win32job.pyd","win32api.pyd",
                 "lib/pywintypes.py","lib/win32timezone.py"):
        shutil.copyfile(windows.locate_file("win32/"+file),runtime/Path(file).name)


def package_server(pkg, scratch):
    node=shutil.which("node.exe")
    if not node:
        raise RuntimeError("Node 24.13.0 x64 is needed on the build PC")
    bindir=pkg/"node"
    bindir.mkdir()
    shutil.copyfile(node,bindir/"node.exe")
    verify(bindir/"node.exe",NODE_SHA)
    license_file=ROOT/"build/node-license.txt"
    if not license_file.exists():
        license_file.parent.mkdir(exist_ok=True)
        with urlopen("https://raw.githubusercontent.com/nodejs/node/v24.13.0/LICENSE",timeout=30) as src:
            license_file.write_bytes(src.read(500000))
    verify(license_file,LICENSE_SHA)
    shutil.copyfile(license_file,bindir/"LICENSE.txt")
    dest=pkg/SERVER.name
    (dest/"dist").mkdir(parents=True)
    shutil.copyfile(SERVER/"LICENSE",dest/"LICENSE")
    (dest/"package.json").write_text('{"type":"module","private":true}',encoding="utf-8")
    bundler=SERVER/"node_modules/@esbuild/win32-x64/esbuild.exe"
    verify(bundler,ESBUILD_SHA)
    script=dest/"dist/index.js"
    manifest=scratch/"meta.json"
    subprocess.run([str(bundler),"dist/index.js","--bundle","--platform=node","--format=esm","--target=node24",
        '--banner:js=import {createRequire as __req} from "node:module";const require=__req(import.meta.url);',
        f"--outfile={script}",f"--metafile={manifest}"],cwd=SERVER,check=True)
    verify(script,BUNDLE_SHA)
    packages=set()
    for file in json.loads(manifest.read_text(encoding="utf-8"))["inputs"]:
        if "node_modules/" not in file:
            continue
        parent,tail=file.rsplit("node_modules/",1)
        folder=SERVER/parent/"node_modules"/Path(*tail.split("/")[:2 if tail.startswith("@") else 1])
        if not folder.resolve().is_relative_to((SERVER/"node_modules").resolve()):
            raise RuntimeError("Unexpected dependency location")
        packages.add(folder)
    notices=["Civitai MCP server 0.2.0 (2f2bd7472e83ee20e37687a9c51039034d44fb61)",
             "https://github.com/civitai/civitai-mcp-server",
             "Compiled and bundled with dependencies and an ESM require shim for BatchDrop."]
    for folder in sorted(packages):
        info=json.loads((folder/"package.json").read_text(encoding="utf-8"))
        licenses=[p for p in folder.iterdir() if p.is_file() and p.name.lower().startswith(("license","notice","copying"))]
        if not licenses and info["name"]=="cookie-signature":
            licenses=[folder/"Readme.md"]
        if not licenses:
            raise RuntimeError("Missing dependency notice for "+info["name"])
        notices.append(info["name"]+" "+info["version"])
        notices.extend(p.read_text(encoding="utf-8",errors="replace") for p in sorted(licenses))
    (dest/"NOTICES.txt").write_text("\n\n".join(notices),encoding="utf-8")
