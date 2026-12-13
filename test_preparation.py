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
        self.assertIn("unknown grouping", flags[2])
        p.edit(data, "exclude-batch", [2])
        self.assertFalse(next(p.assess(self.db, data))[2])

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
        row={"hints":found}
        self.assertFalse(p.consistent_parent(row,dict(version=91,model=16)))
        self.assertTrue(p.consistent_parent(row,dict(version=91,model=15)))
        self.assertIsNone(p.verify_resource(response(),"lora:v42"))
        value=dict(response(),model={"type":"LORA"})
        self.assertIsNone(p.verify_resource(value,"lora:6521ad07be11"))
        self.assertIsNone(p.verify_resource(value,"lora:v43"))
