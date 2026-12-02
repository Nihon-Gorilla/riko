"""キャラ登録・プロンプトの差し替え・チャットの履歴（API を使わない）。"""
import asyncio
import os
import tempfile
import unittest

os.environ["RIKO_HOME"] = tempfile.mkdtemp(prefix="riko-test-")

from riko.chat.session import ChatSession  # noqa: E402
from riko.core import characters, prompts  # noqa: E402


class FakeLLM:
    def __init__(self, system=""):
        self.system = system
        self.prompt_extra = []
        self.seen = []

    async def stream(self, prompt, record=False, max_tokens=400):
        self.seen.append(prompt)
        for ch in "はいはい":
            yield ch


class CoreTest(unittest.TestCase):
    def test_builtin(self):
        cs = characters.all_chars()
        for cid in ("riko", "mina", "jin"):
            self.assertIn(cid, cs)
            self.assertTrue(cs[cid]["builtin"])

    def test_save_delete(self):
        c = characters.save({"id": "hana", "name": "ハナ", "tagline": "新聞部", "system_prompt": "あなたはハナ。"})
        self.assertFalse(c["builtin"])
        self.assertEqual(characters.get("hana")["name"], "ハナ")
        with self.assertRaises(ValueError):
            characters.save({"id": "../x", "name": "x"})
        self.assertFalse(characters.delete("riko"))   # 同梱は消せない
        self.assertTrue(characters.delete("hana"))
        self.assertIsNone(characters.get("hana"))

    def test_override_builtin(self):
        characters.save({"id": "riko", "name": "リコ改", "system_prompt": "x"})
        self.assertEqual(characters.get("riko")["name"], "リコ改")
        characters.delete("riko")
        self.assertEqual(characters.get("riko")["name"], "リコ")

    def test_prompt_override(self):
        prompts.register({"test/x": "元"})
        self.assertEqual(prompts.get("test/x"), "元")
        prompts.override("test/x", "差し替え")
        self.assertEqual(prompts.get("test/x"), "差し替え")
        prompts.override("test/x", None)
        self.assertEqual(prompts.get("test/x"), "元")

    def test_unknown_fields_kept_and_cast_shape(self):
        """知らない欄は消さない。vrm と声は cast の中にあっても読める（開発版の形）。"""
        f = characters.user_dir() / "dev1.json"
        characters.write_file(f, {"id": "dev1", "name": "デブ", "system_prompt": "x", "origin": "original",
                                   "cast": {"vrm": "dev1.vrm", "voicevox_speaker": 8, "color": "#fff"}})
        c = characters.get("dev1")
        self.assertEqual((characters.vrm_name(c), characters.speaker(c)), ("dev1.vrm", 8))
        characters.save({**c, "tagline": "直した"})
        raw = characters.read_file(f)
        self.assertEqual(raw["tagline"], "直した")
        self.assertEqual(raw["origin"], "original")
        self.assertEqual(raw["cast"]["color"], "#fff")
        self.assertNotIn("builtin", raw)
        self.assertEqual(characters.read_file(characters.user_dir() / "nothing.json"), None)
        characters.delete("dev1")

    def test_chat_history(self):
        s = ChatSession("riko", llm_factory=FakeLLM)

        async def go():
            return "".join([d async for d in s.send("こんにちは")])
        self.assertEqual(asyncio.run(go()), "はいはい")
        self.assertEqual([m["role"] for m in s.history], ["user", "assistant"])
        self.assertIn("リコ", s.llm.system())


if __name__ == "__main__":
    unittest.main()
