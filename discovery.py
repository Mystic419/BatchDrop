"""One-shot discovery. No publication, credentials or resident folder watcher."""
from contextlib import closing
import base64
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

import captions
import preparation

BASE=Path(__file__).resolve().parent
DAYS=("Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday")


def schema(db):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS discovery_config(id INTEGER PRIMARY KEY, config TEXT)")
        db.execute("""CREATE TABLE IF NOT EXISTS discovery_runs(
            id INTEGER PRIMARY KEY, started DEFAULT CURRENT_TIMESTAMP, review INTEGER, status TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS discovery_progress(
            run INTEGER PRIMARY KEY, total INTEGER, done INTEGER, saved INTEGER,
            finished TEXT, missing TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS discovery_files(
            path TEXT PRIMARY KEY, modified INTEGER, size INTEGER, digest TEXT)""")


def settings(db,folder=""):
    row=db.execute("SELECT config FROM discovery_config WHERE id=1").fetchone()
    return json.loads(row[0]) if row else dict(folder=folder,enabled=False,days=list(DAYS),
        at="03:00",recursive=False,caption=True,catchup=False)


def validate(cfg):
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",cfg["at"]):
        raise ValueError("Use 24-hour local time, such as 03:00 or 21:30.")
    if not cfg["days"] or not set(cfg["days"])<=set(DAYS):
        raise ValueError("Choose at least one day.")
    if not Path(cfg["folder"]).is_absolute() or not Path(cfg["folder"]).is_dir():
        raise ValueError("Choose an accessible image folder.")


def task_command(cfg):
    shell=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    return [str(shell),"-NoProfile","-NonInteractive","-File",str(BASE/"discovery_task.ps1"),
            "-Python",str(Path(sys.executable).with_name("pythonw.exe")),
            "-AtTime",cfg["at"],"-Days",",".join(cfg["days"]),
            "-Mode","Enable" if cfg["enabled"] else "Disable",
            "-Catchup","Yes" if cfg["catchup"] else "No"]


TASK_ERRORS={
    21:"Windows could not read scheduled tasks. Check that Task Scheduler is running and accessible.",
    22:"A different task uses the BatchDrop name. Inspect its actions in Task Scheduler. It was left unchanged.",
    23:"A discovery task is running or queued. Wait for it to finish and save again.",
    25:"The Windows task changed during confirmation. Review the schedule and save again.",
    26:"Windows could not remove the discovery task. Check Task Scheduler permissions.",
    27:"The BatchDrop installation is incomplete. Extract the full ZIP and retry.",
    28:"Windows rejected the schedule update. Check Task Scheduler permissions and task history.",
}


def save_error(exc):
    if isinstance(exc,sqlite3.Error):
        return "Could not save to the local journal. Close other copies of BatchDrop and retry."
    if isinstance(exc,subprocess.TimeoutExpired):
        return "Task Scheduler timed out. Check the task time in Windows before retrying."
    if isinstance(exc,subprocess.CalledProcessError):
        if exc.returncode in TASK_ERRORS:
            return TASK_ERRORS[exc.returncode]
        if any(marker in (exc.stderr or b"").lower() for marker in
               (b"pssecurityexception",b"securityerror",b"authorizationmanager check failed")):
            return ("Windows blocked the scheduling script. If you trust the ZIP, check its Properties "
                    "for Unblock, then extract it again. Follow any administrator policy.")
        return f"Windows PowerShell could not update discovery (exit {exc.returncode}). Check the installation and script permissions."
    return "Could not launch Windows PowerShell. Check the installation and Windows permissions."


