"""みんなで話す（room.py）。偽物の LLM で回す（API を使わない）。"""
import asyncio
import os
import tempfile
import unittest

os.environ.setdefault("RIKO_HOME", tempfile.mkdtemp(prefix="riko-test-"))
os.environ["RIKO_NO_DOWNLOAD"] = "1"

from riko.chat import room as room_mod, store  # noqa: E402
from riko.chat.room import Room  # noqa: E402
from riko.chat.session import ChatSession  # noqa: E402


class Fake:
    """返事はキャラごとに決めた文。掛け合いの番（「パス」と頼まれた）は answer_turn を返す。"""
    answer_turn = "[普通]パス"
    calls: list = []

    def __init__(self, system=""):
        self.system = system
        self.prompt_extra = []
        self.prompt_now = []

    async def stream(self, prompt, record=False, max_tokens=400):
        sys = self.system() + "\n".join(f() for f in self.prompt_extra)
        Fake.calls.append((sys, prompt))
        last = prompt[-1]["content"] if isinstance(prompt, list) else prompt
        if sys == "":
            text = "- 覚えた"
        elif room_mod.PASS in last:
            text = Fake.answer_turn
        elif "「ミナ: 」" in sys:                  # 「いまの場」の決まりに自分の名前が入る
            text = "[嬉しい]ミナだよ。リコはどう？"
        else:
            text = "[普通]リコだけど"
        for ch in text:
            await asyncio.sleep(0)
            yield ch


def run(coro):
    return asyncio.run(coro)


async def drain(agen):
    out = ""
    async for d in agen:
        out += d
    return out


class RoomTest(unittest.TestCase):
    def setUp(self):
        Fake.calls = []
        Fake.answer_turn = "[普通]パス"
        for cid in ("riko", "mina", "jin"):
            store.delete_all(cid)
        f = room_mod._file()
        if f.exists():
            f.unlink()
        self.sessions = {}
        self.r = Room(lambda c: self.sessions.setdefault(c, ChatSession(c, llm_factory=Fake)))
        self.r.set_main("riko")

    tearDown = setUp

    def test_alone_is_not_active(self):
        self.assertFalse(self.r.active())
        self.assertEqual(self.r.members(), ["riko"])

    def test_named_first_then_banter_and_pass(self):
        self.r.set_guests(["mina"])
        self.assertIn("この場にいるのは: リコ・ミナ", "\n".join(f() for f in self.sessions["mina"].llm.prompt_extra))
        first = self.r.say("ミナ、元気？")
        self.assertEqual(first, "mina")                                   # 名指し
        self.assertEqual(run(drain(self.r.reply(first))), "[嬉しい]ミナだよ。リコはどう？")
        nxt = self.r.next()
        self.assertEqual(nxt, "riko")                                     # 返事の中で呼ばれた子
        Fake.answer_turn = "[普通]べつに"
        run(drain(self.r.reply(nxt)))
        sent = Fake.calls[-1][1][-1]["content"]
        self.assertIn("ミナ: ミナだよ。リコはどう？", sent)                # 最近の流れを付けて渡す
        self.assertEqual([x["who"] for x in self.r.log()], ["user", "mina", "riko"])
        Fake.answer_turn = "[普通]パス"
        n3 = self.r.next()
        self.assertEqual(n3, "mina")
        run(drain(self.r.reply(n3)))
        self.assertEqual(len(self.r.log()), 3)                            # パスは残さない
        self.assertIsNone(self.r.next())                                  # パスのあとは終わり
        h = self.sessions["mina"].history                                  # パスのやり取りは帳面からも消える
        self.assertEqual(len(h), 2)
        self.assertEqual(h[0]["display"], "ミナ、元気？")

    def test_stop_cuts_room_line(self):
        self.r.set_guests(["mina"])
        run(drain(self.r.reply(self.r.say("ミナ、やあ"))))
        self.sessions["mina"].stop(shown="ミナだよ")                       # 画面がここまで出したところで止めた
        self.r.cut("mina")
        self.assertEqual(self.r.log()[-1]["text"], "ミナだよ")
        self.assertIsNone(self.r.next())                                  # 止めたら掛け合いは続けない

    def test_memory_gets_names(self):
        self.r.set_guests(["mina"])
        run(drain(self.r.reply(self.r.say("ミナ、やあ"))))
        p = store.load_pending("riko")
        self.assertEqual(p[-1], {"role": "other", "name": "ミナ", "content": "ミナだよ。リコはどう？"})
        self.assertEqual(store.load_pending("mina")[-1]["role"], "assistant")

    def test_default_is_main_and_limits(self):
        self.r.set_guests(["mina"])
        self.assertEqual(self.r.say("こんにちは"), "riko")
        old, room_mod.MAX_GUESTS = room_mod.MAX_GUESTS, 1
        try:
            with self.assertRaises(ValueError):
                self.r.set_guests(["mina", "jin"])
        finally:
            room_mod.MAX_GUESTS = old
        self.r.set_guests([])
        self.assertFalse(self.r.active())
        self.assertEqual(self.sessions["mina"].llm.prompt_extra, [])        # 帰したら「いまの場」を外す


if __name__ == "__main__":
    unittest.main()
