"""Exercise the unified desktop against disposable local journals."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
import tkinter as tk

import batchdrop as b
import desktop
import preparation as p
import scheduler as s
import test_preparation as fixtures


class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=b.journal(self.root/"desktop.db")
        self.addCleanup(self.db.close)
        s.schema(self.db)
        try:
            self.tk=tk.Tk()
        except tk.TclError:
            self.skipTest("Tk unavailable")
        self.tk.withdraw()
        self.addCleanup(self.cleanup_window)
        self.errors=[]
        self.tk.report_callback_exception=lambda *args:self.errors.append(args)
        guard=patch.object(b,"read",side_effect=AssertionError("Unexpected network access"))
        guard.start()
        self.addCleanup(guard.stop)
        credentials=patch("api_settings.win32cred",None)
        credentials.start()
        self.addCleanup(credentials.stop)

    def cleanup_window(self):
        try:
            self.tk.destroy()
        except tk.TclError:
            pass
        self.assertEqual(self.errors,[])

    def setup_review(self,i):
        path=fixtures.Preparation.image(self,i)
        data=p.discover(self.root,b.inspect_image,names=[path.name])
        return p.resolve(self.db,data,lambda _:fixtures.response())

    def launch(self):
        app=desktop.Desktop(self.tk,self.db)
        self.tk.geometry("990x690+5000+5000")
        self.tk.deiconify()
        self.tk.update()
        return app

    def test_caption_package_blocks_publishing(self):
        import asyncio
        async def try_connection():
            async with b.connection(None,None):
                self.fail("Unexpected connection")
        with patch.object(b,"CAPTION_TEST",True):
            app=self.launch()
            app.go("Settings")
            self.assertFalse(app.api_keys.frame.winfo_manager())
            self.assertEqual(str(app.tabs["Publishing"]["state"]),"disabled")
            app.go("Publishing")
            self.assertEqual(app.page,"Settings")
            with self.assertRaises(b.Stop):
                asyncio.run(try_connection())
            app.close()

    def test_optional_model_setup(self):
        with patch("model_setup.missing",return_value=3074409408) as missing, patch("model_setup.urlopen") as fetch, \
                patch("vision.DEFAULT_SERVER",self.root/"llama-server.exe") as server:
            app=self.launch()
            self.assertTrue(app.setup_button.winfo_ismapped())
            app.setup_button.invoke()
            self.tk.update()
            self.assertEqual(app.page,"Settings")
            self.assertEqual(app.models.action["text"],"Download model")
            self.assertIn("3.07 GB",app.models.status["text"])
            missing.return_value=0
            app.models.refresh()
            self.assertEqual(app.models.action["text"],"Verify files")
            self.assertEqual(app.models.runtime["text"],"Get runtime")
            self.assertTrue(app.setup_button.winfo_manager())
            server.touch()
            app.models.refresh()
            self.assertEqual(app.models.runtime["text"],"Check runtime")
            self.assertFalse(app.setup_button.winfo_manager())
            fetch.assert_not_called()
            app.close()

    def test_first_launch_and_new_review(self):
        app=self.launch()
        self.assertEqual(app.page,"Dashboard")
        self.assertIsNone(app.number)
        app.tabs["Publishing"].invoke()
        self.assertEqual(app.page,"Discovery")
        self.assertIsNone(app.queue)
        number=self.setup_review(1)
        app.refresh()
        self.assertEqual(app.number,number)
        for name in desktop.PAGES:
            app.tabs[name].invoke()
            self.tk.update()
            self.assertTrue(app.frames[name].winfo_ismapped())
            self.assertEqual(sum(f.winfo_ismapped() for f in app.frames.values()),1)
        self.assertEqual(s.queue(self.db),[])
        app.close()

    def test_review_draft_navigation(self):
        one,two=self.setup_review(1),self.setup_review(2)
        app=self.launch()
        app.go("Review",one)
        app.editor.title_value.set("Pending")
        app.go("Publishing",two)
        self.assertEqual((app.page,app.number),("Review",one))
        self.assertEqual(app.editor.values()["title"],"Pending")
        app.editor.detail.insert("1.0","The edited caption.")
        app.editor.save_button.invoke()
        app.go("Review",two)
        self.assertEqual(app.editor.number,two)
        self.assertEqual(app.editor.values()["title"],"")
        app.go("Dashboard")
        app.reviews.selection_set(str(one))
        self.tk.update()
        self.assertEqual(app.number,one)
        app.go("Review")
        self.assertEqual(app.editor.values()["title"],"Pending")
        app.close()

    def test_publishing_clears_key_and_stays_scoped(self):
        one,two=self.setup_review(1),self.setup_review(2)
        job=s.approve(self.db,one,s.snapshot(self.db,one),1,dict(title="Sample",description="Green square."),s.settings(self.db,one))
        app=self.launch()
        self.assertEqual(app.cards[1]["text"],"1")
        app.go("Publishing",one)
        q=app.queue
        q.select_ready()
        q.confirm()
        q.secret.insert(0,"synthetic")
        app.go("Dashboard")
        self.assertFalse(q.pending)
        self.assertFalse(q.secret.get())
        app.go("Publishing",two)
        self.assertFalse(q.rows)
        app.go("Publishing",one)
        self.assertEqual(list(q.rows),[job])
        q.session=Mock()
        q.last_session={job}
        app.go("Dashboard")
        app.go("Review",two)
        self.tk.update()
        self.assertEqual(app.number,one)
        app.close()
        self.assertTrue(self.tk.winfo_exists())
        self.assertEqual(app.page,"Publishing")
        self.assertEqual(q.tree.set(job,"Status"),"scheduled")
        q.session=None
        app.close()
        self.assertEqual(s.states(self.db,one)[1][0],"approved")

    def test_defaults_apply_only_to_unscheduled_reviews(self):
        one,two=self.setup_review(1),self.setup_review(2)
        original=s.settings(self.db,one)
        s.configure(self.db,one,original)
        app=self.launch()
        app.go("Settings")
        def change(k,v):
            app.fields[k].delete(0,"end")
            app.fields[k].insert(0,v)
        change("at","27:20")
        app.save_fields()
        self.assertEqual(s.defaults(self.db)["at"],"15:00")
        change("at","17:45")
        change("target","75")
        app.save_fields()
        self.assertEqual(s.settings(self.db,one),original)
        self.assertEqual(s.settings(self.db,two)["target"],75)
        self.assertTrue(s.local_time(s.settings(self.db,two)["start"]).endswith("17:45"))
        app.close()

