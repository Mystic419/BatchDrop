import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock

from PIL import Image, PngImagePlugin
import batchdrop as b
import preparation as p


def response(digest="6521ad07be"):
    return {"modelId": 7, "id": 42, "model": {"type": "Checkpoint", "name": "Example"},
            "files": [{"type": "Model", "hashes": {"AutoV2": digest.upper()}}]}


class Preparation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = b.journal(self.root / "local.db")
        self.addCleanup(self.db.close)

    def image(self, i, batch=1, digest="6521ad07be", folder=None):
        path = (folder or self.root) / f"image_{i:04}.png"
        meta = PngImagePlugin.PngInfo()
        meta.add_text("parameters", f"private prompt {batch}\nSteps: 12, Seed: {batch}, Model hash: {digest}, Model: Moss")
        Image.new("RGB", (3, 3), (i%256, i//256, 0)).save(path, pnginfo=meta)
        ts = 1700000000 + batch*300
        os.utime(path, (ts, ts))
        return path

    def scan(self, recursive=False):
        return p.discover(self.root, b.inspect_image, recursive)

    def output(self, name, offset, size=(8,8), **metadata):
        path=self.root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        info=PngImagePlugin.PngInfo()
        for key,value in metadata.items():
            info.add_text(key,value)
        Image.new("RGB",size,(int(offset*10)%255,0,0)).save(path,pnginfo=info)
        os.utime(path,(1700000000+offset,)*2)

    def test_comfy_native_and_conflicting_records(self):
        records=dict(prompt='{"input":{"seed":42,"text":"private"}}',workflow='{"nodes":[1]}')
        for i in range(3):
            self.output(f"ComfyUI_{i:05}_.png",i/4,**records)
        self.output("ComfyUI_00003_.png",1,**dict(records,workflow='{"nodes":[2]}'))
        self.output("ComfyUI_00004_.png",2,**dict(records,prompt='{"seed":43}'))
        self.output("ComfyUI_00005_.png",3,prompt=records["prompt"])
        self.output("ComfyUI_00006_.png",4,prompt=records["prompt"])
        data=p.discover(self.root,b.inspect_image,timestamp_seconds=0)
        self.assertEqual([g["members"] for g in data["groups"]],[[1,2,3],[4],[5],[6],[7]])
        self.assertEqual(data["groups"][0]["grouping"],"ComfyUI")
        self.assertNotIn("private",str(data))
        self.assertEqual(next(p.assess(self.db,data))[1:],(p.GENERAL,[]))

    def test_comfy_window_cap_and_parameter_priority(self):
        records=dict(prompt='{"seed":1}',workflow='{"nodes":[1]}')
        for n,t in enumerate([0,10,30,31,32,33,34,35,36]):
            self.output(f"a{n}.png",t,**records)
        for n in range(2):
            self.output(f"x{n}.png",40+n,**records,
                        parameters=f"Steps: 2, Seed: {n}, Model hash: 6521ad07be, Model: Test")
        self.assertEqual([len(g["members"]) for g in self.scan()["groups"]],[3,6,1,1])

    def test_timestamp_sequence_window_and_off(self):
        for n,t in enumerate([0,3,5,6,7,8,9,10,10.5]):
            self.output(f"Output_{n:05}_.png",t)
        data=self.scan()
        self.assertEqual([len(g["members"]) for g in data["groups"]],[3,6])
        self.assertEqual(data["groups"][0]["grouping"],"timestamp")
        self.assertEqual(len(p.discover(self.root,b.inspect_image,timestamp_seconds=0)["groups"]),9)
        self.assertEqual(len(p.discover(self.root,b.inspect_image,timestamp_seconds=1)["groups"]),6)

    def test_twenty_image_fallbacks(self):
        for label,meta in [("plain",{}),("comfy",dict(prompt='{"seed":1}',workflow='{"nodes":[1]}'))]:
            for i in range(21):
                self.output(f"{label}/img_{i:03}_.png",i/8,**meta)
            data=p.discover(self.root/label,b.inspect_image)
            self.assertEqual([len(g["members"]) for g in data["groups"]],[20,1])
            self.assertTrue(all(t==p.GENERAL and not w for _,t,w in p.assess(self.db,data)))

    def test_timestamp_rejects_unrelated_files(self):
        for n,name in enumerate(["a1.png","a3.png","b4.png","sub/b5.png","b5.png","b6.webp","b7.webp",
                                 "no-number.png","b8.png","b9.png"]):
            self.output(name,n/4,size=(9,8) if n in (4,5) else (8,8),
                        **({"workflow":"broken"} if n>=8 else {}))
        self.assertEqual(len(self.scan(True)["groups"]),10)

    def test_backlog_and_cache_reopen(self):
        n = 0
        for batch in range(200):
            for _ in range(3 if batch < 23 else 2):
                self.image(n, batch)
                n += 1
        data = self.scan()
        self.assertEqual((len(data["rows"]), len(data["groups"])), (423, 200))
        fetch = Mock(return_value=response())
        number = p.resolve(self.db, data, fetch)
        self.assertNotIn("private prompt", self.db.execute("SELECT data FROM reviews").fetchone()[0])
        self.db.close()
        self.db = b.journal(self.root/"local.db")
        self.addCleanup(self.db.close)
        saved = p.load(self.db, number)
        self.assertTrue(all(t == (7, 42) and not w for _,t,w in p.assess(self.db, saved)))
        again = self.scan()
        p.resolve(self.db, again, fetch)
        fetch.assert_called_once_with("model-versions/by-hash/6521ad07be")
        self.assertEqual(again["cached"], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM assets").fetchone()[0], 0)

    def test_corrections(self):
        originals = [self.image(i, i//3) for i in range(5)]
        before = [a.read_bytes() for a in originals]
        key = p.resolve(self.db, self.scan())
        for action,args in [("split",[2]),("move",[3,2]),("merge",[3,1]),("cover",[2]),
                            ("exclude",[1]),("exclude-batch",[2])]:
            p.load(self.db, key, action, args)
        saved = p.load(self.db, key)
        self.assertEqual(saved["groups"][0]["members"], [2])
        self.assertEqual(saved["groups"][0]["representative"], 2)
        self.assertEqual(sorted(saved["excluded"]), [1,3,4,5])
        self.assertEqual(before, [a.read_bytes() for a in originals])
        with self.assertRaises(ValueError):
            p.load(self.db, key, "split", [2])
        self.assertEqual(saved, p.load(self.db, key))

    def test_recursive_duplicate_and_history(self):
        sub = self.root/"other"
        sub.mkdir()
        original = self.image(1)
        shutil.copy2(original, sub/"renamed.png")
        (sub/"broken.png").write_bytes(b"bad")
        self.assertEqual(len(self.scan()["rows"]), 1)
        data = self.scan(True)
        self.assertEqual(len(data["groups"]), 2)
        self.assertEqual(len(data["errors"]), 1)
        self.db.execute("INSERT INTO jobs(id,state) VALUES('one','uncertain')")
        digest = hashlib.sha256(original.read_bytes()).hexdigest()
        self.db.execute("INSERT INTO assets(hash,job) VALUES(?, 'one')", (digest,))
        for _, _, flags in p.assess(self.db, data):
            self.assertIn("uncertain", str(flags))
            self.assertIn("duplicate", str(flags))
        self.db.execute("UPDATE jobs SET state='processing'")
        self.assertIn("processing", str(list(p.assess(self.db, data))))

    def test_mismatch_and_cache_expiry(self):
        self.image(0)
        data = self.scan()
        p.resolve(self.db, data, Mock(return_value=response("0123456789")))
        self.assertFalse(data["targets"])
        p.resolve(self.db, data, Mock(return_value=response()))
        data["rows"][0]["hints"]["checkpoint version"] = ["55"]
        self.assertIsNone(next(p.assess(self.db, data))[1])
        self.db.execute("UPDATE target_cache SET checked=0")
        offline = self.scan()
        p.resolve(self.db, offline)
        self.assertFalse(offline["targets"])

    def test_reject_secondary_and_malformed(self):
        v = response()
        v["model"]["type"] = "LORA"
        self.assertIsNone(p.match(v, "6521ad07be"))
        v = response()
        v["files"][0]["hashes"]["SHA256"] = "b"*64
        for invalid in (None, [], {}, v, dict(v, id=True)):
            self.assertIsNone(p.match(invalid, "6521ad07be"))

    def test_rate_limit_stops_additional_calls(self):
        self.image(1)
        self.image(2, 2, "abcdef0123")
        fetch = Mock(side_effect=b.Stop("private"))
        data = self.scan()
        p.resolve(self.db, data, fetch)
        self.assertEqual(fetch.call_count, 1)
        self.assertNotIn("private", data["lookup_error"])
        self.assertTrue(all(not t and flags for _,t,flags in p.assess(self.db, data)))

    def test_repeated_run_and_unknown_metadata(self):
        self.image(1)
        later = self.image(2)
        os.utime(later, (1700000400, 1700000400))
        Image.new("RGB", (4, 4)).save(self.root/"no_metadata.png")
        data = self.scan()
        p.resolve(self.db, data, Mock(return_value=response()))
        flags = [w for _,_,w in p.assess(self.db, data)]
        self.assertEqual(len(flags), 3)
        self.assertIn("parameters repeated in another batch", flags[0])
        self.assertEqual(flags[2], [])
        self.assertEqual(list(p.assess(self.db,data))[2][1], p.GENERAL)
        p.edit(data, "exclude-batch", [2])
        self.assertFalse(next(p.assess(self.db, data))[2])

    def test_general_incremental_mixed_and_malformed(self):
        import discovery
        p.schema(self.db)
        discovery.schema(self.db)
        self.image(1)
        for n,params in enumerate(["Steps: 5, Seed: 6","Steps: 5, Model hash: broken"]):
            meta=PngImagePlugin.PngInfo()
            meta.add_text("parameters",params)
            Image.new("RGB",(8,8),(n,1,1)).save(self.root/f"extra{n}.png",pnginfo=meta)
        shutil.copy2(self.root/"extra0.png",self.root/"repeat.png")
        cfg=dict(folder=str(self.root),recursive=False)
        data=discovery.scan(self.db,cfg,b.inspect_image)
        p.resolve(self.db,data,lambda _:response())
        self.assertCountEqual([t for _,t,_ in p.assess(self.db,data)],[(7,42),p.GENERAL,None])
        self.assertFalse(discovery.scan(self.db,cfg,b.inspect_image)["rows"])

    def test_mixed_targets_after_merge(self):
        self.image(1)
        self.image(2, 2, "abcdef0123")
        data = self.scan()
        p.resolve(self.db, data, Mock(side_effect=[response(),dict(response("abcdef0123"),id=77)]),
                  pause=lambda _: None)
        p.edit(data, "merge", [2,1])
        _, target, warnings = next(p.assess(self.db, data))
        self.assertIsNone(target)
        self.assertIn("mixed destinations", warnings)

    def test_lora_metadata_boundaries(self):
        found={}
        b.lora_hints('Lora hashes: "fake: abcdef1234"\nSteps: 3, Lora hashes: "red: 123456789A, blue: bad", '
                     'Civitai resources: "[{""type"":""lora"",""versionId"":91,""modelId"":15}]"',found)
        self.assertEqual(found,{"lora_hash":{"123456789a"},"lora version":{"91"},"lora_parent":{"91/15"}})
        b.hints({"type":"lora","versionId":42,"modelVersionId":43},found)
        self.assertEqual(found["lora version"],{"91"})
        self.assertIn("invalid_lora",found)
        row={"hints":found}
        self.assertFalse(p.consistent_parent(row,dict(version=91,model=16)))
        self.assertTrue(p.consistent_parent(row,dict(version=91,model=15)))
        self.assertIsNone(p.verify_resource(response(),"lora:v42"))
        value=dict(response(),model={"type":"LORA"})
        self.assertIsNone(p.verify_resource(value,"lora:6521ad07be11"))
        self.assertIsNone(p.verify_resource(value,"lora:v43"))
