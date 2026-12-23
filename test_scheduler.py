import asyncio
import contextlib
from datetime import datetime,timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid
from PIL import Image,PngImagePlugin
import batchdrop as b
import captions
import preparation as p
import scheduler as s
from test_preparation import response
from test_batchdrop import limits


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.db=b.journal(self.folder/"test.db")
        self.addCleanup(self.db.close)
        s.schema(self.db)
        self.now=1900000000
        self.cfg=dict(start=self.now,target=3,interval=15,cycle=2,pause=120,missed="reschedule")
        self.posts=[]
        self.transfers=0
        self.text=dict(title="Example",description="Test image.")
        self.allowed=set()
        clock=patch.object(s.time,"time",side_effect=lambda:self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.calls=0

    def setup_images(self,sizes):
        n=0
        for group,size in enumerate(sizes):
            for _ in range(size):
                meta=PngImagePlugin.PngInfo()
                meta.add_text("parameters",f"Test {group}\nSteps: 10, Seed: {group}, Model hash: 6521ad07be, Model: Test")
                file=self.folder/f"image{n:04}.png"
                Image.new("RGB",(4,4),(n%256,n//256,33)).save(file,pnginfo=meta)
                import os
                os.utime(file,(1700000000+group,)*2)
                n+=1
        self.data=p.discover(self.folder,b.inspect_image)
        self.number=p.resolve(self.db,self.data,lambda _:response())
        s.configure(self.db,self.number,self.cfg)

    def approve(self,i):
        job=s.approve(self.db,self.number,s.snapshot(self.db,self.number),i,
                      dict(self.text,title=str(i)),self.cfg)
        self.allowed.add(job)
        return job

    def fetch(self,route):
        if route!=b.LIMITS:
            return response()
        self.calls+=1
        return limits(5)

    async def send(self,name,args):
        if name=="upload_image":
            self.transfers+=1
            return dict(uuid=str(uuid.uuid4()))
        self.assertEqual(name,"create_post")
        self.assertIs(args["publish"],True)
        self.posts.append((self.now,int(args["title"])))
        return dict(id=len(self.posts),imageIds=list(range(1,len(args["images"])+1)),published=True,
                    publishedAt="2030-03-17T00:00:00Z")

    def step(self,fetch=None,send=None):
        with contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(s.tick(self.db,self.allowed,b,fetch or self.fetch,send or self.send,lambda:self.now))

    def test_approval_reservation_revoke_and_lock(self):
        self.setup_images([2,1])
        self.assertIsNone(self.step())
        self.approve(1)
        with self.assertRaises(ValueError):
            self.approve(1)
        with self.assertRaises(ValueError):
            captions.save(self.db,1,s.snapshot(self.db,1)["groups"][0],self.text,"manual")
        with self.assertRaises(ValueError):
            p.load(self.db,1,"cover",[2])
        s.unapprove(self.db,1,1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM assets").fetchone()[0],0)
        self.assertIsNone(self.step())

    def test_queue_scope_pause_and_changed_source(self):
        self.setup_images([1,1])
        self.approve(1)
        other=self.approve(2)
        self.allowed.remove(other)
        with self.db:
            self.db.execute("UPDATE pacing SET paused=1")
        self.assertIsNone(self.step())
        with self.db:
            self.db.execute("UPDATE pacing SET paused=0")
        (self.folder/"image0000.png").write_bytes(b"changed")
        self.step()
        self.assertEqual(s.states(self.db,1)[1][0],"held")
        self.assertIsNone(self.step())
        self.assertEqual(self.posts,[])
        self.allowed.add(other)
        self.step()
        self.assertEqual(self.posts,[(self.now,2)])

    def test_partial_upload_isolated_by_user(self):
        import review_ui,queue_ui
        root=self.window_root()
        self.setup_images([3,1])
        failed,ready=self.approve(1),self.approve(2)
        async def interrupted(name,args):
            if self.transfers==1:
                raise TimeoutError()
            return await self.send(name,args)
        self.assertIsNone(self.step(send=interrupted))
        self.assertFalse(self.posts)
        self.reopen()
        self.assertEqual(s.partial_upload(self.db,failed),(1,3))
        assets=self.db.execute("SELECT * FROM assets WHERE job=?",(failed,)).fetchall()
        owner=review_ui.Window(root,self.db,1)
        owner.show_queue()
        win=owner.queue_window
        with self.assertRaisesRegex(ValueError,"Set aside"):
            queue_ui.checked(self.db,1,[win.rows[ready]])
        win.tree.selection_set(failed)
        root.update()
        self.assertIn("Request timed out.",win.detail["text"])
        self.assertIn("1/3 confirmed",win.detail["text"])
        self.assertIn("No post requested",owner.guidance)
        self.assertEqual(win.verify["text"],"Set aside")
        win.verify.invoke()
        root.update()
        self.assertEqual(win.rows[failed].state,"set aside")
        self.assertIn("Request timed out.",win.problem["text"])
        self.assertIn("reupload manually",win.problem["text"])
        self.assertFalse(win.session)
        self.assertEqual(self.transfers,1)
        self.assertEqual(self.db.execute("SELECT * FROM assets WHERE job=?",(failed,)).fetchall(),assets)
        with self.assertRaises(ValueError):
            s.unapprove(self.db,1,1)
        win.select_ready()
        self.assertEqual(win.tree.selection(),(ready,))
        self.allowed=queue_ui.checked(self.db,1,[win.rows[ready]])
        win.close()
        self.reopen()
        self.assertEqual(self.step(),900)
        self.now+=900
        self.step()
        self.assertEqual(self.posts,[(self.now,2)])
        self.assertIsNone(self.step())
        self.assertEqual(self.transfers,2)

    def test_legacy_upload_advice_requires_intact_reservations(self):
        self.setup_images([3])
        job=self.approve(1)
        with self.db:
            self.db.execute("UPDATE jobs SET state='set aside'")
            self.db.execute("UPDATE releases SET note='Upload interrupted. 1/3 confirmed. No post requested. Images reserved.'")
            self.db.execute("UPDATE assets SET remote=? WHERE hash=?",(str(uuid.uuid4()),self.data["rows"][0]["sha256"]))
        advice=s.recovery(self.db,1,1)
        self.assertIn("1/3 confirmed",advice)
        self.assertIn("Cause unavailable",advice)
        self.assertIn("reupload manually",advice)
        with self.db:
            self.db.execute("DELETE FROM assets WHERE job=?",(job,))
        self.assertIn("Do not reupload",s.recovery(self.db,1,1))

    def test_upload_http_diagnostics_omit_remote_content(self):
        self.setup_images([1])
        self.approve(1)
        async def rejected(name,args):
            raise b.tool_failure({"error":"Upload PUT failed: 503 confidential response"})
        self.assertIsNone(self.step(send=rejected))
        note=s.states(self.db,1)[1][3]
        self.assertNotIn("confidential",note)
        self.assertIn("HTTP 503",s.recovery(self.db,1,1))
        self.assertFalse(self.posts)

    def test_set_aside_rejects_inconsistent_or_active_jobs(self):
        self.setup_images([3])
        job=self.approve(1)
        for state in ("approved","uploading","creating","reconcile","published"):
            with self.db:
                self.db.execute("UPDATE jobs SET state=?",(state,))
            with self.assertRaises(ValueError):
                s.set_aside(self.db,job,1,1)
        with self.db:
            self.db.execute("UPDATE jobs SET state='uncertain',receipt='{}'")
        self.assertIsNone(s.partial_upload(self.db,job))
        with self.db:
            self.db.execute("UPDATE jobs SET receipt=NULL")
            self.db.execute("UPDATE assets SET remote=? WHERE hash=?",
                            (str(uuid.uuid4()),self.data["rows"][2]["sha256"]))
        self.assertIsNone(s.partial_upload(self.db,job))
        with self.db:
            self.db.execute("DELETE FROM assets")
        self.assertIsNone(s.partial_upload(self.db,job))

    def test_uncertain_does_not_replay(self):
        self.setup_images([2,1])
        self.approve(1)
        self.approve(2)
        async def lost(name,args):
            if name=="create_post":
                raise TimeoutError()
            return await self.send(name,args)
        self.assertIsNone(self.step(send=lost))
        self.reopen()
        self.assertIsNone(self.step())
        self.assertEqual(self.transfers,2)
        self.assertEqual(s.states(self.db,1)[1][0],"uncertain")
        self.assertIn("Do not reupload",s.recovery(self.db,1,1))
        self.assertIn("drafts",s.recovery(self.db,1,1))
        with self.assertRaises(ValueError):
            s.set_aside(self.db,next(iter(s.queue(self.db)))[7],1,1)
        with self.assertRaises(ValueError):
            s.unapprove(self.db,1,1)

    def reopen(self):
        self.db.close()
        self.db=b.journal(self.folder/"test.db")
        self.addCleanup(self.db.close)
        s.schema(self.db)

    def plain_review(self, formats=("png",)):
        for n,fmt in enumerate(formats):
            Image.new("RGB",(8,8),(10*n,20,30)).save(self.folder/f"plain{n}.{fmt}")
        self.data=p.discover(self.folder,b.inspect_image,timestamp_seconds=0)
        self.number=p.resolve(self.db,self.data,self.fail)
        s.configure(self.db,self.number,self.cfg)

    def test_general_formats_merge_order_lock_and_receipt(self):
        import base64, gallery_checks, queue_ui, review_ui
        root=self.window_root()
        self.plain_review(("png","jpg","webp"))
        self.assertEqual([(d,w) for _,d,w in p.assess(self.db,self.data)],[(p.GENERAL,[])]*3)
        win=review_ui.Window(root,self.db,1)
        self.assertEqual(win.gallery.get(),"General Image Post")
        self.assertIn("No model metadata detected",win.model["text"])
        win.merge_button.invoke()
        self.assertEqual(len(win.entries),2)
        win.undo_button.invoke()
        self.assertEqual(len(win.entries),3)
        win.merge_button.invoke()
        win.merge_button.invoke()
        data=p.load(self.db,1,"cover",[3])
        job=self.approve(1)
        with self.assertRaises(ValueError):
            p.load(self.db,1,"gallery",[1,None])
        self.reopen()
        self.assertEqual(queue_ui.posts(self.db,None)[job].kind,"General")
        sent=[]
        async def capture(name,args):
            if name=="upload_image":
                sent.append(base64.b64decode(args["data"]))
            else:
                self.assertEqual(set(args),{"images","title","detail","publish"})
                self.assertEqual(args["detail"],self.text["description"])
                self.assertEqual(len(args["images"]),3)
            return await self.send(name,args)
        routes=[]
        self.step(lambda r:routes.append(r) or limits(),capture)
        self.assertEqual(routes,[b.LIMITS])
        self.assertEqual(sent,[Path(data["rows"][i]["path"]).read_bytes() for i in (2,0,1)])
        monitor=gallery_checks.Monitor(self.db)
        rows=monitor.due(self.db,9999999999)
        self.assertEqual(json.loads(rows[0][1])["url"],b.SITE+"/posts/1")
        self.assertFalse(gallery_checks.probe(rows,lambda _:dict(items=[dict(id=1,postId=2)])))
        def feed(route):
            self.assertIn("images?postId=1&",route)
            return dict(items=[dict(id=i,postId=1) for i in (1,2,3)])
        self.assertEqual(gallery_checks.probe(rows,feed),{job})
        monitor.record(self.db,rows,{job},0,self.now)
        self.assertEqual(s.states(self.db,1)[1][0],"published")
        self.assertTrue(all(w for _,_,w in p.assess(self.db,self.data)))
        win.notify()

    def test_timestamp_split_merge_undo_and_lock(self):
        import review_ui,os
        root=self.window_root()
        for i in range(3):
            path=self.folder/f"set{i}.png"
            Image.new("RGB",(8,8),(i,0,0)).save(path)
            os.utime(path,(1700000000+i,)*2)
        data=p.discover(self.folder,b.inspect_image)
        self.number=p.resolve(self.db,data,self.fail)
        s.configure(self.db,1,self.cfg)
        win=review_ui.Window(root,self.db,1)
        self.assertIn("Grouped by timestamp",win.caption["text"])
        self.assertEqual(str(win.split_button["state"]),"disabled")
        win.set_text(self.text)
        win.preview(2)
        win.split_button.invoke()
        self.assertEqual([g["members"] for g in win.data["groups"]],[[1],[2,3]])
        self.assertEqual(win.values(),self.text)
        self.assertEqual(win.undo_button["text"],"Undo split")
        win.undo_button.invoke()
        self.assertEqual(win.data,data)
        win.preview(3)
        win.split_button.invoke()
        win.merge_button.invoke()
        self.assertEqual(win.data["groups"][0]["members"],[1,2,3])
        self.approve(1)
        win.reload(1)
        self.assertFalse(win.split_button.winfo_manager())
        with self.assertRaises(ValueError):
            p.load(self.db,1,"split",[2])
        win.notify()

    def test_general_merge_limit_duplicates_and_missing_source(self):
        self.plain_review(("png",)*21)
        for i in range(2,21):
            p.load(self.db,1,"merge",[i,1])
        with self.assertRaises(ValueError):
            p.load(self.db,1,"merge",[21,1])
        self.approve(1)
        with self.assertRaises(ValueError):
            self.approve(1)
        (self.folder/"plain0.png").unlink()
        self.step()
        self.assertEqual(self.transfers,0)
        self.assertEqual(s.states(self.db,1)[1][0],"held")

    def test_full_post_review_and_publication(self):
        import review_ui,base64
        root=self.window_root()
        self.setup_images([21])
        self.assertEqual([len(g["members"]) for g in self.data["groups"]],[20,1])
        win=review_ui.Window(root,self.db,1)
        root.geometry("970x620+5000+5000")
        root.deiconify()
        root.update()
        self.assertTrue(win.scroller.winfo_ismapped())
        win.rail.xview_moveto(1)
        root.update()
        self.assertGreater(win.rail.xview()[0],0)
        tile=win.frames[20].winfo_children()[0]
        tile.event_generate("<ButtonPress-1>",x=5,y=5)
        self.assertEqual(win.active,20)
        root.update()
        edge=win.rail.winfo_rootx()+12
        tile.event_generate("<B1-Motion>",x=edge-tile.winfo_rootx(),y=15)
        self.assertIsNotNone(win.drag_timer)
        import time
        deadline=time.monotonic()+5
        while win.rail.xview()[0]>0 and time.monotonic()<deadline:
            root.update()
            time.sleep(.01)
        self.assertEqual(win.rail.xview()[0],0)
        tile.event_generate("<ButtonRelease-1>",x=edge-tile.winfo_rootx(),y=15)
        self.assertIsNone(win.drag_timer)
        root.update()
        self.assertEqual(win.entries[1][0]["members"][0],20)
        self.assertEqual(win.rail.xview()[0],0)
        self.assertFalse(win.entries[1][2])
        win.preview(16)
        win.split_button.invoke()
        self.assertEqual([len(g["members"]) for g in win.data["groups"]],[16,4,1])
        self.assertTrue(all(not flags for _,_,flags in win.entries.values()))
        win.undo_button.invoke()
        self.approve(1)
        calls=[]
        async def capture(name,args):
            calls.append((name,args))
            return await self.send(name,args)
        self.step(send=capture)
        self.assertEqual(self.transfers,20)
        self.assertEqual(len(self.posts),1)
        self.assertEqual(base64.b64decode(calls[0][1]["data"]),Path(self.data["rows"][19]["path"]).read_bytes())
        self.assertEqual(len(calls[-1][1]["images"]),20)
        self.assertEqual(s.states(self.db,1)[1][0],"processing")
        self.assertNotIn(2,s.states(self.db,1))
        win.notify()

    def test_general_defer_restart_and_uncertain(self):
        self.plain_review()
        self.approve(1)
        empty=limits(0)
        empty["limits"][0]["nextAt"]=datetime.fromtimestamp(self.now+450,timezone.utc).isoformat()
        self.assertEqual(self.step(lambda _:empty),450)
        self.assertEqual(self.transfers,0)
        self.now+=450
        self.reopen()
        async def lost(name,args):
            if name=="create_post":
                raise TimeoutError()
            return await self.send(name,args)
        self.assertIsNone(self.step(send=lost))
        self.reopen()
        self.assertIsNone(self.step())
        self.assertEqual(self.transfers,1)
        self.assertEqual(s.states(self.db,1)[1][0],"uncertain")

    def test_mixed_legacy_and_general(self):
        import queue_ui
        self.setup_images([1])
        old=self.approve(1)
        with self.db:
            self.db.execute("UPDATE jobs SET plan=json_remove(plan,'$.destination')")
        self.reopen()
        self.assertEqual(queue_ui.posts(self.db,None)[old].version,42)
        Image.new("RGB",(8,8)).save(self.folder/"new.png")
        data=p.discover(self.folder,b.inspect_image,names=["new.png"])
        self.number=p.resolve(self.db,data,self.fail)
        s.configure(self.db,self.number,self.cfg)
        self.approve(1)
        versions=[]
        async def capture(name,args):
            if name=="create_post":
                versions.append(args.get("modelVersionId","absent"))
            return await self.send(name,args)
        for _ in range(2):
            self.step(send=capture)
            self.now+=60
        self.assertCountEqual(versions,[42,"absent"])
        self.assertFalse(p.is_general(dict(modelId=7,modelVersionId=42)))
        for plan in ({},dict(destination="general",modelId=7),dict(destination="other")):
            with self.assertRaises(ValueError):
                p.is_general(plan)

    def test_general_explicit_conflict_and_stale(self):
        self.setup_images([1])
        self.data["rows"][0]["hints"]["modelId"]=["99"]
        with self.db:
            s.update(self.db,1,self.data)
        with self.assertRaises(ValueError):
            self.approve(1)
        p.load(self.db,1,"gallery",[1,p.GENERAL])
        with self.assertRaises(ValueError):
            s.approve(self.db,1,self.data,1,self.text,self.cfg)
        self.approve(1)
        plan=json.loads(s.queue(self.db)[0][8])
        self.assertTrue(p.is_general(plan))
        self.assertNotIn("modelVersionId",plan)

    def test_stale_and_unresolved(self):
        self.setup_images([1,1])
        self.data["targets"].clear()
        with self.assertRaises(ValueError):
            s.approve(self.db,1,self.data,1,self.text,self.cfg)
        with self.db:
            s.update(self.db,1,self.data)
        with self.assertRaises(ValueError):
            self.approve(1)

    def test_429_and_bounded_reads(self):
        self.setup_images([1])
        self.approve(1)
        def limited(route):
            error=b.Stop("slow down")
            error.status=429
            error.retry_after="600"
            raise error
        self.assertEqual(self.step(limited),600)
        self.reopen()
        self.assertEqual(self.step(),600)
        for _ in range(4):
            self.now+=1000
            self.step(limited)
        self.assertEqual(s.states(self.db,1)[1][0],"held")
        self.assertFalse(self.transfers)

    def test_manual_usage_and_hourly_limit(self):
        self.setup_images([1,1])
        self.approve(1)
        self.approve(2)
        self.step()
        data=limits(127)
        hourly=dict(limits(0)["limits"][0],id="posts.hourly",windowSeconds=3600,
                    nextAt=datetime.fromtimestamp(self.now+450,timezone.utc).isoformat())
        data["limits"].append(hourly)
        self.assertEqual(self.step(lambda r:data if r==b.LIMITS else response()),450)
        self.assertEqual(len(self.posts),1)
        self.now+=450
        self.step()
        self.assertEqual(len(self.posts),2)

    def test_missed_hold(self):
        self.cfg["missed"]="hold"
        self.setup_images([1])
        self.approve(1)
        self.now+=1000
        self.step()
        self.assertEqual(s.states(self.db,1)[1][0],"held")
        self.assertFalse(self.transfers)

    def test_no_post_on_malformed_quota_or_wrong_version(self):
        self.setup_images([1])
        self.approve(1)
        self.assertGreater(self.step(lambda r: {} if r==b.LIMITS else response()),0)
        self.assertFalse(self.transfers)
        self.now+=60
        self.step(lambda r:dict(response(),id=99))
        self.assertEqual(s.states(self.db,1)[1][0],"held")
        self.assertFalse(self.transfers)

    def test_inflight_crash_keeps_reservation(self):
        self.setup_images([1])
        job=self.approve(1)
        with self.db:
            s.claim(self.db,job,json.loads(s.queue(self.db)[0][-1]))
        self.reopen()
        self.assertIsNone(self.step())
        self.assertEqual(s.states(self.db,1)[1][0],"uploading")
        self.assertEqual(self.db.execute("SELECT count(*) FROM assets").fetchone()[0],1)
        self.assertFalse(self.transfers)

    def window_root(self):
        try:
            import tkinter as tk
            import review_ui
        except ImportError:
            self.skipTest("Tk unavailable")
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("No display")
        root.withdraw()
        self.addCleanup(root.destroy)
        return root

    def test_visual_review_controls(self):
        root=self.window_root()
        import review_ui
        self.setup_images([3,2])
        with patch.object(review_ui.messagebox,"showerror",side_effect=AssertionError("unexpected dialog")):
            win=review_ui.Window(root,self.db,1)
            root.update()
            self.assertEqual(len(win.photos),3)
            self.assertEqual(win.approve_button["state"],"disabled")
            win.preview(2)
            self.assertEqual(win.active,2)
            win.title.insert(0,"Sample title")
            win.detail.insert("1.0","Sample description.")
            root.update()
            self.assertEqual(win.approve_button["state"],"normal")
            win.approve_button.invoke()
            root.update()
            self.assertEqual(win.current,2)
            self.assertEqual(len(win.photos),2)
            win.display(1)
            self.assertEqual(win.title["state"],"disabled")
            win.approve_button.invoke()
            self.assertEqual(win.states,{})
            self.assertEqual(win.values()["title"],"Sample title")

    def test_drag_delete_and_timer(self):
        root=self.window_root()
        import review_ui
        self.setup_images([5,1])
        win=review_ui.Window(root,self.db,1)
        root.geometry("970x620+5000+5000")
        root.deiconify()
        root.update()
        self.assertGreaterEqual(win.alert.winfo_height(),win.alert.winfo_reqheight())
        self.assertLessEqual(win.strip.winfo_reqwidth(),win.strip.master.winfo_width())
        win.title_value.set("Pending")
        win.detail.insert("1.0","Test description.")
        tile=win.frames[5].winfo_children()[0]
        tile.event_generate("<ButtonPress-1>",x=5,y=5)
        self.assertEqual(win.frames[5]["bg"],review_ui.MINT)
        self.assertEqual(win.frames[1]["bg"],review_ui.LINE)
        self.assertEqual(win.entries[1][0]["members"][0],1)
        x=win.frames[1].winfo_rootx()-tile.winfo_rootx()+10
        tile.event_generate("<B1-Motion>",x=x,y=15)
        self.assertEqual(win.frames[1]["bg"],review_ui.GOLD)
        tile.event_generate("<ButtonRelease-1>",x=x,y=15)
        root.update()
        self.assertEqual(s.snapshot(self.db,1)["groups"][0]["members"],[5,1,2,3,4])
        self.assertEqual(win.active,5)
        win.frames[5].master.winfo_children()[-1].invoke()
        self.assertEqual(win.active,1)
        self.assertEqual(win.values()["title"],"Pending")
        self.assertTrue(win.changed())
        win.undo_button.invoke()
        self.assertEqual(win.active,5)
        self.assertEqual(win.values()["title"],"Pending")
        win.change(5)
        win.save_button.invoke()
        self.assertEqual(win.status["text"],"Text saved")
        old=win.timer
        win.approve_button.invoke()
        self.assertNotIn(old,root.tk.call("after","info"))
        self.assertEqual(win.status["text"],"Batch 1 approved locally")
        self.assertIn("1 image",win.heading["text"])
        root.after(3150,root.quit)
        root.mainloop()
        self.assertEqual(win.status["text"],"")
        win.change(6)
        self.assertEqual(list(win.entries),[1])
        self.assertEqual(win.frames[1].master.winfo_children()[-1]["state"],"disabled")
        win.undo_button.invoke()
        self.assertEqual(win.active,6)
        self.assertEqual(len(list(self.folder.glob("*.png"))),6)
        win.next()
        self.assertEqual(win.status["text"],"")

    def test_archive_missing_completed_batches(self):
        import review_ui
        root=self.window_root()
        self.setup_images([2,1,1,1,1])
        for i,state in enumerate(("published","verified by me","processing","approved"),1):
            job=self.approve(i)
            with self.db:
                self.db.execute("UPDATE jobs SET state=? WHERE id=?",(state,job))
        before=s.snapshot(self.db,1)
        reservations=self.db.execute("SELECT * FROM assets").fetchall()
        images=sorted(self.folder.glob("*.png"))
        original=images[0].read_bytes()
        for image in images[1:]:
            image.unlink()
        win=review_ui.Window(root,self.db,1)
        self.assertEqual(win.visible,[1,3,4,5])
        self.assertEqual(win.archived,{2})
        win.next()
        self.assertEqual(win.current,3)
        images[0].unlink()
        win.refresh()
        self.assertEqual(win.visible,[3,4,5])
        win.archive_toggle.invoke()
        win.display(2)
        self.assertEqual(win.tree.set("2","state"),"Archived")
        self.assertEqual(win.approve_button["state"],"disabled")
        self.assertEqual(win.values()["title"],"2")
        win.archive_toggle.invoke()
        self.assertEqual(win.current,3)
        images[0].write_bytes(original)
        win.refresh()
        self.assertEqual(win.visible,[1,3,4,5])
        self.assertEqual(s.snapshot(self.db,1),before)
        self.assertEqual(self.db.execute("SELECT * FROM assets").fetchall(),reservations)
        with patch.object(Path,"lstat",side_effect=PermissionError):
            self.assertFalse(review_ui.archived_batches(before,win.states))
        self.assertFalse(review_ui.archived_batches(dict(before,root=str(self.folder/"offline")),win.states))

    def test_archived_only_manual_resume(self):
        import review_ui
        root=self.window_root()
        self.setup_images([1])
        job=self.approve(1)
        win=review_ui.Window(root,self.db,1)
        (self.folder/"image0000.png").unlink()
        with self.db:
            self.db.execute("UPDATE jobs SET state='verified by me' WHERE id=?",(job,))
        win.sync_gallery()
        root.update()
        self.assertIsNone(win.current)
        self.assertEqual(win.next_button["state"],"disabled")
        win.archive_toggle.invoke()
        self.assertEqual(win.current,1)
        win.archive_toggle.invoke()
        with self.db:
            self.db.execute("UPDATE jobs SET state='processing' WHERE id=?",(job,))
        win.sync_gallery()
        self.assertEqual(win.current,1)
        self.assertEqual(win.visible,[1])

    def test_empty_review_undo(self):
        root=self.window_root()
        import review_ui
        self.setup_images([1])
        win=review_ui.Window(root,self.db,1)
        win.change(1)
        root.update()
        self.assertIsNone(win.current)
        self.assertEqual(win.approve_button["state"],"disabled")
        win.undo_button.invoke()
        self.assertEqual(win.active,1)
        win.notify()

    def test_thumbnail_lock_and_slots(self):
        self.setup_images([1,2,1,2])
        original=s.schedule(self.data["groups"],self.cfg)
        self.approve(2)
        data=s.snapshot(self.db,1)
        with self.assertRaises(ValueError):
            s.thumbnail(self.db,1,data,2,2)
        edited=s.thumbnail(self.db,1,data,1,1)
        with self.assertRaises(ValueError):
            s.thumbnail(self.db,1,data,4,5)
        edited=s.thumbnail(self.db,1,edited,4,5)
        self.assertEqual(s.schedule(edited["groups"],self.cfg),{i:original[i] for i in (2,3,4)})
        s.unapprove(self.db,1,2)
        groups=s.snapshot(self.db,1)["groups"]
        self.assertEqual(s.schedule(groups,self.cfg)[3],(1,1,self.now))

    def test_order_reaches_mock_upload(self):
        import base64
        self.setup_images([3])
        old=[p.read_bytes() for p in sorted(self.folder.glob("*.png"))]
        data=s.thumbnail(self.db,1,s.snapshot(self.db,1),1,3,1)
        s.thumbnail(self.db,1,data,1,2)
        self.approve(1)
        sent=[]
        async def record(name,args):
            if name=="upload_image":
                sent.append(base64.b64decode(args["data"]))
            return await self.send(name,args)
        self.step(send=record)
        self.assertEqual(sent,[old[2],old[0]])
        self.assertEqual(old,[p.read_bytes() for p in sorted(self.folder.glob("*.png"))])

    def setup_galleries(self):
        for i in range(2):
            meta=PngImagePlugin.PngInfo()
            meta.add_text("parameters",'prompt\nSteps: 5, Seed: 9, Model hash: 6521ad07be, Model: Test, '
                          'Lora hashes: "Fabric: abcdef123456, Unknown: 0000000000"')
            meta.add_text("resources",json.dumps([dict(type="LoRA",modelVersionId=81,modelId=11)]))
            Image.new("RGB",(8,8),(i,0,0)).save(self.folder/f"{i}.png",pnginfo=meta)
        self.fabric=dict(response("abcdef1234"),model={"type":"LORA","name":"Fabric"},
                         id=80,modelId=10,name="Blue")
        self.fabric["files"][0]["hashes"]["SHA256"]="abcdef123456"+"0"*52
        self.other=dict(id=81,modelId=11,model={"type":"LORA","name":"Light"},name="Sun")
        def lookup(route):
            return {"model-versions/by-hash/6521ad07be":response(),
                    "model-versions/by-hash/abcdef1234":self.fabric,
                    "model-versions/by-hash/0000000000":response("0000000000"),
                    "model-versions/81":self.other}[route]
        self.data=p.discover(self.folder,b.inspect_image)
        self.number=p.resolve(self.db,self.data,lookup,pause=lambda _:None)
        s.configure(self.db,1,self.cfg)

    def test_gallery_selector_and_mock_publication(self):
        root=self.window_root()
        import review_ui
        self.setup_galleries()
        win=review_ui.Window(root,self.db,1)
        root.update()
        self.assertEqual(win.gallery.current(),0)
        self.assertEqual(win.entries[1][1],(7,42))
        self.assertEqual(win.gallery_keys,[None,"lora:abcdef123456","lora:v81",p.GENERAL])
        win.title_value.set("1")
        win.detail.insert("1.0","My caption.")
        win.preview(2)
        for index,expected in [(2,(11,81)),(0,(7,42)),(1,(10,80))]:
            win.gallery.current(index)
            win.gallery.event_generate("<<ComboboxSelected>>")
            root.update()
            self.assertEqual(win.entries[1][1],expected)
            self.assertEqual(win.active,2)
            self.assertEqual(win.values()["description"],"My caption.")
        self.assertIn("Fabric",win.model["text"])
        win.approve_button.invoke()
        self.assertEqual(str(win.gallery["state"]),"disabled")
        with self.assertRaises(ValueError):
            p.load(self.db,1,"gallery",[1,None])
        self.allowed.add(s.queue(self.db)[0][7])
        versions=[]
        async def record(name,args):
            if name=="create_post":
                versions.append(args["modelVersionId"])
            return await self.send(name,args)
        self.step(fetch=lambda r:self.fabric if r=="model-versions/80" else self.fetch(r),send=record)
        self.assertEqual(versions,[80])
        self.assertEqual(self.transfers,2)
        win.notify()

    def test_gallery_shared_identity_and_stale_choice(self):
        self.setup_galleries()
        offline=p.discover(self.folder,b.inspect_image)
        p.resolve(self.db,offline)
        self.assertEqual(len(p.galleries(offline,offline["groups"][0])),2)
        selected=p.load(self.db,1,"gallery",[1,"lora:v81"])
        with self.assertRaises(ValueError):
            p.load(self.db,1,"gallery",[1,None],shown=self.data)
        del selected["rows"][0]["hints"]["lora version"]
        self.assertIsNone(next(p.assess(self.db,selected))[1])
        with self.assertRaises(ValueError):
            p.edit(selected,"gallery",[1,"lora:v81"])
        p.edit(selected,"gallery",[1,None])
        self.assertEqual(next(p.assess(self.db,selected))[1],(7,42))

    def test_changed_lora_or_checkpoint_blocks_transfers(self):
        self.setup_galleries()
        p.load(self.db,1,"gallery",[1,"lora:v81"])
        self.approve(1)
        self.step(fetch=lambda r:dict(self.other,id=99))
        self.assertEqual(s.states(self.db,1)[1][0],"held")
        s.unapprove(self.db,1,1)
        self.approve(1)
        self.step(fetch=lambda r:self.other if r=="model-versions/81" else response("9999999999"))
        self.assertEqual(s.states(self.db,1)[1][0],"held")
        self.assertEqual(self.transfers,0)

    def test_single_isolated_session(self):
        import argparse
        import review_ui
        self.setup_images([1,3])
        first=self.approve(1)
        parser=argparse.ArgumentParser()
        captions.add_commands(parser.add_subparsers(dest="action"))
        files=sorted(self.folder.glob("*.png"))[1:]
        def approve_one(db,number,*,single):
            self.assertTrue(single)
            data=s.snapshot(db,number)
            self.assertEqual([r["file"] for r in data["rows"]],[f.name for f in files])
            s.approve(db,number,data,1,self.text,s.settings(db,number))
        with (patch.object(s.sys.stdin,"isatty",return_value=True),
              patch.object(b,"read",side_effect=AssertionError("unexpected lookup")),
              patch.object(captions,"run"),patch.object(review_ui,"open_review") as window,
              patch.object(b,"prompt_key",return_value=None) as key,
              patch.object(s,"run_session") as run,patch("builtins.input",return_value="PUBLISH 3 1"),
              contextlib.redirect_stdout(io.StringIO())):
            b.single(self.db,files,parser)
            key.assert_not_called()
            run.assert_not_called()
            window.side_effect=approve_one
            b.single(self.db,files,parser)
            run.assert_awaited_once()
            selected=s.snapshot(self.db,3)["groups"][0]["queued"]
            self.assertEqual(run.await_args.args[2],{selected})
            self.assertNotIn(first,run.await_args.args[2])
            self.assertEqual(s.states(self.db,1)[1][0],"approved")
            self.assertEqual(s.states(self.db,3)[1][0],"approved")
            with self.assertRaises(ValueError):
                s.start(self.db,b,only=(2,1))
            with self.assertRaisesRegex(ValueError,"Cancelled"):
                s.start(self.db,b,only=(1,1))
            key.assert_called_once()

    def test_single_never_silently_drops_files(self):
        self.setup_images([1,1])
        files=sorted(self.folder.glob("*.png"))
        with patch.object(s.sys.stdin,"isatty",return_value=True):
            for selection in (files,files[:1]*2,[files[0],self.folder/"missing.png"]):
                with self.assertRaises(b.Stop):
                    b.single(self.db,selection,None)
        self.assertEqual(s.queue(self.db),[])

    def test_afternoon_preview_and_locked_approvals(self):
        root=self.window_root()
        import review_ui
        self.setup_images([3,1])
        owner=review_ui.Window(root,self.db,1)
        owner.schedule_popup()
        root.update()
        def controls():
            popup=root.grab_current()
            return {w.cget("text"):w for w in popup.winfo_children() if w.winfo_class()=="Button"}
        buttons=controls()
        next(w for k,w in buttons.items() if k.startswith("Next 3 PM")).invoke()
        self.assertEqual(s.settings(self.db,1),self.cfg)
        buttons["Save schedule"].invoke()
        self.cfg=s.settings(self.db,1)
        self.assertEqual((self.cfg["target"],self.cfg["interval"]),(100,15))
        self.assertTrue(s.local_time(self.cfg["start"]).endswith("15:00"))
        self.approve(1)
        owner.reload()
        owner.schedule_popup()
        root.update()
        self.assertEqual(list(controls()),["Close"])
        controls()["Close"].invoke()
        owner.notify()

    def test_publish_now_limits_and_scope(self):
        self.cfg.update(start=self.now+86400,cycle=1)
        self.setup_images([2,2,2])
        first,second,other=[self.approve(i) for i in (1,2,3)]
        self.allowed.remove(other)
        original=s.states(self.db,1)[3]
        s.mark(self.db,first,"deferred","Wait",self.now+600,1)
        with self.db:
            s.retime(self.db,1,self.allowed,self.now)
        self.assertEqual(self.step(),600)
        self.assertEqual(self.transfers,0)
        self.now+=600
        self.step()
        self.assertEqual(self.posts,[(self.now,1)])
        self.reopen()
        with self.db:
            s.retime(self.db,1,{second},self.now)
        self.assertEqual(self.step(),900)
        self.now+=900
        self.step()
        self.assertEqual(self.posts[-1],(self.now,2))
        self.assertEqual(s.states(self.db,1)[3],original)

    def test_selected_times_and_cancel(self):
        import review_ui
        root=self.window_root()
        self.setup_images([1,1])
        one,two=self.approve(1),self.approve(2)
        owner=review_ui.Window(root,self.db,1)
        owner.show_queue()
        win=owner.queue_window
        win.tree.selection_set(one)
        root.update()
        win.now.invoke()
        self.assertEqual(win.mode,"now")
        self.assertIsNone(win.session)
        win.cancel()
        win.later.invoke()
        root.update()
        self.assertTrue(win.when.winfo_ismapped())
        win.secret.insert(0,"synthetic")
        win.when.delete(0,"end")
        win.when.insert(0,s.local_time(self.now-120))
        win.start()
        self.assertIsNone(win.session)
        self.assertEqual(s.states(self.db,1)[1][1],self.now)
        future=s.local_time(self.now+3600)
        win.when.delete(0,"end")
        win.when.insert(0,future)
        async def runner(db,api,allowed,key):
            self.seen=allowed
        with patch.object(s,"run_session",runner):
            win.start()
            if win.session:
                win.session.join(5)
            win.refresh()
        self.assertEqual(self.seen,{one})
        self.assertEqual(win.rows[one].due,s.parse_local(future))
        self.assertEqual(win.rows[two].due,self.now)
        win.close()

    def test_publish_now_worker_pauses_and_checks_quota(self):
        import queue_ui
        self.cfg.update(start=self.now+86400,cycle=1)
        self.setup_images([1,1])
        self.approve(1)
        self.approve(2)
        rows=tuple(queue_ui.posts(self.db,1).values())
        worker=queue_ui.Session(self.folder/"test.db",1,rows,"synthetic","now")
        async def runner(db,api,allowed,key):
            self.waits=[await s.tick(db,allowed,b,self.fetch,self.send,lambda:self.now) for _ in range(2)]
        with patch.object(s,"run_session",runner):
            worker.start()
            worker.join(5)
        self.assertFalse(worker.failed)
        self.assertEqual(self.waits,[0,120])
        self.assertEqual(self.calls,1)
        self.assertEqual(self.posts,[(self.now,1)])

    def test_post_links_and_next_check(self):
        import review_ui, gallery_checks
        root=self.window_root()
        self.setup_images([1,1,1,1])
        first,second,third,fourth=[self.approve(i) for i in range(1,5)]
        owner=review_ui.Window(root,self.db,1)
        owner.gallery_monitor=gallery_checks.Monitor(self.db)
        with self.db:
            for job,state,post in [(first,"processing",123),(second,"published",456),
                                   (fourth,"reconcile","https://example.invalid")]:
                self.db.execute("UPDATE jobs SET state=?,receipt=? WHERE id=?",
                    (state,json.dumps(dict(id=post,url="https://example.invalid")),job))
            self.db.execute("INSERT INTO gallery_checks VALUES(?,?,?,?)",(first,self.now,1,self.now+300))
            self.db.execute("INSERT INTO gallery_checks VALUES('',0,0,?)",(self.now+600,))
        owner.show_queue()
        win=owner.queue_window
        win.win.geometry("900x540+4000+4000")
        tree=win.tree
        tree.selection_set(first)
        root.update()
        self.assertIn(s.local_time(self.now+600),win.detail["text"])
        self.assertEqual(win.verify["state"],"normal")
        win.verify.invoke()
        self.assertEqual(tree.set(first,"Status"),"verified by me")
        self.assertEqual(win.verify["text"],"Resume checks")
        self.assertNotIn(first,win.check_times)
        self.assertEqual(win.now["state"],"disabled")
        win.verify.invoke()
        self.assertEqual(tree.set(first,"Status"),"processing")
        self.assertIn(first,win.check_times)
        tree.selection_set(first,third)
        root.update()
        self.assertEqual(win.verify["state"],"disabled")
        self.assertEqual(tree.set(third,"Post"),"")
        self.assertEqual(tree.set(fourth,"Post"),"")
        def click(job):
            x,y,w,h=tree.bbox(job,"Post")
            tree.event_generate("<Motion>",x=x+w//2,y=y+h//2)
            tree.event_generate("<Button-1>",x=x+w//2,y=y+h//2)
            tree.event_generate("<ButtonRelease-1>",x=x+w//2,y=y+h//2)
            root.update()
        with patch("queue_ui.webbrowser.open",return_value=True) as browser:
            for job,post in [(second,456),(first,123)]:
                click(job)
                browser.assert_called_once_with(f"{b.SITE}/posts/{post}")
                browser.reset_mock()
                self.assertEqual(set(tree.selection()),{first,third})
            click(third)
            click(fourth)
            browser.assert_not_called()
        win.close()

    def test_queue_window_mock_worker(self):
        root=self.window_root()
        import review_ui
        self.setup_images([2,1])
        self.cfg["start"]=1
        self.cfg["missed"]="available"
        s.configure(self.db,1,self.cfg)
        first=self.approve(1)
        self.approve(2)
        owner=review_ui.Window(root,self.db,1)
        owner.show_queue()
        win=owner.queue_window
        win.tree.selection_set(first)
        root.update()
        win.confirm()
        @contextlib.asynccontextmanager
        async def connection(*args):
            yield self.send
        with (patch.object(b,"connection",connection),patch.object(b,"read",side_effect=lambda route,*args:self.fetch(route)),
              contextlib.redirect_stdout(io.StringIO())):
            win.secret.insert(0,"synthetic")
            win.start()
            if win.session:
                win.session.join(5)
            win.refresh()
        self.assertEqual(self.transfers,2)
        self.assertEqual(win.rows[first].state,"processing")
        self.assertEqual(win.rows[first].post_id,1)
        self.assertEqual(s.states(self.db,1)[2][0],"approved")
        self.assertTrue(win.close())

    def test_title_ideas_only_change_unsaved_title(self):
        root=self.window_root()
        import review_ui
        self.setup_images([2,1])
        win=review_ui.Window(root,self.db,1)
        win.title_value.set("Old title")
        win.detail.insert("1.0","A blue boat floats.")
        before=s.snapshot(self.db,1)
        with (patch.object(captions,"title_ideas",return_value=["Paper Moon"]) as generate,
              patch.object(review_ui.tk.Menu,"tk_popup",autospec=True) as popup):
            win.ideas_button.invoke()
            root.after(450,root.quit)
            root.mainloop()
            self.assertEqual(generate.call_args.args[0],"A blue boat floats.")
            popup.call_args.args[0].invoke(0)
        self.assertEqual(win.values(),dict(title="Paper Moon",description="A blue boat floats."))
        self.assertEqual(s.snapshot(self.db,1),before)
        win.approve()
        win.display(1)
        self.assertEqual(win.ideas_button["state"],"disabled")
        win.notify()

    def test_queue_window_session_scope_and_pause(self):
        root=self.window_root()
        import review_ui
        import threading
        self.setup_images([3,1,1])
        first=self.approve(1)
        second=self.approve(2)
        owner=review_ui.Window(root,self.db,1)
        owner.show_queue()
        win=owner.queue_window
        root.update()
        self.assertEqual(win.review["state"],"disabled")
        win.select.invoke()
        root.update()
        self.assertEqual(set(win.tree.selection()),{first,second})
        win.group.current(1)
        win.group.event_generate("<<ComboboxSelected>>")
        root.update()
        self.assertEqual(win.number,1)
        self.assertFalse(win.tree.selection())
        win.select.invoke()
        root.update()
        self.assertEqual(set(win.tree.selection()),{first,second})
        win.tree.selection_remove(second)
        root.update()
        self.assertEqual(win.tree.selection(),(first,))
        win.review.invoke()
        self.assertEqual(len(win.pending),1)
        self.approve(3)
        started=threading.Event()
        release=threading.Event()
        observed=[]
        async def runner(db,api,allowed,key):
            observed.append((allowed,len(s.queue(db))))
            started.set()
            release.wait(5)
            observed.append(db.execute("SELECT paused FROM pacing").fetchone()[0])
        with patch.object(s,"run_session",runner):
            win.secret.insert(0,"synthetic")
            win.publish.invoke()
            worker=win.session
            try:
                self.assertTrue(started.wait(3))
                self.assertFalse(win.close())
                self.assertEqual(win.secret.get(),"")
                win.pause.invoke()
                self.assertTrue(win.paused)
            finally:
                release.set()
                worker.join(5)
            self.assertIsNone(worker.key)
            win.refresh()
            win.pause.invoke()
            self.assertFalse(win.paused)
            self.assertIsNone(win.session)
        self.assertEqual(observed,[(frozenset({first}),3),1])
        self.assertTrue(win.close())

    def test_queue_window_stale_selection_and_cancel(self):
        root=self.window_root()
        import review_ui
        self.setup_images([1,1])
        self.approve(1)
        owner=review_ui.Window(root,self.db,1)
        owner.show_queue()
        win=owner.queue_window
        win.select_ready()
        root.update()
        with patch("queue_ui.Session") as worker:
            win.confirm()
            win.secret.insert(0,"synthetic")
            win.cancel()
            self.assertEqual(win.secret.get(),"")
            win.confirm()
            win.secret.insert(0,"synthetic")
            s.unapprove(self.db,1,1)
            win.start()
            self.assertFalse(win.rows)
            self.assertFalse(win.pending)
            worker.assert_not_called()
        self.assertTrue(win.close())

    def test_423_image_rolling_restart(self):
        self.cfg.update(target=100,cycle=10)
        sizes=[3]*23+[2]*177
        self.setup_images(sizes)
        slots=s.schedule(self.data["groups"],self.cfg)
        waves={}
        for i,(_,wave,_) in slots.items():
            waves[wave]=waves.get(wave,0)+sizes[i-1]
        self.assertEqual(list(waves.values()),[99,100,100,100,24])
        for i in range(1,201):
            self.approve(i)
        def rolling(route):
            if route!=b.LIMITS:
                return response()
            live=[t for t,_ in self.posts if self.now-t<86400]
            self.assertLessEqual(len(live),150)
            data=limits(150-len(live))
            if len(live)==150:
                data["limits"][0]["nextAt"]=datetime.fromtimestamp(live[0]+86400,timezone.utc).isoformat()
            return data
        reopened=False
        for _ in range(350):
            wait=self.step(rolling)
            if wait is None:
                break
            if wait>3600 and not reopened:
                self.assertEqual(len(self.posts),150)
                self.reopen()
                self.assertEqual(self.step(rolling),wait)
                reopened=True
            self.now+=wait
        self.assertTrue(reopened)
        self.assertEqual(self.transfers,423)
        self.assertEqual([i for _,i in self.posts],list(range(1,201)))
        self.assertGreaterEqual(self.posts[150][0]-self.posts[0][0],86400)
        for i in range(10,200,10):
            self.assertGreaterEqual(self.posts[i][0]-self.posts[i-1][0],120)
