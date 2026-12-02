"""会話の保存・止める・覚えていること・タグ（API を使わない。偽物の LLM で回す）。"""
import asyncio
import os
import tempfile
import unittest

os.environ.setdefault("RIKO_HOME", tempfile.mkdtemp(prefix="riko-test-"))
os.environ["RIKO_NO_DOWNLOAD"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from riko.chat import memory, store  # noqa: E402
from riko.chat.session import ChatSession, strip_tags  # noqa: E402
from riko.core import characters  # noqa: E402
from riko.web import app as webapp  # noqa: E402


class Fake:
    """返事は reply を 1 文字ずつ。覚える側（system が空）には summary を返す。"""
    reply = "[嬉しい][動作:手を振る]やっほー、元気？"
    summary = "- 相手の名前はタロウ\n- 猫が好き"
    calls: list = []

    def __init__(self, system=""):
        self.system = system
        self.prompt_extra = []
        self.prompt_now = []

    async def stream(self, prompt, record=False, max_tokens=400):
        Fake.calls.append((self.system(), prompt))
        text = Fake.summary if self.system() == "" else Fake.reply
        for ch in text:
            await asyncio.sleep(0)
            yield ch


def run(coro):
    return asyncio.run(coro)


async def say(s, text, limit=None):
    out = ""
    agen = s.send(text)
    async for d in agen:
        out += d
        if limit and len(out) >= limit:
            s.stop()
    return out


class ChatTest(unittest.TestCase):
    def setUp(self):
        Fake.calls = []
        for cid in ("riko", "mina"):
            store.delete_all(cid)

    def test_saved_and_reloaded(self):
        s = ChatSession("riko", llm_factory=Fake)
        run(say(s, "こんにちは"))
        s2 = ChatSession("riko", llm_factory=Fake)          # 起動し直した
        self.assertEqual([m["role"] for m in s2.history], ["user", "assistant"])
        self.assertEqual(s2.history[0]["content"], "こんにちは")
        run(say(s2, "つづき"))
        sent = Fake.calls[-1][1]                             # 前の会話も LLM に渡っている
        self.assertEqual([m["content"] for m in sent][:1], ["こんにちは"])
        s2.reset()
        self.assertEqual(ChatSession("riko", llm_factory=Fake).history, [])

    def test_stop_keeps_partial(self):
        s = ChatSession("riko", llm_factory=Fake)
        out = run(say(s, "長く話して", limit=12))
        self.assertLess(len(out), len(Fake.reply))
        last = s.history[-1]
        self.assertTrue(last["stopped"])
        self.assertEqual(last["content"], out)
        self.assertNotIn("stopped", Fake.calls[-1][1][-1])   # LLM へは role と content だけ

    def test_cancel_keeps_partial(self):
        """受け取る側が途中で読むのをやめた（画面を閉じた・止めた）ときも、そこまでを残す。"""
        s = ChatSession("riko", llm_factory=Fake)

        async def go():
            agen = s.send("ねえ")
            got = ""
            async for d in agen:
                got += d
                if len(got) >= 5:
                    break
            await agen.aclose()
            return got
        got = run(go())
        self.assertEqual(s.history[-1]["content"], got)
        self.assertTrue(s.history[-1]["stopped"])

    def test_stop_after_done_keeps_only_shown(self):
        """サーバーが受け取り終えたあと（画面がまだ流している途中）に止めても、画面に出ていたところまでにする。"""
        s = ChatSession("riko", llm_factory=Fake)
        run(say(s, "長く話して"))
        s.stop(shown="やっほー")
        self.assertEqual(s.history[-1]["content"], "[嬉しい]やっほー")
        self.assertTrue(s.history[-1]["stopped"])
        self.assertEqual(ChatSession("riko", llm_factory=Fake).history[-1]["content"], "[嬉しい]やっほー")
        run(say(s, "もう一回"))
        s.stop(shown="")                                    # 何も出ないうちに止めた → やり取りごと無し
        self.assertEqual(len(s.history), 2)
        s.stop(shown="関係ない文")                           # 別の返事のことなら触らない
        self.assertEqual(s.history[-1]["content"], "[嬉しい]やっほー")

    def test_stop_while_streaming_uses_shown(self):
        s = ChatSession("riko", llm_factory=Fake)

        async def go():
            got = ""
            async for d in s.send("ねえ"):
                got += d
                if len(got) >= 20:
                    s.stop(shown="やっほ")
        run(go())
        self.assertEqual(s.history[-1]["content"], "[嬉しい]やっほ")

    def test_nothing_saved_when_empty(self):
        s = ChatSession("riko", llm_factory=Fake)
        old = Fake.reply
        Fake.reply = ""
        try:
            run(say(s, "もしもし"))
        finally:
            Fake.reply = old
        self.assertEqual(s.history, [])

    def test_remember_every_n_turns_and_used_in_prompt(self):
        s = ChatSession("mina", llm_factory=Fake)

        async def go():
            for i in range(6):
                await say(s, f"話 {i}")
            self.assertIsNone(s.remembering)            # 最後の返事は、次に話しかけたときに記憶へ渡す
            await say(s, "話 6")
            await s.remembering
        run(go())
        self.assertEqual(store.load_memory("mina"), Fake.summary)
        self.assertEqual([m["content"] for m in store.load_pending("mina")], [])   # 渡した分は空になった
        prompt = [p for sys, p in Fake.calls if sys == ""][0]
        self.assertIn("ミナ", prompt)
        self.assertIn("相手: 話 0", prompt)
        self.assertNotIn("[嬉しい]", prompt)                # タグは外して渡す
        self.assertIn("猫が好き", s.llm.system())             # 次からの返事に渡る

    def test_reset_remembers_first(self):
        s = ChatSession("mina", llm_factory=Fake)

        async def go():
            await say(s, "タロウだよ")
            s.reset()
            await s.remembering
        run(go())
        self.assertEqual(store.load_memory("mina"), Fake.summary)
        self.assertEqual(s.history, [])

    def test_memory_keeps_old_when_answer_is_not_a_list(self):
        store.save_memory("riko", "- 前のこと")
        old = Fake.summary
        Fake.summary = "わかりました。"
        try:
            run(memory.update("riko", "リコ", [{"role": "user", "content": "やあ"}], Fake))
        finally:
            Fake.summary = old
        self.assertEqual(store.load_memory("riko"), "- 前のこと")

    def test_strip_tags(self):
        self.assertEqual(strip_tags("[嬉しい][動作:手を振る]やっほー"), "やっほー")
        self.assertEqual(strip_tags("［照れ］べつに[動作：考える]…まあね"), "べつに…まあね")
        self.assertEqual(strip_tags("[場面:教室]これは残す"), "[場面:教室]これは残す")


class MemoryPortTest(unittest.TestCase):
    """記憶の口（memory.MemoryLike）: ChatSession は記憶をこの口でだけ使う。"""

    class Rec:
        def __init__(self, dialog=()):
            self.seen, self.flushed, self.dialog = [], [], list(dialog)

        def enabled(self):
            return True

        def prompt_block(self):
            return "## 記憶\n- 相手はタロウ"

        def prompt_now(self):
            return "今は夜"

        def observe(self, role, text):
            self.seen.append((role, text))

        def recent_dialog(self):
            return self.dialog

        def flush(self, why=""):
            self.flushed.append(why)

    def setUp(self):
        Fake.calls = []
        store.delete_all("riko")

    tearDown = setUp                       # ほかのテストに会話の記録を残さない

    def test_note_memory_is_a_port(self):
        self.assertIsInstance(memory.NoteMemory("riko", lambda: "リコ", Fake), memory.MemoryLike)
        self.assertIsInstance(self.Rec(), memory.MemoryLike)

    def test_block_now_and_observe(self):
        m = self.Rec()
        s = ChatSession("riko", llm_factory=Fake, memory_=m)
        run(say(s, "やあ"))
        self.assertIn("相手はタロウ", s.llm.system())                 # 変わりにくいもの → system
        self.assertEqual([f() for f in s.llm.prompt_now], ["今は夜"])   # 毎ターン変わるもの → LLMClient の prompt_now へ
        self.assertEqual(Fake.calls[-1][1][-1]["content"], "やあ")      # 付けるのは LLMClient（test_llm で確かめる）
        self.assertEqual(s.history[0]["content"], "やあ")               # 帳面には素の発言
        self.assertEqual(m.seen, [])                                    # 最後の返事はまだ渡さない
        run(say(s, "元気？"))
        self.assertEqual(m.seen, [("user", "やあ"), (memory.SELF, "やっほー、元気？")])   # タグは外して渡す
        s.reset()
        self.assertEqual(len(m.seen), 4)
        self.assertEqual(m.flushed, ["リセット"])

    def test_cut_before_observe(self):
        m = self.Rec()
        s = ChatSession("riko", llm_factory=Fake, memory_=m)
        run(say(s, "やあ"))
        s.stop("やっほー")                                               # 受け取り終えたあとに止めた
        run(say(s, "うん"))
        self.assertEqual(m.seen[1], (memory.SELF, "やっほー"))          # 見ていない続きは覚えさせない

    def test_resume_from_memory_when_no_chat_file(self):
        d = [{"role": "user", "content": "前の話"}, {"role": "assistant", "content": "[普通]うん"}]
        s = ChatSession("riko", llm_factory=Fake, memory_=self.Rec(d))
        self.assertEqual([x["content"] for x in s.history], ["前の話", "[普通]うん"])
        run(say(s, "続き"))
        self.assertEqual(Fake.calls[-1][1][0]["content"], "前の話")     # 続きから話す
        self.assertEqual(s.memory.seen, [])                              # 記憶から読んだ分は渡し直さない

    def test_legacy_chat_file(self):
        import json
        f = store._file("chats", "riko", ".json")
        msgs = [{"role": "user", "content": f"q{i}"} if i % 2 == 0 else {"role": "assistant", "content": f"a{i}"}
                for i in range(6)]
        f.write_text(json.dumps({"messages": msgs, "since_memory": 2}, ensure_ascii=False), encoding="utf-8")
        m = self.Rec()
        s = ChatSession("riko", llm_factory=Fake, memory_=m)
        run(say(s, "次"))
        self.assertEqual([t for _, t in m.seen], ["q4", "a5"])          # 古い形: まだ覚えていなかった分だけ渡す


class ApiTest(unittest.TestCase):
    def test_memory_api_and_delete_char(self):
        c = TestClient(webapp.app)
        c.post("/api/characters", json={"id": "hana", "name": "ハナ", "system_prompt": "あなたはハナ。"})
        self.assertEqual(c.put("/api/memory/hana", json={"text": "- 相手はカレーが好き"}).json()["text"], "- 相手はカレーが好き")
        self.assertEqual(c.get("/api/memory/hana").json()["text"], "- 相手はカレーが好き")
        store.save_chat("hana", [{"role": "user", "content": "やあ"}])
        self.assertEqual(c.get("/api/chat/hana").json()["history"][0]["content"], "やあ")
        self.assertEqual(c.post("/api/chat/hana/stop").status_code, 200)
        c.delete("/api/characters/hana")
        self.assertIsNone(characters.get("hana"))
        self.assertEqual(store.load_memory("hana"), "")
        self.assertEqual(store.load_chat("hana")["messages"], [])
        self.assertEqual(c.get("/api/memory/nobody").status_code, 404)
        self.assertEqual(c.delete("/api/memory/riko").status_code, 200)


if __name__ == "__main__":
    unittest.main()
