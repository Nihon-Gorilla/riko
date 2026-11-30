"""キャラとのテキストのチャット。

ChatSession(cid).send(text) で、返事を少しずつ受け取る。履歴はセッションが持つ（直近 N 往復）。
ほかのアプリから使うときは、llm_factory を渡すと LLM の作り方を差し替えられる
（例: 声を出すアプリが、自前の記憶や文脈を prompt_extra に足したクライアントを渡す）。
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable

from ..core import characters, config, prompts
from ..core.llm import LLMClient

EMOTION_TAGS = ("普通", "嬉しい", "照れ", "呆れ", "ツッコミ", "心配", "驚き", "悲しい", "怒り")
CHAT_RULES = ("## チャットの決まり\n"
              "- 相手とテキストで話している。話し言葉で返す。\n"
              "- 見出し・箇条書き・Markdown・URL・絵文字は使わない（相手が頼んだときを除く）。\n"
              "- 自分の名前を前置きに書かない。\n"
              "- 返事の一番最初に、気持ちのタグを 1 つだけ付ける。使えるのは " + " ".join(f"[{x}]" for x in EMOTION_TAGS)
              + " だけ（例: [嬉しい]いいね、それ）。タグは画面の表情に使われ、相手には見えない。")
prompts.register({"chat/rules": CHAT_RULES})


def system_for(cid: str) -> str:
    c = characters.get(cid) or {}
    return "\n\n".join(x for x in [c.get("system_prompt") or f"あなたは「{c.get('name', cid)}」。",
                                   prompts.get("chat/rules", CHAT_RULES)] if x)


class ChatSession:
    def __init__(self, cid: str, llm_factory: Callable[[Callable[[], str]], LLMClient] | None = None):
        if not characters.get(cid):
            raise KeyError(f"キャラがいない: {cid}")
        self.cid = cid
        self.history: list[dict] = []
        self.llm = (llm_factory or LLMClient)(lambda: system_for(self.cid))

    def name(self) -> str:
        return (characters.get(self.cid) or {}).get("name", self.cid)

    def reset(self) -> None:
        self.history = []

    async def send(self, text: str) -> AsyncIterator[str]:
        text = (text or "").strip()
        if not text:
            return
        conf = config.load()["chat"]
        n = int(conf.get("history_turns", 12)) * 2
        msgs = self.history[-n:] + [{"role": "user", "content": text[:2000]}]
        out = ""
        async for d in self.llm.stream(msgs, max_tokens=int(conf.get("max_tokens", 300))):
            out += d
            yield d
        self.history += [{"role": "user", "content": text[:2000]}, {"role": "assistant", "content": out.strip()}]
        self.history = self.history[-n:]
