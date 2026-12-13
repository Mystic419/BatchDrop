"""Run from source against a freshly built, trusted preview ZIP. No external service."""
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
                self.respond(dict(result=dict(data=dict(json=dict(id=13,imageIds=[91,92],publishedAt="2026-12-13T00:00:00Z")))))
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
        for color in ("green","blue"):
            image=Path(work)/(color+".png")
            Image.new("RGB",(128,128),color).save(image)
            images.append(image)
        plan=b.prepare(images,7,42,"Synthetic","Local test only")
        b.SITE=f"http://127.0.0.1:{http.server_port}"
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            result=asyncio.run(send(plan))
        finally:
            http.shutdown()
        assert result["state"]=="processing" and result["imageIds"]==[91,92]
        import gallery_checks
        monitor=gallery_checks.Monitor(db)
        rows=monitor.due(db,4000000000)
        seen=gallery_checks.probe(rows,lambda route:dict(items=[
            dict(id=i,postId=result["id"]) for i in result["imageIds"]]))
        monitor.record(db,rows,seen,0,4000000000)
        assert db.execute("SELECT state FROM jobs").fetchone()==("published",)
        assert received==[p.read_bytes() for p in images]
        assert len(posts)==1 and posts[0]["publish"] and posts[0]["modelVersionId"]==42
        assert [entry["url"] for entry in posts[0]["images"]]==tokens
        print("Bundled Python, Node and Civitai server passed local two-image publishing test")
    db.close()


def test_zip():
    archive=Path(__file__).parent/"dist/BatchDrop-Windows-x64-Preview-4.zip"
    with tempfile.TemporaryDirectory(prefix="BatchDrop check ") as tmp:
        with zipfile.ZipFile(archive) as z:
            assert z.testzip() is None
            assert not any(n.endswith((".sqlite3",".db",".env",".gguf",".log",".pyc",".pem.key")) for n in z.namelist())
            z.extractall(tmp)
        app=Path(tmp)/"BatchDrop/app"
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC")}
        env.update(PATH=env["SystemRoot"]+"/System32",LOCALAPPDATA=tmp,
                   TCL_LIBRARY=str(app/"python/tcl/tcl8.6"),TK_LIBRARY=str(app/"python/tcl/tk8.6"))
        subprocess.run([str(app/"python/python.exe"),"-B",str(Path(__file__).resolve()),"--inside"],
                       env=env,cwd=app,check=True,timeout=120)


if __name__=="__main__":
    import sys
    smoke() if sys.argv[1:]==["--inside"] else test_zip()
