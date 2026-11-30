"""OpenAI 互換の LLM クライアント（OpenRouter・DeepSeek 公式・ローカルの互換サーバーなど）。

LLMClient(system).stream(prompt) で、返事を少しずつ受け取る。
system は文字列か、呼ぶたびに文字列を返す関数（キャラの設定を後から変えても効くように）。
prompt_extra に関数を足すと、その返り値を system の後ろに付ける（ほかのアプリが文脈を足す口）。
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable

import httpx

from . import config


class LLMError(RuntimeError):
    pass


class LLMClient:
    def __init__(self, system: str | Callable[[], str] = "", conf: dict | None = None):
        self.system = system
        self.conf = conf                               # None なら毎回 config.load() の llm を使う
        self.prompt_extra: list[Callable[[], str]] = []

    def _conf(self) -> dict:
        return dict(self.conf if self.conf is not None else config.load()["llm"])

    def _system(self) -> str:
        s = self.system() if callable(self.system) else (self.system or "")
        extra = [x for x in (f() for f in self.prompt_extra) if x]
        return "\n\n".join([s, *extra]).strip()

    def messages(self, prompt: str | list[dict]) -> list[dict]:
        msgs = [{"role": "user", "content": prompt}] if isinstance(prompt, str) else list(prompt)
        sys = self._system()
        return ([{"role": "system", "content": sys}] if sys else []) + msgs

    async def stream(self, prompt: str | list[dict], record: bool = False, max_tokens: int = 400) -> AsyncIterator[str]:
        """返事を少しずつ返す。prompt は文字列（1 回の問い）か、messages の一覧（会話の履歴つき）。
        record は旧版との互換のための引数（ここでは履歴を持たない。履歴は呼ぶ側が持つ）。"""
        c = self._conf()
        key = config.api_key(c)
        if not key:
            raise LLMError(f"API キーが無い。環境変数 {c.get('api_key_env') or 'OPENROUTER_API_KEY'} に入れてから起動して")
        body = {"model": c["model"], "messages": self.messages(prompt), "max_tokens": max_tokens,
                "temperature": c.get("temperature", 0.9), "stream": True, **(c.get("extra_body") or {})}
        url = c["base_url"].rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=c.get("timeout_s", 90)) as cl:
            async with cl.stream("POST", url, json=body, headers=headers) as r:
                if r.status_code != 200:
                    text = (await r.aread()).decode("utf-8", "replace")[:300]
                    raise LLMError(f"LLM の接続先がエラーを返した（{r.status_code}）: {text}")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        d = json.loads(data)
                    except ValueError:
                        continue
                    if d.get("error"):
                        raise LLMError(f"LLM の接続先のエラー: {d['error']}")
                    for ch in d.get("choices") or []:
                        t = (ch.get("delta") or {}).get("content")
                        if t:
                            yield t

    async def complete(self, prompt: str | list[dict], max_tokens: int = 400) -> str:
        out = ""
        async for d in self.stream(prompt, max_tokens=max_tokens):
            out += d
        return out.strip()
