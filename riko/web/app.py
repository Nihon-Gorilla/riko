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
from ..chat import store
from ..chat import room as room_mod
from ..chat.room import Room
from ..chat.session import ChatSession
from ..core import assets, backgrounds, characters, config, motions, voice
from ..core.llm import LLMError

STATIC = pathlib.Path(__file__).resolve().parent / "static"
app = FastAPI(title="riko", version=__version__)
_chats: dict[str, ChatSession] = {}
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def _no_stale_page(request: Request, call_next):
    """画面と静的ファイルは毎回確かめ直させる（更新したあとに古い画面が残らないように）。"""
    r = await call_next(request)
    path = request.url.path
    if path == "/" or path == "/guide" or path.startswith("/static/"):
        r.headers["Cache-Control"] = "no-cache"
    return r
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
    return {"characters": [{**c, "has_vrm": characters.vrm_path(c["id"]) is not None,
                            "voicevox_speaker": characters.speaker(c), "vrm": characters.vrm_name(c)}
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
    if cid in _room.guests:
        _room.set_guests([g for g in _room.guests if g != cid])
    if not characters.get(cid):          # 本当にいなくなった（同梱の写しを消しただけではない）なら、会話と覚えていることも消す
        store.delete_all(cid)
    return {"ok": True}


# ---------- 背景の画像 ----------

@app.get("/api/backgrounds")
async def bg_list():
    return {"items": backgrounds.items()}


@app.get("/api/backgrounds/{name}")
async def bg_get(name: str):
    f = backgrounds.path(name)
    if not f:
        raise err(404, "その背景は無い")
    return FileResponse(f)


@app.post("/api/backgrounds")
async def bg_upload(request: Request, name: str = "bg"):
    """背景の画像を足す（本文 = 画像そのもの）。"""
    try:
        saved = backgrounds.save(name, await request.body())
    except ValueError as e:
        raise err(400, str(e)) from e
    return {"name": saved, "items": backgrounds.items()}


@app.delete("/api/backgrounds/{name}")
async def bg_delete(name: str):
    if not backgrounds.delete(name):
        raise err(404, "その背景は無い")
    return {"items": backgrounds.items()}


# ---------- 動き（.vrma。自分で足したものは [動作:名前] でも使える） ----------

@app.get("/api/motions")
async def motions_list():
    return {"items": motions.items()}


@app.get("/api/motions/file/{file}")
async def motions_file(file: str):
    f = motions.path(file)
    if not f:
        raise err(404, "その動きは無い")
    return FileResponse(f, media_type="model/gltf-binary")


@app.post("/api/motions")
async def motions_add(request: Request, name: str):
    """動きを足す（本文 = .vrma そのもの）。name はタグの名前（[動作:name]）。"""
    try:
        motions.add(name, await request.body())
    except ValueError as e:
        raise err(400, str(e)) from e
    return {"items": motions.items()}


@app.delete("/api/motions/{name}")
async def motions_delete(name: str):
    if not motions.delete(name):
        raise err(404, "消せるのは自分で足した動きだけ")
    return {"items": motions.items()}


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


def _shown(history) -> list[dict]:
    """画面に出す形。みんなで話したときの相手の発言は、最近の流れを足す前の本文にする（掛け合いの番は出さない）。"""
    out = []
    for m in history:
        if "display" in m:
            if not m["display"]:
                continue
            m = {**m, "content": m["display"]}
        out.append({k: v for k, v in m.items() if k != "display"})
    return out


@app.get("/api/chat/{cid}")
async def chat_history(cid: str):
    s = _chat(cid)
    return {"id": cid, "name": s.name(), "history": _shown(s.history), "stopped_mark": "（ここで止めた）"}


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


class StopBody(BaseModel):
    shown: str | None = None      # 止めたとき画面に出ていた本文（ここまでを残す）


@app.post("/api/chat/{cid}/stop")
async def chat_stop(cid: str, body: StopBody | None = None):
    """いま流している返事を止める（画面に出ていたところまでの返事は残る）。"""
    _chat(cid).stop(body.shown if body else None)
    _room.cut(cid)                       # みんなで話しているときは、場の最後の発言もそろえる
    return {"ok": True}


# ---------- みんなで話す（場にいる複数のキャラ。riko/chat/room.py） ----------

_room = Room(_chat)


class RoomBody(BaseModel):
    main: str = ""
    guests: list[str] | None = None


class SayBody(BaseModel):
    text: str
    main: str = ""


def _room_state() -> dict:
    return {"main": _room.main, "guests": _room.guests, "members": _room.members(), "active": _room.active(),
            "max_guests": room_mod.MAX_GUESTS, "log": _room.log()}


@app.get("/api/room")
async def room_get(main: str = ""):
    if main:
        _room.set_main(main)
    return _room_state()


@app.post("/api/room")
async def room_set(body: RoomBody):
    """メインを替える・ゲストを呼ぶ／帰す（guests は呼んでいる子の一覧）。"""
    if body.main:
        _chat(body.main)
        _room.set_main(body.main)
    if body.guests is not None:
        for g in body.guests:
            _chat(g)
        try:
            _room.set_guests(body.guests)
        except ValueError as e:
            raise err(400, str(e)) from e
    return _room_state()


@app.post("/api/room/say")
async def room_say(body: SayBody):
    """相手が話した → 最初に返事をする子。画面はそのあと /api/room/reply/{その子} を流し、/api/room/next を聞く。"""
    if body.main:
        _room.set_main(body.main)
    if not body.text.strip():
        raise err(400, "空の発言")
    return {"next": _room.say(body.text)}


@app.post("/api/room/reply/{cid}")
async def room_reply(cid: str):
    if cid not in _room.members():
        raise err(400, "その子は場にいない")

    async def gen():
        try:
            async for d in _room.reply(cid):
                yield d
        except LLMError as e:
            yield f"\n（エラー: {e}）"
    return StreamingResponse(gen(), media_type="text/plain; charset=utf-8")


@app.post("/api/room/next")
async def room_next():
    return {"next": _room.next()}


@app.post("/api/room/reset")
async def room_reset():
    _room.reset()
    return _room_state()


# ---------- 覚えていること（キャラが相手について覚えていること。自由文） ----------

class MemoryBody(BaseModel):
    text: str


def _memory_cid(cid: str) -> str:
    if not characters.get(cid):
        raise err(404, f"キャラがいない: {cid}")
    return cid


@app.get("/api/memory/{cid}")
async def memory_get(cid: str):
    s = _chats.get(cid)
    busy = bool(s and s.remembering and not s.remembering.done())
    return {"id": cid, "text": store.load_memory(_memory_cid(cid)), "updating": busy,
            "enabled": bool(config.load()["chat"].get("memory", True))}


@app.put("/api/memory/{cid}")
async def memory_put(cid: str, body: MemoryBody):
    return {"id": cid, "text": store.save_memory(_memory_cid(cid), body.text)}


@app.delete("/api/memory/{cid}")
async def memory_delete(cid: str):
    store.save_memory(_memory_cid(cid), "")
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
        sp = characters.speaker(characters.get(body.cid) or {})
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

