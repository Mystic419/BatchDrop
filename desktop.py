"""BatchDrop desktop. One journal, one active review and one supervised queue."""
import os
from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import ttk, messagebox
import webbrowser
from PIL import Image, ImageDraw, ImageTk

import batchdrop
import api_settings
import model_setup
import discovery
import preparation
import discovery_monitor
import queue_ui
import review_ui
import scheduler as s
import gallery_checks as gcards
import tray
import startup
from review_ui import BG, CARD, GOLD, MINT, MUTED, WELL, INK, LINE, button, entry, label

PAGES=("Dashboard","Discovery","Review","Publishing","Settings")
SUPPORT_URL="https://ko-fi.com/mystic419"
VERSION="1.0.1"


def inventory(db):
    return {n:(folder,images,total,missing,locked) for n,folder,images,total,missing,locked in db.execute("""
        SELECT r.id,json_extract(r.data,'$.root'),
        coalesce(sum(json_array_length(g.value,'$.members')),0),count(g.value),
        sum(CASE WHEN g.value IS NOT NULL AND json_extract(g.value,'$.caption') IS NULL THEN 1 ELSE 0 END),
        count(json_extract(g.value,'$.queued'))
        FROM reviews r LEFT JOIN json_each(r.data,'$.groups') g
        GROUP BY r.id ORDER BY r.id DESC""")}


def theme(root):
    mark=Image.new("RGBA",(128,128))
    draw=ImageDraw.Draw(mark)
    draw.rounded_rectangle((0,0,127,127),radius=27,fill=BG)
    for y,color in ((53,"#38796f"),(35,"#4eb49e"),(17,MINT)):
        draw.polygon([(15,y+23),(64,y),(113,y+23),(64,y+46)],fill=color,outline=BG,width=4)
    root.mark=ImageTk.PhotoImage(mark,master=root)
    root.tray_image=mark
    root.iconphoto(True,root.mark)
    style=ttk.Style(root)
    style.theme_use("clam")
    style.configure("Treeview",background=CARD,foreground=INK,fieldbackground=CARD,
                    borderwidth=0,font=("Segoe UI",10),rowheight=32)
    style.map("Treeview",background=[("selected","#255856")],foreground=[("selected","white")])
    style.configure("Treeview.Heading",background=LINE,foreground=INK,font=("Segoe UI",9,"bold"),padding=6)
    style.map("Treeview.Heading",background=[("active","#42526a")])
    style.configure("Horizontal.TProgressbar",background=MINT,troughcolor=LINE,bordercolor=LINE,
                    lightcolor=MINT,darkcolor=MINT)
    style.configure("Vertical.TScrollbar",background=LINE,troughcolor=WELL,arrowcolor=INK)
    style.map("TCombobox",fieldbackground=[("readonly",WELL)],foreground=[("readonly",INK)],
              selectbackground=[("readonly",WELL)],selectforeground=[("readonly",INK)])
    style.configure("TCombobox",background=LINE,arrowcolor=INK,padding=4)


