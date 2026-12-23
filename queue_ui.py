"""Supervised desktop publishing for one or more saved reviews."""
import asyncio
from datetime import datetime, timedelta
from contextlib import closing
from dataclasses import dataclass
import sqlite3
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
import webbrowser

import batchdrop
import api_settings
import scheduler as s
import gallery_checks as gcards
from review_ui import BG, CARD, GOLD, MINT, MUTED, WELL, INK, button, entry, label

READY = ("approved", "deferred")
BUSY = ("uploading", "creating", "uncertain", "reconcile")


@dataclass(frozen=True)
class Post:
    job: str
    batch: int
    wave: int
    due: int
    state: str
    retry: int
    note: str
    count: int
    title: str
    kind: str
    version: int | None
    post_id: int | None
    review: int


def posts(db, number):
    rows = db.execute("""SELECT job,batch,wave,due,state,retry,note,
        json_array_length(plan,'$.images'),json_extract(plan,'$.title'),
        CASE WHEN json_extract(plan,'$.destination')='general' THEN 'General' WHEN json_extract(plan,'$.gallery') IS NULL THEN 'Checkpoint' ELSE 'LoRA' END,
        json_extract(plan,'$.modelVersionId'),json_extract(receipt,'$.id'),review
        FROM releases JOIN jobs ON id=job WHERE (? IS NULL OR review=?) ORDER BY due,review,position""",(number,number))
    return {row[0]:Post(*row) for row in rows}


def checked(db, number, selection):
    if db.execute("SELECT paused FROM pacing WHERE id=1").fetchone()[0]:
        raise ValueError("Clear the queue pause before starting.")
    blocker=db.execute("""SELECT review,batch,job FROM releases JOIN jobs ON job=id
        WHERE state IN (?,?,?,?) ORDER BY review,batch LIMIT 1""",BUSY).fetchone()
    if blocker:
        review,batch,job=blocker
        if s.partial_upload(db,job):
            raise ValueError(f"Select review {review}, batch {batch} alone and click Set aside to continue.")
        raise ValueError(f"Check review {review}, batch {batch}. Active or uncertain post. Do not retry.")
    current=posts(db,number)
    if not selection or any(p.state not in READY or current.get(p.job)!=p for p in selection):
        raise ValueError("Queue changed. Select ready batches again.")
    return frozenset(p.job for p in selection)


class Session(threading.Thread):
    """Own the SQLite connection and event loop. Never call Tk from this thread."""
    def __init__(self, path, number, selection, key, release=None):
        super().__init__(daemon=False)
        self.path,self.number,self.selection,self.key=path,number,selection,key
        self.release=release
        self.failed=False

    def run(self):
        try:
            with closing(sqlite3.connect(self.path)) as db:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    allowed=checked(db,self.number,self.selection)
                    if self.release is not None:
                        s.retime(db,self.number,allowed,int(time.time()) if self.release=="now" else self.release)
                asyncio.run(s.run_session(db,batchdrop,allowed,self.key))
        except Exception:
            # SDK exceptions may contain credentials or private metadata.
            self.failed=True
        finally:
            self.key=None


