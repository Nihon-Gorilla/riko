"""声（VOICEVOX）: キャラの話者 ID の保存、VOICEVOX が無いときの振る舞い、取り次ぎ。本物の VOICEVOX には問い合わせない。"""
import os
import pathlib
import tempfile
import unittest
from unittest import mock

TMP = pathlib.Path(tempfile.mkdtemp(prefix="riko-test-"))
os.environ["RIKO_HOME"] = str(TMP / "home")
os.environ["RIKO_NO_DOWNLOAD"] = "1"

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from riko.core import characters, voice  # noqa: E402
from riko.web import app as webapp  # noqa: E402

SPEAKERS = [{"name": "春日部つむぎ", "styles": [{"id": 8, "name": "ノーマル", "type": "talk"}]},
            {"name": "歌の人", "styles": [{"id": 3001, "name": "歌", "type": "sing"}]}]


def fake_vv(req: httpx.Request) -> httpx.Response:
    """VOICEVOX の代わり（/version・/speakers・/audio_query・/synthesis だけ）。"""
    if req.url.path == "/version":
        return httpx.Response(200, json="0.25.0")
    if req.url.path == "/speakers":
        return httpx.Response(200, json=SPEAKERS)
    if req.url.path == "/audio_query":
        return httpx.Response(200, json={"speedScale": 1.0, "accent_phrases": []})
    if req.url.path == "/synthesis":
        return httpx.Response(200, content=b"RIFF....WAVE", headers={"content-type": "audio/wav"})
    return httpx.Response(404)


class _Client(httpx.AsyncClient):
    def __init__(self, *a, **k):
        k.pop("transport", None)
        super().__init__(*a, transport=httpx.MockTransport(fake_vv), **k)


class VoiceTest(unittest.TestCase):
    def setUp(self):
        voice._cache.update(at=0.0, info=None)
        self.c = TestClient(webapp.app)

    def test_builtin_have_voices(self):
        for cid in ("riko", "mina", "jin"):
            self.assertIsInstance(characters.get(cid).get("voicevox_speaker"), int)

    def test_save_speaker(self):
        r = self.c.post("/api/characters", json={"id": "hana", "name": "ハナ", "voicevox_speaker": 8})
        self.assertEqual(r.json()["voicevox_speaker"], 8)
        r = self.c.post("/api/characters", json={"id": "hana", "name": "ハナ", "voicevox_speaker": None})
        self.assertNotIn("voicevox_speaker", r.json())          # 「声なし」にできる
        characters.delete("hana")

    def test_not_running(self):
        inf = self.c.get("/api/voice?refresh=1").json()          # 127.0.0.1:50021 に何も無い（テスト環境）とみなす
        with mock.patch.object(voice, "info", return_value=None) as m:
            async def off(refresh=False):
                return {"available": False, "reason": "not_running", "speakers": []}
            m.side_effect = off
            self.assertEqual(self.c.post("/api/tts", json={"cid": "riko", "text": "やあ"}).status_code, 503)
        self.assertIn("available", inf)

    def test_proxy(self):
        with mock.patch.object(voice.httpx, "AsyncClient", _Client):
            inf = self.c.get("/api/voice?refresh=1").json()
            self.assertTrue(inf["available"])
            self.assertEqual(inf["speakers"], [{"id": 8, "name": "春日部つむぎ", "style": "ノーマル"}])   # 歌う声は外す
            self.assertEqual(voice.speaker_name(inf, 8), "春日部つむぎ")
            r = self.c.post("/api/tts", json={"cid": "riko", "text": "やあ。"})
            self.assertEqual((r.status_code, r.headers["content-type"]), (200, "audio/wav"))
            self.assertEqual(self.c.post("/api/tts", json={"cid": "nobody", "text": "やあ"}).status_code, 404)   # 声の無いキャラ
            self.assertEqual(self.c.post("/api/tts", json={"cid": "riko", "text": "  "}).status_code, 400)


class QuerySynthTest(unittest.TestCase):
    """読み方の共通部分（開発版も使う）: 調整の欄・書き換えの口・接続が切れたら 1 回だけやり直す。"""
    def test_params_tweak_and_retry_once(self):
        import asyncio
        n, seen = [], []

        def flaky(req):
            n.append(req.url.path)
            if len(n) == 1:
                raise httpx.ReadError("切れた")
            if req.url.path == "/synthesis":
                import json as _j
                seen.append(_j.loads(req.content))
            return fake_vv(req)
        reconnect = []
        c = httpx.AsyncClient(transport=httpx.MockTransport(flaky))
        with mock.patch.object(voice.httpx, "AsyncClient", _Client):
            q, wav = asyncio.run(voice.query_synth("http://vv", "やあ", 8, {"speedScale": 1.2, "pauseLengthScale": 0.5},
                                                   client=c, tweak=lambda q: q.update(volumeScale=0.7),
                                                   extra={"outputStereo": False}, on_reconnect=lambda: reconnect.append(1),
                                                   log=None))
        self.assertEqual(wav, b"RIFF....WAVE")
        self.assertEqual(reconnect, [1])
        self.assertEqual((q["speedScale"], q["volumeScale"], q["outputStereo"]), (1.2, 0.7, False))
        self.assertNotIn("pauseLengthScale", q)              # 既定では 4 つの欄だけ当てる


if __name__ == "__main__":
    unittest.main()
