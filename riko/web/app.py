"""ブラウザの画面（FastAPI）。キャラ登録とチャット。

自分の PC の中だけで使う前提（既定は 127.0.0.1 で待ち受ける）。
"""
from __future__ import annotations

import asyncio
import os
import pathlib

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import __version__
from ..chat.session import ChatSession
from ..core import assets, characters, config, voice
from ..core.llm import LLMError

STATIC = pathlib.Path(__file__).resolve().parent / "static"
app = FastAPI(title="riko", version=__version__)
_chats: dict[str, ChatSession] = {}
app.mount("/static", StaticFiles(directory=STATIC), name="static")
_bg: set = set()


@app.on_event("startup")
async def _startup():
    # 同梱キャラの 3D モデルが無ければ、裏で取ってくる（RIKO_NO_DOWNLOAD=1 で止められる）
    if os.environ.get("RIKO_NO_DOWNLOAD") != "1" and assets.missing():
        t = asyncio.create_task(assets.ensure_models())
        _bg.add(t)
        t.add_done_callback(_bg.discard)


def err(code: int, msg: str) -> HTTPException:
    return HTTPException(status_code=code, detail=msg)


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/guide")
async def guide():
    """使い方（しくみ・キーの登録・料金・チュートリアル）。"""
    return FileResponse(STATIC / "guide.html")


@app.get("/api/status")
async def status():
    c = config.load()["llm"]
    return {"version": __version__, "model": c.get("model"), "base_url": c.get("base_url"),
            "key_env": c.get("api_key_env"), "key_set": bool(config.api_key(c)), "home": str(config.home()),
            "models": assets.status}


# ---------- はじめの設定（API キーと接続先） ----------
# キーは画面に返さない（伏せた末尾 4 文字だけ）。保存先はリポジトリの外（~/.riko/api_key）。

class SetupBody(BaseModel):
    preset: str = "openrouter"
    key: str = ""
    base_url: str = ""
    model: str = ""


@app.get("/api/setup")
async def setup_get():
    c = config.load()["llm"]
    key = config.api_key(c)
    return {"key_set": bool(key), "masked": config.masked(key), "source": config.key_source(c),
            "key_env": c.get("api_key_env"), "base_url": c.get("base_url"), "model": c.get("model"),
            "presets": {k: {x: v[x] for x in ("label", "base_url", "model", "key_url")} for k, v in config.PRESETS.items()}}


