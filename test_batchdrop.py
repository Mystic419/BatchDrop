import asyncio
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import uuid
from PIL import Image, PngImagePlugin
import batchdrop as b


def limits(remaining=1):
    return {"limits": [dict(id="posts.daily", limit=150, used=150-remaining,
                            remaining=remaining, window="rolling", windowSeconds=86400)]}


class Pilot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = [self.root / f"{i}.png" for i in range(2)]
        for i, path in enumerate(self.files):
            meta = PngImagePlugin.PngInfo()
            meta.add_text("prompt", json.dumps({"node": {"inputs": {"seed": 10+i}}}))
            meta.add_text("resources", '[{"type":"checkpoint","versionId":42}]')
            Image.new("RGB", (4, 4), (100, i, 10)).save(path, pnginfo=meta)
        self.plan = b.prepare(self.files, 7, 42, "Test", "Two images")
        self.db = b.journal(self.root / "test.db")
        self.addCleanup(self.db.close)
        self.calls = []

    def test_post_image_limit(self):
        files=[]
        for i in range(21):
            path=self.root/f"large{i}.png"
            Image.new("RGB",(4,4),(i,2,3)).save(path)
            files.append(path)
        self.assertEqual(len(b.prepare(files[:20],7,42,"Full","Test")["images"]),20)
        with self.assertRaises(b.Stop):
            b.prepare(files,7,42,"Over","Test")

    def test_scan_parameters(self):
        for i, (prompt, seconds) in enumerate([("private", 0), ("private", 1),
                                               ("changed", 2), ("changed", 35)]):
            meta = PngImagePlugin.PngInfo()
            meta.add_text("parameters", prompt + "\nNegative prompt: \nSteps: 8, Seed: 13, "
                          'Model hash: 012345ABCD, Model: Test_fp8, Hashes: {"model":"012345ABCD"}')
            path = self.root / f"{i}.png"
            Image.new("RGB", (4, 4), (i, 0, 0)).save(path, pnginfo=meta)
            os.utime(path, (1700000000, 1700000000 + seconds))
        groups = b.scan(self.root)
        self.assertEqual([len(g["files"]) for g in groups], [2, 1, 1])
        self.assertEqual(groups[0]["model_hash"], ["012345abcd"])
        self.assertEqual(groups[0]["seed"], ["13"])
        self.assertNotIn("private", json.dumps(groups))
        self.assertFalse(b.parameter_hints("Steps: 8, Seed: 1, Model: x, Model hash: bad"))

    def test_unknown_metadata_and_duplicate(self):
        shutil.copy2(self.files[0], self.root / "copy.png")
        groups = b.scan(self.root)
        self.assertEqual(len(groups), 3)
        self.assertFalse(any(g["recognized"] for g in groups))
        self.assertEqual(sum(len(g["duplicates"]) for g in groups), 1)

    async def fake(self, name, args):
        self.calls.append((name, args))
        if name == "upload_image":
            return {"uuid": str(uuid.uuid4())}
        return dict(id=9, imageIds=[81, 82], published=args["publish"],
                    publishedAt="2026-01-01T00:00:00Z" if args["publish"] else None)

    def send(self, publish=False, slots=1, approved=True, call=None):
        return asyncio.run(b.submit(self.db, self.plan, publish, call or self.fake, slots, approved))

    def test_bytes_order_and_metadata(self):
        before = [p.read_bytes() for p in self.files]
        self.assertEqual(self.plan["images"][0]["hints"], {"seed":["10"],"checkpoint version":["42"]})
        self.assertEqual(self.send()["state"], "draft")
        self.assertEqual([base64.b64decode(a["data"]) for _, a in self.calls[:2]], before)
        self.assertEqual([p.read_bytes() for p in self.files], before)
        self.assertEqual(self.calls[-1][1]["modelVersionId"], 42)
        self.assertFalse(self.calls[-1][1]["publish"])

    def test_gallery_all_required(self):
        receipt = self.send(True)
        rows = [{"id":81,"postId":9},{"id":82,"postId":3}]
        self.assertFalse(b.gallery(receipt, lambda _: {"items":rows}))
        rows[1]["postId"] = 9
        self.assertTrue(b.gallery(receipt, lambda _: {"items":rows}))

    def test_gallery_combines_rating_filters(self):
        receipt = self.send(True)
        def fetch(route):
            self.assertIn("modelVersionId=", route)
            return {"items":[{"id":82 if "&nsfw=true" in route else 81,"postId":9}]}
        self.assertTrue(b.gallery(receipt,fetch))

    def test_partial_gallery_full_post(self):
        receipt = self.send(True)
        def fetch(route):
            return {"items": [{"id":81,"postId":9}] + (
                [{"id":82,"postId":9}] if "postId=9" in route else [])}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertFalse(b.gallery(receipt, fetch))
        self.assertIn("1/2. Unconfirmed IDs: [82]", out.getvalue())
        self.assertIn("Public post feed matched 2/2", out.getvalue())

    def test_verify_existing_draft_is_read_only(self):
        self.send()
        changes = self.db.total_changes
        with patch("sys.argv", ["batchdrop.py", "verify", "9"]), \
                patch.dict(b.os.environ, {"LOCALAPPDATA": str(self.root)}), \
                patch.object(b, "journal", return_value=self.db), \
                patch.object(b, "gallery", return_value=True) as lookup, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            b.main()
        lookup.assert_called_once()
        self.assertEqual(lookup.call_args.args[0]["imageIds"], [81, 82])
        self.assertIn("Matched in version feed", out.getvalue())
        self.assertEqual(changes, self.db.total_changes)

    def test_publish_existing_once(self):
        self.send()
        draft = b.stored_draft(self.db, 9)
        calls = []
        async def call(name, args):
            calls.append((name, args))
            return dict(ok=True, id=9, publishedAt="2026-12-12T03:30:00Z")
        for slots, approved in [(0, True), (1, False)]:
            with self.assertRaises(b.Stop):
                asyncio.run(b.publish_existing(self.db, draft, call, slots, approved))
        result = asyncio.run(b.publish_existing(self.db, draft, call, 1, True))
        self.assertEqual(result["imageIds"], [81, 82])
        with self.assertRaises(b.Stop):
            asyncio.run(b.publish_existing(self.db, draft, call, 1, True))
        self.assertEqual(calls, [("publish_post", {"id": 9})])
        self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0], "processing")

    def test_existing_publication_timeout(self):
        self.send()
        async def lost(*args):
            raise TimeoutError()
        with self.assertRaises(b.Stop):
            asyncio.run(b.publish_existing(self.db, b.stored_draft(self.db, 9), lost, 1, True))
        with self.assertRaises(b.Stop):
            b.stored_draft(self.db, 9)
        self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0], "reconcile")
        self.assertEqual(self.db.execute("SELECT count(*) FROM assets").fetchone()[0], 2)

    def test_approval(self):
        with self.assertRaises(b.Stop):
            self.send(approved=False)
        with self.assertRaises(b.Stop):
            self.send(slots=0)
        self.assertFalse(self.calls)

    def test_file_change(self):
        self.files[1].write_bytes(b"changed")
        with self.assertRaises(b.Stop):
            self.send()
        self.assertFalse(self.calls)

    def test_duplicate(self):
        renamed = self.root / "copy.png"
        shutil.copyfile(self.files[0], renamed)
        with self.assertRaises(b.Stop):
            b.prepare([renamed, self.files[0]], 7, 42, "test", "")

    def test_timeout_reopen(self):
        async def lost(name, args):
            await self.fake(name, args)
            if name == "create_post":
                raise TimeoutError()
            return {"uuid":str(uuid.uuid4())}
        with self.assertRaises(b.Stop):
            self.send(call=lost)
        self.db.close()
        self.db = b.journal(self.root / "test.db")
        self.addCleanup(self.db.close)
        self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0], "uncertain")
        with self.assertRaises(b.Stop):
            self.send()
        self.assertEqual(len(self.calls), 3)

    def test_incomplete_receipt(self):
        async def partial(name, args):
            result = await self.fake(name, args)
            result["imageIds"] = [81]
            return result
        self.assertEqual(self.send(call=partial)["state"], "reconcile")

    def test_allowances(self):
        data = limits(150)
        data["limits"].append(dict(id="posts.hourly", limit=2, used=2, remaining=0,
                                   window="rolling", windowSeconds=3600))
        self.assertEqual(b.allowance(data), 0)
        for bad in [{"limits":[]},limits(-1),limits(151)]:
            with self.assertRaises(b.Stop):
                b.allowance(bad)

    def test_limits_cli_read_only(self):
        data = limits(37)
        data["limits"][0].update(label="private", nextAt="private", resetAt="2026-12-12T12:00:00Z")
        with patch("sys.argv", ["batchdrop.py", "limits"]), patch.object(b, "prompt_key", return_value="dummy"), \
                patch.object(b, "read", return_value=data) as fetch, patch.object(b, "journal") as db, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            b.main()
        fetch.assert_called_once_with(b.LIMITS, "dummy")
        db.assert_not_called()
        self.assertIn("Available slots 37", out.getvalue())
        self.assertIn("resetAt 2026-12-12", out.getvalue())
        self.assertNotIn("private", out.getvalue())
        self.assertNotIn("dummy", out.getvalue())

    def test_public_target(self):
        def fetch(route):
            self.assertEqual(route, "model-versions/42")
            return {"id": 42, "modelId": 7, "files": [
                {"hashes": None}, {"hashes": {"AutoV2": "012345ABCD"}},
                {"hashes": {"SHA256": "a" * 64}}]}
        for digest in ("012345abcd", "aaaaaaaaaa"):
            b.verify_hash(7, 42, digest, fetch)
        for digest in ("fffffffffe", "bad"):
            with self.assertRaises(b.Stop):
                b.verify_hash(7, 42, digest, fetch)
        with self.assertRaises(b.Stop):
            b.verify_hash(8, 42, "012345abcd", fetch)

    def test_wrong_model(self):
        with self.assertRaises(b.Stop):
            b.check(self.plan, "dummy", lambda route: {"id":42,"modelId":8})

    def test_423_backlog_quota_only(self):
        sizes = [3]*23 + [2]*177
        self.assertEqual(sum(sizes), 423)
        sent = 0
        for _ in sizes:
            if b.allowance(limits(max(0,150-sent))):
                sent += 1
        self.assertEqual((sent,len(sizes)-sent), (150,50))

    def test_portable_never_uses_system_node_when_missing(self):
        server=self.root/"dist"/"index.js"
        server.parent.mkdir()
        server.touch()
        async def connect():
            async with b.connection(server,"synthetic"):
                self.fail("Unexpected server launch")
        with patch.object(b,"PORTABLE",True),patch.object(b,"NODE",self.root/"absent.exe"):
            with self.assertRaisesRegex(b.Stop,"Bundled Node"):
                asyncio.run(connect())

    def test_real_stdio_with_local_stub(self):
        server = self.root / "dist" / "index.js"
        server.parent.mkdir()
        server.write_text("""
const rl = require('readline').createInterface({input:process.stdin});
rl.on('line', line => {
  const q = JSON.parse(line);
  if (q.id === undefined) return;
  let result = {protocolVersion:q.params?.protocolVersion,capabilities:{tools:{}},
                serverInfo:{name:'offline',version:'1'}};
  if(q.method === 'tools/list') result = {tools:['upload_image','create_post'].map(name=>({name,inputSchema:{type:'object'}}))};
  if(q.method === 'tools/call') {
    const a = q.params.arguments;
    const out = q.params.name === 'upload_image' ? {uuid:require('crypto').randomUUID()} :
      {id:9,imageIds:a.images.map((_,i)=>81+i),published:a.publish,publishedAt:null};
    result = {content:[{type:'text',text:'stub'}],structuredContent:out};
  }
  console.log(JSON.stringify({jsonrpc:'2.0',id:q.id,result}));
});
""", encoding="utf8")
        with patch.object(b, "check", return_value=1), patch.object(b, "read", return_value=limits(0)) as fetch, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            result = asyncio.run(b.live(server,self.db,self.plan,False,"fake-only"))
        fetch.assert_called_once_with(b.LIMITS, "fake-only")
        self.assertIn("1 -> 0", out.getvalue())
        self.assertEqual(result["state"], "draft")

    def test_after_draft_read_failure(self):
        def fail(route, key):
            raise TimeoutError("private")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            b.measure_draft("dummy", 150, fail)
        self.assertIn("Do not repeat", out.getvalue())
        self.assertNotIn("private", out.getvalue())

    def test_unchanged_allowance(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            b.measure_draft("dummy", 150, lambda route, key: limits(150))
        self.assertIn("150 -> 150", out.getvalue())


if __name__ == "__main__":
    unittest.main()