HOW_TO={
    "Dashboard": (
        "1. Check the latest scan and the counts for ready batches and issues.",
        "2. Double-click a saved review to inspect its batches. Use Discovery to scan a new folder.",
        "3. To catch older approvals, open Publishing, choose All reviews and click Select ready. Approval alone does not start a release.",
        "4. Check recent activity for receipts. A processing post can take time to appear. Check the gallery before trying again."
    ),
    "Discovery": (
        "1. Browse to your image folder. Choose whether to include subfolders and generate captions locally.",
        "2. For automatic scans, check Enable scheduled discovery and choose days and a local time. If your PC might be off or asleep, check Run missed scan when available. Click Save settings and stay signed in.",
        "3. Click Run discovery now for a manual scan. Monitor shows progress. Public model lookups use metadata. Discovery never approves or publishes images.",
        "4. BatchDrop looks for matching generation settings first. It can also group images with the same ComfyUI prompt and workflow saved within 30 seconds of the first image.",
        "5. Without generation details, BatchDrop can use filenames and save times. See Settings > Timestamp grouping. Open Review to check the suggested batches."
    ),
    "Review": (
        "1. Choose a review in the upper right. Scroll through the thumbnails and check batches marked Grouped by timestamp. Drag your cover to the first position. Hold the thumbnail near either edge to scroll while dragging.",
        "2. Fix groups before approving anything in this review. To join batches without model details, select the first and click Merge next. Repeat up to 20 images total. Only the first caption stays.",
        "3. To divide a batch, select the first thumbnail you want in the new batch, after the cover. Click Split here. That image and all later images move together. Use Undo split or Undo merge before further edits.",
        "4. Check Gallery. General Image Post is the default without model details. It sends no gallery ID. Original metadata stays in the upload.",
        "5. Check each title and description. Save text keeps a draft. Resolve warnings and check Release schedule. Approve & next queues the batch. Select and confirm it separately in Publishing."
    ),
    "Publishing": (
        "1. All reviews includes older approvals. Choose a single review to narrow the list. Select ready picks approved and deferred rows. Ctrl or Shift lets you adjust the selection.",
        "2. Use queue times keeps existing times. Schedule selected sets a new start. Publish now starts as limits allow. Both replace times for selected rows, oldest review first.",
        "3. Check the review numbers and totals. Use the saved key or uncheck it for a temporary key. Confirm only after checking the account. Original metadata is included.",
        "4. Keep BatchDrop open and the PC awake. Pause all stops after the current post. Clear the pause and confirm a new selection to resume. Check uncertain posts on Civitai before retrying."
    ),
    "Settings": (
        "1. Test your Civitai key before saving it in Windows Credential Manager. A temporary publishing key leaves it unchanged. Install the runtime and model for local captions.",
        "2. Timestamp grouping helps when generation details are missing. It uses the file's last modified time, including fractions of a second, even if File Explorer shows only hours and minutes.",
        "3. For example, render_001.png through render_003.png can form one batch if saved within 5 seconds of the first file. Up to 20 files in one folder can group. They need matching pixel dimensions and filenames that differ only by consecutive numbers.",
        "4. Choose 1 to 30 seconds (default 5). Shorten the window if separate runs get combined. Lengthen it if one run gets split. Off disables only timestamp grouping. Changes save immediately for new scans. Use Review to fix existing batches.",
        "5. Save defaults applies release times and pacing to new schedules. Choose whether X hides BatchDrop in the tray. Use Discovery settings to change scan times."
    )
}


