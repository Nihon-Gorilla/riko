"""キャラが相手について覚えていること（自由文の箇条書き）。

数往復ごと（とリセットの前）に、前のまとめ＋最近の会話を LLM に渡して、まとめ直してもらう。
点数やメーターは作らない。覚えていることは文で持ち、画面で見る・直す・消すができる（store.py の memory/<id>.md）。

記憶の口（MemoryLike）: ChatSession は記憶をこの口でだけ使う。中身は差し替えられる。
- 公開版の既定は NoteMemory（このファイル。箇条書き 1 枚）
- 開発版の src/memory.py の Memory（SQLite・日記・心の中・埋め込みで思い出す）も同じ口を持つ
"""
from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import Callable
from typing import Protocol, runtime_checkable

from ..core import config, prompts
from . import store

MEMORY_PROMPT = (
    "あなたは会話の記録係。キャラの「{name}」と相手の会話から、次に話すときに{name}が覚えておくとよいことを、"
    "短い箇条書きでまとめ直す。\n"
    "- 書くもの: 相手の名前・呼び方、好きなもの・苦手なもの、相手の暮らし・仕事・予定、した約束、二人の間であった出来事、"
    "相手が{name}について言ったこと\n"
    "- 書かないもの: その場限りの雑談・あいさつ、{name}自身の人物像（別に書いてある）、相手の住所・電話番号・パスワードのような"
    "個人を特定できる情報\n"
    "- 前のまとめと食い違うことは、新しい会話のほうを残す。古くて要らなくなったことは消す\n"
    "- 1 行に 1 つ、「- 」で始める。全部で 20 行まで。いつのことか分かるものは日付を付ける（今日は {today}）\n"
    "- 新しく覚えることが無ければ、前のまとめをそのまま返す\n\n"
    "前のまとめ:\n{memory}\n\n新しい会話:\n{talk}\n\n"
    "まとめ直した箇条書きだけを返す（前置きは書かない）。"
)
MEMORY_BLOCK = ("## 前の会話で覚えていること（相手について）\n{memory}\n"
                "（話の流れに合うときだけ、自然に使う。全部を持ち出さない。ここに無いことは、覚えていないので作らない）")
prompts.register({"chat/memory_prompt": MEMORY_PROMPT, "chat/memory_block": MEMORY_BLOCK})

_locks: dict[str, asyncio.Lock] = {}

SELF = "riko"      # observe の role で「このキャラ自身」（開発版の記憶と同じ呼び方。キャラの名前には依らない）


@runtime_checkable
class MemoryLike(Protocol):
    """記憶の口。会話の側（ChatSession・開発版の engine）は、これだけを呼ぶ。"""

    def enabled(self) -> bool:
        """覚える・思い出すをするか（設定で切れる）。"""

    def prompt_block(self) -> str:
        """変わりにくいもの（覚えていること）。system の後ろに付ける。"""

    def prompt_now(self) -> str:
        """毎ターン変わるもの（時刻・今の話で思い出すこと）。最後の発言の側に付ける（履歴には残さない）。"""

    def observe(self, role: str, text: str) -> None:
        """会話を 1 つ渡す。role は "user"（相手）・SELF（このキャラ）・ほかのキャラの名前。"""

    def recent_dialog(self) -> list[dict]:
        """起動し直した直後に、続きから話すための履歴（messages の形）。持たなければ []。"""

    def flush(self, why: str = "") -> None:
        """会話の区切り（リセット・会話の終わり）: まだ覚えていない分があれば、裏で覚える。"""


def block(cid: str) -> str:
    """人物像の後ろに付ける「覚えていること」。まだ何も無ければ空。"""
    m = store.load_memory(cid)
    return prompts.get("chat/memory_block", MEMORY_BLOCK).format(memory=m) if m else ""


def _talk(recent: list[dict], name: str) -> str:
    from .session import strip_tags
    rows = []
    for m in recent:
        role = m.get("role")
        who = "相手" if role == "user" else (m.get("name") or "ほかのキャラ") if role == "other" else name
        t = strip_tags(m.get("content") or "").strip()
        if t:
            rows.append(f"{who}: {t[:600]}")
    return "\n".join(rows)