def save(db,cfg,*,confirm_move=None):
    old=settings(db)
    try:
        validate(cfg)
    except ValueError:
        if cfg["enabled"] or not old["enabled"]:
            raise
        # Permit disabling the task even with a disconnected source drive.
        cfg=dict(old,enabled=False)
    confirmed=[]
    while True:
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if settings(db)!=old:
                    raise ValueError("Settings changed. Reopen Discovery.")
                db.execute("INSERT OR REPLACE INTO discovery_config VALUES(1,?)",(json.dumps(cfg),))
                if cfg["enabled"] or old["enabled"]:
                    subprocess.run(task_command(cfg)+confirmed,cwd=BASE,check=True,timeout=25,
                                   capture_output=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            return
        except subprocess.CalledProcessError as exc:
            if exc.returncode!=24 or confirmed or confirm_move is None:
                raise
            match=re.fullmatch(rb"BD_FOLDER=([A-Za-z0-9+/=]{1,4096})",(exc.stdout or b"").strip())
            if not match:
                raise
            token=match[1]
            folder=base64.b64decode(token,validate=True).decode("utf8")
            if not folder.isprintable() or not Path(folder).is_absolute():
                raise
            # The failed transaction rolled back before we ask the user.
            if not confirm_move(folder,cfg):
                raise ValueError("Cancelled. Schedule unchanged.") from None
            confirmed=["-ConfirmedTask",token.decode("ascii")]


def run(db,api,parser,scheduled=False):
    path=db.execute("PRAGMA database_list").fetchone()[2]
    # A separate database lock survives long caption runs without blocking the queue.
    # The OS releases it even if the process is interrupted.
    with closing(sqlite3.connect(path+".discovery-lock",timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            return "Discovery busy or lock unavailable."
        cfg=settings(db)
        if scheduled and not cfg["enabled"]:
            return "Automatic discovery is disabled."
        with db:
            db.execute("UPDATE discovery_runs SET status='Interrupted. Check saved reviews.' WHERE status='Scanning' OR status LIKE 'Captioning%'")
            run_id=db.execute("INSERT INTO discovery_runs(status) VALUES('Scanning')").lastrowid
        def report(status,review=None):
            with db:
                db.execute("UPDATE discovery_runs SET status=?,review=coalesce(?,review) WHERE id=?",
                           (status,review,run_id))
                if status!="Scanning" and not status.startswith("Captioning"):
                    db.execute("UPDATE discovery_progress SET finished=CURRENT_TIMESTAMP WHERE run=?",(run_id,))
            return status
        with db:
            db.execute("INSERT INTO discovery_progress VALUES(?,0,0,0,NULL,'{}')",(run_id,))
        try:
            validate(cfg)
            present={}
            data=scan(db,cfg,api.inspect_image,present)
            skipped=len(data["errors"])
            number=None
            result="No new images."
            if data["rows"]:
                number=preparation.resolve(db,data,api.read)
                result=f"Review {number}   /   {len(data['groups'])} batches   /   {len(data['rows'])} images"
                if any(flags for _,_,flags in preparation.assess(db,data)):
                    result+="   /   Check warnings"
            if skipped:
                result+=f"   /   {skipped} skipped"
            if cfg["caption"]:
                work=missing_captions(db,present)
                incomplete=False
                total_work=sum(map(len,work.values()))
                done=saved=0
                missing={}
                def counts(at,ok):
                    with db:
                        db.execute("UPDATE discovery_progress SET total=?,done=?,saved=?,missing=? WHERE run=?",
                                   (total_work,at,ok,json.dumps(missing),run_id))
                counts(0,0)
                for review,eligible in work.items():
                    number=number or review
                    def progress(n,total,completed=0):
                        counts(done+n-1,saved+completed)
                        report(f"Captioning review {review}   /   batch {n} of {total}",review)
                    report(f"Captioning review {review}   /   loading model",review)
                    try:
                        captions.run(db,parser.parse_args(["caption",str(review)]),
                                     eligible=eligible,progress=progress)
                    except Exception:
                        incomplete=True
                    latest=preparation.load(db,review)
                    filled={g["id"] for g in latest["groups"] if "caption" in g}
                    gaps=sorted(set(eligible)-filled)
                    if gaps:
                        missing[review]=gaps
                        incomplete=True
                    done+=len(eligible)
                    saved+=len(eligible)-len(gaps)
                    counts(done,saved)
                if work:
                    result+="   /   "+("Captions incomplete" if incomplete else "Captioned")
                    result+="   /   "+", ".join(f"Review {i} ({len(g)})" for i,g in work.items())
            return report(result,number)
        except Exception:
            report("Discovery failed. Check the folder, local storage and saved reviews.")
            raise


def missing_captions(db,present):
    """Only resume intact, unreserved batches seen in this folder scan."""
    reserved={r[0] for r in db.execute("SELECT hash FROM assets")}
    work={}
    for number,raw in db.execute("SELECT id,data FROM reviews ORDER BY id DESC"):
        data=json.loads(raw)
        for group in data["groups"]:
            if group.get("queued") or "caption" in group:
                continue
            rows=[data["rows"][i-1] for i in group["members"]]
            if rows and all(r["sha256"] not in reserved and
                            present.get(os.path.normcase(r["path"]))==r["sha256"] for r in rows):
                work.setdefault(number,{})[group["id"]]=group
    return work


def scan(db,cfg,inspect,present=None):
    if present is None:
        present={}
    known={r[0] for r in db.execute("SELECT hash FROM assets")}
    indexed={}
    for raw, in db.execute("SELECT data FROM reviews ORDER BY id"):
        for row in json.loads(raw)["rows"]:
            known.add(row["sha256"])
            indexed[os.path.normcase(row["path"])]=(row["modified"],row.get("size"),row["sha256"])
    for path,modified,size,digest in db.execute("SELECT * FROM discovery_files"):
        indexed[path]=(modified,size,digest)
    duplicates=[]
    def fresh(path):
        key=os.path.normcase(str(path))
        stat=path.stat()
        previous=indexed.get(key)
        if previous and previous[0]==stat.st_mtime_ns and previous[1] in (None,stat.st_size) and previous[2] in known:
            present[key]=previous[2]
            return None
        row=inspect(path)
        digest=row["sha256"]
        if digest in known:
            present[key]=digest
            duplicates.append((key,stat.st_mtime_ns,stat.st_size,digest))
            return None
        known.add(digest)
        return row
    data=preparation.discover(Path(cfg["folder"]),fresh,cfg["recursive"],
                              timestamp_seconds=preparation.timestamp_window(db))
    for row in data["rows"]:
        present[os.path.normcase(row["path"])]=row["sha256"]
    with db:
        db.executemany("INSERT OR REPLACE INTO discovery_files VALUES(?,?,?,?)",duplicates)
    return data


def window(db,parent=None,folder="",*,panel=None,open_review=None):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    from review_ui import BG,CARD,WELL,INK,MUTED,MINT,GOLD,button,label,entry
    w=panel if panel is not None else (tk.Toplevel(parent) if parent else tk.Tk())
    if panel is None:
        w.title("BatchDrop   /   Discovery")
        w.minsize(690,550)
    w.configure(bg=BG,padx=18,pady=14)
    cfg=settings(db,folder)
    label(w,"Image discovery",16,MINT,True).pack(fill="x")
    label(w,"Prepare new images for manual review. Discovery never publishes.",10,MUTED).pack(fill="x",pady=(2,10))
    panel=tk.Frame(w,bg=CARD,padx=12,pady=10)
    panel.pack(fill="x")
    def line():
        row=tk.Frame(panel,bg=CARD)
        row.pack(fill="x",pady=3)
        return row
    def check(row,text,initial):
        var=tk.BooleanVar(master=w,value=initial)
        tk.Checkbutton(row,text=text,variable=var,bg=CARD,fg=INK,selectcolor=WELL,
                       activeforeground=MINT,activebackground=CARD,font=("Segoe UI",10)).pack(side="left")
        return var
    row=line()
    path=entry(row)
    path.insert(0,cfg["folder"])
    path.pack(side="left",fill="x",expand=True,ipady=5)
    def browse():
        choice=filedialog.askdirectory(parent=w,mustexist=True)
        if choice:
            path.delete(0,"end")
            path.insert(0,choice)
    button(row,"Browse",browse).pack(side="left",padx=(8,0))
    row=line()
    enabled=check(row,"Enable scheduled discovery",cfg["enabled"])
    label(row,"Local time (24 hour)").pack(side="left",padx=(20,8))
    at=entry(row)
    at.configure(width=8)
    at.insert(0,cfg["at"])
    at.pack(side="left",ipady=4)
    row=line()
    days={d:check(row,d[:3],d in cfg["days"]) for d in DAYS}
    row=line()
    recursive=check(row,"Include subfolders",cfg["recursive"])
    caption=check(row,"Generate local captions",cfg["caption"])
    catchup=check(row,"Run missed scan when available",cfg["catchup"])
    label(panel,"Windows runs once per scheduled day while signed in. No continuous monitoring.",10,MUTED).pack(fill="x")
    label(panel,"New models use public Civitai hash or version lookups. No images are sent.",10,MUTED).pack(fill="x")
    msg=label(w,"",10,GOLD)
    msg.pack(fill="x",pady=4)
    timer=None
    def notify(text=""):
        nonlocal timer
        if timer:
            w.after_cancel(timer)
        msg.configure(text=text)
        timer=w.after(3000,notify) if text else None
    def values():
        return dict(folder=path.get().strip(),enabled=enabled.get(),days=[d for d in DAYS if days[d].get()],
                    at=at.get().strip(),recursive=recursive.get(),caption=caption.get(),catchup=catchup.get())
    def confirm_move(folder,new):
        action=(f"Move the scheduled scan to this copy and save {new['at']} local time?\n{BASE}"
                if new["enabled"] else "Remove that scheduled scan?")
        return messagebox.askyesno("Existing BatchDrop schedule",
            f"Windows runs discovery from another BatchDrop folder.\n{folder}\n\n{action}\n\n"
            "This affects discovery only. No images will be published.",parent=w,default="no")
    def store():
        try:
            new=values()
            save(db,new,confirm_move=confirm_move)
            notify(f"Discovery scheduled for {new['at']} local time" if new["enabled"] else "Scheduled discovery off")
        except ValueError as exc:
            notify(str(exc))
        except (OSError,sqlite3.Error,subprocess.SubprocessError) as exc:
            messagebox.showerror("Cannot save",save_error(exc)+"\nLocal settings were not saved.",parent=w)
    def launch(*args):
        return subprocess.Popen([str(Path(sys.executable).with_name("pythonw.exe")),
                                 str(BASE/"batchdrop.py"),*args],cwd=BASE)
    process=None
    def start():
        nonlocal process
        if values()!=settings(db):
            notify("Save the settings before running discovery.")
            return
        try:
            process=launch("discovery","--now")
            run_now.configure(state="disabled")
            notify("Discovery started")
        except OSError:
            messagebox.showerror("Cannot start","Check the Python installation.",parent=w)
    actions=tk.Frame(w,bg=BG)
    actions.pack(fill="x")
    button(actions,"Save settings",store,True).pack(side="left")
    run_now=button(actions,"Run discovery now",start)
    run_now.pack(side="left",padx=8)
    def open_selected():
        selected=history.selection()
        if selected and selected[0] in reviews:
            if open_review:
                open_review(reviews[selected[0]])
            else:
                launch("validate",str(reviews[selected[0]]))
    open_button=button(actions,"Open review",open_selected)
    open_button.pack(side="right")
    def monitor():
        import discovery_monitor
        discovery_monitor.window(db,w)
    button(actions,"Monitor",monitor).pack(side="right",padx=8)
    label(w,"RECENT RUNS",10,MUTED,True).pack(fill="x",pady=(12,4))
    history=ttk.Treeview(w,show="headings",columns=("time","result"),height=6,selectmode="browse")
    history.heading("time",text="Local start")
    history.heading("result",text="Result")
    history.column("time",width=155,stretch=False)
    history.column("result",width=475)
    history.pack(fill="both",expand=True)
    reviews={}
    def update_button(*_):
        open_button.configure(state="normal" if any(j in reviews for j in history.selection()) else "disabled")
    history.bind("<<TreeviewSelect>>",update_button)
    refresh_timer=None
    def refresh():
        nonlocal process,refresh_timer
        if process and process.poll() is not None:
            if process.returncode:
                notify("Discovery stopped. Check the scan results.")
            process=None
            run_now.configure(state="normal")
        ids=set()
        reviews.clear()
        for index,(n,started,status,review) in enumerate(db.execute(
                "SELECT id,datetime(started,'localtime'),status,review FROM discovery_runs ORDER BY id DESC LIMIT 100")):
            j=str(n)
            ids.add(j)
            if not history.exists(j):
                history.insert("",index,iid=j)
            history.item(j,values=(started,status))
            if review and not status.startswith("Captioning"):
                reviews[j]=review
        for j in set(history.get_children())-ids:
            history.delete(j)
        update_button()
        refresh_timer=w.after(2000,refresh)
    def cleanup(event):
        if event.widget==w:
            for callback in (timer,refresh_timer):
                if callback:
                    w.after_cancel(callback)
    w.bind("<Destroy>",cleanup)
    refresh()
    if parent is None and panel is None:
        w.mainloop()
    return w
