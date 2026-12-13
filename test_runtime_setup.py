import hashlib
import io
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import runtime_setup as r
from test_model_setup import Response


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.server=self.root/"runtime"/"llama-server.exe"
        self.enterContext(patch.object(r.vision,"DEFAULT_SERVER",self.server))
        self.fetch=self.enterContext(patch.object(r,"urlopen"))
        self.run_process=self.enterContext(patch.object(r.subprocess,"run"))
        self.run_process.return_value.returncode=0
        self.run_process.return_value.stdout=b"Available devices:\n CUDA0: Example"
        self.enterContext(patch.object(r.shutil,"disk_usage")).return_value.free=5_000_000_000
        self.stop=threading.Event()
        self.archive()

    def archive(self,name="llama-server.exe"):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as z:
            z.writestr(name,b"synthetic")
            z.writestr("llama.dll",b"lib")
            z.writestr("llama-cli.exe",b"unused")
        data=buf.getvalue()
        self.fetch.return_value=Response(data)
        package=[("test.zip",len(data),hashlib.sha256(data).hexdigest())]
        self.enterContext(patch.dict(r.PACKAGES,cpu=package,cuda=package))

    def setup_runtime(self,mode="cuda"):
        return r.setup(mode,self.stop,lambda _:None)

    def test_cuda_and_nonreplacement(self):
        self.setup_runtime()
        self.assertEqual(self.server.read_bytes(),b"synthetic")
        self.assertFalse((self.server.parent/"llama-cli.exe").exists())
        self.assertTrue((self.server.parent/"llama.dll").exists())
        with self.assertRaises(r.SetupError):
            self.setup_runtime()
        self.assertIn("CUDA",self.setup_runtime("check"))
        self.fetch.assert_called_once()
        self.assertNotIn("CIVITAI_API_KEY",self.run_process.call_args.kwargs["env"])

    def test_cpu_fallback_is_explicit(self):
        self.run_process.return_value.stdout=b"Available devices:\n"
        with self.assertRaises(r.SetupError):
            self.setup_runtime()
        self.assertEqual(list(self.root.iterdir()),[])
        self.archive()
        self.setup_runtime("cpu")
        self.assertTrue(self.server.exists())

    def test_checksum_and_unsafe_paths(self):
        self.fetch.return_value=Response(b"bad")
        with self.assertRaises(r.SetupError):
            self.setup_runtime()
        self.archive("../unexpected.dll")
        with self.assertRaises(r.SetupError):
            self.setup_runtime()
        self.run_process.assert_not_called()
        self.assertEqual(list(self.root.iterdir()),[])

    def test_cancel_and_disk(self):
        with patch.object(r.shutil,"disk_usage") as usage:
            usage.return_value.free=1
            with self.assertRaises(r.SetupError):
                self.setup_runtime()
        self.stop.set()
        with self.assertRaises(r.SetupError):
            self.setup_runtime()
        self.fetch.assert_not_called()
        self.assertEqual(list(self.root.iterdir()),[])
