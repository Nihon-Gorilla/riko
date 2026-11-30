"""3D モデルの取り寄せ（ローカルの HTTP サーバーで試す。外には出ない）。"""
import asyncio
import functools
import hashlib
import http.server
import os
import pathlib
import tempfile
import threading
import unittest
from unittest import mock

os.environ["RIKO_HOME"] = tempfile.mkdtemp(prefix="riko-test-")

from riko.core import assets, characters  # noqa: E402


class AssetsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv_dir = pathlib.Path(tempfile.mkdtemp(prefix="riko-srv-"))
        (cls.srv_dir / "good.vrm").write_bytes(b"glTF" + b"x" * 5000)
        (cls.srv_dir / "bad.vrm").write_bytes(b"glTF" + b"y" * 5000)
        h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(cls.srv_dir))
        h.log_message = lambda *a, **k: None
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}/"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def run_with(self, models):
        with mock.patch.object(assets, "MODELS", models), \
             mock.patch.object(assets.config, "load", return_value={"assets": {"base_url": self.base}}), \
             mock.patch.object(characters, "BUILTIN_VRM", pathlib.Path(tempfile.mkdtemp())):
            return asyncio.run(assets.ensure_models())

    def test_download_ok(self):
        data = (self.srv_dir / "good.vrm").read_bytes()
        st = self.run_with({"good.vrm": (hashlib.sha256(data).hexdigest(), len(data))})
        self.assertEqual(st["state"], "ok")
        self.assertEqual((characters.vrm_dir() / "good.vrm").read_bytes(), data)

    def test_bad_checksum_not_kept(self):
        st = self.run_with({"bad.vrm": ("0" * 64, 5004)})
        self.assertEqual(st["state"], "error")
        self.assertFalse((characters.vrm_dir() / "bad.vrm").exists())
        self.assertFalse((characters.vrm_dir() / "bad.vrm.part").exists())

    def test_missing_file(self):
        st = self.run_with({"nothere.vrm": ("0" * 64, 1)})
        self.assertEqual(st["state"], "error")
        self.assertIn("404", st["detail"])


if __name__ == "__main__":
    unittest.main()
