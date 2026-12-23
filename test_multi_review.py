"""Offline tests. Run with python -B -m unittest test_multi_review from source."""
import asyncio, json, unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
import batchdrop, scheduler as s, queue_ui as q, desktop, gallery_checks

class MultiReview(unittest.TestCase):
    def setUp(self):
        self.db=db=batchdrop.journal(":memory:")
        self.addCleanup(db.close)
        s.schema(db)
        self.monitor=gallery_checks.Monitor(db)
        for name,n,b,state in [('a',5,1,'approved'),('b',8,1,'deferred'),('c',9,1,'approved'),
                ('d',9,2,'processing'),('e',9,3,'held'),('f',5,2,'published')]:
            self.add(name,n,b,state)
        self.rows=q.posts(db,None)
        self.selection=tuple(p for p in self.rows.values() if p.state in q.READY)
        self.ids=q.checked(db,None,self.selection)

    def add(self,name,n,b,state,wave=1):
        plan=dict(images=[dict(sha256=name,hints=dict(model_hash=['hash']))],root='mock',modelId=1,modelVersionId=2,title=name)
        with self.db as db:
            db.execute('INSERT INTO jobs(id,state,plan,receipt) VALUES(?,?,?,?)',(name,state,json.dumps(plan),
                '{"id":15}' if state in ('processing','published') else None))
            db.execute('INSERT INTO releases(job,review,batch,due,wave,position) VALUES(?,?,?,?,?,?)',(name,n,b,1000,wave,b))
            db.execute('INSERT INTO assets(hash,job) VALUES(?,?)',(name,name))

    def test_select(self):
        self.assertEqual(self.ids,set('abc'))
        self.assertEqual(list(q.posts(self.db,5)),['a','f'])
        self.assertEqual(set(self.monitor.check_times(self.db,None)),{'d'})
        self.assertFalse(self.monitor.check_times(self.db,5))
        with self.assertRaises(ValueError):q.checked(self.db,9,self.selection)
        self.assertEqual(q.checked(self.db,9,[self.rows['c']]),{'c'})

    def test_retime(self):
        self.add('g',5,3,'approved',2)
        self.add('h',5,4,'approved')
        self.db.execute("UPDATE releases SET retry=4000 WHERE job='b'")
        self.db.execute("UPDATE pacing SET until_at=1200")
        self.db.execute("INSERT INTO schedules VALUES(8,?)",(json.dumps(dict(s.settings(self.db,8),interval=3)),))
        with self.db:s.retime(self.db,None,self.ids|{'g','h'},1100)
        self.assertEqual({j:p.due for j,p in q.posts(self.db,None).items()},
            dict(a=1200,h=1200,g=2100,b=4000,c=4180,d=1000,e=1000,f=1000))

    def test_scope_and_stale(self):
        with self.db:s.retime(self.db,5,{'a'},1250)
        self.assertEqual(q.posts(self.db,None)['c'].due,1000)
        with self.assertRaises(ValueError):q.checked(self.db,None,self.selection)
        with self.assertRaises(ValueError):
            with self.db:s.retime(self.db,None,{'a','d'},2000)
        self.assertEqual(q.posts(self.db,None)['a'].due,1250)

    def test_blockers(self):
        for state in q.BUSY:
            self.db.execute("UPDATE jobs SET state=? WHERE id='e'",(state,))
            with self.assertRaises(ValueError):q.checked(self.db,5,[self.rows['a']])
        self.db.execute('UPDATE pacing SET paused=1')
        with self.assertRaisesRegex(ValueError,'pause'):q.checked(self.db,None,self.selection)

    def test_session(self):
        self.add('new',4,1,'approved')
        seen=[]
        async def submit(db,plan,*args,reserved,**kw):
            with db:
                s.claim(db,reserved,plan)
                s.finish(db,reserved)
                db.execute("UPDATE jobs SET state='processing' WHERE id=?",(reserved,))
            seen.append(reserved)
            return dict(state='processing',url='mock')
        api=SimpleNamespace(LIMITS='limit',allowance=lambda data:10,submit=submit)
        with patch.object(s.captions,'pixels'),patch.object(s.preparation,'match',return_value=dict(model=1,version=2)):
            for expected in [0,0,0,None]:
                self.assertEqual(asyncio.run(s.tick(self.db,self.ids,api,lambda route:{},None,lambda:1000)),expected)
        self.assertEqual(seen,list('abc'))
        self.assertEqual(self.db.execute('SELECT sent FROM pacing').fetchone()[0],3)
        self.assertEqual(q.posts(self.db,None)['new'].state,'approved')

    def test_controls(self):
        win=q.QueueWindow.__new__(q.QueueWindow)
        win.db=self.db
        win.tree=Mock()
        win.session=None
        win.pending=()
        win.rows=self.rows
        win.select_ready()
        win.tree.selection_set.assert_called_with(list('abc'))
        win.group=Mock()
        win.group.get.return_value='Review 5'
        win.tree.selection.return_value=('a','b')
        win.notify=Mock()
        win.heading=Mock()
        win.refresh=Mock()
        win.change_scope()
        self.assertEqual(win.number,5)
        win.rows=q.posts(self.db,win.number)
        win.select_ready()
        win.tree.selection_set.assert_called_with(['a'])
        win.use_saved=Mock()
        win.secret=Mock()
        win.use_saved.get.return_value=True
        win.key_mode()
        win.secret.delete.assert_called_once_with(0,'end')
        win.secret.configure.assert_called_with(state='disabled')
        win.use_saved.get.return_value=False
        win.key_mode()
        win.secret.configure.assert_called_with(state='normal')
        win.secret.focus_set.assert_called_once()

    def test_help(self):
        with patch.object(desktop.messagebox,'showinfo') as popup:
            for page in desktop.PAGES:
                desktop.Desktop.how_to(SimpleNamespace(root=None,page=page))
                self.assertIn(page,popup.call_args.args[0])
                if page=="Discovery":
                    self.assertIn("Run missed scan when available",popup.call_args.args[1])
                    self.assertIn("ComfyUI",popup.call_args.args[1])
                if page=="Review":
                    for control in ("Grouped by timestamp","first position","20 images","Merge next","Split here","Undo split","Undo merge"):
                        self.assertIn(control,popup.call_args.args[1])
                if page=="Settings":
                    for detail in ("Timestamp grouping","last modified","1 to 30 seconds","default 5","new scans"):
                        self.assertIn(detail,popup.call_args.args[1])
            self.assertEqual(popup.call_count,5)

    def test_no_allowance(self):
        api=SimpleNamespace(LIMITS='limit',allowance=lambda data:0,submit=Mock())
        with patch.object(s.captions,'pixels'),patch.object(s.preparation,'match',return_value=dict(model=1,version=2)),patch.object(s,'next_slot',return_value=1500):
            wait=asyncio.run(s.tick(self.db,self.ids,api,lambda route:{},None,lambda:1000))
        self.assertEqual(wait,500)
        self.assertEqual(q.posts(self.db,None)['a'].retry,1500)
        api.submit.assert_not_called()

    def test_worker(self):
        import tempfile, pathlib, sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory(dir=pathlib.Path(__file__).parent) as tmp:
            path=pathlib.Path(tmp)/'mock.sqlite3'
            with closing(sqlite3.connect(path)) as target:
                self.db.backup(target)
                with patch.object(s,'run_session') as runner:
                    worker=q.Session(path,None,self.selection,'dummy',2500)
                    worker.start()
                    worker.join(5)
                    self.assertFalse(worker.is_alive() or worker.failed)
                    self.assertIsNone(worker.key)
                    self.assertEqual(runner.await_args.args[2],self.ids)
                    self.assertEqual([p.due for p in q.posts(target,None).values() if p.job in self.ids],[2500,3400,4300])
                    stale=q.Session(path,None,self.selection,'dummy','now')
                    stale.run()
                    self.assertTrue(stale.failed)
                    self.assertEqual(runner.await_count,1)

    def test_confirmation(self):
        w=q.QueueWindow.__new__(q.QueueWindow)
        w.rows=self.rows
        w.number=None
        w.db=self.db
        for attr in 'tree actions notify restore_key_mode form publish warning use_saved saved_choice secret when timing'.split():
            setattr(w,attr,Mock())
        w.tree.selection.return_value=('a','b','c')
        for mode in ('queue','now','later'):
            w.confirm(mode)
            self.assertEqual(w.pending,self.selection)
            self.assertIn('reviews 5, 8, 9',w.warning.configure.call_args.kwargs['text'])