async def _check_key(base_url: str, key: str, path: str) -> tuple[bool, str]:
    """キーが通るかを、確認用の窓口に 1 回だけ問い合わせて確かめる（LLM は呼ばないので料金はかからない）。"""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=15) as cl:
            r = await cl.get(base_url.rstrip("/") + path, headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError as e:
        return False, f"接続先につながらない（{type(e).__name__}）。URL とネットワークを確かめて"
    if r.status_code == 200:
        return True, "キーが通った"
    if r.status_code in (401, 403):
        return False, "キーが通らない（違うキーか、無効になっている）"
    return False, f"接続先が {r.status_code} を返した"


@app.post("/api/setup")
async def setup_save(body: SetupBody):
    pre = config.PRESETS.get(body.preset) or config.PRESETS["custom"]
    base_url = (body.base_url or pre["base_url"]).strip()
    model = (body.model or pre["model"]).strip()
    if not base_url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise err(400, "接続先の URL は https:// で始まるもの（手元のサーバーなら http://localhost）にして")
    if not model:
        raise err(400, "モデルの名前を入れて")
    key = body.key.strip() or config.api_key(config.load()["llm"])
    if not key:
        raise err(400, "キーを入れて")
    ok, msg = await _check_key(base_url, key, pre.get("check") or "/models")
    if not ok:
        raise err(400, msg)
    if body.key.strip():
        config.save_key(body.key)
    config.save_llm({"base_url": base_url, "model": model, "extra_body": pre.get("extra_body", {})})
    return {"ok": True, "message": msg, **(await setup_get())}


@app.delete("/api/setup/key")
async def setup_delete_key():
    return {"deleted": config.delete_key(), **(await setup_get())}


# ---------- キャラ ----------

class CharBody(BaseModel):
    id: str
    name: str
    tagline: str = ""
    system_prompt: str = ""
    rpg: str = ""
    boundaries: list[str] = []
    vrm: str = ""             # 空なら、いま登録してある VRM をそのまま使う
    voicevox_speaker: int | None = None   # None なら声なし


@app.get("/api/characters")
async def chars_list():
    return {"characters": [{**c, "has_vrm": characters.vrm_path(c["id"]) is not None}
                           for c in characters.all_chars().values()]}


@app.post("/api/characters")
async def chars_save(body: CharBody):
    try:
        d = body.model_dump()
        old = characters.get(d["id"]) or {}
        d["vrm"] = d["vrm"] or old.get("vrm", "")
        d["boundaries"] = d["boundaries"] or old.get("boundaries", [])
        return characters.save(d)
    except ValueError as e:
        raise err(400, str(e)) from e


@app.delete("/api/characters/{cid}")
async def chars_delete(cid: str):
    if not characters.delete(cid):
        raise err(400, "消せるのは自分で登録したキャラだけ（同梱のキャラは、直した写しだけ消せる）")
    _chats.pop(cid, None)
    return {"ok": True}


# ---------- VRM ----------

@app.get("/api/vrm/{cid}")
async def vrm_get(cid: str):
    f = characters.vrm_path(cid)
    if not f:
        raise err(404, "このキャラの VRM は無い")
    return FileResponse(f, media_type="model/gltf-binary")


@app.post("/api/vrm/{cid}")
async def vrm_upload(cid: str, request: Request):
    data = await request.body()
    try:
        return characters.save_vrm(cid, data)
    except ValueError as e:
        raise err(400, str(e)) from e


# ---------- チャット ----------

class ChatBody(BaseModel):
    text: str


def _chat(cid: str) -> ChatSession:
    if cid not in _chats:
        try:
            _chats[cid] = ChatSession(cid)
        except KeyError as e:
            raise err(404, str(e)) from e
    return _chats[cid]


@app.get("/api/chat/{cid}")
async def chat_history(cid: str):
    s = _chat(cid)
    return {"id": cid, "name": s.name(), "history": s.history}


@app.post("/api/chat/{cid}")
async def chat_send(cid: str, body: ChatBody):
    s = _chat(cid)

    async def gen():
        try:
            async for d in s.send(body.text):
                yield d
        except LLMError as e:
            yield f"\n（エラー: {e}）"
    return StreamingResponse(gen(), media_type="text/plain; charset=utf-8")


@app.post("/api/chat/{cid}/reset")
async def chat_reset(cid: str):
    _chat(cid).reset()
    return {"ok": True}


# ---------- 声（VOICEVOX。起動しているときだけ） ----------

class TtsBody(BaseModel):
    text: str
    cid: str = ""
    speaker: int | None = None    # 指定があればこちら（キャラのタブの「試しに聞く」）


@app.get("/api/voice")
async def voice_info(refresh: bool = False):
    return await voice.info(refresh)


@app.post("/api/tts")
async def tts(body: TtsBody):
    sp = body.speaker
    if sp is None:
        c = characters.get(body.cid) or {}
        sp = c.get("voicevox_speaker")
    if sp is None:
        raise err(404, "このキャラには声が設定されていない")
    inf = await voice.info()
    if not inf.get("available"):
        raise err(503, "VOICEVOX が起動していない")
    try:
        wav = await voice.synth(body.text, int(sp))
    except ValueError as e:
        raise err(400, str(e)) from e
    except Exception as e:                 # noqa: BLE001  VOICEVOX が途中で落ちた・話者 ID が無い など
        raise err(502, f"VOICEVOX で読めなかった: {type(e).__name__}") from e
    return Response(wav, media_type="audio/wav")   # クレジット表記は、画面が /api/voice の話者名から出す

