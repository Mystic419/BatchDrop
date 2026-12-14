"""Local Civitai key management. No credentials are written to the journal."""
from queue import SimpleQueue
import sqlite3
import threading
import tkinter as tk

import batchdrop
from review_ui import CARD, GOLD, INK, MINT, MUTED, button, entry, label

try:
    import win32cred
except ImportError:
    win32cred = None

TARGET = "BatchDrop/civitai.red"
NOT_FOUND = 1168


class KeyUnavailable(Exception):
    def __init__(self, code=None):
        self.code = code if type(code) is int else None
        super().__init__("Windows credential operation failed.")


def valid(key):
    return bool(key and key.isascii() and key.isprintable() and not any(c.isspace() for c in key))


def credential(action, key=None):
    """Use one Windows generic credential scoped to this user on this PC."""
    if win32cred is None:
        raise KeyUnavailable()
    kind = win32cred.CRED_TYPE_GENERIC
    try:
        if action == "save":
            if not valid(key):
                raise KeyUnavailable()
            # pywin32 takes text on write and returns UTF-16LE bytes on read.
            win32cred.CredWrite(dict(Type=kind,TargetName=TARGET,UserName="Civitai",
                                     CredentialBlob=key,
                                     Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE),0)
            return
        if action == "delete":
            win32cred.CredDelete(TARGET,kind,0)
            return
        if action not in ("exists","read"):
            raise ValueError("Unknown credential action.")
        data=win32cred.CredRead(TARGET,kind,0)
        if action=="exists":
            return True
        key=data["CredentialBlob"].decode("utf-16-le")
        if not valid(key):
            raise KeyUnavailable()
        return key
    except Exception as exc:
        if getattr(exc,"winerror",None)==NOT_FOUND and action in ("exists","delete"):
            return False
        raise KeyUnavailable(getattr(exc,"winerror",None)) from None


def check_connection(key):
    try:
        slots=batchdrop.allowance(batchdrop.read(batchdrop.LIMITS,key))
        return True,f"Connected. {slots} posting slots available."
    except Exception as exc:
        status=getattr(exc,"status",None)
        if status in (401,403):
            return False,"Access denied. Check the key and Media & Posts permission."
        if status==429:
            return False,"Civitai is limiting requests. Try again later."
        return False,"Could not verify the posting allowance. Check the connection."


def set_saved_choice(db, enabled):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS desktop_preferences(name TEXT PRIMARY KEY,value INTEGER NOT NULL)")
        db.execute("INSERT OR REPLACE INTO desktop_preferences(name,value) VALUES('use_saved_key',?)",
                   (int(enabled),))


def saved_choice(db):
    # Standalone review windows can open before desktop settings exist.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_preferences'").fetchone():
        return False
    row=db.execute("SELECT value FROM desktop_preferences WHERE name='use_saved_key'").fetchone()
    if not row or row[0]!=1:
        return False
    try:
        if credential("exists"):
            return True
    except KeyUnavailable:
        return False
    try:
        set_saved_choice(db,False)
    except sqlite3.Error:
        pass  # Keep the checkbox off even if the journal is busy.
    return False


