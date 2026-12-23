"""Local human validation with a separate, supervised publishing window."""
from pathlib import Path
from datetime import datetime, timedelta
import io
import sqlite3
import threading
from queue import SimpleQueue
import tkinter as tk
from tkinter import messagebox, ttk
from collections import Counter
from PIL import Image, ImageTk

import captions
import preparation
import scheduler as s
import gallery_checks as gcards

BG = "#10151d"
CARD = "#19222f"
WELL = "#0b1017"
LINE = "#324053"
INK = "#f1f5fb"
MUTED = "#a9bbce"
MINT = "#69dfc1"
GOLD = "#ffc479"


def label(parent, text, size=10, color=INK, bold=False, **kw):
    return tk.Label(parent,text=text,bg=parent["bg"],fg=color,anchor="w",justify="left",
                    font=("Segoe UI",size,"bold" if bold else "normal"),**kw)


def button(parent, text, command, primary=False):
    return tk.Button(parent,text=text,command=command,font=("Segoe UI",10,"bold"),cursor="hand2",
                     relief="flat",borderwidth=0,padx=12,pady=8,disabledforeground="#718194",
                     bg=MINT if primary else LINE,fg=WELL if primary else INK,
                     activebackground="#9eeeda",activeforeground=WELL)


def entry(parent):
    return tk.Entry(parent,background=WELL,foreground=INK,insertbackground=INK,relief="flat",
                    font=("Segoe UI",11),highlightbackground=LINE,highlightcolor=MINT,highlightthickness=1)


def archived_batches(data, states):
    """Derive the Review filter without modifying release history or review snapshots."""
    archived=set()
    root=Path(data["root"])
    try:
        if not root.is_dir():
            return archived
    except OSError:
        return archived
    for group in data["groups"]:
        i=group["id"]
        if not group["members"] or i not in states or states[i][0] not in gcards.VERIFIED:
            continue
        for member in group["members"]:
            try:
                Path(data["rows"][member-1]["path"]).lstat()
            except FileNotFoundError:
                continue
            except OSError:
                pass  # An access problem is not evidence of deletion.
            break
        else:
            archived.add(i)
    return archived