class Desktop:
    def __init__(self,root,db,*,with_tray=False,start_in_tray=False):
        self.root,self.db=root,db
        if start_in_tray:
            root.withdraw()
        s.schema(db)
        discovery.schema(db)
        self.gallery_monitor=None if batchdrop.CAPTION_TEST else gcards.Monitor(db)
        theme(root)
        root.title("BatchDrop   /   Intelligent Image Publishing")
        root.configure(bg=BG)
        root.minsize(990,690)
        root.geometry(f"{min(root.winfo_screenwidth()-28,1400)}x{min(root.winfo_screenheight()-84,900)}")
        root.protocol("WM_DELETE_WINDOW",self.window_close)
        self.page=self.editor=self.queue=self.timer=self.flash_timer=None
        self.version=None
        self.tray=None
        self.hidden=False
        self.scan_event=None
        self.items=inventory(db)
        self.number=next((n for n,(_,_,total,_,locked) in self.items.items() if total>locked),
                         next(iter(self.items),None))
        top=tk.Frame(root,bg=WELL,padx=16,pady=10)
        top.pack(fill="x")
        label(top,"BatchDrop",17,MINT,True).pack(side="left",padx=(0,20))
        self.tabs={}
        for name in PAGES:
            tab=button(top,name,lambda page=name:self.go(page))
            tab.configure(padx=10,pady=7)
            tab.pack(side="left",padx=2)
            self.tabs[name]=tab
        help_link=button(top,"How To",self.how_to)
        help_link.configure(fg=MINT,cursor="hand2",padx=6,pady=7,underline=0)
        help_link.pack(side="left",padx=5)
        root.bind("<F1>",self.how_to)
        self.picker=ttk.Combobox(top,width=14,state="readonly",font=("Segoe UI",10))
        self.picker.pack(side="right")
        self.picker.bind("<<ComboboxSelected>>",self.pick)
        self.footer=tk.Frame(root,bg=WELL,padx=16,pady=5)
        self.footer.pack(side="bottom",fill="x")
        self.hide_button=button(self.footer,"Hide to tray",self.hide)
        self.hide_button.configure(pady=1,padx=8)
        self.indicator=label(self.footer,"",10,MUTED)
        self.indicator.pack(side="left")
        self.message=label(self.footer,"",10,GOLD,True)
        self.message.pack(side="right")
        self.frames={name:tk.Frame(root,bg=BG) for name in PAGES}
        self.dashboard()
        self.preferences()
        if batchdrop.CAPTION_TEST:
            root.title("BatchDrop   /   Portable caption test")
            self.tabs["Publishing"].configure(state="disabled")
            self.api_keys.frame.pack_forget()
        self.sync_picker()
        self.go("Dashboard")
        if with_tray:
            self.tray=tray.attach(root,root.tray_image,self.tray_action)
            if self.tray:
                self.hide_button.pack(side="right",padx=(10,0))
                root.bind("<Unmap>",self.minimized,add="+")
                root.bind("<Destroy>",self.cleanup_tray,add="+")
            else:
                self.flash("Tray unavailable. Minimize to the taskbar.")
        self.update_close_hint()
        self.poll()
        if start_in_tray:
            self.hide()
            if not self.hidden:
                root.deiconify()

    def startup_setting(self,save=False):
        requested=self.start_at_login.get() if save else None
        try:
            enabled=startup.registration(requested)
        except startup.StartupError as exc:
            if save:
                self.start_at_login.set(not requested)
            self.start_toggle.configure(state="disabled")
            self.flash(str(exc))
            return
        self.start_toggle.configure(state="normal")
        self.start_at_login.set(enabled)
        if save:
            if enabled!=requested:
                self.flash("Windows did not keep the startup setting.")
            else:
                self.flash("Start in tray at sign-in" if enabled else "Windows startup turned off",MINT)

    def window_close(self):
        if not self.close_to_tray.get():
            self.close()
        elif self.tray:
            self.hide()
        else:
            self.root.iconify()

    def update_close_hint(self):
        hint="X exits BatchDrop."
        if self.close_to_tray.get():
            hint=("Use Quit BatchDrop in the tray menu to exit." if self.tray
                  else "Tray unavailable. X minimizes to the taskbar.")
        self.close_hint.configure(text=hint)

    def save_timestamp_window(self, _):
        seconds=self.timestamp_box.current()
        if seconds<0:
            return
        try:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO desktop_preferences(name,value) VALUES('timestamp_seconds',?)",
                                (seconds,))
        except sqlite3.Error:
            self.timestamp_box.current(preparation.timestamp_window(self.db))
            self.flash("Could not save timestamp grouping. Previous setting kept.")
            return
        self.flash("Timestamp grouping saved for new scans",MINT)

    def save_close_behavior(self):
        enabled=self.close_to_tray.get()
        try:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO desktop_preferences(name,value) VALUES('close_to_tray',?)",
                                (int(enabled),))
        except sqlite3.Error:
            self.close_to_tray.set(not enabled)
            self.flash("Could not save the close setting. Previous setting kept.")
            return
        self.update_close_hint()
        self.flash("Close setting saved",MINT)

    def cleanup_tray(self,event=None):
        if self.tray and (event is None or event.widget==self.root):
            self.tray.close()
            self.tray=None

    def minimized(self,event):
        if event.widget==self.root and self.tray and self.root.state()=="iconic":
            self.hide()

    def hide(self):
        if not self.tray or self.hidden or self.root.grab_current():
            return
        if not self.update_tray(force=True):
            return
        self.hidden=True
        self.root.withdraw()

    def restore(self):
        self.hidden=False
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def tray_action(self,action):
        if action=="unavailable":
            self.cleanup_tray()
            self.update_close_hint()
            self.hide_button.pack_forget()
            self.restore()
            self.flash("Tray unavailable. Minimize to the taskbar.")
        elif action=="menu":
            if self.tray:
                self.tray.menu()
        elif action in ("pause","resume") and not batchdrop.CAPTION_TEST:
            resume=action=="resume"
            if resume and self.queue and self.queue.session:
                self.restore()
                self.flash("Wait for the current session to stop.")
                return
            try:
                with self.db:
                    self.db.execute("UPDATE pacing SET paused=? WHERE id=1",(int(not resume),))
                if self.queue:
                    self.queue.cancel()
                    self.queue.refresh()
                self.refresh()
                self.update_tray()
                if resume:
                    self.restore()
                    self.go("Publishing")
                    self.flash("Pause cleared. Review your selection before starting.")
            except sqlite3.Error:
                self.restore()
                messagebox.showerror("Queue control failed","Check the publishing queue.",parent=self.root)
        else:
            self.restore()
            if action=="quit":
                self.close()
            elif action=="publishing":
                self.go("Publishing")
            elif action=="discovery":
                self.go("Discovery")

    def update_tray(self,force=False):
        if not self.tray:
            return False
        q=self.queue
        running=bool(q and q.session)
        scan=self.latest_scan
        discovery_line="Discovery idle" if scan["run"] is None else "Discovery / "+scan["title"]
        if scan["active"] and scan["counts"]:
            discovery_line+=" "+scan["counts"].split("    /")[0]
        lines=[discovery_line]
        actions=[("open","Open BatchDrop"),("discovery","Discovery")]
        if not batchdrop.CAPTION_TEST:
            state="Paused" if self.paused else "Publishing" if running else "Stopped"
            if running:
                rows=[p for p in q.rows.values() if p.job in q.last_session]
                sent=sum(p.state in gcards.ACK for p in rows)
                lines.append(f"{state} / {sent} of {len(q.last_session)} acknowledged")
                due=next((max(p.due,p.retry,self.until) for p in rows if p.state in queue_ui.READY),None)
            else:
                lines.append(f"{state} / {self.ready_count} pending / {self.held_count} held")
                due=self.next_due
            if due is not None:
                lines.append(("Next release " if running and not self.paused else "Pending ")+s.local_time(due))
            lines.append(self.last_slots)
            actions.append(("publishing","Publishing"))
            if self.paused and not running:
                actions.append(("resume","Clear pause and review..."))
            elif not self.paused and (running or self.ready_count):
                actions.append(("pause","Pause all publishing"))
        actions.append(("quit","Quit BatchDrop"))
        return self.tray.update(lines,actions,force)

    def session_ended(self,failed,paused,done,total):
        if not self.hidden or not self.tray:
            return
        if failed:
            self.restore()
        elif not paused:
            self.tray.notify("BatchDrop / Publishing",f"{done} of {total} acknowledged. "+
                             ("Check the queue." if done!=total else "Session complete."),done!=total)

    def sync_picker(self):
        self.picker.configure(values=[f"Review {n}" for n in self.items],
                              state="readonly" if self.items else "disabled")
        self.picker.set(f"Review {self.number}" if self.number else "No reviews")

    def flash(self,text="",color=GOLD):
        if self.flash_timer:
            self.root.after_cancel(self.flash_timer)
        self.message.configure(text=text,fg=color)
        self.flash_timer=self.root.after(3000,self.flash) if text else None

    def pick(self,_):
        index=self.picker.current()
        if index>=0:
            self.go(self.page,list(self.items)[index])

    def go(self,page,number=None):
        self.flash()
        if page=="Publishing" and batchdrop.CAPTION_TEST:
            self.flash("Publishing is disabled in the portable caption test.")
            return
        if number and number not in self.items:
            self.refresh()
            if number not in self.items:
                self.flash("Review unavailable. Refresh discovery history.")
                return
        target=number or self.number
        switching=target!=self.number
        if self.editor and (switching or page!="Review") and not self.editor.discard():
            self.sync_picker()
            return
        if self.queue and (switching or page!="Publishing") and self.queue.pending:
            self.queue.cancel()
        if self.page=="Settings" and page!="Settings":
            self.api_keys.clear()
        if page=="Settings" and self.page!="Settings" and not batchdrop.CAPTION_TEST:
            self.api_keys.refresh(bool(self.queue and self.queue.session))
            self.startup_setting()
        if page=="Settings" and self.page!="Settings":
            self.models.refresh()
        if switching:
            self.number=target
        self.sync_picker()
        if page in ("Review","Publishing") and not self.number:
            page="Discovery"
            self.flash("Choose a source folder and run discovery to create your first review.")
        frame=self.frames[page]
        if page=="Discovery" and not frame.winfo_children():
            folder=self.items[self.number][0] if self.number else ""
            discovery.window(self.db,self.root,folder,panel=frame,open_review=lambda i:self.go("Review",i))
        elif page=="Review":
            if not self.editor:
                self.editor=review_ui.Window(frame,self.db,self.number,embedded=True)
            elif self.editor.number!=self.number:
                self.editor.notify()
                self.editor.number=self.number
                self.editor.undo_data=None
                self.editor.reload()
            elif not self.editor.changed():
                self.editor.reload(self.editor.current)
        elif page=="Publishing":
            if not self.queue:
                self.queue=queue_ui.QueueWindow(self,panel=frame)
            else:
                self.queue.refresh()
        elif page=="Dashboard":
            self.refresh()
        if self.page:
            self.frames[self.page].pack_forget()
        self.page=page
        if page=="Publishing":
            self.picker.pack_forget()
        elif not self.picker.winfo_manager():
            self.picker.pack(side="right")
        frame.pack(fill="both",expand=True)
        for name,tab in self.tabs.items():
            tab.configure(bg="#20413f" if name==page else WELL,fg=MINT if name==page else MUTED)

    def how_to(self,event=None):
        if self.page in HOW_TO:
            messagebox.showinfo("How To  /  "+self.page,"\n\n".join(HOW_TO[self.page]),parent=self.root)
        return "break"

    def about(self):
        dialog=getattr(self,"about_dialog",None)
        if dialog is not None and dialog.winfo_exists():
            dialog.lift()
            return
        dialog=self.about_dialog=tk.Toplevel(self.root)
        dialog.title("About BatchDrop")
        dialog.transient(self.root)
        dialog.configure(bg=BG,padx=24,pady=20)
        dialog.resizable(False,False)
        dialog.bind("<Escape>",lambda _:dialog.destroy())
        header=tk.Frame(dialog,bg=BG)
        header.pack(fill="x")
        tk.Label(header,image=self.root.mark,bg=BG).pack(side="left",padx=(0,14))
        text=tk.Frame(header,bg=BG)
        text.pack(side="left")
        label(text,"BatchDrop",24,MINT,True).pack(fill="x")
        label(text,"Intelligent Image Publishing",13,INK,True).pack(fill="x")
        edition="Caption test" if batchdrop.CAPTION_TEST else "Windows"
        label(text,f"{edition}   /   {VERSION}   /   Mystic419",10,MUTED).pack(fill="x",pady=(6,0))
        note=("Publishing is disabled in this test build." if batchdrop.CAPTION_TEST else
              "Publishing requires your approval and a separate start. Uploaded originals include embedded metadata.")
        label(dialog,"Captions run on your computer. Discovery may look up model information on Civitai. "+note,
              10,MUTED,wraplength=440).pack(fill="x",pady=(8,16))
        box=tk.Frame(dialog,bg=CARD,padx=16,pady=14)
        box.pack(fill="x")
        label(box,"Enjoying BatchDrop?",13,INK,True).pack(fill="x")
        label(box,"BatchDrop is free. If it saves you time, you can help support development on Ko-fi.",
              10,MUTED,wraplength=400).pack(fill="x",pady=(4,12))
        def support():
            try:
                if webbrowser.open(SUPPORT_URL):
                    return
            except (OSError,webbrowser.Error):
                pass
            self.flash("Could not open Ko-fi. Visit ko-fi.com/mystic419.")
        self.support_button=button(box,"Buy me a shot",support,True)
        self.support_button.pack(side="left")
        label(box,"ko-fi.com/mystic419",10,MUTED).pack(side="left",padx=12)
        button(dialog,"Close",dialog.destroy).pack(anchor="e",pady=(14,0))
        dialog.update_idletasks()
        x=self.root.winfo_rootx()+(self.root.winfo_width()-dialog.winfo_reqwidth())//2
        y=self.root.winfo_rooty()+(self.root.winfo_height()-dialog.winfo_reqheight())//2
        dialog.geometry(f"+{x}+{y}")

    def dashboard(self):
        f=self.frames["Dashboard"]
        f.configure(padx=22,pady=16)
        header=tk.Frame(f,bg=BG)
        header.pack(fill="x")
        label(header,"Dashboard",19,INK,True).pack(side="left")
        button(header,"About",self.about).pack(side="left",padx=14)
        button(header,"Open review",lambda:self.go("Review"),True).pack(side="right")
        button(header,"Discovery",lambda:self.go("Discovery")).pack(side="right",padx=8)
        self.setup_button=button(header,"Set up local captions",lambda:self.go("Settings"))
        metrics=tk.Frame(f,bg=BG)
        metrics.pack(fill="x",pady=(15,12))
        self.cards=[]
        for i,title in enumerate(("AWAITING REVIEW","APPROVED OR DEFERRED","NEEDS ATTENTION","LAST KNOWN SLOTS")):
            metrics.columnconfigure(i,weight=1,uniform="cards")
            box=tk.Frame(metrics,bg=CARD,padx=14,pady=9)
            box.grid(row=0,column=i,sticky="ew",padx=(0,9 if i<3 else 0))
            label(box,title,9,MUTED,True).pack(fill="x")
            value=label(box,"",20,MINT,True)
            value.pack(fill="x")
            self.cards.append(value)
        live=tk.Frame(f,bg=CARD,padx=14,pady=10)
        live.pack(fill="x")
        button(live,"Monitor",lambda:discovery_monitor.window(self.db,self.root)).pack(side="right",padx=(10,0))
        self.scan=label(live,"",11,INK,True,wraplength=780)
        self.scan.pack(fill="x")
        self.release=label(live,"",10,MUTED,wraplength=780)
        self.release.pack(fill="x",pady=(3,0))
        self.reviews=self.table(f,"Saved reviews",("Review","Folder","Images","Batches","No text","Locked"),
                                (80,330,85,85,75,75),1,4,self.open_row)
        self.reviews.bind("<<TreeviewSelect>>",self.choose_row)
        self.history=self.table(f,"Recent activity",("Local time","Review","Batch","Title","State","Post"),
                                (156,72,65,260,124,100),3,4,self.open_history)

    def table(self,parent,title,columns,widths,expand,rows,action):
        line=tk.Frame(parent,bg=BG)
        line.pack(fill="x",pady=(12,5))
        label(line,title,12,INK,True).pack(side="left")
        label(line,"Double-click to open a review" if expand==1 else "Double-click a post to open it on Civitai",
              9,MUTED).pack(side="right")
        box=tk.Frame(parent,bg=CARD)
        box.pack(fill="both",expand=True)
        tree=ttk.Treeview(box,columns=columns,show="headings",height=rows,selectmode="browse")
        for i,(key,width) in enumerate(zip(columns,widths)):
            tree.heading(key,text=key)
            tree.column(key,width=width,stretch=i==expand,anchor="w" if i==expand else "center")
        bar=ttk.Scrollbar(box,command=tree.yview)
        bar.pack(side="right",fill="y")
        tree.configure(yscrollcommand=bar.set)
        tree.pack(fill="both",expand=True)
        tree.bind("<Double-Button-1>",action)
        return tree

    def choose_row(self,_):
        selected=self.reviews.selection()
        if selected and int(selected[0])!=self.number and self.page=="Dashboard":
            self.go("Dashboard",int(selected[0]))

    def open_row(self,event):
        row=self.reviews.identify_row(event.y)
        if row:
            self.go("Review",int(row))

    def open_history(self,event):
        row=self.history.identify_row(event.y)
        if row:
            post=self.history.set(row,"Post")
            if post.isascii() and post.isdecimal():
                webbrowser.open(f"{batchdrop.SITE}/posts/{post}")

    def offer_model(self,needed):
        if needed:
            self.setup_button.pack(side="right")
        else:
            self.setup_button.pack_forget()

    def preferences(self):
        f=self.frames["Settings"]
        f.configure(padx=24,pady=6)
        self.api_keys=api_settings.KeyPanel(f,self.flash,self.db)
        self.models=model_setup.ModelPanel(f,self.offer_model)
        label(f,"Release defaults",15,INK,True).pack(fill="x")
        label(f,"Defaults for new schedules only. To release approved batches, open Publishing and choose Publish now or Schedule selected.",
              10,MUTED).pack(fill="x",pady=(2,8))
        box=tk.Frame(f,bg=CARD,padx=18,pady=6)
        box.pack(fill="x")
        self.fields={}
        for key,title,hint in (
                ("at","First release","24-hour local time"),
                ("target","Images per group","Whole batches stay together"),
                ("interval","Minutes between groups","Earliest time each group can start"),
                ("cycle","Posts per cycle","One upload at a time"),
                ("pause","Pause between cycles","Seconds"),
                ("missed","Missed releases","Reschedule, run when available, or hold")):
            row=tk.Frame(box,bg=CARD)
            row.pack(fill="x",pady=2)
            label(row,title,11,INK,True,width=26).pack(side="left")
            field=entry(row) if key!="missed" else ttk.Combobox(row,values=("reschedule","available","hold"),state="readonly")
            field.configure(width=16)
            field.pack(side="left",ipady=4)
            label(row,hint,10,MUTED).pack(side="left",padx=15)
            self.fields[key]=field
        self.reset_fields()
        controls=tk.Frame(f,bg=BG)
        controls.pack(fill="x",pady=5)
        button(controls,"Save defaults",self.save_fields,True).pack(side="left")
        button(controls,"Revert",self.reset_fields).pack(side="left",padx=8)
        button(controls,"Discovery settings",lambda:self.go("Discovery")).pack(side="right")
        self.db.execute("CREATE TABLE IF NOT EXISTS desktop_preferences(name TEXT PRIMARY KEY,value INTEGER NOT NULL)")
        label(controls,"Timestamp grouping",10,MUTED).pack(side="left",padx=(12,6))
        self.timestamp_box=ttk.Combobox(controls,width=12,state="readonly",
            values=["Off","1 second"]+[f"{i} seconds" for i in range(2,31)])
        self.timestamp_box.current(preparation.timestamp_window(self.db))
        self.timestamp_box.pack(side="left",ipady=3)
        self.timestamp_box.bind("<<ComboboxSelected>>",self.save_timestamp_window)
        row=self.db.execute("SELECT value FROM desktop_preferences WHERE name='close_to_tray'").fetchone()
        self.close_to_tray=tk.BooleanVar(master=f,value=bool(row and row[0]==1))
        behavior=tk.Frame(f,bg=CARD)
        behavior.pack(fill="x")
        self.close_toggle=tk.Checkbutton(behavior,text="Minimize to tray when I click X",
            variable=self.close_to_tray,command=self.save_close_behavior,font=("Segoe UI",10,"bold"),
            fg=INK,bg=CARD,selectcolor=WELL,activebackground=CARD,activeforeground=MINT,
            highlightthickness=0,pady=0)
        self.close_toggle.pack(side="left",padx=8)
        self.close_hint=label(behavior,"",10,MUTED)
        self.close_hint.pack(side="left",padx=8)
        if batchdrop.CAPTION_TEST:
            label(f,"Caption test only. Run Test offline caption.cmd after setup. Publishing is disabled.",10,MUTED).pack(fill="x")
        else:
            self.start_at_login=tk.BooleanVar(master=f,value=False)
            self.start_toggle=tk.Checkbutton(behavior,text="Start in tray with Windows",
                variable=self.start_at_login,command=lambda:self.startup_setting(save=True),
                font=("Segoe UI",10,"bold"),fg=INK,bg=CARD,selectcolor=WELL,
                activebackground=CARD,activeforeground=MINT,highlightthickness=0,pady=0)
            self.start_toggle.pack(side="right",padx=8)

    def reset_fields(self):
        for k,v in s.defaults(self.db).items():
            box=self.fields[k]
            if k=="missed":
                box.set(v)
            else:
                box.delete(0,"end")
                box.insert(0,v)

    def save_fields(self):
        cfg={k:v.get().strip() for k,v in self.fields.items()}
        for k in ("target","interval","cycle","pause"):
            if not cfg[k].isascii() or not cfg[k].isdigit() or len(cfg[k])>6:
                self.flash("Enter whole numbers for group and cycle settings.")
                return
            cfg[k]=int(cfg[k])
        try:
            s.save_defaults(self.db,cfg)
            self.flash("Release defaults saved",MINT)
        except ValueError as exc:
            self.flash(str(exc))

    def refresh(self):
        self.items=inventory(self.db)
        if self.number not in self.items:
            self.number=next(iter(self.items),None)
        self.sync_picker()
        for n,(folder,images,total,missing,locked) in self.items.items():
            if not self.reviews.exists(n):
                self.reviews.insert("","end",iid=n)
            self.reviews.item(n,values=(n,folder,images,total,missing,locked))
        if self.number and self.reviews.selection()!=(str(self.number),):
            self.reviews.selection_set(str(self.number))
            self.reviews.see(str(self.number))
        self.until,paused,left,checked=self.db.execute("SELECT until_at,paused,remaining,checked FROM pacing WHERE id=1").fetchone()
        rows=self.db.execute("SELECT review,batch,due,state,retry FROM releases JOIN jobs ON id=job ORDER BY due,review,position").fetchall()
        pending=[r for r in rows if r[3] in queue_ui.READY]
        held=sum(r[3] in ("held","uncertain","reconcile","set aside") for r in rows)
        waiting=sum(total-locked for _,_,total,_,locked in self.items.values())
        for i,value in enumerate((waiting,len(pending),held,left if checked else "—")):
            self.cards[i].configure(text=str(value),fg=GOLD if i==2 and held else MINT)
        recent=discovery_monitor.latest(self.db)
        self.latest_scan=recent
        event=(recent["run"],recent["active"])
        if self.hidden and self.tray:
            if (self.scan_event and event!=self.scan_event and not recent["active"]
                    and (recent["review"] or recent["counts"] or recent["warning"])):
                self.tray.notify("BatchDrop / Discovery",recent["title"]+". "+recent["counts"],recent["warning"])
            if held>self.held_count:
                self.tray.notify("BatchDrop / Publishing","Check the queue. Do not retry uncertain posts.",True)
        self.scan_event=event
        self.ready_count,self.held_count=len(pending),held
        self.next_due=max(pending[0][2],pending[0][4],self.until) if pending else None
        self.last_slots=f"Last check / {left} slots" if checked else "Allowance not checked"
        cfg=discovery.settings(self.db)
        schedule=f"Scheduled {cfg['at']} local" if cfg["enabled"] else "Manual"
        text=recent["counts"] or recent["detail"]
        self.scan.configure(text=f"Discovery   /   {schedule}   /   {recent['title']}   /   {text}")
        next_slot="No pending approvals"
        if pending:
            n,b,due,_,retry=pending[0]
            next_slot=f"First pending   /   Review {n}, batch {b}   /   {s.local_time(max(due,retry))} local"
        when=f"Allowance checked {s.local_time(checked)}" if checked else "No allowance check yet"
        self.release.configure(text=f"{next_slot}      ·      {when}")
        if self.editor:
            self.editor.sync_gallery()
        self.history.tag_configure("published",foreground=MINT)
        self.history.tag_configure(gcards.MANUAL,foreground=MINT)
        self.history.tag_configure("check gallery",foreground=GOLD)
        self.history.delete(*self.history.get_children())
        for job,stamp,number,batch,title,state,post in self.db.execute("""
            SELECT id,datetime(updated,'localtime'),review,batch,json_extract(plan,'$.title'),state,
                   json_extract(receipt,'$.id') FROM jobs LEFT JOIN releases ON job=id
            ORDER BY updated DESC LIMIT 100"""):
            self.history.insert("","end",iid=job,tags=(state,),values=(stamp,number or "—",batch or "—",title or "",state,post or "—"))
        self.paused=paused

    def poll(self):
        try:
            if self.gallery_monitor:
                self.gallery_monitor.poll(self.db)
            version=(self.db.total_changes,self.db.execute("PRAGMA data_version").fetchone()[0])
            if version!=self.version:
                self.refresh()
                self.version=version
            active=self.queue and self.queue.session
            status="Publishing paused" if self.paused else (
                "Publishing session running" if active else "Publisher stopped")
            self.indicator.configure(text=status,fg=GOLD if self.paused else MINT if active else MUTED)
            self.update_tray()
        except sqlite3.Error:
            self.indicator.configure(text="Waiting for local storage",fg=GOLD)
        self.timer=self.root.after(2000,self.poll)

    def close(self):
        if self.hidden:
            self.restore()
        if self.queue and self.queue.session:
            self.go("Publishing")
            self.flash("Pause the active session and wait for it to stop before closing.")
            return
        if self.editor and not self.editor.discard():
            return
        if self.queue:
            self.queue.cancel()
            for callback in (self.queue.timer,self.queue.notice_timer):
                if callback:
                    self.queue.win.after_cancel(callback)
        self.api_keys.clear()
        self.models.close()
        self.cleanup_tray()
        for callback in (self.timer,self.flash_timer):
            if callback:
                self.root.after_cancel(callback)
        self.root.destroy()


def main(*,start_in_tray=False):
    root=tk.Tk()
    db=None
    try:
        home=Path(os.environ.get("LOCALAPPDATA",Path.home()))/("BatchDropTest" if batchdrop.CAPTION_TEST else "BatchDrop")
        home.mkdir(exist_ok=True)
        db=batchdrop.journal(home/"pilot.sqlite3")
        def handle_error(*_):
            messagebox.showerror("BatchDrop","Could not complete the action. Check local storage and review status.",parent=root)
        root.report_callback_exception=handle_error
        Desktop(root,db,with_tray=True,start_in_tray=start_in_tray and not batchdrop.CAPTION_TEST)
        root.mainloop()
    except Exception:
        messagebox.showerror("BatchDrop","Startup failed. Check the local journal and Python installation.",parent=root)
    finally:
        if db is not None:
            db.close()


if __name__=="__main__":
    main()
