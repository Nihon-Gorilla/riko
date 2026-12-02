"""返事の中のタグを読む（公開版・開発版で共通の部品）。

- 気持ちのタグ: 返事の頭の [嬉しい] など。括弧の中は 1〜8 文字で、「:」を含まないもの。画面の表情や声に使う
- 名前つきのタグ: 文中のどこにでも置ける [動作:手を振る] など。どの名前を読むかは使う側が Tag で決める
  （公開版は「動作」だけ。開発版は「新しい動き」「真似する」「姿勢」なども足す）
- 返事は少しずつ届くので、タグが届ききるまでは本文に出さない（TagFilter / take_head）

会話の履歴にはタグ付きのまま残す（LLM がタグを付け続けやすい）。画面・声・覚えることには、タグを外して渡す。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

OPEN = "[［【"
CLOSE = "]］】"
_HEAD_RE = re.compile(r"^[\[［【]([^\]］】\s]{1,8})[\]］】]\s*")
HOLD = 24              # 閉じていない括弧を、タグの途中かもしれないとして溜めておく長さ
EMOTIONS = ("普通", "嬉しい", "照れ", "呆れ", "ツッコミ", "心配", "驚き", "悲しい", "怒り")


@dataclass(frozen=True)
class Tag:
    """名前つきのタグ [名前:値] の決まり。"""
    name: str                          # タグの名前（「動作」など）
    aliases: tuple[str, ...] = ()      # 同じ意味の別名（「动作」など）
    min_len: int = 1                   # 値の長さ
    max_len: int = 120
    colon_optional: bool = False       # [真似する] のように「:値」を省けるか
    hold: int = HOLD                   # 閉じるのを待つ長さ（長い説明が入るものは長く）

    @property
    def words(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)

    def regex(self) -> re.Pattern:
        names = "|".join(re.escape(w) for w in self.words)
        colon = r"[:：]?" if self.colon_optional else r"[:：]"
        return re.compile(rf"[\[［【]\s*(?:{names})\s*{colon}\s*([^\]］】]{{{self.min_len},{self.max_len}}}?)\s*[\]］】]")


ACTION = Tag("動作", aliases=("动作",))


# ---------- 気持ちのタグ（返事の頭） ----------
def take_head(buf: str) -> tuple[str, str, bool]:
    """少しずつ届く返事の頭から、気持ちのタグを抜く。戻り値 (気持ち, 流してよい本文, 判定済みか)。
    気持ちのタグが無ければ気持ちは ""。判定に文字が足りない間は ("", "", False) を返すので、呼ぶ側はもう少し溜める。"""
    s = buf.lstrip()
    if not s:
        return "", "", False
    if s[0] not in OPEN:                   # タグなし
        return "", buf, True
    m = _HEAD_RE.match(s)
    if m and re.search(r"[:：]", m.group(1)):   # 頭が [動作:xx] など「名前:値」のタグ → 気持ちのタグは無い
        return "", buf, True
    if m:
        return m.group(1), s[m.end():], True
    if len(s) > 12:                        # 閉じないまま長い → タグではなかった
        return "", buf, True
    return "", "", False


def split_head(text: str) -> tuple[str, str]:
    """まとまった返事から、頭の気持ちのタグを抜く → (気持ち, 残り)。"""
    emo, rest, done = take_head(text or "")
    return (emo, rest) if done else ("", text or "")


# ---------- 名前つきのタグ（文中） ----------
def strip(text: str, tags: tuple[Tag, ...] | list[Tag] = (ACTION,)) -> tuple[str, list[tuple[str, str]]]:
    """まとまった文字列から、名前つきのタグを全部抜く → (本文, [(名前, 値), ...])。
    並びは tags の順（同じ名前の中は文中の順）。名前は Tag.name にそろえる（別名で書かれていても）。"""
    text = text or ""
    found: list[tuple[str, str]] = []
    for t in tags:
        rx = t.regex()
        found += [(t.name, m.group(1).strip()) for m in rx.finditer(text)]
        text = rx.sub("", text)
    return text, found


def _open_tail(tail: str, tags) -> Tag | None:
    """閉じていない「[名前…」（名前の途中まででも）が、どのタグのものか。"""
    t = tail[1:].lstrip()
    if not t:
        return None
    for tag in tags:
        if any(t.startswith(w) or w.startswith(t) for w in tag.words):
            return tag
    return None


class TagFilter:
    """少しずつ届く返事から、名前つきのタグを抜きながら本文を流す。
    feed(増分) → (流してよい本文, [(名前, 値), ...])。最後に flush()。"""

    def __init__(self, tags: tuple[Tag, ...] | list[Tag] = (ACTION,)):
        self.tags = tuple(tags)
        self.buf = ""
        names = "|".join(re.escape(w) for t in self.tags for w in t.words)
        self._tail_re = re.compile(rf"[\[［【]\s*(?:{names})[^\]］】]*$")

    def feed(self, delta: str) -> tuple[str, list[tuple[str, str]]]:
        self.buf += delta or ""
        text, found = strip(self.buf, self.tags)
        # 末尾に閉じていない開き括弧があれば、タグの途中かもしれないので残す
        i = max(text.rfind(c) for c in OPEN)
        if i >= 0 and not any(c in text[i:] for c in CLOSE):
            tag = _open_tail(text[i:], self.tags)
            hold = max(HOLD, tag.hold) if tag else HOLD
            if len(text) - i <= hold:
                self.buf = text[i:]
                return text[:i], found
        self.buf = ""
        return text, found

    def flush(self) -> tuple[str, list[tuple[str, str]]]:
        text, found = strip(self.buf, self.tags)
        self.buf = ""
        return self._tail_re.sub("", text), found      # 閉じないまま終わったタグは捨てる


def clean(text: str, tags: tuple[Tag, ...] | list[Tag] = (ACTION,)) -> str:
    """表示・読み上げ・覚えることに使う本文（頭の気持ちのタグと、名前つきのタグを外す）。"""
    return strip(split_head(text)[1], tags)[0].strip()
