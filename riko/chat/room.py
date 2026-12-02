"""みんなで話す（場にいる複数のキャラ）。開発版の src/cast.py と同じ決まりにそろえる。

- メイン（画面で選んでいるキャラ）はいつも場にいる。ほかのキャラを MAX_GUESTS 人まで呼べる（ゲスト）
- 履歴はキャラごと（それぞれの ChatSession）。場の会話（room）は全員で共有し、話す番のキャラには
  「最近の流れ」として、最後の発言の側に付けて渡す（system は変えないので、接続先の計算の使い回しが外れにくい）
- だれが返事をするか: 名指しされた子 → 30 秒以内に話した子 → メイン。そのあと BANTER_MAX 回まで、
  名指しの残り、いなければ直前に話した子以外から選んで掛け合う。言うことが無ければ「パス」と返してもらい、そこで終わる
- 記憶: 場の発言は、場にいる全員の記憶に渡す（自分の発言は自分、ほかのキャラはその名前で）

画面との流れ: say(text) → 最初に話す子 → その子の reply を流す → next() → 次の子（無ければ終わり）。
"""
from __future__ import annotations

import json
import random
import time
from collections.abc import AsyncIterator, Callable

from ..core import characters, config, prompts
from . import memory
from .session import ChatSession, strip_tags

MAX_GUESTS = 2
BANTER_MAX = 2
ROOM_KEEP = 40          # 場の会話を覚えておく件数
FLOW_N = 8              # 話す番の子に渡す「最近の流れ」の件数
RECENT_S = 30           # この秒数以内に話した子は、名指しが無くても続けて返事をしやすい
PASS = "パス"

ROOM_RULES = ("## いまの場\n"
              "- いまは相手と、ほかのキャラも一緒に話している。この場にいるのは: {members}\n"
              "- 自分の台詞だけを書く。ほかのキャラの台詞や、名前の前置き（「{me}: 」など）は書かない。\n"
              "- ほかのキャラに話しかけたり、言ったことに反応したりしてよい。")
FLOW_HEAD = "（最近の流れ）"
YOUR_TURN = "（{prev}が言ったことに続けて、あなたが一言。話に入ることが無ければ「" + PASS + "」とだけ返す）"
prompts.register({"room/rules": ROOM_RULES})


def _name(cid: str) -> str:
    return (characters.get(cid) or {}).get("name", cid)


def _file():
    return config.home() / "room.json"


