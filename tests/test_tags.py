"""タグの読み方（公開版・開発版で共通の riko.core.tags）。"""
import unittest

from riko.core import tags as t


def feed_all(f, pieces):
    out, found = "", []
    for p in pieces:
        a, b = f.feed(p)
        out += a
        found += b
    a, b = f.flush()
    return out + a, found + b


class TagsTest(unittest.TestCase):
    def test_head(self):
        self.assertEqual(t.take_head(""), ("", "", False))
        self.assertEqual(t.take_head("[嬉"), ("", "", False))            # まだ判定できない
        self.assertEqual(t.take_head("[嬉しい] やあ"), ("嬉しい", "やあ", True))
        self.assertEqual(t.take_head("やあ"), ("", "やあ", True))
        self.assertEqual(t.take_head("[動作:手を振る]やあ"), ("", "[動作:手を振る]やあ", True))   # 名前つきは気持ちではない
        self.assertEqual(t.take_head("[これはとても長い括弧の中身です"), ("", "[これはとても長い括弧の中身です", True))
        self.assertEqual(t.split_head("【照れ】べつに"), ("照れ", "べつに"))

    def test_strip_and_aliases(self):
        text, found = t.strip("やあ[动作：手を振る]、またね[動作:拍手]")
        self.assertEqual(text, "やあ、またね")
        self.assertEqual(found, [("動作", "手を振る"), ("動作", "拍手")])
        self.assertEqual(t.clean("[嬉しい][動作:考える]うーん"), "うーん")

    def test_filter_split_across_pieces(self):
        out, found = feed_all(t.TagFilter(), ["おは", "よ[動", "作:手を", "振る]ね", "。[メモ"])
        self.assertEqual(out, "おはよね。[メモ")                         # 名前の無い括弧は本文に戻す
        self.assertEqual(found, [("動作", "手を振る")])

    def test_unclosed_tag_dropped_at_end(self):
        out, found = feed_all(t.TagFilter(), ["じゃあね[動作:手を"])
        self.assertEqual((out, found), ("じゃあね", []))

    def test_extra_tags_with_long_hold(self):
        """使う側がタグを足せる（開発版の「新しい動き」など。長い説明は閉じるまで溜める）。"""
        learn = t.Tag("新しい動き", min_len=2, hold=140)
        mimic = t.Tag("真似する", min_len=0, colon_optional=True, hold=140)
        f = t.TagFilter((learn, mimic, t.ACTION))
        desc = "両手を頭の上で大きく振ってから、くるっと一回転して最後に決めポーズをする動き"
        out, found = feed_all(f, ["いくよ[新しい動き:", desc[:20], desc[20:], "]完成", "[真似する]"])
        self.assertEqual(out, "いくよ完成")
        self.assertEqual(found, [("新しい動き", desc), ("真似する", "")])


if __name__ == "__main__":
    unittest.main()
