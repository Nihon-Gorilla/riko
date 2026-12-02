"""キャラとのテキストのチャット。

ChatSession(cid).send(text) で、返事を少しずつ受け取る。会話はキャラごとに保存し（store.py）、起動し直しても続きから話せる。
返事の途中で stop() を呼ぶか、受け取る側が読むのをやめると、そこまでの返事を残して終わる。
記憶は memory.MemoryLike の口でだけ使う（既定は箇条書きの NoteMemory。開発版の SQLite の記憶も同じ口）。
ほかのアプリから使うときは、llm_factory を渡すと LLM の作り方を差し替えられる
（例: 声を出すアプリが、自前の記憶や文脈を prompt_extra に足したクライアントを渡す）。
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable

from ..core import characters, config, motions, prompts, tags
from ..core.llm import LLMClient
from . import memory, store
from .history import History, messages

EMOTION_TAGS = tags.EMOTIONS
# 動作のタグ [動作:名前] の名前 → 画面の動き（avatar.js の GESTURES の名前）
ACTION_TAGS = {"手を振る": "wave", "拍手": "clap", "ジャンプ": "jump", "考える": "think", "見回す": "look",
               "伸び": "stretch", "眠い": "sleepy"}
CHAT_RULES = ("## チャットの決まり\n"
              "- 相手とテキストで話している。話し言葉で返す。\n"
              "- 見出し・箇条書き・Markdown・URL・絵文字は使わない（相手が頼んだときを除く）。\n"
              "- 自分の名前を前置きに書かない。\n"
              "- 返事の一番最初に、気持ちのタグを 1 つだけ付ける。使えるのは " + " ".join(f"[{x}]" for x in EMOTION_TAGS)
              + " だけ（例: [嬉しい]いいね、それ）。タグは画面の表情に使われ、相手には見えない。\n"
              "- 体を動かすのが自然なとき（あいさつ・別れ・喜び・考えこむ など）だけ、返事の中に [動作:名前] を 1 つ入れてよい。"
              "名前は " + "・".join(ACTION_TAGS) + " のどれか（例: [嬉しい][動作:手を振る]おはよ）。毎回は入れない。")
prompts.register({"chat/rules": CHAT_RULES})

STOPPED = "（ここで止めた）"


def strip_tags(text: str) -> str:
    """返事の気持ちのタグと動作のタグを外す（覚えることをまとめるとき・表示するとき）。"""
    return tags.clean(text)


def system_for(cid: str, mem: memory.MemoryLike | None = None) -> str:
    c = characters.get(cid) or {}
    parts = [c.get("system_prompt") or f"あなたは「{c.get('name', cid)}」。", prompts.get("chat/rules", CHAT_RULES)]
    more = motions.tag_names()           # 自分で足した動き（画面の「🕺 動き」）も、動作のタグで使える
    if more:
        parts[-1] += "\n- 動作の名前には、ほかに " + "・".join(more) + " も使える。"
    if mem is not None:
        parts.append(mem.prompt_block())
    elif config.load()["chat"].get("memory", True):
        parts.append(memory.block(cid))
    return "\n\n".join(x for x in parts if x)


class ChatSession:
    def __init__(self, cid: str, llm_factory: Callable[[Callable[[], str]], LLMClient] | None = None,
                 memory_: memory.MemoryLike | None = None):
        """memory_: 記憶の口（memory.MemoryLike）。省くと箇条書きの記憶（memory.NoteMemory）。"""
        if not characters.get(cid):
            raise KeyError(f"キャラがいない: {cid}")
        self.cid = cid
        self._factory = llm_factory or LLMClient
        self.memory: memory.MemoryLike = memory_ or memory.NoteMemory(cid, self.name, self._factory)
        self.llm = self._factory(lambda: system_for(self.cid, self.memory))
        if isinstance(getattr(self.llm, "prompt_now", None), list):   # 毎ターン変わるものは最後の発言の側に（llm.py）
            self.llm.prompt_now.append(self.memory.prompt_now)
        d = store.load_chat(cid)
        msgs = d["messages"]
        if d.get("legacy"):                # 古い形の記録: 最後の since_memory 件のほかは、もう覚えたことにする
            for m in msgs[:max(0, len(msgs) - d["since_memory"])]:
                m["observed"] = True
        if not msgs:                       # 会話の記録が無い → 記憶の側が続きを持っていれば、そこから話す
            msgs = [{**m, "observed": True} for m in (self.memory.recent_dialog() or [])]
        self.history = History(msgs, maxlen=store.KEEP)   # 会話の帳面（開発版と共通）
        self._stop = False
        self._streaming = False
        self._cut: str | None = None      # 止めたとき、画面に出ていた本文（ここまでを残す）

    @property
    def remembering(self) -> asyncio.Task | None:
        """裏で覚えている途中の task（記憶の側が持っていれば）。"""
        return getattr(self.memory, "remembering", None)

    def name(self) -> str:
        return (characters.get(self.cid) or {}).get("name", self.cid)

    def _save(self) -> None:
        try:
            store.save_chat(self.cid, self.history)
        except OSError as e:
            print(f"[riko] ⚠ 会話を保存できない: {e}", flush=True)

    def stop(self, shown: str | None = None) -> None:
        """いま流している返事を、ここで止める。
        shown: 止めたとき画面に出ていた本文（タグは除く）。返事は読む速さで流すので、サーバーが受け取り終えたあとに
        止めることも多い。そのときも、残す返事は画面に出ていたところまでにする（見ていない続きを、言ったことにしない）。"""
        self._stop = True
        if shown is not None:
            self._cut = shown
            if not self._streaming:
                self._apply_cut()

    def _apply_cut(self) -> None:
        shown, self._cut = self._cut, None
        if shown is None:
            return
        # 残すのは画面に出ていた本文。何も出ないうちに止めたら、このやり取りは無かったことにする（history.py）
        if self.history.cut_last(shown):
            self._save()

    def _observe(self) -> None:
        """まだ記憶の側に渡していない発言を渡す。最後の返事は、あとから止めた位置で短くなることがあるので、
        次に話しかけたとき・リセットのときに渡す（見ていない続きを覚えさせない）。"""
        new = [m for m in self.history if not m.get("observed")]
        if not new:
            return
        for m in new:
            try:
                self.memory.observe("user" if m["role"] == "user" else memory.SELF, strip_tags(m["content"]))
            except Exception as e:                   # noqa: BLE001
                print(f"[riko] ⚠ 記憶に渡せなかった（会話はそのまま）: {type(e).__name__}: {e}", flush=True)
            m["observed"] = True
        self._save()

    def reset(self) -> None:
        """会話を消して最初から。まだ覚えていない分は、消す前に覚えさせる（覚えていることは残る）。"""
        self._observe()
        self.memory.flush("リセット")
        self.history = History(maxlen=store.KEEP)
        store.delete_chat(self.cid)

    async def send(self, text: str, display: str | None = None, observe: bool = True) -> AsyncIterator[str]:
        """display: 画面とログに出す相手の発言（みんなで話すとき、text には最近の流れを足して渡すので）。
        observe=False: このやり取りは記憶の側に渡さない（みんなで話すときは、場の会話を room.py が全員に渡す）。"""
        text = (text or "").strip()[:4000 if display is not None else 2000]
        if not text:
            return
        self._observe()
        conf = config.load()["chat"]
        # 頭に渡すのは最後の数往復。始まりはまとめてしか動かさない（接続先の計算の使い回しを外さない。history.py）
        msgs = messages(self.history.window(int(conf.get("history_turns", 12))))
        msgs.append({"role": "user", "content": text})   # 「いまの状況」は LLMClient が最後の発言の側に付ける
        self._stop, self._cut, self._streaming = False, None, True
        out, done = "", False
        gen = self.llm.stream(msgs, max_tokens=int(conf.get("max_tokens", 300)))
        try:
            async for d in gen:
                if self._stop:
                    break
                out += d
                yield d
            done = not self._stop
        finally:
            try:                                     # 止めたら LLM への問い合わせも閉じる（残りのトークンを使わない）
                await gen.aclose()
            except BaseException:                    # noqa: BLE001
                pass
            self._streaming = False
            # 止めた・受け取る側が読むのをやめたときも、そこまでの返事を残す（何も来ていなければ残さない）
            if out.strip():
                self.history.add_turn(text, out.strip(), stopped=not done)
                if display is not None:
                    self.history[-2]["display"] = display
                if not observe:
                    self.history[-2]["observed"] = self.history[-1]["observed"] = True
                self._save()
                if self._cut is not None:
                    self._apply_cut()
                warm = getattr(self.llm, "schedule_warm", None)   # 次のターンの頭を先に計算（prefix_warm のときだけ）
                if callable(warm):
                    warm(messages(self.history.window(int(conf.get("history_turns", 12)))))
