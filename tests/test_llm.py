"""LLM の呼び出し（再試行・予備のモデル・使った量）。外には問い合わせない（偽の接続先）。"""
import asyncio
import json
import unittest

import httpx

from riko.core import llm


def sse(*pieces, usage=None):
    rows = [f"data: {json.dumps({'choices': [{'delta': {'content': p}}]})}" for p in pieces]
    if usage:
        rows.append(f"data: {json.dumps({'choices': [], 'usage': usage})}")
    return ("\n\n".join(rows + ["data: [DONE]"]) + "\n\n").encode()


def run(url_plan):
    """url_plan: model → [応答, …]（呼ばれるたびに 1 つずつ使う）。返事と呼ばれた順を返す。"""
    calls = []

    def handler(req):
        model = json.loads(req.content)["model"]
        calls.append(model)
        r = url_plan[model].pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def go():
        out = ""
        async for t in llm.stream_chat("http://x/v1/chat/completions", "k", {"model": "a", "messages": []}, ["a", "b"],
                                       transport=httpx.MockTransport(handler), log=None):
            out += t
        return out
    return asyncio.run(go()), calls


class LlmTest(unittest.TestCase):
    def test_retry_then_fallback(self):
        out, calls = run({"a": [httpx.Response(503, text="busy"), httpx.ConnectError("x")],
                          "b": [httpx.Response(200, content=sse("や", "あ"))]})
        self.assertEqual((out, calls), ("やあ", ["a", "a", "b"]))

    def test_no_retry_on_bad_request(self):
        with self.assertRaises(llm.LLMError) as cm:
            run({"a": [httpx.Response(400, text="bad")], "b": []})
        self.assertEqual(cm.exception.status, 400)

    def test_usage_counted(self):
        seen = []

        async def go():
            t = httpx.MockTransport(lambda r: httpx.Response(200, content=sse("ok", usage={"total_tokens": 7})))
            return [x async for x in llm.stream_chat("http://x", "k", {"model": "a"}, on_usage=seen.append,
                                                      transport=t, log=None)]
        self.assertEqual(asyncio.run(go()), ["ok"])
        self.assertEqual(seen, [{"total_tokens": 7}])

    def test_error_in_stream(self):
        t = httpx.MockTransport(lambda r: httpx.Response(200, content=b'data: {"error": {"message": "x"}}\n\n'))

        async def go():
            return [x async for x in llm.stream_chat("http://x", "k", {"model": "a"}, transport=t, log=None)]
        with self.assertRaises(llm.LLMError):
            asyncio.run(go())


class NowNoteTest(unittest.TestCase):
    """毎ターン変わるものと繰り返しの注意は、system ではなく最後の発言の側に付ける（計算の使い回しを外さない）。"""

    def _cl(self, **conf):
        return llm.LLMClient("人格", conf={"base_url": "http://x/v1", "model": "m", **conf})

    def test_prompt_now_goes_to_last_user(self):
        cl = self._cl()
        cl.prompt_now.append(lambda: "今は夜")
        hist = [{"role": "user", "content": "やあ"}, {"role": "assistant", "content": "よ"}]
        msgs = cl.messages(hist + [{"role": "user", "content": "元気？"}])
        self.assertEqual(msgs[0], {"role": "system", "content": "人格"})       # system は変わらない
        self.assertEqual(msgs[1:3], hist)                                       # 履歴は素のまま
        self.assertEqual(msgs[-1]["content"], llm.with_now_note("元気？", "今は夜"))
        self.assertEqual(cl.messages("やあ")[-1]["content"], llm.with_now_note("やあ", "今は夜"))

    def test_no_note_keeps_plain(self):
        self.assertEqual(self._cl().messages("やあ")[-1]["content"], "やあ")

    def test_loop_guard(self):
        same = "[普通]それって、だいたい設定の書き忘れが原因だよ"
        hist = [{"role": "user", "content": "a"}, {"role": "assistant", "content": same},
                {"role": "user", "content": "b"}, {"role": "assistant", "content": same + "。前も言った"},
                {"role": "user", "content": "c"}]
        last = self._cl().messages(hist)[-1]["content"]
        self.assertIn("繰り返し", last)
        self.assertTrue(last.endswith("c"))
        self.assertEqual(self._cl(loop_guard=False).messages(hist)[-1]["content"], "c")
        self.assertEqual(llm.loop_note(["短い", "短い"]), "")                   # 短い返事どうしは偶然似る

    def test_warm_prefix_sends_common_head(self):
        sent = []

        def handler(req):
            body = json.loads(req.content)
            sent.append((req.url.path, body))
            if req.url.path == "/apply-template":
                text = "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in body["messages"])
                return httpx.Response(200, json={"prompt": text + "<|im_start|>assistant\n"})
            return httpx.Response(200, json={"timings": {"prompt_n": 5}})
        real = httpx.AsyncClient
        base = [{"role": "system", "content": "人格"}, {"role": "user", "content": "やあ"},
                {"role": "assistant", "content": "よ"}]
        orig = llm.httpx.AsyncClient
        llm.httpx.AsyncClient = lambda **kw: real(transport=httpx.MockTransport(handler))
        try:
            tm = asyncio.run(llm.warm_prefix("http://x3:18080/v1", base,
                                             {"chat_template_kwargs": {"enable_thinking": False}, "id_slot": 1}))
        finally:
            llm.httpx.AsyncClient = orig
        self.assertEqual(tm, {"prompt_n": 5})
        self.assertEqual([p for p, _ in sent], ["/apply-template", "/apply-template", "/completion"])
        self.assertTrue(sent[2][1]["prompt"].endswith("<|im_start|>user\n"))     # 次の発言の見出しまで
        self.assertEqual((sent[2][1]["n_predict"], sent[2][1]["id_slot"]), (0, 1))

    def test_warm_off_by_default(self):
        cl = self._cl()

        async def go():
            cl.schedule_warm([])
            return cl._warm_task
        self.assertIsNone(asyncio.run(go()))


if __name__ == "__main__":
    unittest.main()
