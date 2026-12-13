"""Optional download of the pinned BatchDrop vision model. No account required."""
import hashlib
import os
from pathlib import Path
from queue import SimpleQueue
import shutil
import tempfile
import threading
import tkinter as tk
from tkinter import ttk
from urllib.error import HTTPError, URLError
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
        choices=tk.Frame(self.frame,bg=CARD)
        choices.pack(side="right",padx=6)
        self.runtime=button(choices,"Check runtime",lambda:self.click("check"))
        self.cuda=button(choices,"Download CUDA (659 MB)",lambda:self.click("cuda"),True)
        self.cpu=button(choices,"Download CPU (25 MB)",lambda:self.click("cpu"))
        for item in (self.cpu,self.cuda):
            item.configure(padx=7)
        label(self.frame,"Local captions   /   Huihui Qwen3.5 4B + vision projector",11,INK,True).pack(fill="x")
        self.status=label(self.frame,"",10,MUTED)
        self.status.pack(fill="x")
        self.progress=ttk.Progressbar(self.frame,mode="indeterminate")
        self.last_result=None
        self.refresh()

    def refresh(self):
        if self.stop:
            return
        needed=missing()
        self.budget=needed
        installed=vision.DEFAULT_SERVER.is_file()
        self.offer(needed or not installed)
        for item in (self.runtime,self.cuda,self.cpu):
            item.pack_forget()
            item.configure(state="normal")
        if installed:
            self.runtime.pack()
        else:
            self.cuda.pack(side="left",padx=(0,6))
            self.cpu.pack(side="left")
        text="Both files present" if not needed else f"Model download from Hugging Face   /   {needed/1e9:.2f} GB"
        if not installed:
            text+="   /   Choose a runtime"
        if self.last_result and self.last_result[:2]==(needed,installed):
            self.status.configure(text=self.last_result[2],fg=self.last_result[3])
        else:
            self.last_result=None
            self.status.configure(text=text,fg=MUTED)
        self.action.configure(text="Download model" if needed else "Verify files",state="normal")

    def click(self,mode=None):
        if self.stop:
            if mode is None:
                self.stop.set()
                self.action.configure(text="Cancelling...",state="disabled")
            return
        stop=self.stop=threading.Event()
        budget=self.budget
        messages=SimpleQueue()
        self.last_result=None
        for item in (self.runtime,self.cuda,self.cpu):
            item.configure(state="disabled")
        self.action.configure(text="Cancel")
        start={"cuda":"Starting NVIDIA CUDA download...","cpu":"Starting CPU download...",
               "check":"Checking runtime..."}.get(mode,"Checking local files...")
        self.status.configure(text=start,fg=MINT)
        self.progress.place(relx=0,rely=1,relwidth=1,height=4,anchor="sw")
        self.progress.start(30)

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
                        result+=" Choose CUDA or CPU."
                messages.put((result,MINT))
            except SetupError as exc:
                messages.put((str(exc),GOLD))
            except HTTPError as exc:
                messages.put((f"Download failed (HTTP {exc.code}). Try again later.",GOLD))
            except PermissionError:
                messages.put(("Access denied. Check the app folder permissions.",GOLD))
            except (URLError,TimeoutError,ConnectionError):
                messages.put(("Connection failed. Check your network and retry.",GOLD))
            except Exception:
                messages.put(("Setup failed. Check the connection, disk space and folder permissions.",GOLD))

        def poll():
            while not messages.empty():
                text,color=messages.get()
                if color:
                    self.progress.stop()
                    self.progress.place_forget()
                    self.timer=self.stop=None
                    self.last_result=(missing(),vision.DEFAULT_SERVER.is_file(),text,color)
                    self.refresh()
                    return
                self.status.configure(text=text)
            self.timer=self.frame.after(150,poll)

        threading.Thread(target=worker,daemon=False).start()
        poll()

    def close(self):
        self.progress.stop()
        if self.stop:
            self.stop.set()
        if self.timer:
            self.frame.after_cancel(self.timer)
