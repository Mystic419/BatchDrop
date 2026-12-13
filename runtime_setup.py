"""Opt-in Windows x64 llama.cpp downloads. Never replace a user's runtime."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.request import urlopen
import zipfile

from model_setup import SetupError, transfer
import vision

BASE = "https://github.com/ggml-org/llama.cpp/releases/download/b12843/"
PACKAGES = {
    "cpu": [("llama-b12843-bin-win-cpu-x64.zip", 25413702,
             "53cc9a5e7a796398a86b0665ff07a360735ad070ee13e4fdd69f68950ff1b44c")],
    "cuda": [
        ("llama-b12843-bin-win-cuda-13.5-x64.zip", 232567197,
         "9ae93d86884d4defa4a628b2d90954492160775878712cc7bc09a3e5cb959bae"),
        ("cudart-llama-bin-win-cuda-13.5-x64.zip", 426314199,
         "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba"),
    ],
}


def probe(server, require_cuda=False):
    try:
        proc = subprocess.run([str(server), "--list-devices"], cwd=server.parent,
                              env=vision.worker_env(server), timeout=30, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise SetupError("Runtime could not start. Check the Windows runtime libraries.") from None
    if proc.returncode or b"Available devices" not in proc.stdout:
        raise SetupError("Runtime check failed. Check the runtime DLLs and driver.")
    cuda = bool(re.search(rb"(?im)^\s*CUDA\d+\s*:", proc.stdout))
    if require_cuda and not cuda:
        raise SetupError("No CUDA device detected. Check your NVIDIA driver or choose CPU.")
    return "CUDA device detected." if cuda else "Runtime started. No CUDA device detected."


def check_stop(stop):
    if stop.is_set():
        raise SetupError("Runtime setup cancelled.")


def extract(archive, folder, stop):
    with zipfile.ZipFile(archive) as package:
        for item in package.infolist():
            check_stop(stop)
            name = item.filename
            if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name):
                raise SetupError("Unexpected archive path.")
            if not (name == "llama-server.exe" or name.startswith("LICENSE") or
                    (name.endswith(".dll") and ("-impl." not in name or name == "llama-server-impl.dll"))):
                continue
            with package.open(item) as source, (folder/name).open("xb") as dest:
                while block := source.read(1024*1024):
                    check_stop(stop)
                    dest.write(block)


def setup(mode, stop, report):
    server = vision.DEFAULT_SERVER
    folder = server.parent
    if mode == "check":
        report("Checking the local caption runtime...")
        return probe(server)
    packages = PACKAGES[mode]
    name_tag="NVIDIA CUDA" if mode=="cuda" else "CPU"
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise SetupError("Existing runtime folder kept. Move it aside before reinstalling.")
    folder.parent.mkdir(parents=True, exist_ok=True)
    total = sum(size for _,size,_ in packages)
    reserve = 3_000_000_000 if mode == "cuda" else 200_000_000
    if shutil.disk_usage(folder.parent).free < reserve:
        raise SetupError(f"Free at least {reserve/1e9:g} GB on the BatchDrop drive.")
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix="setup-") as tmp:
        stage = Path(tmp)/"runtime"
        stage.mkdir()
        done = 0
        for index,(name,size,digest) in enumerate(packages,1):
            check_stop(stop)
            report(f"{name_tag}   /   Connecting to GitHub (file {index} of {len(packages)})...")
            archive = Path(tmp)/name
            def progress(n):
                report(f"{name_tag} download   {(done+n)*100//total}%    {(done+n)/1e6:.1f} / {total/1e6:.1f} MB")
            with urlopen(BASE+name, timeout=30) as response, archive.open("xb") as output:
                if response.status != 200 or not response.geturl().startswith("https://"):
                    raise SetupError("Unexpected download response.")
                transfer(response, size, digest, stop, progress, output)
            report("Unpacking verified runtime files...")
            extract(archive, stage, stop)
            archive.unlink()
            done += size
        check_stop(stop)
        report("Testing the new runtime...")
        result = probe(stage/server.name, require_cuda=mode=="cuda")
        check_stop(stop)
        if folder.exists():
            folder.rmdir()  # Only succeeds on an empty directory.
        stage.rename(folder)
        return "Runtime installed. " + result
