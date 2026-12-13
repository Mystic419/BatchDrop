import hashlib
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import model_setup as m


class Response(io.BytesIO):
    status=200
    def geturl(self):
        return "https://example.invalid/model"


class SetupTests(unittest.TestCase):
    def setUp(self):
        folder=self.enterContext(tempfile.TemporaryDirectory())
        self.root=Path(folder)
        self.a=self.root/"model.gguf"
        self.b=self.root/"vision.gguf"
        files=[(p,len(data),hashlib.sha256(data).hexdigest())
               for p,data in [(self.a,b"model"),(self.b,b"lens")]]
        self.enterContext(patch.object(m,"FILES",files))
        self.fetch=self.enterContext(patch.object(m,"urlopen"))
        self.stop=threading.Event()

    def run_setup(self,budget=9):
        m.install(self.stop,lambda msg:None,budget)

    def test_pair_and_offline_verification(self):
        self.fetch.side_effect=[Response(b"model"),Response(b"lens")]
        self.assertEqual(m.missing(),9)
        self.run_setup()
        self.assertEqual(m.missing(),0)
        self.run_setup(0)
        self.assertEqual(self.fetch.call_count,2)
        self.assertEqual(self.a.read_bytes(),b"model")
        self.assertEqual(self.b.read_bytes(),b"lens")

    def test_corrupt_download_and_retry(self):
        self.fetch.side_effect=[Response(b"model"),Response(b"oops"),Response(b"lens")]
        with self.assertRaises(m.SetupError):
            self.run_setup()
        self.assertEqual(list(self.root.iterdir()),[self.a])
        self.run_setup(4)
        self.assertEqual(self.fetch.call_count,3)

    def test_preserve_custom_file(self):
        self.b.write_bytes(b"mine")
        with self.assertRaises(m.SetupError):
            self.run_setup()
        self.fetch.assert_not_called()
        self.assertEqual(self.b.read_bytes(),b"mine")

    def test_cancel(self):
        self.fetch.return_value=Response(b"model")
        with self.assertRaises(m.SetupError):
            m.install(self.stop,lambda msg:self.stop.set() if "%" in msg else None,9)
        self.assertFalse(list(self.root.iterdir()))

    def test_disk_and_verify_only(self):
        with self.assertRaises(m.SetupError):
            self.run_setup(0)
        with patch.object(m.shutil,"disk_usage") as usage:
            usage.return_value.free=8
            with self.assertRaises(m.SetupError):
                self.run_setup()
        self.fetch.assert_not_called()
