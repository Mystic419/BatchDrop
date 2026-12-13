import argparse
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from PIL import Image,PngImagePlugin
import batchdrop as b
import captions
import discovery as d
import scheduler as s
from test_preparation import response


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=b.journal(self.root/"test.db")
        self.addCleanup(self.db.close)
        s.schema(self.db)
        d.schema(self.db)
        self.cfg=d.settings(self.db,str(self.root))
        self.api=Mock(inspect_image=Mock(wraps=b.inspect_image),read=Mock(return_value=response()))
        self.parser=argparse.ArgumentParser()
        captions.add_commands(self.parser.add_subparsers(dest="action"))

    def image(self,name,color):
        meta=PngImagePlugin.PngInfo()
        meta.add_text("parameters","Synthetic\nSteps: 12, Seed: 1, Model hash: 6521ad07be, Model: Moss")
        path=self.root/name
        path.parent.mkdir(exist_ok=True)
        Image.new("RGB",(4,4),color).save(path,pnginfo=meta)
        return path

    def run_now(self):
        return d.run(self.db,self.api,self.parser)

    def save_mock_captions(self,db,args,*,eligible,progress):
        for n,group in enumerate(eligible.values(),1):
            progress(n,len(eligible))
            captions.save(db,args.number,group,dict(title="Example",description="A blue square."),"generated")

    def test_no_work_no_model_or_lookup(self):
        d.save(self.db,self.cfg)
        with patch.object(captions,"run") as worker:
            self.assertIn("disabled",d.run(self.db,self.api,self.parser,True))
            self.assertEqual(self.run_now(),"No new images.")
            worker.assert_not_called()
            self.api.read.assert_not_called()
        self.assertEqual(self.db.execute("SELECT count(*) FROM reviews").fetchone()[0],0)

    def test_incremental_manual_review_only(self):
        d.save(self.db,self.cfg)
        a=self.image("a.png","red")
        self.image("b.png","green")
        self.image("sub/c.png","blue")
        with patch.object(captions,"run",side_effect=self.save_mock_captions) as worker:
            self.assertIn("2 images",self.run_now())
            self.assertEqual(self.run_now(),"No new images.")
            self.assertEqual(self.api.inspect_image.call_count,2)
            shutil.copy2(a,self.root/"renamed.png")
            self.assertEqual(self.run_now(),"No new images.")
            self.assertEqual(self.run_now(),"No new images.")
            self.assertEqual(self.api.inspect_image.call_count,3)
            worker.assert_called_once()
            self.assertEqual(worker.call_args.args[1].number,1)
            d.save(self.db,dict(self.cfg,recursive=True,caption=False))
            self.assertIn("Review 2",self.run_now())
            worker.assert_called_once()
        self.assertEqual(len(s.snapshot(self.db,1)["groups"]),1)
        self.assertEqual(len(s.snapshot(self.db,2)["rows"]),1)
        self.assertEqual(s.queue(self.db),[])
        self.assertTrue(a.exists())
        self.assertEqual(self.api.read.call_count,1)

    def test_reservations_and_caption_failure(self):
        d.save(self.db,self.cfg)
        taken=self.image("taken.png","green")
        digest=b.inspect_image(taken)["sha256"]
        with self.db:
            self.db.execute("INSERT INTO jobs(id,state) VALUES('old','uncertain')")
            self.db.execute("INSERT INTO assets(hash,job) VALUES(?,'old')",(digest,))
        self.image("new.png","blue")
        with patch.object(captions,"run",side_effect=ValueError("invalid")):
            self.assertIn("incomplete",self.run_now())
        with patch.object(captions,"run",side_effect=self.save_mock_captions) as worker:
            self.assertIn("Captioned",self.run_now())
            self.assertEqual(self.run_now(),"No new images.")
            worker.assert_called_once()
        self.assertEqual([i["file"] for i in s.snapshot(self.db,1)["rows"]],["new.png"])
        self.assertEqual(self.db.execute("SELECT job FROM assets").fetchall(),[("old",)])

    def test_scheduled_backlog_only(self):
        d.save(self.db,dict(self.cfg,recursive=True,caption=False))
        self.image("a.png","blue")
        self.image("sub/b.png","red")
        self.run_now()
        with patch.object(subprocess,"run"):
            d.save(self.db,dict(self.cfg,enabled=True))
        self.api.read.reset_mock()
        with patch.object(captions,"run",side_effect=self.save_mock_captions) as worker:
            self.assertIn("Review 1 (1)",d.run(self.db,self.api,self.parser,True))
            self.assertEqual(self.run_now(),"No new images.")
            worker.assert_called_once()
        self.api.read.assert_not_called()
        self.assertEqual(self.db.execute("SELECT count(*) FROM reviews").fetchone()[0],1)
        self.assertEqual(sum("caption" in g for g in s.snapshot(self.db,1)["groups"]),1)

    def test_schedule_and_rollback(self):
        with patch.object(subprocess,"run") as task:
            cfg=dict(self.cfg,enabled=True,at="21:37",days=["Tuesday","Friday"],catchup=True)
            d.save(self.db,cfg)
            args=task.call_args.args[0]
            for value in ("21:37","Tuesday,Friday","Enable","Yes"):
                self.assertIn(value,args)
            self.assertNotIn(cfg["folder"],args)
            with self.assertRaises(ValueError):
                d.save(self.db,dict(cfg,at="25:00"))
            task.side_effect=subprocess.CalledProcessError(1,"task")
            with self.assertRaises(subprocess.CalledProcessError):
                d.save(self.db,dict(cfg,at="12:00"))
            self.assertEqual(d.settings(self.db),cfg)
            task.side_effect=None
            d.save(self.db,dict(cfg,enabled=False))
            self.assertIn("Disable",task.call_args.args[0])

    def test_discovery_window(self):
        import tkinter as tk
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("No display")
        self.addCleanup(root.destroy)
        root.withdraw()
        with patch.object(subprocess,"run") as task,patch.object(subprocess,"Popen") as launch:
            child=d.window(self.db,root,str(self.root))
            child.geometry("+5000+5000")
            root.update()
            actions={c["text"]:c for row in child.winfo_children() for c in row.winfo_children()
                     if c.winfo_class()=="Button"}
            actions["Save settings"].invoke()
            task.assert_not_called()
            self.assertFalse(d.settings(self.db)["enabled"])
            actions["Run discovery now"].invoke()
            self.assertEqual(launch.call_args.args[0][-2:],["discovery","--now"])
            child.destroy()

    def test_monitor_backlog_and_completion(self):
        import discovery_monitor as m
        self.assertFalse(m.latest(self.db)["active"])
        d.save(self.db,self.cfg)
        self.image("a.png","blue")
        self.image("sub/b.png","green")
        d.save(self.db,dict(self.cfg,recursive=True))
        samples=[]
        def partial(db,args,*,eligible,progress):
            progress(1,2,0)
            samples.append(m.latest(db))
            captions.save(db,args.number,eligible[1],dict(title="Blue",description="A blue square."),"generated")
            progress(2,2,1)
            samples.append(m.latest(db))
        with patch.object(captions,"run",side_effect=partial):
            self.run_now()
        self.assertTrue(samples[0]["active"])
        self.assertEqual(samples[1]["fraction"],50)
        self.assertIn("1 remaining",samples[1]["counts"])
        end=m.latest(self.db)
        self.assertFalse(end["active"])
        self.assertIn("1 skipped",end["counts"])
        self.assertIn("missing batches 2",end["detail"])
        self.assertIn("Ended",end["stamp"])
        with patch.object(captions,"run",side_effect=self.save_mock_captions):
            self.run_now()
        self.assertEqual(m.latest(self.db)["title"],"Finished")
        self.assertEqual(m.latest(self.db)["fraction"],100)

    def test_monitor_old_record(self):
        import discovery_monitor as m
        import tkinter as tk
        d.save(self.db,dict(self.cfg,caption=False))
        self.image("old.png","red")
        self.run_now()
        with self.db:
            self.db.execute("DELETE FROM discovery_progress")
        self.assertIn("1 missing",m.latest(self.db)["counts"])
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("No display")
        self.addCleanup(root.destroy)
        root.withdraw()
        child=m.window(self.db,root)
        child.geometry("+5000+5000")
        root.update()
        self.assertIn("missing captions",child.title())
        child.destroy()
