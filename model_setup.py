"""Optional download of the pinned BatchDrop vision model. No account required."""
import hashlib
import os
from pathlib import Path
from queue import SimpleQueue
import shutil
import tempfile
import threading
import tkinter as tk
from urllib.error import URLError
from urllib.request import urlopen

import vision
from review_ui import CARD, GOLD, MINT, MUTED, INK, button, label

SOURCE = ("https://huggingface.co/mradermacher/Huihui-Qwen3.5-4B-abliterated-GGUF/"
          "resolve/9d3aebb998fcf084086a3d1c60c31035fcfbf8e1/")
FILES = (
    (vision.DEFAULT_MODEL, 2707514688, "423f10b6ec2d99c3378143d7cd3b80eb4887b3ed92103103ac59173b404f4f7c"),
    (vision.DEFAULT_PROJECTOR, 366894720, "650e2af8754b8b10e21debdbaf352cab43cd2435ec8ed56b893b9b581ae4a95c"),
)


class SetupError(Exception):
    pass


def missing():
    return sum(size for path,size,_ in FILES if not path.is_file())


def transfer(stream, size, digest, stop, progress, output=None):
    sha=hashlib.sha256()
    count=0
    while not stop.is_set():
        block=stream.read(min(1024*1024,size-count+1))
        if not block:
            break
        count+=len(block)
        if count>size:
            raise SetupError("Unexpected file size. Download discarded.")
        sha.update(block)
        if output is not None:
            output.write(block)
        progress(count)
    if stop.is_set():
        raise SetupError("Cancelled. Completed files kept.")
    if count!=size or sha.hexdigest()!=digest:
        raise SetupError("File verification failed.")


def install(stop, report, budget):
    # Validate user-supplied files before spending bandwidth. Never overwrite them.
    todo=[]
    for path,size,digest in FILES:
        if not path.exists():
            todo.append((path,size,digest))
            continue
        try:
            with path.open("rb") as stream:
                transfer(stream,size,digest,stop,lambda n:report(f"Checking {path.name}   {n*100//size}%"))
        except SetupError as exc:
            if stop.is_set():
                raise
            raise SetupError(f"Mismatch. Move {path.name} aside and retry.") from exc
    total=sum(size for _,size,_ in todo)
    if total>budget:
        raise SetupError("Local files changed. Check the download size and retry.")
    done=0
    for path,size,digest in todo:
        if stop.is_set():
            raise SetupError("Cancelled. Completed files kept.")
        path.parent.mkdir(parents=True,exist_ok=True)
        if shutil.disk_usage(path.parent).free < total-done:
            raise SetupError("Insufficient free space on the BatchDrop drive.")
        report("Connecting to Hugging Face…")
        def progress(n):
            report(f"Downloading   {(done+n)*100//total}%     {(done+n)/1e9:.2f} / {total/1e9:.2f} GB")
        with tempfile.NamedTemporaryFile(dir=path.parent,suffix=".part",delete=False) as output:
            temp=Path(output.name)
            try:
                with urlopen(SOURCE+path.name,timeout=30) as response:
                    if not response.geturl().startswith("https://") or response.status!=200:
                        raise SetupError("Unexpected download response. Try again.")
                    transfer(response,size,digest,stop,progress,output)
                output.close()
                # Atomic publication without replacing a file created during download.
                if os.name=="nt":
                    temp.rename(path)
                else:
                    path.hardlink_to(temp)
            finally:
                output.close()
                temp.unlink(missing_ok=True)
        done+=size


class ModelPanel:
    def __init__(self,parent,offer):
        self.offer=offer
        self.stop=None
        self.timer=None
        self.frame=tk.Frame(parent,bg=CARD,padx=14,pady=6)
        self.frame.pack(fill="x",pady=(0,6))
        self.action=button(self.frame,"",self.click)
        self.action.pack(side="right")
        self.runtime=button(self.frame,"",self.runtime_menu)
        self.runtime.pack(side="right",padx=6)
        label(self.frame,"Local captions   /   Huihui Qwen3.5 4B + vision projector",11,INK,True).pack(fill="x")
        self.status=label(self.frame,"",10,MUTED)
        self.status.pack(fill="x")
        self.refresh()

    def refresh(self):
        if self.stop:
            return
        needed=missing()
        self.budget=needed
        installed=vision.DEFAULT_SERVER.is_file()
        self.offer(needed or not installed)
        self.runtime.configure(text="Check runtime" if installed else "Get runtime",state="normal")
        text="Both files present" if not needed else f"Optional download from Hugging Face   /   {needed/1e9:.2f} GB"
        if not vision.DEFAULT_SERVER.is_file():
            text+="   /   Runtime missing"
        self.status.configure(text=text,fg=MUTED)
        self.action.configure(text="Download model" if needed else "Verify files",state="normal")

    def runtime_menu(self):
        if vision.DEFAULT_SERVER.is_file():
            self.click("check")
            return
        menu=tk.Menu(self.frame,tearoff=False)
        menu.add_command(label="Download NVIDIA CUDA 13.5  (659 MB)",command=lambda:self.click("cuda"))
        menu.add_command(label="Download CPU only  (25 MB)",command=lambda:self.click("cpu"))
        try:
            menu.tk_popup(self.runtime.winfo_rootx(),self.runtime.winfo_rooty()+self.runtime.winfo_height())
        finally:
            menu.destroy()

    def click(self,mode=None):
        if self.stop:
            self.stop.set()
            self.action.configure(text="Cancelling…",state="disabled")
            return
        stop=self.stop=threading.Event()
        budget=self.budget
        messages=SimpleQueue()
        self.runtime.configure(state="disabled")
        self.action.configure(text="Cancel")
        self.status.configure(text="Checking local files…",fg=MUTED)

        def worker():
            try:
                def report(msg):
                    messages.put((msg,None))
                if mode:
                    import runtime_setup
                    result=runtime_setup.setup(mode,stop,report)
                else:
                    install(stop,report,budget)
                    result="Model and projector verified."
                    if not vision.DEFAULT_SERVER.is_file():
                        result+=" Use Get runtime to enable captions."
                messages.put((result,MINT))
            except SetupError as exc:
                messages.put((str(exc),GOLD))
            except (URLError,TimeoutError,ConnectionError):
                messages.put(("Connection failed. Check your network and retry.",GOLD))
            except Exception:
                messages.put(("Setup failed. Check the connection, disk space and folder permissions.",GOLD))

        def poll():
            while not messages.empty():
                text,color=messages.get()
                if color:
                    self.timer=self.stop=None
                    self.refresh()
                    self.status.configure(text=text,fg=color)
                    return
                self.status.configure(text=text)
            self.timer=self.frame.after(150,poll)

        threading.Thread(target=worker,daemon=False).start()
        poll()

    def close(self):
        if self.stop:
            self.stop.set()
        if self.timer:
            self.frame.after_cancel(self.timer)
