"""Run from source against a freshly built, trusted release ZIP. No external service."""
from pathlib import Path
import os
import subprocess
import tempfile
import zipfile


def smoke():
    import asyncio
    import json
    import sys
    import threading
    import tkinter as tk
    import uuid
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from unittest.mock import patch
    from PIL import Image
    import batchdrop as b
    import desktop, win32cred, win32gui, pywintypes
    assert desktop.VERSION=="1.0.1"
    assert b.PORTABLE and not b.CAPTION_TEST
    assert all(Path(p).resolve().is_relative_to(Path.cwd()) for p in sys.path)
    db=b.journal(":memory:")
    # Exercise the same native timestamp conversion used by CredRead without opening the vault.
    def local_record(*args):
        stamp=pywintypes.DosDateTimeToTime(0x5821,0)
        assert stamp.year==2024 and stamp.tzinfo is not None
        return dict(LastWritten=stamp,CredentialBlob="synthetic".encode("utf-16-le"))
    with patch.object(win32cred,"CredRead",side_effect=local_record),patch("startup.registration",return_value=False):
        root=tk.Tk()
        root.withdraw()
        app=desktop.Desktop(root,db)
        root.geometry("990x690+5000+5000")
        root.deiconify()
        app.go("Settings")
        assert app.api_keys.saved and not app.api_keys.key.get()
        with patch.object(b,"read",return_value={"limits":[dict(id="posts.daily",used=0,limit=5,
                remaining=5,window="rolling",windowSeconds=86400)]}) as read:
            app.api_keys.test.invoke()
            root.after(550,root.quit)
            root.mainloop()
            read.assert_called_once_with(b.LIMITS,"synthetic")
            assert "Connected" in app.message["text"]
        app.go("Dashboard")
        app.about()
        root.update()
        assert app.support_button.winfo_ismapped()
        app.close()
    print("Isolated UI and Windows dependencies OK",flush=True)
    received=[]
    tokens=[]
    posts=[]
    class Local(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def respond(self,data):
            out=json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path=="/api/v1/image-upload":
                tokens.append(str(uuid.uuid4()))
                self.respond(dict(id=tokens[-1],uploadURL=b.SITE+"/bytes"))
            elif self.path=="/api/trpc/post.createWithImages":
                posts.append(body["json"])
                self.respond(dict(result=dict(data=dict(json=dict(id=13,imageIds=list(range(91,111)),publishedAt="2026-12-13T00:00:00Z")))))
            else:
                self.send_error(404)
        def do_PUT(self):
            assert self.path=="/bytes" and not self.headers.get("Authorization")
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.respond({})
    server=Path.cwd()/"civitai-mcp-server/dist/index.js"
    async def send(plan):
        async with b.connection(server,uuid.uuid4().hex) as call:
            return await b.submit(db,plan,True,call,1,approved=True)
    with tempfile.TemporaryDirectory() as work,ThreadingHTTPServer(("127.0.0.1",0),Local) as http:
        images=[]
        for index in range(20):
            image=Path(work)/f"{index:02}.png"
            Image.new("RGB",(128,128),(index,64,128)).save(image)
            images.append(image)
        plan=b.prepare(images,7,42,"Synthetic","Local test only")
        b.SITE=f"http://127.0.0.1:{http.server_port}"
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            result=asyncio.run(send(plan))
        finally:
            http.shutdown()
        assert result["state"]=="processing" and result["imageIds"]==list(range(91,111))
        import gallery_checks
        assert (Path.cwd().parent/"Recheck gallery.cmd").is_file()
        monitor=gallery_checks.Monitor(db)
        rows=monitor.due(db,4000000000)
        seen=gallery_checks.probe(rows,lambda route:dict(items=[
            dict(id=i,postId=result["id"]) for i in result["imageIds"]]))
        monitor.record(db,rows,seen,0,4000000000)
        assert db.execute("SELECT state FROM jobs").fetchone()==("published",)
        assert received==[p.read_bytes() for p in images]
        assert len(posts)==1 and posts[0]["publish"] and posts[0]["modelVersionId"]==42
        assert [entry["url"] for entry in posts[0]["images"]]==tokens
        print("Bundled Python, Node and Civitai server passed local 20-image publishing test")
    db.close()


def schedule_smoke(restart, native):
    """Two independent packaged processes share only an isolated test profile."""
    import time
    import tkinter as tk
    import uuid
    from contextlib import asynccontextmanager, ExitStack
    from unittest.mock import patch
    from PIL import Image, PngImagePlugin
    import batchdrop as b
    import desktop, scheduler as s, preparation, tray

    home=Path(os.environ["LOCALAPPDATA"])
    if not b.PORTABLE or not (home/"schedule-test.marker").is_file() or home != Path.cwd().parents[1]:
        raise RuntimeError("Run via test_zip in a disposable extraction")
    db=b.journal(home/"schedule-test.sqlite3")
    s.schema(db)
    version=dict(modelId=7,id=42,model=dict(type="Checkpoint",name="Example"),
                 files=[dict(type="Model",hashes=dict(AutoV2="6521AD07BE"))])
    def read(route,*args):
        if route==b.LIMITS:
            return dict(limits=[dict(id="posts.daily",used=0,limit=5,
                remaining=5,window="rolling",windowSeconds=86400)])
        assert route=="model-versions/42"
        return version

    calls=[]
    @asynccontextmanager
    async def publisher(*args):
        async def send(name,params):
            import base64
            calls.append((name,time.time()))
            assert not restart and app.hidden and calls[-1][1]>=due
            if name=="upload_image":
                assert base64.b64decode(params["data"])==expected
                return {"uuid":str(uuid.uuid4())}
            assert name=="create_post" and params["title"]=="Selected" and params["publish"]
            return dict(id=13,imageIds=[91],published=True,publishedAt="2026-12-13T00:00:00Z")
        yield send

    if not restart:
        folder=home/"fixtures"
        folder.mkdir()
        for n,color in enumerate(("blue","green")):
            meta=PngImagePlugin.PngInfo()
            meta.add_text("parameters",f"Test {n}\nSteps: 10, Seed: {n}, Model hash: 6521ad07be, Model: Test")
            Image.new("RGB",(128,128),color).save(folder/f"{n}.png",pnginfo=meta)
        data=preparation.discover(folder,b.inspect_image)
        number=preparation.resolve(db,data,lambda _:version)
        cfg=dict(start=int(time.time())-60,target=100,interval=15,cycle=10,pause=120,missed="reschedule")
        s.configure(db,number,cfg)
        for n,title in enumerate(("Unselected","Selected"),1):
            selected=s.approve(db,number,s.snapshot(db,number),n,
                               dict(title=title,description="Test image."),cfg)
        expected=Path(data["rows"][data["groups"][1]["members"][0]-1]["path"]).read_bytes()

    with ExitStack() as stack:
        stack.enter_context(patch.object(b,"SITE","http://127.0.0.1:1"))
        stack.enter_context(patch.object(b,"connection",publisher))
        stack.enter_context(patch.object(b,"read",read))
        stack.enter_context(patch("api_settings.win32cred",None))
        stack.enter_context(patch("startup.registration",return_value=False))
        stack.enter_context(patch("tkinter.messagebox.showerror",side_effect=AssertionError("UI error")))
        stack.enter_context(patch.object(tray.Tray,"notify"))
        if not native:
            stack.enter_context(patch.object(tray.gui,"Shell_NotifyIcon"))
        root=tk.Tk()
        root.geometry("+5000+5000")
        errors=[]
        root.report_callback_exception=lambda kind,*_:errors.append(kind)
        app=desktop.Desktop(root,db,with_tray=True,start_in_tray=restart)
        assert app.tray, "Windows tray unavailable"
        if not restart:
            app.go("Publishing")
            q=app.queue
            q.tree.selection_set(selected)
            root.update()
            due=(int(time.time())//60+1)*60
            if due-time.time()<8:
                due+=60
            q.later.invoke()
            q.when.delete(0,"end")
            q.when.insert(0,s.local_time(due))
            q.secret.insert(0,"synthetic")
            q.publish.invoke()
            assert q.session
            app.hide()
            print("Testing tray schedule, seconds to deadline:",round(due-time.time()),flush=True)
        else:
            due=time.time()+6
        deadline=time.monotonic()+100
        while time.monotonic()<deadline:
            root.update()
            assert not errors and app.hidden and root.state()=="withdrawn"
            if restart:
                assert not calls and not (app.queue and app.queue.session)
                if time.time()>=due:
                    break
            elif q.session is None:
                break
            elif time.time()<due:
                assert not calls
            time.sleep(0.05)
        else:
            raise AssertionError("Schedule test timed out")
        assert [name for name,_ in calls]==([] if restart else ["upload_image","create_post"])
        assert db.execute("SELECT batch,state FROM jobs JOIN releases ON id=job ORDER BY batch").fetchall()==[
            (1,"approved"),(2,"processing")]
        if not restart:
            other=preparation.resolve(db,preparation.discover(folder,b.inspect_image),lambda _:version)
            app.refresh()
            app.restore()
            root.update()
            app.go('Review')
            for target in (other,number):
                app.picker.current(list(app.items).index(target))
                app.picker.event_generate("<<ComboboxSelected>>")
                root.update()
                assert not errors and app.number==app.editor.number==target
                assert q.number is None and q.last_session=={selected}
                assert not q.session and not q.pending and len(calls)==2
            print("Review selector switched both ways after tray publishing",flush=True)
        app.cleanup_tray()
        app.hidden=False
        app.close()
        db.close()
    print("Restart stayed idle" if restart else "One selected upload and post after deadline",flush=True)


def test_zip(native=False):
    archive=Path(__file__).parent/"dist/BatchDrop-Windows-x64-1.0.1.zip"
    with tempfile.TemporaryDirectory(prefix="BatchDrop check ") as tmp:
        with zipfile.ZipFile(archive) as z:
            assert z.testzip() is None
            names=z.namelist()
            assert len(names)==len(set(names))
            import certifi
            for n in names:
                if n=="BatchDrop/app/python/certifi/cacert.pem":
                    # This is the pinned dependency's public CA bundle.
                    assert z.read(n)==Path(certifi.where()).read_bytes()
                    assert b"PRIVATE KEY" not in z.read(n)
                    continue
                p=Path(n)
                assert n.startswith("BatchDrop/") and ".." not in p.parts and ":" not in n
                assert not p.name.lower().startswith(".env")
                assert not n.lower().endswith((".sqlite3",".db",".gguf",".log",".pyc",".pem",".key"))
                assert not set(p.parts).intersection({".git",".workspace","samples","local-ai","private-backups"})
            for doc in ("LICENSE","README.md","RELEASE_NOTES.md","THIRD_PARTY.md"):
                assert z.read("BatchDrop/"+doc)==Path(__file__).with_name(doc).read_bytes()
            for n in ("python/LICENSE.txt","python/pywin32-license.txt","node/LICENSE.txt",
                      "civitai-mcp-server/LICENSE","civitai-mcp-server/NOTICES.txt",
                      "python/pillow-12.1.1.dist-info/licenses/LICENSE"):
                assert z.getinfo("BatchDrop/app/"+n).file_size>0
            markers=[Path(tmp)/"BatchDrop/app/local-ai"/d/"preserve.test" for d in ("models","runtime")]
            for marker in markers:
                marker.parent.mkdir(parents=True,exist_ok=True)
                marker.write_bytes(b"keep")
            z.extractall(tmp)
            assert all(marker.read_bytes()==b"keep" for marker in markers)
        app=Path(tmp)/"BatchDrop/app"
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC")}
        env.update(PATH=env["SystemRoot"]+"/System32",LOCALAPPDATA=tmp,
                   TCL_LIBRARY=str(app/"python/tcl/tcl8.6"),TK_LIBRARY=str(app/"python/tcl/tk8.6"))
        (Path(tmp)/"schedule-test.marker").touch()
        for phase in ("--inside","--scheduled","--restart"):
            subprocess.run([str(app/"python/python.exe"),"-B",str(Path(__file__).resolve()),phase,
                            *(["--native-tray"] if native else [])],env=env,cwd=app,check=True,timeout=120)


if __name__=="__main__":
    import sys
    native="--native-tray" in sys.argv
    if "--inside" in sys.argv:
        smoke()
    elif "--scheduled" in sys.argv or "--restart" in sys.argv:
        schedule_smoke("--restart" in sys.argv,native)
    else:
        test_zip(native)
