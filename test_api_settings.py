"""Only in-memory simulated credentials and mocked Civitai responses."""
import unittest
from unittest.mock import patch
import tkinter as tk

import api_settings as keys
import batchdrop
import desktop
from test_batchdrop import limits


class Missing(Exception):
    winerror=1168


class Store:
    CRED_TYPE_GENERIC=1
    CRED_PERSIST_LOCAL_MACHINE=2

    def __init__(self):
        self.data={}

    def CredWrite(self,record,flags):
        blob=record["CredentialBlob"]
        if not isinstance(blob,str):
            raise TypeError("CredWrite expects Unicode text")
        self.data[record["TargetName"]]=dict(record,CredentialBlob=blob.encode("utf-16-le"))

    def CredRead(self,name,kind,flags):
        if name not in self.data:
            raise Missing()
        return self.data[name]

    def CredDelete(self,name,kind,flags):
        if name not in self.data:
            raise Missing()
        del self.data[name]


class KeyTests(unittest.TestCase):
    def setUp(self):
        self.store=Store()
        self.enterContext(patch.object(keys,"win32cred",self.store))
        self.read=self.enterContext(patch.object(batchdrop,"read",side_effect=AssertionError("Unexpected lookup")))

    def panel(self,path=':memory:'):
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("Tk unavailable")
        root.withdraw()
        db=batchdrop.journal(path)
        self.addCleanup(db.close)
        app=desktop.Desktop(root,db)
        self.addCleanup(app.close)
        root.geometry("990x690+5000+5000")
        root.deiconify()
        app.go("Settings")
        root.update()
        return app,app.api_keys

    def test_explicit_saved_key_connection(self):
        keys.credential("save","synthetic")
        app,p=self.panel()
        self.read.assert_not_called()
        self.read.side_effect=None
        self.read.return_value=limits(5)
        p.test.invoke()
        app.root.after(450,app.root.quit)
        app.root.mainloop()
        self.read.assert_called_once_with(batchdrop.LIMITS,"synthetic")
        self.assertIn("Connected",app.message["text"])
        self.assertFalse(p.busy)
        self.assertEqual(p.key.get(),"")

    def test_store_replace_delete(self):
        app,p=self.panel()
        self.assertTrue(p.key["show"])
        self.assertFalse(p.saved)
        p.key.insert(0,"synthetic-one")
        p.save.invoke()
        self.assertEqual(p.key.get(),"")
        self.assertEqual(keys.credential("read"),"synthetic-one")
        self.assertEqual(self.store.data[keys.TARGET]["Persist"],2)
        p.key.insert(0,"synthetic-two")
        p.save.invoke()
        self.assertEqual(keys.credential("read"),"synthetic-one")
        p.save.invoke()
        self.assertEqual(keys.credential("read"),"synthetic-two")
        p.delete.invoke()
        self.assertTrue(keys.credential("exists"))
        p.delete.invoke()
        self.assertFalse(keys.credential("exists"))
        self.assertNotIn("synthetic","".join(app.db.iterdump()))
        self.read.assert_not_called()
        p.key.insert(0,"unsaved")
        app.go("Dashboard")
        self.assertEqual(p.key.get(),"")

    def test_denied_save_preserves_key_and_redacts_error(self):
        app,p=self.panel()
        p.key.insert(0,"synthetic")
        error=OSError("synthetic")
        error.winerror=5
        with patch.object(self.store,"CredWrite",side_effect=error):
            p.save.invoke()
        self.assertIn("denied",app.message["text"])
        self.assertNotIn("synthetic",app.message["text"])
        self.assertFalse(p.saved)
        self.assertEqual(p.key.get(),"synthetic")
        p.save.invoke()
        self.assertTrue(p.saved)
        self.assertEqual(keys.credential("read"),"synthetic")
        self.read.assert_not_called()

    def test_connection_read_only_and_failure_redaction(self):
        self.read.side_effect=None
        self.read.return_value=limits(5)
        ok,message=keys.check_connection("synthetic")
        self.assertTrue(ok)
        self.assertIn("5 posting slots",message)
        self.read.assert_called_once_with(batchdrop.LIMITS,"synthetic")
        self.read.side_effect=RuntimeError("synthetic")
        ok,message=keys.check_connection("synthetic")
        self.assertFalse(ok)
        self.assertNotIn("synthetic",message)

    def test_unavailable_store_connection_diagnostic(self):
        error=OSError("private")
        error.winerror=5
        with patch.object(self.store,"CredRead",side_effect=error):
            app,p=self.panel()
            self.assertIn("Windows error 5",p.status["text"])
            self.assertNotIn("private",p.status["text"])
            p.test.invoke()
            self.assertIn("one-time key",app.message["text"])
            self.read.assert_not_called()

    def test_unavailable_or_invalid_key(self):
        with self.assertRaises(keys.KeyUnavailable):
            keys.credential("read")
        with self.assertRaises(keys.KeyUnavailable):
            keys.credential("save","not valid")
        with patch.object(keys,"win32cred",None),self.assertRaises(keys.KeyUnavailable):
            keys.credential("save","synthetic")
        self.assertFalse(self.store.data)

    def test_saved_choice_survives_cancel_restart_and_opt_out(self):
        import tempfile
        from pathlib import Path
        folder=self.enterContext(tempfile.TemporaryDirectory())
        path=str(Path(folder)/"test.sqlite3")
        keys.credential("save","synthetic")
        app,p=self.panel(path)
        with app.db:
            app.db.execute("INSERT INTO reviews(data) VALUES(?)",('{"root":"example","groups":[]}',))
        app.refresh()
        app.go("Publishing")
        q=app.queue
        q.saved_choice.invoke()
        q.cancel()
        self.assertTrue(q.use_saved.get())
        other,_=self.panel(path)
        other.go("Publishing")
        self.assertTrue(other.queue.use_saved.get())
        self.assertEqual(other.queue.secret["state"],"disabled")
        other.queue.saved_choice.invoke()
        self.assertFalse(keys.saved_choice(app.db))
        self.read.assert_not_called()

    def test_delete_then_replace_resets_choice(self):
        keys.credential("save","synthetic")
        app,p=self.panel()
        keys.set_saved_choice(app.db,True)
        p.delete.invoke()
        p.delete.invoke()
        self.assertFalse(keys.credential("exists"))
        keys.credential("save","replacement")
        self.assertFalse(keys.saved_choice(app.db))

    def test_publish_explicit_choice_and_cancel(self):
        app,p=self.panel()
        keys.credential("save","synthetic")
        with app.db:
            app.db.execute("INSERT INTO reviews(data) VALUES(?)",('{"root":"example","groups":[]}',))
        app.refresh()
        app.go("Publishing")
        q=app.queue
        self.assertFalse(q.use_saved.get())
        q.secret.insert(0,"unsaved")
        q.saved_choice.invoke()
        self.assertEqual(q.secret.get(),"")
        self.assertEqual(q.secret["state"],"disabled")
        with patch("queue_ui.Session") as worker:
            keys.credential("delete")
            q.start()
            worker.assert_not_called()
            self.assertIn("unavailable",q.notice["text"])
        q.cancel()
        self.assertFalse(q.use_saved.get())
        self.assertEqual(q.secret["state"],"normal")
        self.read.assert_not_called()
