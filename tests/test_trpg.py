"""TRPG を偽物の LLM で最後まで回す（API を使わない）。"""
import asyncio
import os
import random
import tempfile
import unittest

os.environ["RIKO_HOME"] = tempfile.mkdtemp(prefix="riko-test-")

from riko.trpg import airpg  # noqa: E402
from riko.trpg.runner import Runner  # noqa: E402

PLAN = ('{"final": "プリンを食べた犯人を特定する", "core": "推理", "genre": "ほのぼのミステリー", "avoid": "毒・陰謀", '
        '"acts": [{"name": "台所の謎", "goal": "犯人を突き止める", "contest": "", "kind": ""}], '
        '"stage": {"scope": "夜の家", "why": "同じ家に住む", "people": [{"name": "リコ", "role": "仲間", "aim": "x"}, '
        '{"name": "サチ", "role": "母", "aim": "夕飯を作りたい"}, {"name": "ケンタ", "role": "兄", "aim": "夜食がほしい"}], '
        '"rules": ["冷蔵庫は共有"]}, "culprit": "ケンタ"}')


class FakeLLM:
    calls: list[str] = []

    def __init__(self, system=""):
        self.system = system
        self.prompt_extra = []

    async def stream(self, prompt, record=False, max_tokens=400):
        p = prompt if isinstance(prompt, str) else prompt[-1]["content"]
        FakeLLM.calls.append(p)
        if "幕構成を作る" in p:
            out = PLAN
        elif "起承転結で" in p:
            out = '{"steps": ["起: 台所を調べる", "承: 話を聞く", "転: 食い違いに気づく", "結: 名指しする"]}'
        elif "サイコロの判定が要るか" in p:
            out = "[判定: あなた | 冷蔵庫を調べる | 普]"
        elif "システム通知" in p:
            out = "それ、ちゃんと調べたほうがいいよ。"
        elif "最後の手" in p or "後日談" in p:
            out = "犯人はケンタだった。みんなで笑った。[終幕]"
        else:
            out = "冷蔵庫が低くうなる。[題: プリン事件] [状態: 場所=台所; 目的=犯人探し; 状況=調査中] [方針: 調べる]"
        for i in range(0, len(out), 7):
            yield out[i:i + 7]


class TrpgTest(unittest.TestCase):
    def test_full_run(self):
        lines = []

        async def on_line(who, name, text):
            lines.append((who, name, text))

        async def go():
            r = Runner(on_line=on_line, llm_factory=FakeLLM, rng=random.Random(1))
            await r.op("new", members=["riko", "jin"], theme="夜の台所でプリンが消えた", turns=4)
            for _ in range(200):
                await asyncio.sleep(0.01)
                g = r.g
                if g.phase == "over" and not r.busy():
                    break
                if g.waiting:
                    await r.op("say", text="冷蔵庫の中を調べる")
            return r

        r = asyncio.run(go())
        st = r.state()
        self.assertEqual(st["phase"], "over")
        self.assertEqual(st["title"], "プリン事件")
        self.assertEqual(r.error, "")
        self.assertTrue(any(w == "dice" for w, _, _ in lines), "サイコロが振られていない")
        self.assertTrue(any(w == "riko" for w, _, _ in lines) and any(w == "jin" for w, _, _ in lines))
        # 画面の state に真相（筋書き・人物の狙い）が出ていない
        self.assertNotIn("ケンタ", str({k: v for k, v in st.items() if k not in ("log",)}))
        self.assertNotIn("road", st)
        # GM の語りにタグが残っていない
        for who, _, text in lines:
            if who == "gm":
                self.assertNotIn("[", text)

    def test_mystery_accusation(self):
        """謎解き: 名指しの当たり外れはコードが決める。外れなら続き、当たりで終わる。名指しではサイコロを振らない。"""
        class MysteryLLM(FakeLLM):
            async def stream(self, prompt, record=False, max_tokens=400):
                p = prompt if isinstance(prompt, str) else prompt[-1]["content"]
                if "名指ししているか" in p:
                    out = "[名指し: ケンタ]" if "ケンタが" in p else "[名指し: サチ]" if "サチが" in p else "[なし]"
                    yield out
                    return
                if "サイコロの判定が要るか" in p:
                    yield "[判定なし]"
                    return
                async for d in super().stream(prompt, record, max_tokens):
                    yield d

        lines = []

        async def on_line(who, name, text):
            lines.append((who, text))

        inputs = iter(["周りを見る", "サチさんに話を聞く", "サチが犯人だ", "冷蔵庫を調べる", "ケンタが犯人だ"])

        async def go():
            r = Runner(on_line=on_line, llm_factory=MysteryLLM, rng=random.Random(2))
            await r.op("new", members=["riko", "jin"], theme="夜の台所でプリンが消えた。犯人を探す", turns=10)
            for _ in range(400):
                await asyncio.sleep(0.01)
                if r.g.phase == "over" and not r.busy():
                    break
                if r.g.waiting:
                    await r.op("say", text=next(inputs, "もう一度調べる"))
            return r

        r = asyncio.run(go())
        self.assertTrue(r.mystery)
        self.assertEqual(r.g.phase, "over")
        self.assertEqual(r.misses, 1)                       # サチは外れ
        self.assertEqual(r.g.turn, 5)                       # ケンタで当たり → そこで終わる
        self.assertEqual(r.g.rolls, [])                     # 名指し・質問ではサイコロを振らない
        self.assertTrue(all(not a.get("contest") for a in r.g.plan))
        self.assertNotIn("リコ", [x["name"] for x in r.g.bible["people"]])   # 仲間は顔ぶれ（容疑者）から外す
        # だれも呼ばれていない手でも、仲間が話している
        self.assertGreaterEqual(sum(1 for w, _ in lines if w in ("riko", "jin")), 5)

    def test_bands(self):
        self.assertEqual(airpg.band(12, 9), "大成功")
        self.assertEqual(airpg.band(2, 5), "大失敗")
        self.assertEqual(airpg.band(10, 7), "大成功")
        self.assertEqual(airpg.band(7, 7), "成功")
        self.assertEqual(airpg.band(6, 7), "失敗")


if __name__ == "__main__":
    unittest.main()
