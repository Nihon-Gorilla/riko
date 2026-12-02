"""会話の帳面（相手とキャラのやり取りの並び）。公開版の ChatSession と、開発版の LLMClient の両方が使う。

History は list の仲間（append・extend・clear・[-1]・len・for がそのまま使える）。足したのは:
- add_turn(user, assistant)       : 1 往復を足す（止めた返事には stopped を付ける）
- trim(turns) / trim_turns(...)   : 上限を超えたら、数往復ぶん余分に「まとめて」削る
- window(turns)                   : 削らずに、頭に渡す範囲だけを返す（範囲の始まりは、まとめてしか動かない）
- cut_last(shown)                 : 止めた返事を、画面に出ていたところまでにする
- messages(items)                 : 頭に渡す形（role と content だけ）

まとめて削る理由: 毎ターン 1 往復ずつ削ると、頭に渡す並びの先頭が毎回ずれて、接続先の計算の使い回し
（prefix キャッシュ）が外れ、毎回全部を計算し直す。上限を超えたときだけ、slack 往復ぶん余分に削ると、
そのあと slack 往復のあいだ先頭が動かない（ローカルの頭では返事の出だしが数秒〜十数秒ちがう）。
"""
from __future__ import annotations

from collections.abc import Iterable

from ..core import tags


def default_slack(turns: int) -> int:
    return max(1, turns // 3)


def trim_turns(hist: list, turns: int, slack: int | None = None) -> list:
    """hist が turns 往復を超えていたら、(turns - slack) 往復まで削った並びを返す（超えていなければ hist そのもの）。
    先頭は相手の発言から始める。"""
    if len(hist) <= turns * 2:
        return hist
    slack = default_slack(turns) if slack is None else slack
    hist = hist[-max(2, (turns - slack) * 2):]
    while hist and hist[0].get("role") != "user":
        hist = hist[1:]
    return hist


def messages(items: Iterable[dict]) -> list[dict]:
    """頭に渡す形（role と content だけ。stopped などの印は渡さない）。"""
    return [{"role": m["role"], "content": m["content"]} for m in items]


class History(list):
    """会話の帳面。maxlen を渡すと、超えた分を古い方から捨てる（collections.deque の maxlen と同じ動き）。"""

    def __init__(self, items: Iterable[dict] = (), maxlen: int | None = None):
        super().__init__(items)
        self.maxlen = maxlen
        self._start = 0                        # window() の始まり
        self._cap()

    def _cap(self) -> None:
        if self.maxlen is not None and len(self) > self.maxlen:
            n = len(self) - self.maxlen
            del self[:n]
            self._start = max(0, self._start - n)

    def append(self, item: dict) -> None:
        super().append(item)
        self._cap()

    def extend(self, items: Iterable[dict]) -> None:
        super().extend(items)
        self._cap()

    def clear(self) -> None:
        super().clear()
        self._start = 0

    def replace(self, items: Iterable[dict]) -> None:
        """中身をまるごと入れ替える（読み直し・削ったあと）。"""
        items = list(items)
        super().clear()
        super().extend(items)
        self._start = 0
        self._cap()

    # ---------- 足す ----------
    def add_turn(self, user: str, assistant: str, stopped: bool = False) -> None:
        self.append({"role": "user", "content": user})
        self.append({"role": "assistant", "content": assistant, **({"stopped": True} if stopped else {})})

    # ---------- 削る・頭に渡す範囲 ----------
    def trim(self, turns: int, slack: int | None = None) -> bool:
        """上限を超えていたら、まとめて削る（帳面そのものを短くする）。削ったら True。"""
        kept = trim_turns(list(self), turns, slack)
        if len(kept) == len(self):
            return False
        self.replace(kept)
        return True

    def window(self, turns: int, slack: int | None = None) -> list[dict]:
        """帳面は削らずに、頭に渡す範囲（最後の turns 往復まで）を返す。範囲の始まりは、超えたときだけ
        まとめて進む（trim と同じ並びになる）。保存する帳面は長く、頭に渡すのは短く、のときに使う。"""
        self._start = min(self._start, len(self))
        if len(self) - self._start > turns * 2:
            view = trim_turns(list(self[self._start:]), turns, slack)
            self._start = len(self) - len(view)
        while self._start < len(self) and self[self._start].get("role") != "user":
            self._start += 1
        return list(self[self._start:])

    # ---------- 止めた返事 ----------
    def cut_last(self, shown: str) -> str | None:
        """最後の返事を、画面に出ていた本文 shown（タグは除く）までにする。
        戻り値: "kept"（出ていたところまで残した）・"dropped"（何も出ていなかった → その往復を消した）・
        None（最後まで出ていた・別の返事のこと → 何もしない）。"""
        if len(self) < 2 or self[-1].get("role") != "assistant":
            return None
        last = self[-1]
        raw = last["content"]
        body = tags.clean(raw)
        shown = (shown or "").strip()
        if not body.startswith(shown) or (len(shown) >= len(body) and not last.get("stopped")):
            return None
        if shown:
            emo = tags.split_head(raw)[0]      # 気持ちのタグは付け直す（動作のタグは外れる）
            self[-1] = {**last, "content": (f"[{emo}]" if emo else "") + shown, "stopped": True}
            return "kept"
        del self[-2:]
        self._start = min(self._start, len(self))
        return "dropped"
