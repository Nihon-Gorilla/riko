"""会話の帳面（riko.chat.history）。公開版と開発版の両方が使う。"""
import unittest

from riko.chat.history import History, messages, trim_turns


def _turns(n, start=0):
    out = []
    for i in range(start, start + n):
        out += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]
    return out


class TrimTest(unittest.TestCase):
    def test_trim_in_chunks(self):
        h = History(_turns(15))
        self.assertFalse(h.trim(15))                                # 上限ちょうどは削らない
        h.extend(_turns(1, 15))
        self.assertTrue(h.trim(15))
        self.assertEqual((len(h), h[0]["content"]), (20, "q6"))     # 超えたら 5 往復ぶん余分に削る
        for i in range(16, 21):                                     # そのあと 5 往復は先頭が動かない
            h.extend(_turns(1, i))
            h.trim(15)
            self.assertEqual(h[0]["content"], "q6")

    def test_trim_starts_with_user(self):
        hist = [{"role": "assistant", "content": "x"}] + _turns(5)
        self.assertEqual(trim_turns(hist, 2, 1)[0]["role"], "user")

    def test_window_matches_trim_without_cutting(self):
        h, t = History(), History()
        heads = []
        for i in range(40):
            h.extend(_turns(1, i))
            t.extend(_turns(1, i))
            t.trim(12)
            w = h.window(12)
            self.assertEqual(w, list(t))                             # 頭に渡す範囲は trim と同じ
            heads.append(w[0]["content"])
        self.assertEqual(len(h), 80)                                 # 帳面そのものは削らない
        self.assertLess(len(set(heads)), 12)                         # 始まりはまとめてしか動かない

    def test_maxlen_like_deque(self):
        h = History(maxlen=4)
        h.extend(_turns(3))
        self.assertEqual([m["content"] for m in h], ["q1", "a1", "q2", "a2"])
        h.append({"role": "user", "content": "q3"})
        self.assertEqual(h[0]["content"], "a1")


class CutTest(unittest.TestCase):
    def test_cut_keeps_shown_and_emotion(self):
        h = History()
        h.add_turn("やあ", "[嬉しい][動作:手を振る]やっほー、元気？")
        self.assertEqual(h.cut_last("やっほー"), "kept")
        self.assertEqual(h[-1], {"role": "assistant", "content": "[嬉しい]やっほー", "stopped": True})

    def test_cut_nothing_shown_drops_turn(self):
        h = History(_turns(1))
        h.add_turn("やあ", "[普通]うん")
        self.assertEqual(h.cut_last(""), "dropped")
        self.assertEqual(len(h), 2)

    def test_cut_fully_shown_does_nothing(self):
        h = History()
        h.add_turn("やあ", "[普通]うん")
        self.assertIsNone(h.cut_last("うん"))
        self.assertIsNone(h.cut_last("別の返事"))
        self.assertEqual(h[-1]["content"], "[普通]うん")

    def test_messages_drop_marks(self):
        h = History()
        h.add_turn("やあ", "[普通]う", stopped=True)
        self.assertEqual(messages(h)[-1], {"role": "assistant", "content": "[普通]う"})


if __name__ == "__main__":
    unittest.main()