class Room:
    def __init__(self, session: Callable[[str], ChatSession]):
        """session: キャラの id → その子の ChatSession（画面の側と同じものを使う）。"""
        self._session = session
        self.main = ""
        self.guests: list[str] = []
        self.room: list[dict] = []          # {"who": "user" | キャラの id, "text": 本文（タグなし）, "t": 時刻}
        self._queue: list[str] = []          # このターンで、名指しされてまだ話していない子
        self._banter = 0
        self._last = ""                      # 直前に話した子
        self._ruled: set[str] = set()        # system に「いまの場」を付けている子
        self._load()

    # ---------- 保存 ----------
    def _load(self) -> None:
        try:
            d = json.loads(_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.guests = [g for g in d.get("guests", []) if characters.get(g)][:MAX_GUESTS]
        self.room = [r for r in d.get("room", []) if isinstance(r, dict)][-ROOM_KEEP:]

    def _save(self) -> None:
        try:
            _file().write_text(json.dumps({"guests": self.guests, "room": self.room[-ROOM_KEEP:]}, ensure_ascii=False),
                               encoding="utf-8")
        except OSError as e:
            print(f"[riko] ⚠ 場の会話を保存できない: {e}", flush=True)

    # ---------- 顔ぶれ ----------
    def members(self) -> list[str]:
        return [self.main] + [g for g in self.guests if g != self.main] if self.main else list(self.guests)

    def active(self) -> bool:
        """ゲストがいる（みんなで話している）か。"""
        return any(g != self.main for g in self.guests)

    def set_main(self, cid: str) -> None:
        if cid != self.main and characters.get(cid):
            self.main = cid
            self._sync_rules()

    def set_guests(self, guests: list[str]) -> list[str]:
        out = []
        for g in guests:
            if g != self.main and characters.get(g) and g not in out:
                out.append(g)
        if len(out) > MAX_GUESTS:
            raise ValueError(f"呼べるのは {MAX_GUESTS} 人まで")
        if not out and self.guests:          # みんな帰った → 場の区切り。覚えていない分を覚える
            for c in self.members():
                self._session(c).memory.flush("みんなで話すのを終えた")
        self.guests = out
        self._sync_rules()
        self._save()
        return self.members()

    def _sync_rules(self) -> None:
        """場にいる子の system に「いまの場」を付ける（いないときは外す）。顔ぶれが変わったときだけ変わる。"""
        names = "・".join(_name(c) for c in self.members())
        for c in {*self.members(), *self._ruled}:
            s = self._session(c)
            fn = getattr(s, "_room_rule", None)
            if fn and fn in s.llm.prompt_extra:
                s.llm.prompt_extra.remove(fn)
            s._room_rule = None
            if self.active() and c in self.members():
                me = _name(c)
                fn = (lambda me=me, names=names: prompts.get("room/rules", ROOM_RULES).format(members=names, me=me))
                s.llm.prompt_extra.append(fn)
                s._room_rule = fn
        self._ruled = set(self.members()) if self.active() else set()

    # ---------- 場の会話 ----------
    def _add(self, who: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.room.append({"who": who, "text": text, "t": time.time()})
        del self.room[:-ROOM_KEEP]
        for c in self.members():             # 場にいる全員の記憶へ（自分の発言は自分として）
            role = "user" if who == "user" else memory.SELF if who == c else _name(who)
            try:
                self._session(c).memory.observe(role, text)
            except Exception as e:           # noqa: BLE001
                print(f"[riko] ⚠ 記憶に渡せなかった: {type(e).__name__}: {e}", flush=True)
        self._save()

    def _flow(self, me: str, n: int = FLOW_N) -> str:
        """me に渡す「最近の流れ」（me が前に話したところより後ろ。多すぎれば最後の n 件）。"""
        rows = []
        for r in reversed(self.room):
            if r["who"] == me or len(rows) >= n:
                break
            rows.append(f"{'相手' if r['who'] == 'user' else _name(r['who'])}: {r['text']}")
        return "\n".join(reversed(rows))

    def _named(self, text: str) -> list[str]:
        """text の中で名前を呼ばれた子（前に出た順）。"""
        hits = []
        for c in self.members():
            for w in {_name(c), c}:
                i = text.find(w)
                if w and i >= 0:
                    hits.append((i, c))
                    break
        return [c for _, c in sorted(hits)]

    # ---------- 進め方 ----------
    def say(self, text: str) -> str:
        """相手が話した。場に残して、最初に返事をする子を返す。"""
        text = (text or "").strip()[:2000]
        self._add("user", text)
        self._banter = 0
        named = self._named(text)
        now = time.time()
        recent = next((r["who"] for r in reversed(self.room[:-1]) if r["who"] != "user"), "")
        recent_t = next((r["t"] for r in reversed(self.room[:-1]) if r["who"] != "user"), 0)
        if named:
            first = named[0]
        elif recent in self.members() and now - recent_t < RECENT_S:
            first = recent
        else:
            first = self.main
        self._queue = [c for c in named if c != first]
        return first

    def next(self) -> str | None:
        """掛け合い: 次に話す子（無ければ None）。"""
        if self._banter >= int(config.load().get("room", {}).get("banter_max", BANTER_MAX)) or len(self.members()) < 2:
            return None
        self._banter += 1
        if self._queue:
            return self._queue.pop(0)
        others = [c for c in self.members() if c != self._last]
        named = [c for c in self._named(self.room[-1]["text"] if self.room else "") if c in others]
        return named[0] if named else random.choice(others)

    async def reply(self, cid: str) -> AsyncIterator[str]:
        """cid の番。最近の流れを付けて、その子の ChatSession で返事を流す。"""
        s = self._session(cid)
        last = self.room[-1] if self.room else None
        flow = self._flow(cid)
        banter = bool(last and last["who"] != "user")
        if not banter:
            shown = last["text"] if last else ""
            # 流れが相手の発言だけなら、いつもの 1 対 1 と同じ形で渡す
            ask = shown if "\n" not in flow else f"{FLOW_HEAD}\n{flow}\n\n（相手の言ったことに、あなたが返す）"
        else:
            shown = ""
            ask = f"{FLOW_HEAD}\n{flow}\n\n" + YOUR_TURN.format(prev=_name(last["who"]))
        before = s.history[-1] if s.history else None
        gen = s.send(ask, display=shown, observe=False)
        try:
            async for d in gen:
                yield d
        finally:                             # 止めた・読むのをやめたときも、そこまでを場に残す
            await gen.aclose()
            self._done(cid, s, banter, before)

    def _done(self, cid: str, s: ChatSession, banter: bool, before: dict | None = None) -> None:
        """返事を受け取り終えた（止めた・読むのをやめたときも）。パスなら無かったことに、そうでなければ場に残す。"""
        h = s.history
        if len(h) < 2 or h[-1].get("role") != "assistant" or h[-1] is before:
            if banter:
                self._banter = 99            # 何も返ってこなかった → このターンはここまで
            return
        body = strip_tags(h[-1]["content"]).strip().strip("。.!！ ")
        if banter and (body == PASS or body.startswith(PASS) and len(body) <= len(PASS) + 2):
            h.cut_last("")                   # 掛け合いのパス: このやり取りは残さない
            s._save()
            self._banter = 99                # このターンの掛け合いはここまで
            return
        self._last = cid
        self._add(cid, strip_tags(h[-1]["content"]))

    def cut(self, cid: str) -> None:
        """止めたあと（ChatSession.stop が返事を短くしたあと）: 場の最後の発言も、残った本文にそろえる。"""
        s = self._session(cid)
        if self.room and self.room[-1]["who"] == cid:
            h = s.history
            if h and h[-1].get("role") == "assistant":
                self.room[-1]["text"] = strip_tags(h[-1]["content"]).strip()
            else:
                self.room.pop()
            self._save()
        self._banter = 99

    def reset(self) -> None:
        """場の会話を消す（それぞれのキャラとの会話・覚えていることはそのまま）。"""
        self.room = []
        self._save()

    def log(self) -> list[dict]:
        return [{"who": r["who"], "name": "あなた" if r["who"] == "user" else _name(r["who"]), "text": r["text"]}
                for r in self.room]
