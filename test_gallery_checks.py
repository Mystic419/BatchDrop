import json
import unittest
from unittest.mock import patch
import batchdrop
import gallery_checks as g


class GalleryTests(unittest.TestCase):
    def setUp(self):
        self.db=batchdrop.journal(":memory:")
        self.addCleanup(self.db.close)
        self.monitor=g.Monitor(self.db)
        self.now=2000000000
        self.db.execute("INSERT INTO jobs(id,state,plan,receipt) VALUES('a','processing',?,?)",
                        (json.dumps(dict(modelVersionId=42,images=[{},{}])),
                         json.dumps(dict(id=3,imageIds=[17,18],modelVersionId=42))))
        self.db.execute("INSERT INTO assets VALUES('hash','a','token')")
        self.db.commit()
        self.rows=self.monitor.due(self.db,self.now)

    def state(self):
        return self.db.execute("SELECT state FROM jobs WHERE id='a'").fetchone()[0]

    def test_manual_confirmation_survives_inflight_and_resume(self):
        g.scheduler.schema(self.db)
        self.monitor.record(self.db,self.rows,set(),0,self.now)
        before=self.db.execute("SELECT receipt,updated FROM jobs").fetchone()
        g.set_manual(self.db,"a",3,"processing")
        for matched in (set(),{"a"}):
            self.monitor.record(self.db,self.rows,matched,0,self.now+600)
            self.assertEqual(self.state(),g.MANUAL)
        self.assertFalse(g.Monitor(self.db).due(self.db,self.now+3*g.DAY))
        self.assertEqual(self.db.execute("SELECT receipt,updated FROM jobs").fetchone(),before)
        self.assertEqual(self.db.execute("SELECT * FROM assets").fetchall(),[("hash","a","token")])
        g.set_manual(self.db,"a",3,g.MANUAL)
        self.assertFalse(self.monitor.due(self.db,self.now+299))
        self.assertEqual(self.monitor.due(self.db,self.now+300),self.rows)
        self.monitor.record(self.db,self.rows,{"a"},0,self.now+300)
        self.assertEqual(self.state(),"published")

    def test_manual_rejects_stale_and_unsafe_states(self):
        g.scheduler.schema(self.db)
        for post in (0,False,"3",4):
            with self.assertRaises(ValueError):
                g.set_manual(self.db,"a",post,"processing")
        for state in ("draft","approved","uncertain","reconcile","held","published","uploading"):
            with self.db:
                self.db.execute("UPDATE jobs SET state=?",(state,))
            for shown in (state,"processing"):
                with self.assertRaises(ValueError):
                    g.set_manual(self.db,"a",3,shown)
            self.assertEqual(self.state(),state)
        self.assertEqual(self.db.execute("SELECT count(*) FROM manual_checks").fetchone()[0],0)

    def test_mixed_ratings_across_pages(self):
        calls=[]
        def feed(route):
            calls.append(route)
            self.assertTrue(route.startswith("images?modelVersionId=42&sort=Newest&limit=100&nsfw=X"))
            if len(calls)==1:
                return dict(items=[dict(postId=3,id=17,nsfwLevel="Soft")],
                            metadata=dict(nextPage="https://example.invalid",nextCursor="feed:123&other=2"))
            self.assertTrue(route.endswith("&cursor=feed%3A123%26other%3D2"))
            return dict(items=[dict(postId=3,id=18)],metadata=dict(nextCursor="more"))
        self.assertEqual(g.recheck(self.db,feed),1)
        self.assertEqual(len(calls),2)
        self.assertEqual(self.state(),"published")
        self.assertEqual(g.recheck(self.db,feed),0)
        self.assertEqual(len(calls),2)

    def test_cursor_cycle_and_incomplete_match_keep_timing(self):
        calls=[]
        def feed(route):
            calls.append(route)
            return dict(items=[dict(postId=3,id=17),dict(postId=4,id=18)],metadata=dict(nextCursor="loop"))
        self.monitor.record(self.db,self.rows,set(),0,self.now)
        original=self.db.execute("SELECT * FROM gallery_checks").fetchall()
        self.assertEqual(g.recheck(self.db,feed),0)
        self.assertEqual(len(calls),4)
        self.assertEqual(self.db.execute("SELECT * FROM gallery_checks").fetchall(),original)
        self.assertEqual(self.state(),"processing")

    def test_recheck_ignores_manual_change_during_fetch(self):
        g.scheduler.schema(self.db)
        def feed(route):
            g.set_manual(self.db,"a",3,"processing")
            return dict(items=[dict(postId=3,id=i) for i in (17,18)])
        self.assertEqual(g.recheck(self.db,feed),0)
        self.assertEqual(self.state(),g.MANUAL)

    def test_recheck_respects_global_cooldown(self):
        error=batchdrop.Stop("slow")
        error.retry_after="600"
        with patch.object(g.time,"time",return_value=self.now):
            with patch.object(batchdrop,"read",side_effect=error) as fetch:
                g.recheck(self.db,fetch)
                g.recheck(self.db,fetch)
                self.assertEqual(fetch.call_count,1)
        self.assertEqual(self.db.execute("SELECT due FROM gallery_checks WHERE job=''").fetchone()[0],self.now+600)
        self.assertEqual(self.state(),"processing")

    def test_partial_and_wrong_post(self):
        def fetch(route):
            self.assertIn("modelVersionId=42&",route)
            return dict(items=[dict(id=17,postId=3),dict(id=18,postId=4)])
        self.assertFalse(g.probe(self.rows,fetch))
        self.monitor.record(self.db,self.rows,set(),0,self.now)
        self.assertEqual(self.state(),"processing")
        again=g.Monitor(self.db)
        self.assertFalse(again.due(self.db,self.now+299))
        self.assertEqual(self.rows,again.due(self.db,self.now+300))

    def test_long_delay_and_recovery(self):
        self.monitor.record(self.db,self.rows,set(),0,self.now)
        self.monitor.record(self.db,self.rows,set(),0,self.now+g.DAY)
        self.assertEqual(self.state(),"check gallery")
        self.assertFalse(self.monitor.due(self.db,self.now+2*g.DAY-1))
        rows=self.monitor.due(self.db,self.now+2*g.DAY)
        matches=g.probe(rows,lambda route:dict(items=[dict(postId=3,id=18 if "nsfw" in route else 17)]))
        self.monitor.record(self.db,rows,matches,0,self.now+2*g.DAY)
        self.assertEqual(self.state(),"published")
        self.assertFalse(self.monitor.due(self.db,self.now+3*g.DAY))
        self.assertEqual(self.db.execute("SELECT * FROM assets").fetchall(),[("hash","a","token")])

    def test_throttled(self):
        error=batchdrop.Stop("slow down")
        error.retry_after="900"
        with patch.object(g.api,"read",side_effect=error),patch.object(g.time,"time",return_value=self.now):
            self.monitor.worker(self.rows)
            self.monitor.active=True
            self.monitor.poll(self.db)
        self.assertEqual(self.state(),"processing")
        self.assertFalse(self.monitor.due(self.db,self.now+899))
        self.assertTrue(self.monitor.due(self.db,self.now+900))

    def test_changed_state_ignored(self):
        for state in ("uncertain","approved","reconcile","draft","published"):
            self.db.execute("UPDATE jobs SET state=?",(state,))
            self.assertFalse(self.monitor.due(self.db,self.now))
            self.monitor.record(self.db,self.rows,{"a"},0,self.now)
            self.assertEqual(self.state(),state)