class KeyPanel:
    def __init__(self, parent, flash, db):
        self.db=db
        self.flash=flash
        self.pending=None
        self.busy=False
        self.timer=None
        self.saved=False
        self.frame=tk.Frame(parent,bg=CARD,padx=14,pady=9)
        self.frame.pack(fill="x",pady=(0,12))
        self.frame.bind("<Destroy>",self.cleanup)
        header=tk.Frame(self.frame,bg=CARD)
        header.pack(fill="x")
        label(header,"Civitai API key",13,INK,True).pack(side="left")
        self.status=label(header,"",10,MUTED,True)
        self.status.pack(side="left",padx=14)
        row=tk.Frame(self.frame,bg=CARD)
        row.pack(fill="x",pady=6)
        self.key=entry(row)
        self.key.configure(show="*",exportselection=False)
        self.key.pack(side="left",fill="x",expand=True,ipady=5)
        for event in ("<<Cut>>","<<Copy>>"):
            self.key.bind(event,lambda _:"break")
        self.key.bind("<KeyPress>",lambda _:self.reset_confirmation())
        self.key.bind("<<Paste>>",lambda _:self.reset_confirmation())
        self.test=button(row,"Test connection",self.test_connection)
        self.save=button(row,"Save key",lambda:self.change("save"),True)
        self.delete=button(row,"Delete saved key",lambda:self.change("delete"))
        for control in (self.test,self.save,self.delete):
            control.pack(side="left",padx=(8,0))
        self.hint=label(self.frame,"",10,MUTED)
        self.hint.pack(fill="x")

    def reset_confirmation(self):
        self.request=None
        self.pending=None
        self.save.configure(text="Replace key" if self.saved else "Save key")
        self.delete.configure(text="Delete saved key")

    def cleanup(self,event):
        if event.widget==self.frame and self.timer:
            self.frame.after_cancel(self.timer)

    def clear(self):
        self.key.delete(0,"end")
        self.reset_confirmation()

    def refresh(self,active=None):
        if active is not None:
            self.active=active
        try:
            self.saved=credential("exists")
        except KeyUnavailable as exc:
            self.saved=None
            self.storage_error="Windows Credential Manager unavailable"
            if exc.code is not None:
                self.storage_error+=f" (Windows error {exc.code})"
        self.reset_confirmation()
        if self.saved is None:
            self.status.configure(text=self.storage_error,fg=GOLD)
        else:
            self.status.configure(text="Saved in Windows Credential Manager" if self.saved else "No key saved",
                                  fg=MINT if self.saved else MUTED)
        self.save.configure(state="disabled" if self.saved is None else "normal")
        self.delete.configure(state="normal" if self.saved else "disabled")
        hint="Optional. Save in Windows Credential Manager or use a one-time key in Publishing."
        if self.saved:
            hint="Leave blank to test the saved key. Delete removes the local copy only."
        if getattr(self,"active",False):
            hint="Changes apply to future sessions. Pause publishing to stop the current session."
        self.hint.configure(text=hint)

    def change(self,action):
        key=self.key.get().strip()
        if action=="save" and not valid(key):
            self.flash("Enter a valid Civitai key first.")
            return
        try:
            if credential("exists")!=self.saved:
                self.refresh()
                self.flash("Stored key status changed. Review the settings again.")
                return
            if self.saved and self.pending!=action:
                self.reset_confirmation()
                self.pending=action
                if action=="delete":
                    self.delete.configure(text="Confirm deletion")
                else:
                    self.save.configure(text="Confirm replacement")
                return
            credential(action,key if action=="save" else None)
        except KeyUnavailable as exc:
            self.refresh()
            if exc.code == 5:
                self.flash("Windows denied credential access (5). You can use a one-time key in Publishing.")
            elif exc.code is not None:
                self.flash(f"Could not update Credential Manager (Windows error {exc.code}).")
            else:
                self.flash("Could not update Windows Credential Manager. Check the saved key status.")
            return
        self.clear()
        self.refresh()
        if action=="delete":
            try:
                set_saved_choice(self.db,False)
            except sqlite3.Error:
                self.flash("Local key deleted. Could not reset the publishing preference.")
                return
        self.flash("Local key deleted" if action=="delete" else "Key saved on this PC",MINT)

    def test_connection(self):
        if self.busy:
            return
        self.reset_confirmation()
        key=self.key.get().strip()
        if not key and self.saved is None:
            self.flash("Saved key unavailable. Enter a one-time key to test.")
            return
        if not key and self.saved:
            try:
                key=credential("read")
            except KeyUnavailable:
                self.flash("Cannot read the saved key. Check Windows Credential Manager.")
                return
        if not valid(key):
            self.flash("Enter a valid key or save one first.")
            return
        results=SimpleQueue()
        def test():
            results.put(check_connection(key))
        self.busy=True
        self.test.configure(state="disabled",text="Checking…")
        self.request=object()
        request=self.request
        def poll():
            if results.empty():
                self.timer=self.frame.after(150,poll)
                return
            self.timer=None
            self.busy=False
            self.test.configure(state="normal",text="Test connection")
            success,message=results.get()
            if request is self.request:
                self.flash(message,MINT if success else GOLD)
        threading.Thread(target=test,daemon=True).start()
        self.timer=self.frame.after(150,poll)
