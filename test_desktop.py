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
        self.startup=self.enterContext(patch("startup.registration",return_value=False))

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
            self.assertFalse(hasattr(app,"start_toggle"))
            self.startup.assert_not_called()
            self.assertEqual(str(app.tabs["Publishing"]["state"]),"disabled")
            app.go("Publishing")
            self.assertEqual(app.page,"Settings")
            with self.assertRaises(b.Stop):
                asyncio.run(try_connection())
            app.close()

    def test_about_opens_support_only_on_click(self):
        app=self.launch()
        with patch("desktop.webbrowser.open",return_value=True) as browser:
            app.about()
            self.tk.update()
            first=app.about_dialog
            app.about()
            self.assertIs(first,app.about_dialog)
            self.assertTrue(app.support_button.winfo_ismapped())
            browser.assert_not_called()
            app.support_button.invoke()
            browser.assert_called_once_with("https://ko-fi.com/mystic419")
            first.destroy()
        app.close()

    def test_startup_control_and_failed_write(self):
        app=self.launch()
        app.go("Settings")
        self.tk.update()
        self.assertEqual(app.start_toggle.winfo_width(),app.start_toggle.winfo_reqwidth())
        self.assertFalse(app.start_at_login.get())
        self.startup.return_value=True
        app.start_toggle.invoke()
        self.startup.assert_called_with(True)
        self.assertTrue(app.start_at_login.get())
        self.assertFalse(app.close_to_tray.get())
        self.startup.side_effect=desktop.startup.StartupError("Access denied")
        app.start_toggle.invoke()
        self.startup.assert_called_with(False)
        self.assertTrue(app.start_at_login.get())
        self.assertEqual(app.message["text"],"Access denied")
        app.close()

    def test_sign_in_launch_only_hides_with_tray(self):
        self.setup_review(1)
        with patch("tray.attach") as attach, patch("queue_ui.Session") as session, patch("api_settings.credential") as credential:
            app=desktop.Desktop(self.tk,self.db,with_tray=True,start_in_tray=True)
            self.tk.update()
            self.assertTrue(app.hidden)
            self.assertEqual(self.tk.state(),"withdrawn")
            self.assertEqual(app.page,"Dashboard")
            self.assertIsNone(app.queue)
            session.assert_not_called()
            credential.assert_not_called()
            self.startup.assert_not_called()
            app.close()
            attach.return_value.close.assert_called_once()

    def test_sign_in_fallback(self):
        with patch("tray.attach",return_value=None):
            app=desktop.Desktop(self.tk,self.db,with_tray=True,start_in_tray=True)
            self.tk.geometry("990x690+5000+5000")
            self.tk.update()
            self.assertFalse(app.hidden)
            self.assertTrue(self.tk.winfo_ismapped())
            app.close()

    def test_close_preference_restart_and_explicit_quit(self):
        app=self.launch()
        self.assertFalse(app.close_to_tray.get())
        app.go("Settings")
        self.tk.update()
        self.assertTrue(app.close_toggle.winfo_ismapped())
        app.close_toggle.invoke()
        self.assertTrue(app.close_to_tray.get())
        app.close()
        self.tk=tk.Tk()
        self.tk.withdraw()
        app=self.launch()
        self.assertTrue(app.close_to_tray.get())
        app.tray=Mock()
        app.go("Settings")
        self.tk.tk.call(self.tk.protocol("WM_DELETE_WINDOW"))
        self.assertTrue(app.hidden)
        self.assertEqual(self.tk.state(),"withdrawn")
        icon=app.tray
        app.tray_action("quit")
        icon.close.assert_called_once()

    def test_close_fallback_and_toggle_off(self):
        app=self.launch()
        app.close_toggle.invoke()
        with patch.object(self.tk,"iconify") as minimize:
            app.window_close()
            minimize.assert_called_once()
        self.assertFalse(app.hidden)
        app.close_toggle.invoke()
        self.assertFalse(app.close_to_tray.get())
        with patch.object(app,"close") as exit_app:
            app.window_close()
            exit_app.assert_called_once()
        app.close()

    def test_tray_pause_resume_preserves_approval(self):
        one=self.setup_review(1)
        s.approve(self.db,one,s.snapshot(self.db,one),1,dict(title="Sample",description="Green square."),s.settings(self.db,one))
        app=self.launch()
        app.tray=Mock()
        app.hide()
        self.assertEqual(self.tk.state(),"withdrawn")
        with patch("queue_ui.Session") as worker:
            app.tray_action("pause")
            self.assertTrue(app.paused)
            self.assertTrue(app.hidden)
            app.tray_action("resume")
            self.assertFalse(app.paused)
            self.assertFalse(app.hidden)
            self.assertEqual(app.page,"Publishing")
            self.assertFalse(app.queue.pending)
            worker.assert_not_called()
        self.assertEqual(s.states(self.db,one)[1][0],"approved")
        app.queue.session=Mock()
        app.hide()
        app.tray_action("quit")
        self.assertTrue(self.tk.winfo_exists())
        self.assertFalse(app.hidden)
        app.queue.session=None
        app.close()

    def test_tray_scan_and_session_notices(self):
        app=self.launch()
        app.tray=Mock()
        app.hide()
        with self.db:
            self.db.execute("INSERT INTO discovery_runs(status) VALUES('No new images.')")
        app.refresh()
        app.tray.notify.assert_not_called()
        with self.db:
            self.db.execute("INSERT INTO discovery_runs(status) VALUES('Discovery failed')")
        app.refresh()
        app.refresh()
        app.tray.notify.assert_called_once()
        self.assertTrue(app.tray.notify.call_args.args[-1])
        app.session_ended(False,False,2,2)
        self.assertIn("2 of 2",app.tray.notify.call_args.args[1])
        app.session_ended(True,False,0,2)
        self.assertFalse(app.hidden)
        app.close()

    @unittest.skipIf(desktop.tray.gui is None,"Windows only")
    def test_tray_native_message_loop(self):
        tray=desktop.tray
        g=tray.gui
        with patch.object(g,"Shell_NotifyIcon") as shell:
            app=desktop.Desktop(self.tk,self.db,with_tray=True)
            self.tk.geometry("990x690+5000+5000")
            self.tk.deiconify()
            self.tk.update()
            self.tk.iconify()
            self.tk.update()
            self.assertTrue(app.hidden)
            t=app.tray
            g.PostMessage(t.hwnd,t.callback,1,tray.win.WM_LBUTTONUP)
            self.tk.after(450,self.tk.quit)
            self.tk.mainloop()
            self.assertFalse(app.hidden)
            with patch.object(g,"TrackPopupMenu",return_value=1):
                t.menu()
            t.restart()
            self.assertEqual(shell.call_args.args[0],g.NIM_ADD)
            app.close()
            self.assertEqual(shell.call_args.args[0],g.NIM_DELETE)

    @unittest.skipIf(desktop.tray.gui is None,"Windows only")
    def test_tray_shell_access_denied(self):
        g=desktop.tray.gui
        with patch.object(g,"Shell_NotifyIcon",side_effect=g.error(5,"Shell_NotifyIcon","Denied")):
            app=desktop.Desktop(self.tk,self.db,with_tray=True)
            self.assertIsNone(app.tray)
            app.hide()
            self.assertFalse(app.hidden)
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
            self.assertTrue(app.models.cuda.winfo_manager())
            self.assertTrue(app.models.cpu.winfo_manager())
            self.assertFalse(app.models.runtime.winfo_manager())
            self.assertTrue(app.setup_button.winfo_manager())
            server.touch()
            app.models.refresh()
            self.assertEqual(app.models.runtime["text"],"Check runtime")
            self.assertFalse(app.models.cuda.winfo_manager())
            self.assertFalse(app.models.cpu.winfo_manager())
            self.assertFalse(app.setup_button.winfo_manager())
            fetch.assert_not_called()
            app.close()

    def test_runtime_buttons_and_visible_status(self):
        with patch("vision.DEFAULT_SERVER",self.root/"llama-server.exe"), patch("runtime_setup.setup") as setup:
            app=self.launch()
            app.go("Settings")
            p=app.models
            self.tk.update()
            def simulate(mode,stop,report):
                report("Downloading "+mode)
                stop.wait(3)
                raise desktop.model_setup.SetupError("Cancelled")
            setup.side_effect=simulate
            p.cuda.invoke()
            self.tk.update()
            self.assertTrue(p.progress.winfo_ismapped())
            self.assertIn("cuda",p.status["text"].lower())
            self.assertEqual(str(p.cpu["state"]),"disabled")
            self.assertEqual(p.action["text"],"Cancel")
            p.action.invoke()
            self.tk.after(450,self.tk.quit)
            self.tk.mainloop()
            self.assertEqual(setup.call_args.args[0],"cuda")
            self.assertEqual(p.status["text"],"Cancelled")
            self.assertFalse(p.progress.winfo_ismapped())
            setup.side_effect=desktop.model_setup.SetupError("Insufficient space")
            p.cpu.invoke()
            self.tk.after(450,self.tk.quit)
            self.tk.mainloop()
            self.assertEqual(setup.call_args.args[0],"cpu")
            app.go("Dashboard")
            app.go("Settings")
            self.assertEqual(p.status["text"],"Insufficient space")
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

    def test_picker_after_completed_session_on_every_tab(self):
        one,two=self.setup_review(1),self.setup_review(2)
        job=s.approve(self.db,one,s.snapshot(self.db,one),1,
                      dict(title="Sample",description="Green square."),s.settings(self.db,one))
        app=self.launch()
        app.go("Publishing",one)
        q=app.queue
        for page in desktop.PAGES:
            with self.subTest(page=page):
                app.go("Publishing",one)
                q.select_ready()
                q.confirm()
                q.secret.insert(0,"synthetic")
                with patch("queue_ui.Session") as worker:
                    worker.return_value.is_alive.return_value=False
                    worker.return_value.failed=False
                    q.start()
                    worker.return_value.start.assert_called_once()
                self.assertIsNone(q.session)
                self.assertEqual(q.last_session,{job})
                app.go(page)
                with patch("desktop.messagebox.showinfo") as help_box:
                    app.how_to()
                    self.assertIn(page,help_box.call_args.args[0])
                if page=="Publishing":
                    self.assertFalse(app.picker.winfo_ismapped())
                    q.group.set(f"Review {one}")
                    q.group.event_generate("<<ComboboxSelected>>")
                    self.tk.update()
                    self.assertEqual(q.number,one)
                    self.assertFalse(q.last_session)
                    q.group.current(0)
                    q.change_scope()
                    app.go("Review")
                app.picker.current(list(app.items).index(two))
                app.picker.event_generate("<<ComboboxSelected>>")
                self.tk.update()
                if self.errors:
                    raise self.errors.pop()[1]
                self.assertEqual((app.number,q.number),(two,None))
                self.assertEqual(q.last_session,set() if page=="Publishing" else {job})
                self.assertEqual(list(q.rows),[job])
                self.assertFalse(q.secret.get())
                self.assertFalse(q.pending)
                self.assertEqual(s.states(self.db,one)[1][0],"approved")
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
        self.assertIsNone(q.number)
        self.assertEqual(list(q.rows),[job])
        q.group.set(f"Review {one}")
        q.change_scope()
        app.go("Publishing",one)
        self.assertEqual(list(q.rows),[job])
        q.session=Mock()
        q.last_session={job}
        app.go("Dashboard")
        app.go("Review",two)
        self.tk.update()
        self.assertEqual(app.number,two)
        self.assertEqual(q.number,one)
        self.assertEqual(q.last_session,{job})
        app.close()
        self.assertTrue(self.tk.winfo_exists())
        self.assertEqual(app.page,"Publishing")
        self.assertEqual(q.tree.set(job,"Status"),"scheduled")
        q.session=None
        app.close()
        self.assertEqual(s.states(self.db,one)[1][0],"approved")

    def test_timestamp_preference_and_discovery(self):
        from PIL import Image
        import discovery,os
        app=self.launch()
        app.go("Settings")
        self.tk.update()
        self.assertTrue(app.timestamp_box.winfo_ismapped())
        self.assertEqual(app.timestamp_box.current(),5)
        for i in range(2):
            path=self.root/f"render{i}.png"
            Image.new("RGB",(5,5),(i,0,0)).save(path)
            os.utime(path,(1700000000+i*2,)*2)
        for seconds,count in [(0,2),(1,2),(2,1)]:
            app.timestamp_box.current(seconds)
            app.timestamp_box.event_generate("<<ComboboxSelected>>")
            self.tk.update()
            self.assertEqual(p.timestamp_window(self.db),seconds)
            scan=discovery.scan(self.db,discovery.settings(self.db,str(self.root)),b.inspect_image)
            self.assertEqual(len(scan["groups"]),count)
        app.close()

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

