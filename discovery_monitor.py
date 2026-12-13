"""Compact local discovery status. No model or publishing session is started."""
import json
import sqlite3
import subprocess
import sys
import tkinter as tk
from tkinter import ttk
from pathlib import Path

from review_ui import BG,CARD,MINT,MUTED,GOLD,INK,button,label


def latest(db):
    row=db.execute("""SELECT r.id, datetime(r.started,'localtime'), r.status, r.review,
        p.total,p.done,p.saved,datetime(p.finished,'localtime'),p.missing
        FROM discovery_runs r LEFT JOIN discovery_progress p ON p.run=r.id
        ORDER BY r.id DESC LIMIT 1""").fetchone()
    if not row:
        return dict(run=None,title="Waiting for discovery",detail="No scans recorded yet.",fraction=0,review=None,
                    counts="",active=False,warning=False,stamp="")
    run,started,status,review,total,done,saved,finished,missing=row
    active=status=="Scanning" or status.startswith("Captioning")
    warning=any(word in status.lower() for word in ("failed","incomplete","interrupted","skipped","warnings"))
    title="Scanning" if status=="Scanning" else "Captioning" if active else "Finished"
    if not active and warning:
        title="Stopped" if status.startswith(("Interrupted","Discovery failed")) else "Finished with warnings"
    stamp=f"Started {started}"
    if finished:
        stamp+=f"    /    Ended {finished[11:] if started[:10]==finished[:10] else finished}"
    counts=""
    fraction=0 if active or title=="Stopped" else 100
    detail=status
    if total:
        fraction=100*done/total
        counts=f"{done} of {total} batches    /    {saved} saved    /    {done-saved} skipped    /    {total-done} remaining"
        gaps=json.loads(missing)
        if gaps and not active and title!="Stopped":
            title="Finished with missing captions"
            detail="   |   ".join(f"Review {n} missing batches "+", ".join(map(str,ids[:12]))+
                                 (f" (+{len(ids)-12} more)" if len(ids)>12 else "") for n,ids in gaps.items())
            warning=True
        elif not active and not warning:
            detail="All requested captions saved. Ready for manual review."
    elif total is None and review:
        # Older runs recorded no per-run counts. Show the actual current review instead.
        data=db.execute("SELECT data FROM reviews WHERE id=?",(review,)).fetchone()
        if data:
            groups=json.loads(data[0])["groups"]
            gaps=[g["id"] for g in groups if "caption" not in g]
            counts=f"Review {review} now    /    {len(groups)-len(gaps)} of {len(groups)} captioned    /    {len(gaps)} missing"
            fraction=100*(len(groups)-len(gaps))/max(1,len(groups))
            if gaps and not active:
                title="Finished with missing captions"
                detail="Missing batches   "+", ".join(map(str,gaps[:15]))+(" ..." if len(gaps)>15 else "")
                warning=True
    return dict(run=run,title=title,detail=detail,fraction=fraction,review=review,counts=counts,
                active=active,warning=warning,stamp=stamp)


def window(db,parent=None):
    w=tk.Toplevel(parent) if parent else tk.Tk()
    w.configure(bg=BG,padx=16,pady=14)
    w.minsize(560,240)
    header=tk.Frame(w,bg=BG)
    header.pack(fill="x")
    label(header,"BatchDrop   /   Discovery",13,MINT,True).pack(side="left")
    pinned=tk.BooleanVar(master=w)
    tk.Checkbutton(header,text="Keep on top",variable=pinned,command=lambda:w.attributes("-topmost",pinned.get()),
                   fg=MUTED,bg=BG,selectcolor=CARD,activebackground=BG,activeforeground=INK).pack(side="right")
    body=tk.Frame(w,bg=CARD,padx=12,pady=10)
    body.pack(fill="both",expand=True,pady=10)
    title=label(body,"",15,INK,True)
    title.pack(fill="x")
    counts=label(body,"",10,INK,True)
    counts.pack(fill="x",pady=(4,7))
    bar=ttk.Progressbar(body,maximum=100,length=510)
    bar.pack(fill="x")
    detail=label(body,"",10,MUTED,wraplength=505)
    detail.pack(fill="x",pady=(6,0))
    footer=tk.Frame(w,bg=BG)
    footer.pack(fill="x")
    stamp=label(footer,"",9,MUTED)
    stamp.pack(side="left")
    state={}
    def open_review():
        if state.get("review") and not state["active"]:
            subprocess.Popen([str(Path(sys.executable).with_name("pythonw.exe")),
                              str(Path(__file__).with_name("batchdrop.py").resolve()),"validate",str(state["review"])])
    launch=button(footer,"Open review",open_review)
    launch.pack(side="right")
    timer=None
    version=None
    def refresh():
        nonlocal timer,version,state
        try:
            current=(db.execute("PRAGMA data_version").fetchone()[0],db.total_changes)
            if version!=current:
                state=latest(db)
                version=current
                color=GOLD if state["warning"] else MINT
                title.configure(text=state["title"],fg=color)
                counts.configure(text=state["counts"])
                bar.configure(value=state["fraction"])
                detail.configure(text=state["detail"])
                stamp.configure(text=state["stamp"])
                w.title("BatchDrop  /  "+state["title"]+(f"  {int(state['fraction'])}%" if state["active"] else ""))
                launch.configure(state="normal" if state["review"] and not state["active"] else "disabled")
        except sqlite3.Error:
            version=None
            title.configure(text="Waiting for local storage",fg=GOLD)
            launch.configure(state="disabled")
        timer=w.after(1500 if state.get("active") else 4000,refresh)
    def close(event):
        if event.widget==w and timer:
            w.after_cancel(timer)
    w.bind("<Destroy>",close)
    refresh()
    if parent is None:
        w.mainloop()
    return w
