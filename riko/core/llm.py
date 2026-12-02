"""OpenAI 互換の LLM クライアント（OpenRouter・DeepSeek 公式・ローカルの互換サーバーなど）。

LLMClient(system).stream(prompt) で、返事を少しずつ受け取る。
system は文字列か、呼ぶたびに文字列を返す関数（キャラの設定を後から変えても効くように）。
prompt_extra に関数を足すと、その返り値を system の後ろに付ける（ほかのアプリが文脈を足す口）。
prompt_now に関数を足すと、その返り値を最後の発言の側に「いまの状況」として付ける（毎ターン変わるもの）。
同じ話を繰り返していたら、その注意も最後の発言の側に付ける（loop_guard。既定で入）。
llama-server につなぐときは prefix_warm を true にすると、返事のあとに次のターンの頭を先に計算しておく。

送る・再試行する・予備のモデルに替える・届いた分を読む、の部分は stream_chat()（ほかのアプリもこれを使う）。
- 混んでいる（429・5xx）・時間切れ・つながらないときは、同じモデルでもう 1 回、だめなら fallback_models を順に試す
- 1 文字でも届いたあとに切れたら、やり直さない（同じ返事を 2 回言わないように）
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable

import httpx

from . import config

RETRY_CODES = frozenset({429, 500, 502, 503, 504})


class LLMError(RuntimeError):
    """LLM の接続先のエラー。status は HTTP の状態コード（分かるとき）。"""

    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


def _retryable(e: Exception) -> bool:
    return getattr(e, "status", None) in RETRY_CODES or isinstance(
        e, (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError))


async def _once(client: httpx.AsyncClient, url: str, headers: dict, body: dict,
                on_usage: Callable[[dict], None] | None) -> AsyncIterator[str]:
    async with client.stream("POST", url, json=body, headers=headers) as r:
        if r.status_code >= 400:
            text = (await r.aread()).decode("utf-8", "replace")[:300]
            raise LLMError(f"LLM の接続先がエラーを返した（{r.status_code}）: {text}", r.status_code)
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
            if on_usage and isinstance(d.get("usage"), dict):
                on_usage(d["usage"])
            for ch in d.get("choices") or []:
                t = (ch.get("delta") or {}).get("content")
                if t:
                    yield t


async def stream_chat(url: str, key: str, body: dict, models: list[str] | None = None, *,
                      timeout: httpx.Timeout | float = 90, verify=True, on_usage: Callable[[dict], None] | None = None,
                      log: Callable[[str], None] | None = print, transport=None) -> AsyncIterator[str]:
    """chat/completions を流しで呼び、本文を少しずつ返す。models は [本命, 予備…]（省くと body["model"] だけ）。
    再試行の決まりはモジュールの説明のとおり。最後まで失敗したら、最後のエラーを投げる。"""
    models = [m for m in (models or [body.get("model")]) if m]
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    last: Exception | None = None
    async with httpx.AsyncClient(verify=verify, timeout=timeout, transport=transport) as client:
        for mi, model in enumerate(models):
            for attempt in range(2):
                got = False
                try:
                    async for piece in _once(client, url, headers, {**body, "model": model}, on_usage):
                        got = True
                        yield piece
                    return
                except Exception as e:                   # noqa: BLE001
                    if got or not _retryable(e):
                        raise                            # もう話し始めていた・やり直しても同じ → そのまま
                    last = e
                    if log:
                        code = getattr(e, "status", None)
                        nxt = "もう 1 回" if attempt == 0 else ("予備のモデルへ" if mi + 1 < len(models) else "あきらめる")
                        log(f"[llm] ⚠ {model} の {attempt + 1} 回目が失敗（{type(e).__name__}{' ' + str(code) if code else ''}）→ {nxt}")
                    await asyncio.sleep(0.45 if attempt == 0 else 0.9)
    if last is not None:
        raise last


# ---------- 同じ話の繰り返しに気づかせる（公開版・開発版で共通） ----------
_LOOP_TAGS = re.compile(r"\[[^\]]{1,20}\]|[\s、。！？!?…「」『』（）()]")


def plain(text: str) -> str:
    """似ているかを見るための形（タグ・空白・句読点・かっこを外す）。"""
    return _LOOP_TAGS.sub("", text or "")


def bigram_jaccard(a: str, b: str) -> float:
    x = {a[i:i + 2] for i in range(len(a) - 1)}
    y = {b[i:i + 2] for i in range(len(b) - 1)}
    return len(x & y) / len(x | y) if x and y else 0.0


def common_str(a: str, b: str) -> str:
    """a と b に共通する、いちばん長い連続した文字列（決め台詞の使い回し・繰り返している話題を見る）。"""
    best, end = 0, 0
    prev = [0] * (len(b) + 1)
    for i, ca in enumerate(a, 1):
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best, end = cur[j], i
        prev = cur
    return a[end - best:end]


def loop_note(replies: list[str]) -> str:
    """直近のキャラの返事（古い順）どうしが、ほぼ同じ話・同じ決め台詞になっていたら、いまの状況に足す 1 行を返す。
    履歴に残った自分の言い分に毎ターン引っ張られて抜け出せなくなるのを防ぐ（思考を止めたモデルは自分では気づきにくい）。
    直近 4 回のどの 2 つが似ていても注意する（1 回話をそらしても、注意が消えた次のターンで戻るため）。"""
    mine = [plain(r) for r in replies][-4:]
    if len(mine) < 2:
        return ""
    hits = []
    for i in range(len(mine)):
        for j in range(i + 1, len(mine)):
            a, b = mine[i], mine[j]
            run = common_str(a, b)
            # 短い返事どうしは偶然似るので、近さは 20 字以上のときだけ見る。決め台詞は 10 字以上の一致
            if (min(len(a), len(b)) >= 20 and bigram_jaccard(a, b) >= 0.3) or len(run) >= 10:
                hits.append(run)
    if not hits:
        return ""
    topic = max(hits, key=len)
    about = f"「{topic}」" if len(topic) >= 4 else "同じ話"
    return (f"（注意: ここ数回の自分の返事が、どれも{about}の繰り返しになっている。相手がその話を続けたがって"
            "いないなら、その話はもう出さずに、相手の最新の発言に別の答えで返す。前に言ったことに意地を張らない。"
            "「さっき言った」「あんたが言った」と言うのは、今の会話の中に本当にあるときだけ。）")


# ---------- 次のターンの頭を先に計算しておく（llama-server。公開版・開発版で共通） ----------
async def warm_prefix(base_url: str, base: list[dict], extra_body: dict | None = None, *, verify=True,
                      timeout: httpx.Timeout | float = httpx.Timeout(10.0, read=60.0)) -> dict | None:
    """返事のあと、次のターンで変わらない頭（system＋履歴＋次の相手の発言の見出しまで）を、llama-server に
    先に計算させておく。相手が話している間に終わるので、次のターンは新しい発言の分だけの計算になる。渡す中身は変えない。
    - 並べ方は /apply-template（本番と同じ chat_template_kwargs）で作る。相手の発言を 2 通りにして、共通の頭だけを
      /completion（n_predict 0、cache_prompt）で送る。テンプレートの形に依らない。id_slot があれば同じスロットに。
    - base: 次のターンで頭に渡す messages の、相手の新しい発言より前の部分（毎ターン変わる「いまの状況」は入れない）。
    戻り値: llama-server の timings（共通の頭が短すぎて送らなかったときは None）。"""
    root = base_url.rstrip("/")
    root = root[:-3] if root.endswith("/v1") else root
    eb = extra_body if isinstance(extra_body, dict) else {}
    tk = {k: v for k, v in eb.items() if k == "chat_template_kwargs"}
    async with httpx.AsyncClient(verify=verify, timeout=timeout) as cli:
        ps = []
        for probe in ("あ", "い"):
            r = await cli.post(root + "/apply-template", json={"messages": base + [{"role": "user", "content": probe}], **tk})
            r.raise_for_status()
            ps.append(r.json().get("prompt") or "")
        n = 0
        for x, y in zip(*ps):
            if x != y:
                break
            n += 1
        if n < 16:
            return None
        body = {"prompt": ps[0][:n], "n_predict": 0, "cache_prompt": True}
        if "id_slot" in eb:
            body["id_slot"] = eb["id_slot"]
        r = await cli.post(root + "/completion", json=body)
        r.raise_for_status()
        return r.json().get("timings") or {}


def with_now_note(user_text: str, note: str) -> str:
    """最後の発言の前に「いまの状況」を付けた形（毎ターン変わるものを system に入れず、ここに付ける。
    system と履歴が変わらないので、接続先の計算の使い回しが外れない）。公開版・開発版で共通。"""
    return f"［いまの状況（相手の発言ではない）］\n{note}\n［相手の発言］\n{user_text}"


class LLMClient:
    def __init__(self, system: str | Callable[[], str] = "", conf: dict | None = None):
        self.system = system
        self.conf = conf                               # None なら毎回 config.load() の llm を使う
        self.prompt_extra: list[Callable[[], str]] = []
        # 毎ターン変わるもの（時刻・今の話で思い出すことなど）を返す関数。system に入れず、最後の発言の側に付ける
        # （system と履歴が変わらないので、接続先の計算の使い回しが外れない）。履歴には残らない
        self.prompt_now: list[Callable[[], str]] = []
        self.usage = {"prompt": 0, "completion": 0, "total": 0, "calls": 0}
        self._warm_task: asyncio.Task | None = None

    def _conf(self) -> dict:
        return dict(self.conf if self.conf is not None else config.load()["llm"])

    def _system(self) -> str:
        s = self.system() if callable(self.system) else (self.system or "")
        extra = [x for x in (f() for f in self.prompt_extra) if x]
        return "\n\n".join([s, *extra]).strip()

    def now_note(self, msgs: list[dict]) -> str:
        """最後の発言の側に付ける「いまの状況」: 同じ話の繰り返しの注意（loop_guard）＋ prompt_now。"""
        parts = []
        if self._conf().get("loop_guard", True):
            parts.append(loop_note([m["content"] for m in msgs
                                    if m.get("role") == "assistant" and isinstance(m.get("content"), str)]))
        for f in self.prompt_now:
            try:
                parts.append((f() or "").strip())
            except Exception as e:                       # noqa: BLE001
                print(f"[llm] ⚠ prompt_now 失敗: {e}", flush=True)
        return "\n".join(x for x in parts if x)

    def messages(self, prompt: str | list[dict]) -> list[dict]:
        msgs = [{"role": "user", "content": prompt}] if isinstance(prompt, str) else list(prompt)
        sys = self._system()
        note = self.now_note(msgs)
        if note and msgs and msgs[-1].get("role") == "user" and isinstance(msgs[-1].get("content"), str):
            msgs[-1] = {**msgs[-1], "content": with_now_note(msgs[-1]["content"], note)}
        return ([{"role": "system", "content": sys}] if sys else []) + msgs

    # ---------- 次のターンの頭を先に計算しておく（llm.prefix_warm。llama-server のときだけ） ----------
    def schedule_warm(self, history: list[dict]) -> None:
        """返事のあとに呼ぶ。history は次のターンで頭に渡す履歴（相手の新しい発言より前）。裏で warm_prefix を送る。"""
        c = self._conf()
        if not c.get("prefix_warm") or not c.get("base_url"):
            return
        base = ([{"role": "system", "content": s}] if (s := self._system()) else []) + list(history)

        async def run():
            try:
                tm = await warm_prefix(c["base_url"], base, c.get("extra_body"))
                if tm:
                    print(f"[llm] 次のターンの頭を先に計算: {tm.get('prompt_n')} トークン {round(tm.get('prompt_ms') or 0)}ms",
                          flush=True)
            except Exception as e:                       # noqa: BLE001
                print(f"[llm] ⚠ 先に計算できず: {type(e).__name__} {str(e)[:120]}", flush=True)
        try:
            self._warm_task = asyncio.get_running_loop().create_task(run())
        except RuntimeError:
            pass

    async def _wait_warm(self) -> None:
        """先に計算している途中なら、終わるまで待つ（並べて送ると別のスロットに回り、全部計算し直しになる）。"""
        t = self._warm_task
        if t is not None and not t.done():
            try:
                await asyncio.wait_for(asyncio.shield(t), timeout=float(self._conf().get("prefix_warm_wait", 8)))
            except Exception:                            # noqa: BLE001
                pass

    def _count(self, u: dict) -> None:
        for k, src in (("prompt", "prompt_tokens"), ("completion", "completion_tokens"), ("total", "total_tokens")):
            self.usage[k] += int(u.get(src) or 0)
        self.usage["calls"] += 1

    async def stream(self, prompt: str | list[dict], record: bool = False, max_tokens: int = 400) -> AsyncIterator[str]:
        """返事を少しずつ返す。prompt は文字列（1 回の問い）か、messages の一覧（会話の履歴つき）。
        record は旧版との互換のための引数（ここでは履歴を持たない。履歴は呼ぶ側が持つ）。"""
        await self._wait_warm()
        c = self._conf()
        key = config.api_key(c)
        if not key:
            raise LLMError(f"API キーが無い。環境変数 {c.get('api_key_env') or 'OPENROUTER_API_KEY'} に入れてから起動して")
        body = {"model": c["model"], "messages": self.messages(prompt), "max_tokens": max_tokens,
                "temperature": c.get("temperature", 0.9), "stream": True,
                "stream_options": {"include_usage": True}, **(c.get("extra_body") or {})}
        models = [c["model"], *[m for m in (c.get("fallback_models") or []) if m and m != c["model"]]]
        url = c["base_url"].rstrip("/") + "/chat/completions"
        async for t in stream_chat(url, key, body, models, timeout=c.get("timeout_s", 90), on_usage=self._count):
            yield t

    async def complete(self, prompt: str | list[dict], max_tokens: int = 400) -> str:
        out = ""
        async for d in self.stream(prompt, max_tokens=max_tokens):
            out += d
        return out.strip()
