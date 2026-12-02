"""背景の画像（足す・一覧・読む・消す。画像でないもの・置き場所の外は受け付けない）。"""
import os
import tempfile
import unittest

os.environ.setdefault("RIKO_HOME", tempfile.mkdtemp(prefix="riko-test-"))
os.environ["RIKO_NO_DOWNLOAD"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from riko.core import backgrounds  # noqa: E402
from riko.web import app as webapp  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


class BackgroundsTest(unittest.TestCase):
    def setUp(self):
        for it in backgrounds.items():
            backgrounds.delete(it["name"])
        self.c = TestClient(webapp.app)

    tearDown = setUp

    def test_add_list_get_delete(self):
        r = self.c.post("/api/backgrounds?name=../../夕焼け.png", content=PNG).json()
        self.assertEqual(r["name"], "夕焼け.png")                       # 置き場所の外は指せない
        self.assertEqual(self.c.post("/api/backgrounds?name=夕焼け.png", content=PNG).json()["name"], "夕焼け-2.png")
        self.assertEqual([i["name"] for i in self.c.get("/api/backgrounds").json()["items"]], ["夕焼け.png", "夕焼け-2.png"])
        self.assertEqual(self.c.get("/api/backgrounds/夕焼け.png").content, PNG)
        self.assertEqual(self.c.delete("/api/backgrounds/夕焼け.png").json()["items"], [{"name": "夕焼け-2.png"}])
        self.assertEqual(self.c.get("/api/backgrounds/夕焼け.png").status_code, 404)

    def test_rejects_non_images(self):
        self.assertEqual(self.c.post("/api/backgrounds?name=x.png", content=b"<script>").status_code, 400)
        self.assertEqual(self.c.post("/api/backgrounds?name=x.png", content=b"").status_code, 400)
        self.assertEqual(self.c.get("/api/backgrounds/..%2Fconfig.json").status_code, 404)
        self.assertEqual(self.c.delete("/api/backgrounds/nothing.png").status_code, 404)


if __name__ == "__main__":
    unittest.main()
