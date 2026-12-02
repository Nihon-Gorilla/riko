"""はじめの設定: キーの読む順・保存・消す、設定 API（キーは画面に返さない）。外には問い合わせない。"""
import os
import pathlib
import tempfile
import unittest
from unittest import mock

TMP = pathlib.Path(tempfile.mkdtemp(prefix="riko-test-"))
os.environ["RIKO_HOME"] = str(TMP / "home")
os.environ["RIKO_KEY_FILE"] = str(TMP / "key" / "api_key")
os.environ["RIKO_NO_DOWNLOAD"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from riko.core import config  # noqa: E402
from riko.web import app as webapp  # noqa: E402


class SetupTest(unittest.TestCase):
    def setUp(self):
        os.environ.pop("OPENROUTER_API_KEY", None)
        config.delete_key()
        self.c = TestClient(webapp.app)

    def test_key_order(self):
        llm = config.load()["llm"]
        self.assertEqual(config.key_source(llm), "")
        config.save_key("saved-key-1234")
        self.assertEqual((config.key_source(llm), config.api_key(llm)), ("saved", "saved-key-1234"))
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "env-key-5678"}):
            self.assertEqual((config.key_source(llm), config.api_key(llm)), ("env", "env-key-5678"))   # 環境変数が先
        self.assertTrue(config.delete_key())
        self.assertEqual(config.api_key(llm), "")

    def test_setup_api_never_returns_key(self):
        async def ok(*a):
            return True, "キーが通った"
        with mock.patch.object(webapp, "_check_key", ok):
            r = self.c.post("/api/setup", json={"preset": "openrouter", "key": "sk-test-abcdefgh9999"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("sk-test-abcdefgh9999", r.text)        # キーそのものは返さない
        self.assertEqual(r.json()["masked"], "…9999")
        self.assertEqual(config.api_key(config.load()["llm"]), "sk-test-abcdefgh9999")
        self.assertNotIn("sk-test", (config.home() / "config.json").read_text(encoding="utf-8"))   # config.json にキーを書かない

    def test_bad_key_not_saved(self):
        async def ng(*a):
            return False, "キーが通らない"
        with mock.patch.object(webapp, "_check_key", ng):
            r = self.c.post("/api/setup", json={"preset": "openrouter", "key": "wrong-key-0000"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(config.api_key(config.load()["llm"]), "")   # 通らないキーは保存しない

    def test_custom_needs_https(self):
        r = self.c.post("/api/setup", json={"preset": "custom", "key": "x" * 12, "base_url": "http://example.com/v1",
                                            "model": "m"})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()


class PageTest(unittest.TestCase):
    """画面: 舞台の土台（stage.css・shell.js）を配り、古い画面が残らないように毎回確かめ直させる。"""
    def test_stage_files_and_no_cache(self):
        c = TestClient(webapp.app)
        r = c.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("cache-control"), "no-cache")
        self.assertIn("/static/shell.js?v=", r.text)
        self.assertIn("/static/stage.css?v=", r.text)
        self.assertIn("/static/base.css?v=", r.text)          # 開発版と共通の基本の見た目
        for f in ("/static/shell.js", "/static/stage.css", "/static/base.css", "/static/avatar.js"):
            r = c.get(f)
            self.assertEqual(r.status_code, 200, f)
            self.assertEqual(r.headers.get("cache-control"), "no-cache", f)
        self.assertNotIn("cache-control", {k.lower() for k in c.get("/api/status").headers})
