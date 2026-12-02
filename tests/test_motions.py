"""動きを足す（.vrma の確かめ・名前・一覧・会話の決まりへの反映・消す）。"""
import os
import pathlib
import tempfile
import unittest

os.environ.setdefault("RIKO_HOME", tempfile.mkdtemp(prefix="riko-test-"))
os.environ["RIKO_NO_DOWNLOAD"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from riko.chat.session import system_for  # noqa: E402
from riko.core import motions  # noqa: E402
from riko.web import app as webapp  # noqa: E402

STATIC = pathlib.Path(webapp.__file__).resolve().parent / "static" / "motions"
VRMA = (STATIC / "Goodbye.vrma").read_bytes()


class MotionsTest(unittest.TestCase):
    def setUp(self):
        for x in motions.user_items():
            motions.delete(x["name"])
        self.c = TestClient(webapp.app)

    tearDown = setUp

    def test_add_use_delete(self):
        r = self.c.post("/api/motions?name=おじぎ", content=VRMA)
        self.assertEqual(r.status_code, 200, r.text)
        mine = [x for x in r.json()["items"] if not x["builtin"]]
        self.assertEqual([x["name"] for x in mine], ["おじぎ"])
        self.assertEqual(self.c.get(mine[0]["url"]).content, VRMA)
        self.assertIn("おじぎ", system_for("riko"))                    # 返事の [動作:おじぎ] で使える
        self.assertEqual(self.c.delete("/api/motions/おじぎ").status_code, 200)
        self.assertNotIn("おじぎ", system_for("riko"))
        self.assertEqual(self.c.get(mine[0]["url"]).status_code, 404)

    def test_rejects(self):
        self.assertEqual(self.c.post("/api/motions?name=x", content=b"glTF" + b"\0" * 40).status_code, 400)   # VRMA でない
        self.assertEqual(self.c.post("/api/motions?name=手を振る", content=VRMA).status_code, 400)          # 同梱と同じ名前
        self.assertEqual(self.c.post("/api/motions?name=[動作:x]", content=VRMA).status_code, 400)          # タグを壊す名前
        self.assertEqual(self.c.delete("/api/motions/手を振る").status_code, 404)                           # 同梱は消せない
        self.assertEqual(self.c.get("/api/motions/file/..%2Findex.json").status_code, 404)


if __name__ == "__main__":
    unittest.main()
