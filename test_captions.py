import argparse
import contextlib
import io
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from PIL import Image, PngImagePlugin

import batchdrop
import captions
import preparation
import vision


def caption(title):
    return dict(title=title, description="A simple illustration.")


class CaptionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = batchdrop.journal(self.root / "review.db")
        self.addCleanup(self.db.close)
        for n in range(3):
            meta = PngImagePlugin.PngInfo()
            meta.add_text("parameters", f"hidden text\nSteps: 5, Seed: {n//2}, Model hash: 0123456789, Model: test")
            Image.new("RGB", (1000, 200), (n*50, 0, 0)).save(self.root/f"{n}.png", pnginfo=meta)
        data = preparation.discover(self.root, batchdrop.inspect_image)
        self.review = preparation.resolve(self.db, data)
        self.parser = argparse.ArgumentParser()
        captions.add_commands(self.parser.add_subparsers(dest="action"))
        self.generate = Mock(side_effect=[caption("First"), caption("Second")])
        self.worker = Mock(return_value=contextlib.nullcontext(self.generate))

    def run_cmd(self, *args, action="caption"):
        parsed = self.parser.parse_args([action, str(self.review), *args])
        with contextlib.redirect_stdout(io.StringIO()):
            captions.run(self.db, parsed, self.worker)

    def groups(self):
        return preparation.load(self.db, self.review)["groups"]

    def test_no_metadata_caption(self):
        Image.new("RGB",(50,50)).save(self.root/"plain.png")
        data=preparation.discover(self.root,batchdrop.inspect_image,names=["plain.png"])
        self.review=preparation.resolve(self.db,data)
        self.run_cmd()
        self.assertEqual(self.groups()[0]["caption"]["title"],"First")
        self.assertFalse(self.db.execute("SELECT 1 FROM jobs").fetchone())

    def test_single_session_pixels_only_and_no_writes_to_assets(self):
        self.run_cmd()
        self.worker.assert_called_once()
        self.assertEqual(self.generate.call_count, 2)
        for call in self.generate.call_args_list:
            jpeg, prompt = call.args
            self.assertNotIn(b"hidden text", jpeg)
            self.assertNotIn("hidden text", prompt)
            with Image.open(io.BytesIO(jpeg)) as im:
                self.assertEqual(im.width, 896)
                self.assertFalse(im.getexif())
        self.assertEqual([g["caption"]["title"] for g in self.groups()], ["First","Second"])
        self.assertFalse(self.db.execute("SELECT 1 FROM assets").fetchone())
        self.assertFalse(self.db.execute("SELECT 1 FROM jobs").fetchone())

    def test_resume_manual_cover_and_regenerate(self):
        self.run_cmd("--limit","1")
        self.run_cmd()
        self.run_cmd("1","--title","My text",action="edit-caption")
        preparation.load(self.db, self.review, "cover", [2])
        self.run_cmd()
        self.assertEqual(self.worker.call_count, 2)
        self.assertTrue(self.groups()[0]["caption"]["stale"])
        self.assertEqual(self.groups()[0]["caption"]["title"], "My text")
        self.generate.side_effect = [caption("Chosen cover")]
        self.run_cmd("--batch","1","--regenerate")
        first, second = self.groups()
        self.assertFalse(first["caption"]["stale"])
        self.assertEqual(first["caption"]["title"], "Chosen cover")
        self.assertEqual(second["caption"]["title"], "Second")
        with self.assertRaises(ValueError):
            self.run_cmd("--regenerate")

    def test_invalid_preserves_manual_and_retry_bounded(self):
        self.run_cmd("1","--title","Mine","--description","My description",action="edit-caption")
        self.generate.side_effect = [caption("<script>"), {"title": "bad", "cmd": "execute"}]*2
        with self.assertRaises(ValueError):
            self.run_cmd("--batch","1","--regenerate")
        self.assertEqual(self.generate.call_count, 4)
        self.assertEqual(self.groups()[0]["caption"]["title"], "Mine")

    def test_changed_representative_does_not_block_next(self):
        (self.root/"0.png").write_bytes(b"changed")
        self.run_cmd()
        self.assertEqual(self.generate.call_count,2)
        self.assertIn("image 2",self.groups()[0]["caption"]["notes"][0])
        self.assertIn("caption", self.groups()[1])

    def test_failed_caption_uses_next_member_without_moving_cover(self):
        self.generate.side_effect=[ValueError(),ValueError(),caption("Blue Ribbon")]
        self.run_cmd("--limit","1")
        group=self.groups()[0]
        self.assertEqual(group["members"],[1,2])
        self.assertEqual(group["representative"],1)
        self.assertEqual(group["caption"]["title"],"Blue Ribbon")
        self.assertIn("image 2",group["caption"]["notes"][0])
        calls=self.generate.call_args_list
        self.assertEqual(calls[0].args[0],calls[1].args[0])
        self.assertNotEqual(calls[1].args[0],calls[2].args[0])

    def test_single_member_failure_is_bounded(self):
        self.generate.side_effect=[ValueError(),ValueError()]
        with self.assertRaises(ValueError):
            self.run_cmd("--batch","2")
        self.assertEqual(self.generate.call_count,2)
        self.assertNotIn("caption",self.groups()[1])

    def test_title_ideas_text_only_and_distinct(self):
        self.generate.side_effect=[
            dict(title1="Dark Glass",title2="Dark Glass",title3="Paper 船"),
            dict(title1="Red Velvet",title2="Twice Around",title3="Behind the Curtain")]
        result=captions.title_ideas("A red curtain hangs beside dark glass.",["Red Velvet"],self.worker)
        self.assertEqual(result,["Dark Glass","Twice Around","Behind the Curtain"])
        for call in self.generate.call_args_list:
            self.assertIsNone(call.args[0])
            self.assertEqual(call.kwargs["field"],"ideas")

    def test_interruption_persists_first_and_closes_worker(self):
        exited = []
        @contextlib.contextmanager
        def worker(*args):
            try:
                yield self.generate
            finally:
                exited.append(True)
        self.worker = worker
        self.generate.side_effect = [caption("Saved"), KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            self.run_cmd()
        self.assertEqual(exited, [True])
        self.assertEqual(self.groups()[0]["caption"]["title"], "Saved")
        self.assertNotIn("caption", self.groups()[1])

    def test_concurrent_edits_preserved(self):
        original = self.groups()[0]
        preparation.load(self.db, self.review, "cover", [2])
        with self.assertRaises(ValueError):
            captions.save(self.db, self.review, original, caption("Outdated"), "generated")
        self.assertEqual(self.groups()[0]["representative"], 2)

    def test_custom_prompt_duplicate_retry(self):
        path = self.root/"instructions.txt"
        path.write_text("My style", encoding="utf8")
        self.generate.side_effect = [caption("Title"), caption("title"), caption("Different")]
        self.run_cmd("--instructions",str(path))
        self.assertEqual(self.generate.call_args_list[0].args[1], "My style")
        self.assertEqual(self.groups()[1]["caption"]["title"], "Different")

    def test_shared_title_phrase_across_sessions(self):
        self.generate.side_effect = [caption("Autumn Urban Elegance"), caption("Urban-Elegance in Motion"),
                                     caption("The Emerald Bag")]
        self.run_cmd("--limit", "1")
        self.run_cmd()
        self.assertEqual(self.groups()[1]["caption"]["title"], "The Emerald Bag")
        self.assertTrue(captions.title_keys("Light in the Forest").isdisjoint(
            captions.title_keys("Wind in the Trees")))

    def test_serenity_and_length_together_use_one_retry(self):
        long = dict(title="Steampunk Serenity", description="A " * 20 + "beam.")
        self.generate.side_effect = [caption("Coastal Serenity"), long, caption("Rust and Leather")]
        self.run_cmd("--limit", "1")
        self.run_cmd()
        self.assertEqual(self.generate.call_count, 3)
        self.assertIn("Shorten", self.generate.call_args.args[1])
        self.assertIn("another concrete detail", self.generate.call_args.args[1])
        self.assertEqual(self.groups()[1]["caption"]["title"], "Rust and Leather")

    def test_over_limit_never_replaces_previous_text(self):
        self.run_cmd("--limit", "1")
        before = self.groups()
        self.generate.side_effect = [caption("Morning Light"), ValueError()]*2
        with self.assertRaises(ValueError):
            self.run_cmd("--repair", "1", "1", "--max-words", "2")
        self.assertEqual(self.groups(), before)

    def test_copied_example_and_partial_copy_rejected(self):
        path = self.root/"instructions.txt"
        path.write_text("Example: A brass key hangs from a red ribbon on the garden gate.", encoding="utf8")
        self.generate.side_effect = [
            dict(title="One",description="She pauses before a brass key hangs from a red ribbon on the garden gate."),
            dict(title="Two",description="A brass key hangs from a red ribbon on the garden gate.")]*2
        with self.assertRaises(ValueError):
            self.run_cmd("--instructions",str(path),"--limit","1")
        self.assertNotIn("caption",self.groups()[0])
        self.assertNotIn("brass key",self.generate.call_args.args[1])

    def test_repair_skips_manual_and_nonselected(self):
        self.run_cmd()
        self.run_cmd("1","--title","Keep me",action="edit-caption")
        self.generate.side_effect = [caption("Updated")]
        self.run_cmd("--repair","1","2")
        self.assertEqual([g["caption"]["title"] for g in self.groups()], ["Keep me","Updated"])
        self.run_cmd("--repair","3","8")
        self.assertEqual(self.generate.call_count,3)

    def test_multisentence_and_duplicate_retry(self):
        long = "A woman holding a parasol stands in a field."
        self.generate.side_effect = [
            dict(title="One", description="A woman stands. She holds a parasol."),
            dict(title="Two", description=long),
            dict(title="Three", description=long),
            caption("Four")]
        self.run_cmd()
        self.assertEqual([g["caption"]["title"] for g in self.groups()],["Two","Four"])

    def test_deleted_original_preserves_caption_and_history(self):
        self.run_cmd()
        before = self.groups()
        with self.db:
            self.db.execute("INSERT INTO jobs(id,state) VALUES('published','processing')")
            self.db.execute("INSERT INTO assets(hash,job) VALUES('saved-hash','published')")
        for path in self.root.glob("*.png"):
            path.unlink()
        self.run_cmd()
        self.assertEqual(self.groups(), before)
        self.assertEqual(self.db.execute("SELECT hash FROM assets").fetchone()[0], "saved-hash")

    def test_repair_does_not_match_own_previous_text(self):
        same = dict(title="The Top Hat and Umbrella",
                    description="A woman holds a black umbrella on a tree-lined path.")
        self.generate.side_effect = [same, same]
        self.run_cmd("--limit", "1")
        self.run_cmd("--repair", "1", "1")
        self.assertFalse(self.groups()[0]["caption"]["notes"])
        self.assertEqual(self.generate.call_count, 2)

    def test_replaced_phrases_expire_but_other_batches_still_match(self):
        self.generate.side_effect = [caption("Silver Bells"), caption("Oak Leaves"),
                                     caption("Blue Skies"), caption("Silver Bells")]
        self.run_cmd()
        self.run_cmd("--repair","1","2")
        self.assertFalse(self.groups()[1]["caption"]["notes"])
        self.generate.side_effect = [caption("Blue Skies"), caption("Blue Skies")]
        self.run_cmd("--repair","2","2")
        self.assertEqual(self.groups()[1]["caption"]["notes"], ["similar title to batch 1"])

    def test_generic_title_gets_one_retry(self):
        self.generate.side_effect = [caption("Woman in Lace Dress on Log"), caption("Lace by the Water")]
        self.run_cmd("--limit","1")
        self.assertEqual(self.groups()[0]["caption"]["title"], "Lace by the Water")

    def test_two_step_title_retry_uses_only_text(self):
        desc = "A blue door stands at the end of a hall."
        self.generate.side_effect = [{"description": desc}, caption("Woman in Blue"), caption("Beyond Blue")]
        self.run_cmd("--two-step", "--limit", "1")
        calls = self.generate.call_args_list
        self.assertIsInstance(calls[0].args[0], bytes)
        self.assertEqual(calls[0].kwargs, {"field": "description"})
        self.assertEqual(len(calls), 3)
        for call in calls[1:]:
            self.assertIsNone(call.args[0])
            self.assertEqual(call.kwargs, {"field":"editor", "description":desc})
        result = self.groups()[0]["caption"]
        self.assertEqual((result["title"],result["description"]),("Beyond Blue","A simple illustration."))
        self.assertNotIn(desc, json.dumps(result))

    def test_two_step_preview_preserves_stored_caption(self):
        self.run_cmd("--limit", "1")
        before = self.groups()
        self.generate.side_effect = [{"description":"A small boat floats."},caption("The Crossing")]
        self.run_cmd("--two-step","--repair","1","1","--preview")
        self.assertEqual(self.groups(), before)
        self.assertEqual(self.generate.call_count, 3)

    def test_two_step_invalid_description_skips_title(self):
        self.generate.side_effect = [{"description":""}, {"description":"bad", "extra":1}]*2
        with self.assertRaises(ValueError):
            self.run_cmd("--two-step","--limit","1")
        self.assertEqual(self.generate.call_count, 4)
        self.assertNotIn("caption",self.groups()[0])

    def test_editor_request_is_text_only(self):
        response = {"choices":[{"finish_reason":"stop","message":{"content":json.dumps(caption("The Crossing"))}}]}
        with patch.object(vision, "request", return_value=response) as req:
            vision.infer(1,"dummy",None,"Give a title",field="editor",description="Scene placeholder")
        body = req.call_args.args[-1]
        self.assertNotIn("image_url",json.dumps(body))
        self.assertNotIn("Scene placeholder",body["messages"][0]["content"])
        self.assertEqual(body["response_format"]["json_schema"]["schema"]["required"],["title","description"])

    def test_bad_responses(self):
        for text in ["", "a"*121, "<img>", "a\x1b[31m", "one\ntwo", None]:
            with self.assertRaises(ValueError):
                captions.clean(caption(text))
        with patch.object(vision, "request", return_value={"choices":[]}), self.assertRaises(ValueError):
            vision.infer(1, "dummy", b"pixels", "test")

    def test_no_runtime_for_excluded_batch(self):
        preparation.load(self.db, self.review, "exclude-batch", [1])
        with self.assertRaises(ValueError):
            self.run_cmd("--batch","1")
        self.worker.assert_not_called()