class QueueWindow:
    def __init__(self, owner, panel=None):
        self.owner,self.db,self.number=owner,owner.db,None
        self.session=None
        self.pending=()
        self.timer=self.notice_timer=None
        self.rows={}
        self.check_times={}
        self.last_session=frozenset()
        self.rendered_session=None
        w=self.win=panel if panel is not None else tk.Toplevel(owner.root)
        w.configure(bg=BG,padx=16,pady=14)
        if panel is None:
            w.title(f"BatchDrop   /   Publishing queue   /   All reviews")
            w.geometry(f"{min(1100,w.winfo_screenwidth()-50)}x{min(700,w.winfo_screenheight()-85)}")
            w.minsize(900,540)
            w.protocol("WM_DELETE_WINDOW",self.close)
        header=tk.Frame(w,bg=BG)
        header.pack(fill="x")
        self.heading=label(header,f"Publishing queue   /   All reviews",16,MINT,True)
        self.heading.pack(side="left")
        self.pause=button(header,"Pause all",self.toggle_pause)
        self.pause.pack(side="right")
        self.allowance=label(header,"",10,MUTED)
        self.allowance.pack(side="right",padx=12)
        self.summary=label(w,"",11,INK,True)
        self.summary.pack(fill="x",pady=(12,4))
        self.progress=ttk.Progressbar(w,mode="determinate")
        self.progress.pack(fill="x")
        self.status=label(w,"",10,MUTED,wraplength=840)
        self.status.pack(fill="x",pady=6)
        self.problem=label(w,"",10,GOLD,True,wraplength=820)
        bottom=tk.Frame(w,bg=CARD,padx=12,pady=10)
        self.bottom=bottom
        bottom.pack(side="bottom",fill="x",pady=(10,0))
        self.notice=label(bottom,"",10,GOLD,True)
        self.notice.pack(side="bottom",fill="x",pady=(5,0))
        self.actions=tk.Frame(bottom,bg=CARD)
        self.actions.pack(fill="x")
        self.group=ttk.Combobox(self.actions,state="readonly",width=15,values=["All reviews"])
        self.group.current(0)
        self.group.bind("<<ComboboxSelected>>",self.change_scope)
        self.group.pack(side="left",padx=(0,8),ipady=5)
        self.select=button(self.actions,"Select ready",self.select_ready)
        self.select.pack(side="left")
        self.open_link=button(self.actions,"Open post",self.open_post)
        self.open_link.pack(side="left",padx=8)
        self.now=button(self.actions,"Publish now",lambda:self.confirm("now"),True)
        self.now.pack(side="right")
        self.later=button(self.actions,"Schedule selected",lambda:self.confirm("later"))
        self.later.pack(side="right",padx=8)
        self.review=button(self.actions,"Use queue times",self.confirm)
        self.review.pack(side="right")
        self.total=label(bottom,"",10,MUTED)
        self.total.pack(before=self.actions,fill="x",pady=(0,5))
        self.form=tk.Frame(bottom,bg=CARD)
        self.warning=label(self.form,"",10,GOLD,True,wraplength=810)
        self.warning.pack(fill="x",pady=(0,6))
        self.mode="queue"
        self.timing=tk.Frame(self.form,bg=CARD)
        label(self.timing,"First release (local)   YYYY-MM-DD HH:MM").pack(side="left")
        self.when=entry(self.timing)
        self.when.configure(width=20)
        self.when.pack(side="left",padx=10,ipady=4)
        self.use_saved=tk.BooleanVar(master=w,value=False)
        self.saved_choice=tk.Checkbutton(self.form,text="Use saved key",variable=self.use_saved,
                            command=self.key_mode,bg=CARD,fg=INK,selectcolor=WELL,
                            activebackground=CARD,activeforeground=MINT,font=("Segoe UI",10))
        self.saved_choice.pack(side="left")
        label(self.form,"Temporary key (alt account)").pack(side="left",padx=(8,0))
        self.secret=entry(self.form)
        self.secret.configure(disabledbackground="#424b55",disabledforeground=MUTED,show="*",exportselection=False,width=24)
        self.secret.pack(side="left",ipady=5,padx=8)
        self.restore_key_mode()
        self.publish=button(self.form,"Start public release",self.start,True)
        self.publish.pack(side="right")
        button(self.form,"Cancel",self.cancel).pack(side="right",padx=8)
        info=tk.Frame(w,bg=BG)
        info.pack(side="bottom",fill="x",pady=(6,0))
        self.verify=button(info,"Mark as verified",self.toggle_verified)
        self.verify.pack(side="right",padx=(8,0))
        self.detail=label(info,"",10,MUTED,wraplength=660)
        self.detail.pack(side="left",fill="x",expand=True)
        table=tk.Frame(w,bg=WELL)
        table.pack(fill="both",expand=True)
        cols=[("Review",60),("Batch",55),("Group",55),("Local release",147),("Images",58),
              ("Title",130),("Destination",158),("Status",110),("Post",106)]
        self.tree=ttk.Treeview(table,columns=[k for k,_ in cols],show="headings",selectmode="extended")
        self.tree.tag_configure("scheduled",foreground=MINT)
        for k,width in cols:
            self.tree.heading(k,text=k)
            self.tree.column(k,width=width,stretch=k=="Title",anchor="w" if k=="Title" else "center")
        for state in ("held","uncertain","reconcile","deferred","set aside"):
            self.tree.tag_configure(state,foreground=GOLD)
        self.tree.tag_configure("published",foreground=MINT)
        self.tree.tag_configure(gcards.MANUAL,foreground=MINT)
        self.tree.tag_configure("check gallery",foreground=GOLD)
        scroll=ttk.Scrollbar(table,command=self.tree.yview)
        scroll.pack(side="right",fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill="both",expand=True)
        self.tree.bind("<<TreeviewSelect>>",self.selected)
        self.tree.bind("<Motion>",self.link_cursor)
        self.tree.bind("<Leave>",lambda _:self.tree.configure(cursor=""))
        self.tree.bind("<Button-1>",self.follow_link)
        self.tree.bind("<Double-Button-1>",self.suppress_repeat)
        self.poll()

    def change_scope(self, event=None):
        if self.session or self.pending:
            return
        value=self.group.get()
        self.number=None if value=="All reviews" else int(value.split()[1])
        self.tree.selection_remove(*self.tree.selection())
        self.notify()
        self.last_session=frozenset()
        self.heading.configure(text=f"Publishing queue   /   {value}")
        self.refresh()

    def notify(self,text=""):
        if self.notice_timer:
            self.win.after_cancel(self.notice_timer)
        self.notice.configure(text=text)
        self.notice_timer=self.win.after(3000,self.notify) if text else None

    def poll(self):
        try:
            if self.session or not getattr(self.owner,"hidden",False):
                self.refresh()
        except sqlite3.Error:
            self.status.configure(text="Queue unavailable. Waiting for local storage.",fg=GOLD)
            for control in (self.review,self.later,self.now):
                control.configure(state="disabled")
        self.timer=self.win.after(1000,self.poll)

    def refresh(self):
        ended=None
        if self.session and not self.session.is_alive():
            ended=self.session
        until,paused,left,at=self.db.execute("SELECT until_at,paused,remaining,checked FROM pacing WHERE id=1").fetchone()
        rows=posts(self.db,self.number)
        if ended:
            self.session=None
            done=sum(p.state in gcards.ACK for job,p in rows.items() if job in self.last_session)
            if hasattr(self.owner,"session_ended"):
                self.owner.session_ended(ended.failed,paused,done,len(self.last_session))
            failed=next((p for p in rows.values() if p.job in self.last_session and p.state in s.ATTENTION),None)
            if failed:
                self.tree.selection_set(failed.job)
                self.tree.see(failed.job)
            if ended.failed:
                messagebox.showerror("Session stopped","Check history and Civitai before retrying. Reservations are retained.",parent=self.win)
        for job in self.rows.keys()-rows.keys():
            self.tree.delete(job)
        for index,(job,p) in enumerate(rows.items()):
            if self.rows.get(job)==p and self.rendered_session is self.session:
                continue
            if not self.tree.exists(job):
                self.tree.insert("","end",iid=job)
            self.tree.move(job,"",index)
            state="scheduled" if self.session and job in self.last_session and p.state=="approved" else p.state
            self.tree.item(job,values=(p.review,p.batch,p.wave,s.local_time(p.due),p.count,p.title,
                            p.kind if p.kind=="General" else f"{p.kind} / {p.version}",state,
                            f"{p.post_id} ↗" if batchdrop.positive(p.post_id) else ""),tags=(state,))
        monitor=getattr(self.owner,"gallery_monitor",None)
        self.check_times=monitor.check_times(self.db,self.number) if monitor else {}
        self.rows=rows
        self.rendered_session=self.session
        self.paused=paused
        self.pause.configure(text="Clear pause" if paused else "Pause all",
                             state="disabled" if paused and self.session else "normal")
        self.allowance.configure(text=f"Last check {s.local_time(at)}   /   {left} slots" if at else "Allowance not checked")
        ready=[p for p in rows.values() if p.state in READY]
        sent=sum(p.state in gcards.ACK for p in rows.values())
        verified=sum(p.state in gcards.VERIFIED for p in rows.values())
        by_user=sum(p.state==gcards.MANUAL for p in rows.values())
        manual=sum(p.state=="check gallery" for p in rows.values())
        held=sum(p.state in ("held","uncertain","reconcile","set aside") for p in rows.values())
        self.summary.configure(text=f"{len(ready)} ready or deferred    /    {sum(p.count for p in ready)} images    /    "
                               f"{sent} acknowledged    /    {held} need attention")
        self.progress.configure(maximum=max(1,len(rows)),value=sent)
        active=next((p for p in rows.values() if p.state in ("uploading","creating")),None)
        waiting=[p for p in ready if not self.session or p.job in self.last_session]
        blocked=next((p for p in rows.values() if p.state in ("uncertain","reconcile")),None)
        issue=blocked or next((p for p in rows.values() if p.state=="held"),None) or next(
            (p for p in rows.values() if p.state=="set aside"),None)
        if issue and not self.session and not self.pending and self.tree.selection()!=(issue.job,):
            self.problem.configure(text=f"Review {issue.review}, batch {issue.batch} ({issue.state})   /   "+s.recovery(self.db,issue.review,issue.batch))
            if not self.problem.winfo_manager():
                self.problem.pack(before=self.bottom,fill="x",pady=(0,6))
        else:
            self.problem.pack_forget()
        if blocked and not self.session:
            status=f"Publishing blocked. Select review {blocked.review}, batch {blocked.batch} alone to review the problem."
        elif paused:
            status="All queues paused after the current post. Clearing the pause requires a separate start."
        elif active:
            status=f"Review {active.review}, batch {active.batch}   /   {active.state}"
        elif waiting:
            p=waiting[0]
            floor=s.group_floor(self.db,p.review,p.wave,s.settings(self.db,p.review)["interval"]*60)
            when=max(p.due,p.retry,until,floor)
            seconds=max(0,int(when-time.time()))
            countdown=f"{seconds//3600}h {(seconds//60)%60:02}m" if seconds>=3600 else f"{seconds//60}m {seconds%60:02}s"
            timing=f"{s.local_time(when)} local ({countdown})" if seconds else "due now"
            status=(f"Running   /   Next: review {p.review}, batch {p.batch}   /   {timing}" if self.session else
                    "Stopped. Select approved batches, choose a release option and confirm to start.")
        elif self.session:
            status="Finishing session"
        elif not rows:
            status="No approvals yet. Approve batches in the review window to add them here."
        else:
            status="No pending releases."
            if held:
                status="Stopped. Check batches needing attention."
            elif manual:
                status=f"Check {manual} on Civitai. Daily checks continue. Do not repost."
            elif sent>verified:
                status=f"{sent-verified} awaiting verification. "
                status+=self.check_label(min(self.check_times.values())) if self.check_times else "Check the post before retrying."
            elif verified:
                status=(f"Verification complete. {by_user} confirmed manually." if by_user else "All posts verified.")
        if self.last_session and not self.session and not paused:
            done=sum(rows[j].state in gcards.ACK for j in self.last_session if j in rows)
            status=f"Session ended   /   {done} of {len(self.last_session)} acknowledged   /   "+status
        self.status.configure(text=status,fg=GOLD if paused or held else MINT if self.session else MUTED)
        reviews={row[0] for row in self.db.execute("SELECT DISTINCT review FROM releases")}
        if self.number is not None:
            reviews.add(self.number)  # Never broaden a user's filter automatically.
        groups=["All reviews",*(f"Review {n}" for n in sorted(reviews,reverse=True))]
        if tuple(groups)!=tuple(self.group["values"]):
            self.group.configure(values=groups)
        self.group.configure(state="disabled" if self.session or self.pending else "readonly")
        self.select.configure(state="normal" if ready and not self.session else "disabled")
        self.selected()

    def selected(self,*_):
        picked=[self.rows[j] for j in self.tree.selection() if j in self.rows]
        reviews=len({p.review for p in picked})
        images=sum(p.count for p in picked)
        self.total.configure(text=f"{reviews} review{'s' if reviews!=1 else ''}   /   {len(picked)} post{'s' if len(picked)!=1 else ''}   /   {images} image{'s' if images!=1 else ''} selected")
        valid=picked and all(p.state in READY for p in picked)
        for control in (self.review,self.later,self.now):
            control.configure(state="normal" if valid and not self.session and not self.paused else "disabled")
        p=picked[0] if len(picked)==1 else None
        self.open_link.configure(state="normal" if p and batchdrop.positive(p.post_id) else "disabled")
        self.isolate_target=None
        self.detail.configure(fg=GOLD if p and p.state in s.ATTENTION else MUTED)
        if p and p.state=="uncertain":
            progress=s.partial_upload(self.db,p.job)
            if progress:
                self.verify_target=None
                self.isolate_target=p
                self.verify.configure(text="Set aside",state="disabled" if self.session or self.pending else "normal")
                self.detail.configure(text=f"Review {p.review}, batch {p.batch}   /   "+s.recovery(self.db,p.review,p.batch))
                return
        can_verify=(p and batchdrop.positive(p.post_id) and p.state in (*gcards.PENDING,gcards.MANUAL))
        self.verify.configure(text="Resume checks" if p and p.state==gcards.MANUAL else "Mark as verified",
                              state="normal" if can_verify else "disabled")
        self.verify_target=p if can_verify else None
        if p and p.state in s.ATTENTION:
            self.detail.configure(text=f"Review {p.review}, batch {p.batch}   /   "+s.recovery(self.db,p.review,p.batch))
            return
        timing="  "+self.check_label(self.check_times[p.job]) if p and p.job in self.check_times else ""
        self.detail.configure(text=(f"{p.title}   /   {gcards.HELP.get(p.state,p.note or p.state)}{timing}" if p else
            "Ctrl or Shift selects multiple rows. Keep BatchDrop open and the computer awake during a session."))

    def toggle_verified(self):
        if self.isolate_target:
            p=self.isolate_target
            if self.session or self.pending or self.tree.selection()!=(p.job,):
                return
            try:
                s.set_aside(self.db,p.job,p.review,p.batch)
                self.tree.selection_remove(p.job)
                self.notify(f"Review {p.review}, batch {p.batch} set aside. Select ready to continue.")
            except ValueError as exc:
                self.notify(str(exc))
            except sqlite3.Error:
                messagebox.showerror("Cannot set aside","Check local storage. No release started.",parent=self.win)
            self.refresh()
            return
        p=self.verify_target
        if not p or self.tree.selection()!=(p.job,):
            return
        try:
            state=gcards.set_manual(self.db,p.job,p.post_id,p.state)
            self.notify("Verified locally. Automatic checks stopped." if state==gcards.MANUAL
                        else "Gallery checks resumed.")
        except ValueError as exc:
            self.notify(str(exc))
        except sqlite3.Error:
            messagebox.showerror("Verification failed","Could not save the local status.",parent=self.win)
        self.refresh()

    @staticmethod
    def check_label(due):
        if due<=time.time():
            return "Gallery check due."
        return f"Next check around {s.local_time(due)} local."

    def link_at(self,event):
        if self.tree.identify_region(event.x,event.y)!="cell":
            return None
        column=self.tree.identify_column(event.x)
        if column!="#"+str(len(self.tree["columns"])):
            return None
        p=self.rows.get(self.tree.identify_row(event.y))
        return p if p and batchdrop.positive(p.post_id) else None

    def link_cursor(self,event):
        self.tree.configure(cursor="hand2" if self.link_at(event) else "")

    def follow_link(self,event):
        p=self.link_at(event)
        if p:
            self.open_post(p)
            return "break"

    def suppress_repeat(self,event):
        if self.link_at(event):
            return "break"

    def open_post(self,p=None):
        if p is None:
            selected=self.tree.selection()
            p=self.rows.get(selected[0]) if len(selected)==1 else None
        if p and batchdrop.positive(p.post_id):
            if not webbrowser.open(f"{batchdrop.SITE}/posts/{p.post_id}"):
                self.notify("Could not open the default browser.")

    def select_ready(self):
        if self.pending or self.session:
            return
        jobs=[j for j,p in self.rows.items() if p.state in READY]
        self.tree.selection_set(jobs)
        if jobs:
            self.tree.see(jobs[0])

    def toggle_pause(self):
        try:
            with self.db:
                self.db.execute("UPDATE pacing SET paused=? WHERE id=1",(int(not self.paused),))
            self.cancel()
            self.refresh()
        except sqlite3.Error:
            messagebox.showerror("Queue control failed","Check the queue before continuing.",parent=self.win)

    def confirm(self,mode="queue"):
        picked=tuple(self.rows[j] for j in self.tree.selection())
        try:
            checked(self.db,self.number,picked)
        except ValueError as exc:
            self.notify(str(exc))
            return
        self.mode=mode
        self.pending=picked
        self.actions.pack_forget()
        self.notify()
        self.restore_key_mode()
        self.form.pack(fill="x")
        self.tree.configure(selectmode="none")
        first=s.local_time(min(p.due for p in picked))
        numbers=sorted({p.review for p in picked})
        source=("review " if len(numbers)==1 else "reviews ")+", ".join(map(str,numbers[:8]))
        if len(numbers)>8:
            source+=f" and {len(numbers)-8} more"
        cfg=s.settings(self.db,numbers[0])
        pacing=(f"Groups {cfg['interval']} min apart. Pause {cfg['pause']}s every {cfg['cycle']} posts."
                if len(numbers)==1 else "Each review keeps its pacing and missed-release rules.")
        timing=f"First release {first} local. Overdue posts may start immediately."
        self.publish.configure(text="Start public release")
        if mode=="later":
            hour,minute=map(int,s.defaults(self.db)["at"].split(":"))
            now=datetime.now()
            target=now.replace(hour=hour,minute=minute,second=0,microsecond=0)
            if target<=now:
                target+=timedelta(days=1)
            self.when.delete(0,"end")
            self.when.insert(0,target.strftime("%Y-%m-%d %H:%M"))
            self.timing.pack(before=self.saved_choice,fill="x",pady=(0,6))
            self.publish.configure(text="Start scheduled release")
            timing="Replace selected times only. Keep BatchDrop running and the computer awake."
        elif mode=="now":
            timing="Replace selected times and start as soon as limits allow."
            self.publish.configure(text="Confirm publish now")
        self.warning.configure(text=f"Publish {len(picked)} post{'s' if len(picked)!=1 else ''} ({sum(p.count for p in picked)} originals with metadata) "
            f"from {source} to Civitai. {timing} {pacing} Account limits apply.")
        (self.when if mode=="later" else self.saved_choice if self.use_saved.get() else self.secret).focus_set()

    def restore_key_mode(self):
        self.use_saved.set(api_settings.saved_choice(self.db))
        self.secret.configure(state="disabled" if self.use_saved.get() else "normal")

    def key_mode(self):
        try:
            api_settings.set_saved_choice(self.db,self.use_saved.get())
        except sqlite3.Error:
            self.notify("Could not save this preference. This choice applies to this session only.")
        self.secret.configure(state="normal")
        if self.use_saved.get():
            self.secret.delete(0,"end")
            self.secret.configure(state="disabled")
        else:
            self.secret.focus_set()

    def cancel(self):
        self.pending=()
        self.timing.pack_forget()
        self.mode="queue"
        self.secret.configure(state="normal")
        self.secret.delete(0,"end")
        if self.use_saved.get():
            self.secret.configure(state="disabled")
        self.form.pack_forget()
        self.actions.pack(fill="x")
        self.tree.configure(selectmode="extended")

    def start(self):
        release="now" if self.mode=="now" else None
        if self.mode=="later":
            try:
                release=s.parse_local(self.when.get().strip())
                if release<=time.time():
                    raise ValueError
            except (ValueError,OverflowError,OSError):
                self.notify("Enter a future, unambiguous local time in YYYY-MM-DD HH:MM format.")
                return
        try:
            key=api_settings.credential("read") if self.use_saved.get() else self.secret.get().strip()
        except api_settings.KeyUnavailable:
            self.use_saved.set(False)
            self.key_mode()
            self.notify("Saved key unavailable. Check Settings or enter a session key.")
            return
        if not api_settings.valid(key):
            self.notify("Enter a valid Civitai key for this session.")
            return
        try:
            if self.session or set(self.tree.selection())!={p.job for p in self.pending}:
                raise ValueError("Selection changed. Review the batches again.")
            allowed=checked(self.db,self.number,self.pending)
            path=self.db.execute("PRAGMA database_list").fetchone()[2]
            if not path:
                raise ValueError("Publishing requires a saved local database.")
            worker=Session(path,self.number,self.pending,key,release)
            worker.start()
            self.session=worker
            self.last_session=allowed
        except ValueError as exc:
            self.notify(str(exc))
        except (sqlite3.Error,RuntimeError):
            messagebox.showerror("Cannot start","Check local storage and queue status.",parent=self.win)
        finally:
            self.cancel()
        self.refresh()

    def close(self):
        if self.session and self.session.is_alive():
            self.win.lift()
            self.notify("Pause all and wait for the active session to finish before closing.")
            return False
        self.cancel()
        for timer in (self.timer,self.notice_timer):
            if timer:
                self.win.after_cancel(timer)
        self.win.destroy()
        self.owner.queue_window=None
        if not self.owner.changed():
            self.owner.reload(self.owner.current)
        return True