def _clean(text: str) -> str:
    """箇条書きの行だけを残す（前置きやコードの囲みが付いて返ってきても）。"""
    rows = [x.strip() for x in (text or "").splitlines()]
    rows = [("- " + x.lstrip("-・*• ").strip()) for x in rows if x and x[0] in "-・*•"]
    return "\n".join(r for r in rows if len(r) > 2)[:store.MEMORY_MAX]


async def update(cid: str, name: str, recent: list[dict], llm_factory: Callable) -> str:
    """最近の会話から、覚えていることをまとめ直して保存する。まとめられなければ前のまま。"""
    talk = _talk(recent, name)
    if not talk:
        return store.load_memory(cid)
    lock = _locks.setdefault(cid, asyncio.Lock())
    async with lock:                       # 同じキャラを 2 つ同時にまとめ直さない（後のほうが前の結果を使う）
        old = store.load_memory(cid)
        prompt = prompts.get("chat/memory_prompt", MEMORY_PROMPT).format(
            name=name, today=dt.date.today().isoformat(), memory=old or "（まだ無い）", talk=talk)
        llm = llm_factory(lambda: "")
        out = ""
        async for d in llm.stream(prompt, max_tokens=700):
            out += d
        new = _clean(out)
        if not new:                        # 箇条書きが返ってこなかった（空・形が違う）ときは、前のまとめを残す
            return old
        return store.save_memory(cid, new)


_bg: set = set()       # 裏で覚えている途中の task（捨てられないように持っておく）


class NoteMemory:
    """公開版の記憶: 相手について覚えていることを箇条書き 1 枚で持つ（MemoryLike の口）。
    observe で渡された会話は memory/<id>.pending.json にためる。キャラの返事が every 往復ぶんたまるか、
    flush（リセットの前など）で、前のまとめ＋たまった会話を LLM に渡してまとめ直す。"""

    def __init__(self, cid: str, name: Callable[[], str], llm_factory: Callable):
        self.cid = cid
        self._name = name
        self._factory = llm_factory
        self.remembering: asyncio.Task | None = None

    def _conf(self) -> dict:
        return config.load()["chat"]

    def enabled(self) -> bool:
        return bool(self._conf().get("memory", True))

    def prompt_block(self) -> str:
        return block(self.cid) if self.enabled() else ""

    def prompt_now(self) -> str:
        return ""

    def recent_dialog(self) -> list[dict]:
        return []                          # 会話の続きは store の chats/<id>.json が持つ

    def pending(self) -> list[dict]:
        return store.load_pending(self.cid)

    def observe(self, role: str, text: str) -> None:
        text = (text or "").strip()
        if not self.enabled() or not text:
            return
        p = self.pending()
        if role == "user":
            p.append({"role": "user", "content": text})
        elif role == SELF:
            p.append({"role": "assistant", "content": text})
        else:                              # みんなで話すとき: ほかのキャラの発言（role はその名前）
            p.append({"role": "other", "name": role, "content": text})
        store.save_pending(self.cid, p)
        every = int(self._conf().get("memory_every_turns", 6))
        if role == SELF and every > 0 and sum(m["role"] == "user" for m in p) >= every:
            self.flush("たまった")

    def flush(self, why: str = "") -> None:
        p = self.pending()
        if not self.enabled() or not p:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        store.save_pending(self.cid, [])   # 渡した分は空にする（覚え損ねても会話は止めない。前と同じ）
        t = loop.create_task(self.remember(p))
        self.remembering = t
        _bg.add(t)
        t.add_done_callback(_bg.discard)

    async def remember(self, recent: list[dict]) -> str:
        """recent（最近の会話）から、覚えていることをまとめ直して保存する。失敗しても会話は止めない。"""
        try:
            return await update(self.cid, self._name(), recent, self._factory)
        except Exception as e:                       # noqa: BLE001
            print(f"[riko] ⚠ 覚えられなかった（会話はそのまま）: {type(e).__name__}: {e}", flush=True)
            return store.load_memory(self.cid)