class Window:
    def __init__(self, root, db, number, *, single=False, embedded=False):
        self.root,self.db,self.number = root,db,number
        self.embedded=embedded
        self.current = None
        self.active = None
        self.eligible = False
        self.originals = {}
        self.photos = []
        self.frames = {}
        self.timer = None
        self.undo_data = None
        self.queue_window = None
        if not embedded:
            root.title(f"BatchDrop   /   Review {number}")
            root.geometry(f"{min(root.winfo_screenwidth()-36,1370)}x{min(root.winfo_screenheight()-85,860)}")
            root.minsize(970,620)
            root.protocol("WM_DELETE_WINDOW",self.close)
        root.configure(bg=BG)
        top=tk.Frame(root,bg=BG,padx=18,pady=6 if embedded else 12)
        top.pack(fill="x")
        if not embedded:
            label(top,"BatchDrop",17,MINT,True).pack(side="left")
            label(top,f"   /   Review {number}",13).pack(side="left")
        else:
            label(top,"Batch review",13,INK,True).pack(side="left")
        button(top,"Release schedule",self.schedule_popup).pack(side="right")
        if not single and not embedded:
            button(top,"Queue",self.show_queue,True).pack(side="right",padx=(0,8))
            button(top,"Discovery",self.show_discovery).pack(side="right")
        button(top,"Refresh",self.refresh).pack(side="right",padx=8)
        self.summary=label(top,"",10,MUTED)
        self.summary.pack(side="right",padx=12)
        footer=tk.Frame(root,bg=BG,padx=18,pady=9)
        footer.pack(side="bottom",fill="x")
        label(footer,"Local review only. Publishing requires a separate start.",10,MUTED).pack(side="left")
        self.undo_button=button(footer,"Undo delete",self.undo_delete)
        self.undo_button.configure(pady=1)
        self.status=label(footer,"",10,MINT,True)
        self.status.pack(side="right")
        body=tk.Frame(root,bg=BG)
        body.pack(expand=True,fill="both",padx=14)
        side=tk.Frame(body,bg=CARD,padx=10,pady=10)
        side.pack(side="left",fill="y")
        label(side,"BATCHES",10,MUTED,True).pack(fill="x",pady=(0,8))
        self.show_archived=tk.BooleanVar(master=root,value=False)
        self.archive_toggle=tk.Checkbutton(side,text="Show archived",variable=self.show_archived,
            command=self.toggle_archive,bg=CARD,fg=INK,activebackground=CARD,activeforeground=MINT,
            selectcolor=WELL,font=("Segoe UI",10),anchor="w")
        self.archive_toggle.pack(side="bottom",fill="x",pady=(6,0))
        style=ttk.Style(root)
        style.theme_use("clam")
        style.configure("Treeview",background=CARD,foreground=INK,fieldbackground=CARD,borderwidth=0,
                        font=("Segoe UI",10),rowheight=31)
        style.map("Treeview",background=[("selected","#255856")],foreground=[("selected","white")])
        style.configure("Treeview.Heading",background=LINE,foreground=INK,font=("Segoe UI",9,"bold"))
        self.tree=ttk.Treeview(side,columns=("batch","size","state"),show="headings",selectmode="browse")
        for k,t,w in (("batch","#",45),("size","Imgs",42),("state","Status",110)):
            self.tree.heading(k,text=t)
            self.tree.column(k,width=w,stretch=False,anchor="center")
        scroll=ttk.Scrollbar(side,command=self.tree.yview)
        scroll.pack(side="right",fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.merge_button=button(side,"Merge next",self.merge_next)
        self.split_button=button(side,"Split here",self.split_here)
        self.drag_timer=None
        self.reveal_timer=None
        self.tree.pack(fill="both",expand=True)
        self.tree.tag_configure("published",foreground=MINT)
        self.tree.tag_configure(gcards.MANUAL,foreground=MINT)
        self.tree.tag_configure("check gallery",foreground=GOLD)
        self.tree.bind("<<TreeviewSelect>>",self.choose)
        right=tk.Frame(body,bg=CARD,width=350)
        right.pack(side="right",fill="y")
        right.pack_propagate(False)
        actions=tk.Frame(right,bg=CARD,padx=16,pady=14)
        actions.pack(side="bottom",fill="x")
        self.approve_button=button(actions,"Approve & next",self.approve,True)
        self.approve_button.pack(fill="x",pady=(0,8))
        self.save_button=button(actions,"Save text",self.save)
        self.save_button.pack(side="left")
        self.next_button=button(actions,"Next batch",self.next)
        self.next_button.pack(side="right")
        self.revert=button(actions,"Revert",self.revert_text)
        self.revert.configure(padx=5)
        info=tk.Frame(right,bg=CARD,padx=16,pady=12)
        info.pack(fill="both",expand=True)
        self.heading=label(info,"",16,INK,True)
        self.heading.pack(fill="x")
        line=tk.Frame(info,bg=CARD)
        line.pack(fill="x",pady=(4,0))
        label(line,"Gallery",10,INK,True).pack(side="left",padx=(0,8))
        self.gallery=ttk.Combobox(line,state="readonly",font=("Segoe UI",10))
        self.gallery.pack(side="left",expand=True,fill="x")
        self.gallery.bind("<<ComboboxSelected>>",self.select_gallery)
        self.model=label(info,"",10,MINT,True,wraplength=312)
        self.model.pack(fill="x",pady=6)
        self.release=label(info,"",10,MUTED,wraplength=312)
        self.release.pack(fill="x")
        title_line=tk.Frame(info,bg=CARD)
        title_line.pack(fill="x",pady=(5,3))
        label(title_line,"Title",10,INK,True).pack(side="left")
        self.ideas_busy=False
        self.ideas_button=button(title_line,"Title ideas",self.suggest_titles)
        self.ideas_button.configure(padx=7,pady=0,font=("Segoe UI",9,"bold"))
        self.ideas_button.pack(side="right")
        self.title=entry(info)
        self.title_value=tk.StringVar()
        self.title.configure(textvariable=self.title_value)
        self.title.pack(fill="x",ipady=6)
        label(info,"Description",10,INK,True).pack(fill="x",pady=(7,3))
        self.detail=tk.Text(info,height=4,wrap="word",bg=WELL,fg=INK,insertbackground=INK,
                            font=("Segoe UI",11),padx=8,pady=6,relief="flat",highlightthickness=1,
                            highlightbackground=LINE,highlightcolor=MINT)
        self.detail.pack(fill="x")
        self.alert=label(info,"",10,GOLD,wraplength=310)
        self.alert.pack(fill="x",pady=5)
        info.bind("<Configure>",lambda e:self.detail.configure(height=3 if e.height<435 else 4))
        self.title_value.trace_add("write",self.check_text)
        self.detail.bind("<<Modified>>",self.modified)
        middle=tk.Frame(body,bg=WELL)
        middle.pack(fill="both",expand=True,padx=10)
        self.caption=label(middle,"",10,MUTED)
        self.caption.pack(side="bottom",fill="x",padx=10,pady=(0,8))
        self.rail=tk.Canvas(middle,bg=WELL,highlightthickness=0,width=1,height=1)
        self.rail.pack(side="bottom",fill="x",pady=4)
        self.scroller=ttk.Scrollbar(middle,orient="horizontal",command=self.rail.xview)
        self.rail.configure(xscrollcommand=self.scroller.set)
        self.strip=tk.Frame(self.rail,bg=WELL)
        self.strip_id=self.rail.create_window(0,0,window=self.strip,anchor="nw")
        self.rail.bind("<Configure>",self.fit_strip)
        self.rail.bind("<Destroy>",self.cancel_strip_callbacks)
        self.strip.bind("<Configure>",self.fit_strip)
        self.canvas=tk.Canvas(middle,bg=WELL,highlightthickness=0,width=200,height=200)
        self.canvas.pack(fill="both",expand=True)
        self.canvas.bind("<Configure>",lambda _:self.draw())
        self.reload()

    def suggest_titles(self):
        batch=self.current
        review=self.number
        if self.ideas_busy or batch is None or batch in self.states:
            return
        values=self.values()
        try:
            captions.clean({"description":values["description"]},("description",))
        except ValueError:
            self.notify("Enter a one-line description for title ideas.",GOLD)
            return
        existing=[g["caption"]["title"] for g in self.data["groups"] if "caption" in g]
        existing.append(values["title"])
        results=SimpleQueue()
        def generate():
            try:
                results.put(captions.title_ideas(values["description"],existing))
            except Exception:
                results.put(None)
        self.ideas_busy=True
        self.ideas_button.configure(text="Writing…",state="disabled")
        threading.Thread(target=generate,daemon=True).start()
        def poll():
            if results.empty():
                self.root.after(150,poll)
                return
            choices=results.get()
            self.ideas_busy=False
            locked=self.current is None or self.current in self.states
            self.ideas_button.configure(text="Title ideas",state="disabled" if locked else "normal")
            if (locked or self.number!=review or self.current!=batch or self.values()!=values
                    or (self.embedded and not self.root.winfo_ismapped())):
                return
            if choices is None:
                self.notify("Local title model unavailable. Check GPU memory.",GOLD)
            elif not choices:
                self.notify("No distinct alternatives. Try again.",GOLD)
            else:
                self.title_menu(choices)
        self.root.after(150,poll)

    def title_menu(self,choices):
        menu=tk.Menu(self.root,tearoff=False,bg=CARD,fg=INK,activebackground=MINT,
                     activeforeground=WELL,font=("Segoe UI",11))
        for title in choices:
            menu.add_command(label=title,command=lambda t=title:self.title_value.set(t))
        menu.add_separator()
        menu.add_command(label="Keep current title",command=lambda:None)
        menu.bind("<Unmap>",lambda _:self.root.after_idle(menu.destroy))
        menu.tk_popup(self.title.winfo_rootx(),self.title.winfo_rooty()+self.title.winfo_height())

    def changed(self):
        return self.current is not None and self.values()!=self.initial

    def values(self):
        return dict(title=self.title.get(),description=self.detail.get("1.0","end-1c"))

    def modified(self,_):
        if self.detail.edit_modified():
            self.detail.edit_modified(False)
            self.check_text()

    def check_text(self,*_):
        if self.eligible:
            try:
                captions.clean(self.values())
            except ValueError:
                self.approve_button.configure(state="disabled")
                self.alert.configure(text="Enter a title and a one-line description before approval.",fg=GOLD)
            else:
                self.approve_button.configure(state="normal")
                self.alert.configure(text=self.guidance,fg=self.guidance_color)

    def notify(self, text="", color=MINT):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer=None
        self.status.configure(text=text,fg=color)
        if text:
            self.timer=self.root.after(3000,self.notify)

    def failure(self, title, exc):
        if isinstance(exc,ValueError):
            self.notify(str(exc),GOLD)
        else:
            messagebox.showerror(title,str(exc),parent=self.root)

    def revert_text(self):
        self.display(self.current)

    def discard(self):
        if not self.changed():
            return True
        self.revert.pack(side="left",padx=6)
        self.notify("Save or revert your text edits first.",GOLD)
        return False

    def close(self):
        if self.queue_window and not self.queue_window.close():
            return
        if self.discard():
            self.notify()
            self.root.destroy()

    def show_discovery(self):
        import discovery
        discovery.schema(self.db)
        discovery.window(self.db,self.root,self.data["root"])

    def show_queue(self):
        if self.queue_window:
            self.queue_window.win.lift()
        elif self.discard():
            from queue_ui import QueueWindow
            self.queue_window=QueueWindow(self)

    def refresh(self):
        if self.discard():
            self.reload(self.current)

    def toggle_archive(self):
        if not self.discard():
            self.show_archived.set(not self.show_archived.get())
            return
        self.reload(self.current)

    def sync_gallery(self):
        # Update only locked rows. Never reload over a caption being edited.
        for i,row in s.states(self.db,self.number).items():
            if row[0] not in gcards.ACK or i not in self.states or row==self.states[i]:
                continue
            if (row[0] in gcards.VERIFIED)!=(self.states[i][0] in gcards.VERIFIED) and not self.changed():
                self.reload(self.current)
                return
            self.states[i]=row
            if not self.tree.exists(str(i)):
                continue
            self.tree.set(str(i),"state",row[0])
            self.tree.item(str(i),tags=(row[0],))
            if self.current==i:
                self.guidance=gcards.HELP[row[0]]
                self.guidance_color=MINT if row[0] in gcards.VERIFIED else GOLD
                self.alert.configure(text=self.guidance,fg=self.guidance_color)

    def reload(self, select=None):
        self.data=preparation.load(self.db,self.number)
        self.cfg=s.settings(self.db,self.number)
        if not self.db.execute("SELECT 1 FROM schedules WHERE review=?",(self.number,)).fetchone():
            s.configure(self.db,self.number,self.cfg)
        self.slots=s.schedule(self.data["groups"],self.cfg)
        self.states=s.states(self.db,self.number)
        self.entries={g["id"]:(g,target,flags) for g,target,flags in preparation.assess(self.db,self.data)}
        self.archived=archived_batches(self.data,self.states)
        self.archive_toggle.configure(text=f"Show archived ({len(self.archived)})")
        self.visible=[i for i in self.entries if self.show_archived.get() or i not in self.archived]
        self.tree.delete(*self.tree.get_children())
        for i in self.visible:
            g,target,flags=self.entries[i]
            state=self.states[i][0] if i in self.states else (
                "Check" if flags or g.get("caption",{}).get("stale") else "Review" if "caption" in g else "No text")
            self.tree.insert("","end",iid=str(i),tags=(state,),values=(i,len(g["members"]),
                             "Archived" if i in self.archived else state))
        total=sum(len(self.entries[i][0]["members"]) for i in self.visible)
        batches=len(self.visible)
        self.summary.configure(text=f"{total} image{'s' if total!=1 else ''}   /   "
                                    f"{batches} batch{'es' if batches!=1 else ''}   /   {sum(i in self.states for i in self.visible)} locked")
        self.current=None
        self.merge_button.pack_forget()
        self.split_button.pack_forget()
        if self.undo_data and self.data!=self.undo_data[1]:
            self.undo_data=None
        if self.undo_data:
            before,after,_,member=self.undo_data
            action="split" if len(before["groups"])<len(after["groups"]) else "merge"
            self.undo_button.configure(text="Undo "+action if member is None else "Undo delete")
            self.undo_button.pack(side="left",padx=10)
        else:
            self.undo_button.pack_forget()
        if self.visible:
            self.next_button.configure(state="normal")
            self.display(select if select in self.visible else self.visible[0])
        else:
            self.eligible=False
            self.active=None
            self.clear_strip()
            self.draw()
            self.revert.pack_forget()
            self.heading.configure(text="All batches archived" if self.archived else "No active batches")
            self.gallery.set("")
            self.gallery.configure(state="disabled",values=())
            for field in (self.model,self.release,self.alert,self.caption):
                field.configure(text="")
            self.title.configure(state="normal")
            self.detail.configure(state="normal")
            self.title_value.set("")
            self.detail.delete("1.0","end")
            for control in (self.title,self.detail,self.save_button,self.approve_button,self.next_button,self.ideas_button):
                control.configure(state="disabled")

    def fit_strip(self,event=None):
        width=self.strip.winfo_reqwidth()
        height=self.strip.winfo_reqheight()
        visible=self.rail.winfo_width()
        self.rail.configure(height=height,scrollregion=(0,0,max(width,visible),height))
        self.rail.coords(self.strip_id,max(0,(visible-width)//2),0)
        if width>visible and visible>1:
            if not self.scroller.winfo_manager():
                self.scroller.pack(side="bottom",fill="x",before=self.rail)
        else:
            self.scroller.pack_forget()
            self.rail.xview_moveto(0)

    def cancel_strip_callbacks(self,event=None):
        self.stop_drag_scroll()
        if self.reveal_timer is not None:
            self.rail.after_cancel(self.reveal_timer)
            self.reveal_timer=None

    def reveal_selected(self):
        self.reveal_timer=None
        cell=self.frames.get(self.active)
        if not cell or not self.scroller.winfo_manager():
            return
        width=self.strip.winfo_reqwidth()
        left=cell.master.winfo_x()
        right=left+cell.master.winfo_width()
        start,end=self.rail.xview()
        if left<start*width:
            self.rail.xview_moveto(left/width)
        elif right>end*width:
            self.rail.xview_moveto((right-self.rail.winfo_width())/width)

    def clear_strip(self):
        self.cancel_strip_callbacks()
        self.rail.xview_moveto(0)
        self.scroller.pack_forget()
        self.originals.clear()
        self.photos.clear()
        self.frames.clear()
        for child in self.strip.winfo_children():
            child.destroy()

    def choose(self,_):
        selection=self.tree.selection()
        if not selection or int(selection[0])==self.current:
            return
        if not self.discard():
            self.tree.selection_set(str(self.current))
            return
        self.display(int(selection[0]))

    def split_here(self):
        self.edit_groups("split",[self.active])

    def merge_next(self):
        other=self.visible[self.visible.index(self.current)+1]
        self.edit_groups("merge",[other,self.current])

    def edit_groups(self,action,numbers):
        batch=self.current
        edits=self.values() if self.changed() else None
        try:
            result=preparation.load(self.db,self.number,action,numbers,shown=self.data)
            self.undo_data=(self.data,result,batch,None)
            self.reload(batch)
            if edits:
                self.set_text(edits)
            self.notify("Split saved. Caption the new batch." if action=="split" else
                        "Merged. Check the retained caption.")
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.failure("Cannot change batches",exc)

    def show_gallery(self,g,locked):
        options=preparation.galleries(self.data,g)
        self.gallery_keys=[None,*options]
        labels=["Generating checkpoint"]
        for item in options.values():
            labels.append(f"LoRA / {item['name']} / {item['label']} (v{item['version']})")
        if preparation.no_resource(self.data,g):
            self.gallery_keys,labels=[],[]
        self.gallery_keys.append(preparation.GENERAL)
        labels.append("General Image Post")
        key=preparation.GENERAL if preparation.general_choice(self.data,g) else g.get("gallery")
        self.gallery.configure(values=labels,state="disabled" if locked else "readonly")
        if self.entries[g["id"]][1] is None:
            self.gallery.set("Choose a destination")
        elif key in self.gallery_keys:
            self.gallery.current(self.gallery_keys.index(key))
        else:
            self.gallery.set("Choose a destination")

    def select_gallery(self,_):
        index=self.gallery.current()
        if index<0 or self.current is None:
            return
        group=self.entries[self.current][0]
        key=self.gallery_keys[index]
        if key==group.get("gallery"):
            return
        edits=self.values() if self.changed() else None
        selected=self.active
        try:
            preparation.load(self.db,self.number,"gallery",[self.current,key],shown=self.data)
            self.reload(self.current)
            if edits:
                self.set_text(edits)
            if selected in self.frames:
                self.preview(selected)
            self.notify("Destination saved for this batch")
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.show_gallery(group,self.current in self.states)
            self.failure("Cannot save gallery",exc)

    def display(self,i):
        self.eligible=False
        self.current=i
        self.revert.pack_forget()
        self.tree.selection_set(str(i))
        self.tree.see(str(i))
        g,target,flags=self.entries[i]
        locked=i in self.states
        self.show_gallery(g,locked)
        self.merge_button.pack_forget()
        following=self.visible.index(i)+1
        if not self.states and preparation.no_resource(self.data,g) and following<len(self.visible):
            other=self.entries[self.visible[following]][0]
            if (preparation.no_resource(self.data,other)
                    and len(g["members"])+len(other["members"])<=preparation.MAX_POST_IMAGES):
                self.merge_button.configure(text=f"Merge next (#{other['id']})")
                self.merge_button.pack(side="bottom",fill="x",before=self.tree)
        count=len(g["members"])
        self.heading.configure(text=f"Batch {i}   /   Archived" if i in self.archived else
                               f"Batch {i}   /   {count} image{'s' if count!=1 else ''}")
        match=next((v for v in self.data["targets"].values() if (v["model"],v["version"])==target),None)
        if match:
            summary=f"{match['name']}  /  {match['label']}\nModel {target[0]}   Version {target[1]}"
        elif target==preparation.GENERAL:
            summary=("No model metadata detected. This batch will be published as a general image post."
                     if preparation.no_resource(self.data,g) else
                     "No gallery selected. Civitai may still recognize embedded resources.")
        else:
            summary="Unresolved model. Check attribution or choose General Image Post."
        self.model.configure(text=summary,fg=MINT if target else GOLD)
        _,wave,due=self.slots[i]
        if locked:
            due=self.states[i][1]
        self.release.configure(text=f"Group {wave}    {s.local_time(due)} local")
        text=g.get("caption",{})
        for box in (self.title,self.detail):
            box.configure(state="normal")
        self.set_text(text)
        self.initial=self.values()
        for box in (self.title,self.detail):
            box.configure(state="disabled" if locked else "normal")
        self.save_button.configure(state="disabled" if locked else "normal")
        self.ideas_button.configure(state="disabled" if locked or self.ideas_busy else "normal")
        issues=list(flags) if not locked else [gcards.HELP.get(self.states[i][0],self.states[i][0]),self.states[i][3]]
        if locked and self.states[i][0] in s.ATTENTION:
            issues=[s.recovery(self.db,self.number,i)]
        if not locked and g.get("grouping")=="timestamp":
            issues.append("Grouped by timestamp. Check every image before approval.")
        if not locked and target!=preparation.GENERAL and len(self.gallery_keys)==2 and any(
                preparation.lora_keys(self.data["rows"][m-1]) or self.data["rows"][m-1]["hints"].get("lora_name")
                for m in g["members"]):
            issues.append("No shared LoRA verified.")
        if text.get("stale"):
            issues.append("Cover or group changed. Check both fields.")
        issues.extend(text.get("notes",[]))
        self.clear_strip()
        for index,member in enumerate(g["members"]):
            row=self.data["rows"][member-1]
            photo=None
            try:
                raw=captions.pixels(self.data["root"],row)
                im=Image.open(io.BytesIO(raw))
                im.load()
            except Exception:
                if i not in self.archived:
                    issues.append(f"Image #{member} missing or changed")
            else:
                self.originals[member]=im
                thumb=im.copy()
                thumb.thumbnail((50,60))
                photo=ImageTk.PhotoImage(thumb)
                self.photos.append(photo)
            cell=tk.Frame(self.strip,bg=WELL)
            cell.pack(side="left",padx=2)
            label(cell,"COVER" if not index else str(index+1),8,MINT if not index else MUTED,True).pack()
            border=tk.Frame(cell,bg=LINE,width=56,height=66)
            border.pack()
            self.frames[member]=border
            tile=tk.Label(border,image=photo,text="Missing",bg=WELL,fg=GOLD,cursor="hand2",bd=0)
            tile.place(x=3,y=3,width=50,height=60)
            tile.bind("<ButtonPress-1>",lambda e,m=member:self.preview(m))
            remove=button(cell,"Delete",lambda m=member:self.change(m))
            remove.configure(padx=1,pady=1,font=("Segoe UI",9),state="disabled" if locked else "normal")
            remove.pack(fill="x",pady=(3,0))
            if not locked:
                tile.bind("<B1-Motion>",self.drag)
                tile.bind("<ButtonRelease-1>",lambda e,m=member:self.drop(e,m))
        if i in self.archived:
            issues.append("Originals removed locally. Open the post in Publishing.")
        self.preview(g["members"][0])
        self.guidance="  •  ".join(filter(None,issues)) or "Check the image, text and destination before approving."
        self.guidance_color=MINT if locked and self.states[i][0] in gcards.VERIFIED else GOLD if any(issues) else MUTED
        self.alert.configure(text=self.guidance,fg=self.guidance_color)
        removable=locked and self.states[i][0] in ("approved","deferred","held")
        eligible=not locked and not flags and target and len(self.originals)==len(g["members"])
        self.approve_button.configure(text="Remove approval" if removable else "Locked" if locked else "Approve & next",
                                      state="normal" if removable or eligible else "disabled")
        self.eligible=bool(eligible)
        self.check_text()
        self.notify()

    def highlight(self, target=None):
        for member,frame in self.frames.items():
            frame.configure(bg=MINT if member==self.active else GOLD if member==target else LINE)

    def preview(self,i):
        self.active=i
        self.highlight()
        self.cancel_strip_callbacks()
        if i!=self.entries[self.current][0]["members"][0]:
            self.reveal_timer=self.rail.after_idle(self.reveal_selected)
        name=self.data["rows"][i-1]["file"]
        group=self.entries[self.current][0]
        cover=i==group["members"][0]
        kind="Cover" if cover else "Preview"
        self.split_button.pack_forget()
        if not self.states and len(group["members"])>1:
            self.split_button.configure(state="disabled" if cover else "normal")
            self.split_button.pack(side="bottom",fill="x",before=self.tree)
        method=group.get("grouping")
        if method in ("timestamp","ComfyUI"):
            kind+=f"   /   Grouped by {method}"
        hint="" if self.current in self.states else "   /   Drag to reorder"
        self.caption.configure(text=f"{kind}   /   {Path(name).name[:32]}{hint}")
        self.draw()

    def hit(self,event):
        if not 0 <= event.x_root-self.rail.winfo_rootx() < self.rail.winfo_width():
            return None
        for member,frame in self.frames.items():
            cell=frame.master
            if (0<=event.x_root-cell.winfo_rootx()<cell.winfo_width() and
                    0<=event.y_root-cell.winfo_rooty()<cell.winfo_height()):
                return member

    def stop_drag_scroll(self):
        if self.drag_timer is not None:
            self.rail.after_cancel(self.drag_timer)
            self.drag_timer=None

    def drag(self,event):
        self.stop_drag_scroll()
        self.highlight(self.hit(event))
        x=event.x_root-self.rail.winfo_rootx()
        y=event.y_root-self.rail.winfo_rooty()
        if not self.scroller.winfo_manager() or not 0<=y<self.rail.winfo_height():
            return
        direction=-1 if x<24 else 1 if x>=self.rail.winfo_width()-24 else 0
        if direction:
            self.drag_timer=self.rail.after(60,self.scroll_drag,event,direction)

    def scroll_drag(self,event,direction):
        self.drag_timer=None
        start,end=self.rail.xview()
        if (direction<0 and start>0) or (direction>0 and end<1):
            self.rail.xview_scroll(direction,"units")
            self.drag_timer=self.rail.after(60,self.scroll_drag,event,direction)
        self.highlight(self.hit(event))

    def drop(self,event,member):
        self.stop_drag_scroll()
        target=self.hit(event)
        self.highlight()
        if target is not None and target!=member:
            self.change(member,target)

    def change(self,member,target=None):
        batch=self.current
        members=self.entries[batch][0]["members"]
        if len(members)==1 and not self.discard():
            return
        edits=self.values() if self.changed() else None
        selected=self.active
        ids=list(self.visible)
        index=ids.index(batch)
        try:
            result=s.thumbnail(self.db,self.number,self.data,batch,member,target)
            self.undo_data=(self.data,result,batch,member) if target is None else None
            if len(members)==1:
                ids.remove(batch)
                batch=ids[min(index,len(ids)-1)] if ids else None
            self.reload(batch)
            if edits:
                self.set_text(edits)
            if selected in self.frames:
                self.preview(selected)
            self.notify("Batch removed. Original kept." if len(members)==1 and target is None else
                        "Removed from review. Original kept." if target is None else "Upload order saved")
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.failure("Cannot edit batch",exc)

    def undo_delete(self):
        if not self.undo_data:
            return
        before,after,batch,member=self.undo_data
        if self.current!=batch and not self.discard():
            return
        edits=self.values() if self.changed() else None
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if s.snapshot(self.db,self.number)!=after:
                    raise ValueError("Review changed. Refresh before editing.")
                s.update(self.db,self.number,before)
            self.reload(batch)
            if edits:
                self.set_text(edits)
            if member in self.frames:
                self.preview(member)
            self.notify("Batches restored" if member is None else "Image restored")
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.failure("Cannot restore image",exc)

    def set_text(self,text):
        self.title_value.set(text.get("title",""))
        self.detail.delete("1.0","end")
        self.detail.insert("1.0",text.get("description",""))
        self.check_text()

    def draw(self):
        self.canvas.delete("all")
        w,h=self.canvas.winfo_width(),self.canvas.winfo_height()
        if self.active not in self.originals:
            self.canvas.create_text(w//2,h//2,text="Preview unavailable",fill=MUTED)
            return
        if w<10 or h<10:
            return
        im=self.originals[self.active].copy()
        im.thumbnail((w-4,h-4),Image.Resampling.LANCZOS)
        self.photo=ImageTk.PhotoImage(im)
        self.canvas.create_image(w//2,h//2,image=self.photo)

    def following(self):
        ids=list(self.visible)
        return ids[min(ids.index(self.current)+1,len(ids)-1)]

    def next(self):
        if self.discard():
            self.display(self.following())

    def save(self):
        try:
            selected=self.active
            captions.save(self.db,self.number,self.entries[self.current][0],self.values(),"manual")
            self.reload(self.current)
            if selected in self.frames:
                self.preview(selected)
            self.notify("Text saved")
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.failure("Cannot save",exc)

    def approve(self):
        try:
            i=self.current
            if i in self.states:
                s.unapprove(self.db,self.number,i)
                self.reload(i)
                self.notify(f"Batch {i} removed from queue")
            else:
                s.approve(self.db,self.number,self.data,i,self.values(),self.cfg)
                self.reload(self.following())
                self.notify(f"Batch {i} approved locally")
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.failure("Cannot change approval",exc)

    def schedule_popup(self):
        if not self.discard():
            return
        pop=tk.Toplevel(self.root,bg=CARD,padx=20,pady=16)
        pop.title("Release schedule")
        pop.transient(self.root.winfo_toplevel())
        pop.grab_set()
        label(pop,"Release schedule",16,INK,True).pack(fill="x")
        locked=bool(self.states)
        label(pop,"Use Publishing to change the release time for approved batches." if locked else
              "All active batches shown. Only approved posts can run.",10,GOLD if locked else MUTED).pack(fill="x",pady=6)
        fields={}
        for k,title in (("start","First local release  (YYYY-MM-DD HH:MM)"),("target","Images per group"),
                        ("interval","Minutes between groups"),("cycle","Posts per cycle"),("pause","Pause in seconds"),
                        ("missed","Missed release policy")):
            line=tk.Frame(pop,bg=CARD)
            line.pack(fill="x",pady=3)
            label(line,title).pack(side="left")
            box=ttk.Combobox(line,values=["reschedule","available","hold"],state="readonly",width=19) if k=="missed" else entry(line)
            box.pack(side="right",ipady=4)
            if k=="missed":
                box.set(self.cfg[k])
            else:
                box.insert(0,s.local_time(self.cfg[k]) if k=="start" else self.cfg[k])
            fields[k]=box
            if locked:
                box.configure(state="disabled")
        preview=tk.Text(pop,height=9,width=60,bg=WELL,fg=INK,relief="flat",padx=10,pady=8)
        preview.pack(fill="x",pady=10)
        def apply(save):
            try:
                cfg={k:int(fields[k].get()) for k in ("target","interval","cycle","pause")}
                cfg.update(start=s.parse_local(fields["start"].get()),missed=fields["missed"].get())
                slots=s.schedule(self.data["groups"],cfg)
                counts=Counter((wave,due) for _,wave,due in slots.values())
                sizes=Counter()
                for i,(_,wave,due) in slots.items():
                    sizes[wave]+=len(self.entries[i][0]["members"])
                preview.configure(state="normal")
                preview.delete("1.0","end")
                preview.insert("end","Group   Local release      Posts   Images   Approved\n")
                approved=Counter(slots[i][1] for i,state in self.states.items()
                                 if i in slots and state[0] in ("approved","deferred"))
                for (wave,due),count in counts.items():
                    preview.insert("end",f"{wave:>4}    {s.local_time(due)}   {count:>4}    {sizes[wave]:>4}      {approved[wave]:>4}\n")
                preview.configure(state="disabled")
                if save:
                    s.configure(self.db,self.number,cfg)
                    pop.destroy()
                    self.reload(self.current)
                    self.notify("Release schedule saved")
            except (ValueError,OverflowError) as exc:
                preview.configure(state="normal")
                preview.delete("1.0","end")
                preview.insert("end",str(exc))
                preview.configure(state="disabled")
            except (OSError,sqlite3.Error) as exc:
                messagebox.showerror("Cannot save schedule",str(exc),parent=pop)
        def afternoon():
            now=datetime.now()
            first=now.replace(hour=15,minute=0,second=0,microsecond=0)
            if first<=now:
                first+=timedelta(days=1)
            for k,value in (("start",first.strftime("%Y-%m-%d %H:%M")),("target",100),("interval",15)):
                fields[k].delete(0,"end")
                fields[k].insert(0,value)
            apply(False)
        if locked:
            button(pop,"Close",pop.destroy).pack(side="right")
        else:
            button(pop,"Next 3 PM · 100 images · 15 min",afternoon).pack(side="left")
            button(pop,"Preview",lambda:apply(False)).pack(side="left",padx=6)
            button(pop,"Save schedule",lambda:apply(True),True).pack(side="right")
        apply(False)


def open_review(db,number,*,single=False):
    root=tk.Tk()
    try:
        Window(root,db,number,single=single)
        root.mainloop()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
