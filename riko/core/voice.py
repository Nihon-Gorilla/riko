"""声（VOICEVOX につなぐ。任意）。

VOICEVOX（https://voicevox.hiroshiba.jp/）を自分の PC で起動しているときだけ、キャラの返事を読み上げる。
起動していなければ何もしない（文字だけで話す）。riko は VOICEVOX を同梱しない。

設定は RIKO_HOME/config.json の "voice":
  {"voicevox_url": "http://127.0.0.1:50021", "enabled": true}
キャラごとの声は、キャラの "voicevox_speaker"（VOICEVOX の話者・スタイルの ID）。無いキャラは読み上げない。

VOICEVOX の声を使うときは、音声ライブラリごとに「VOICEVOX:（キャラ名）」のクレジット表記が要る。
画面には、いま話しているキャラの声のクレジットを出す（speaker_name で引く）。
"""
from __future__ import annotations

import time

import httpx

from . import config

DEFAULT_URL = "http://127.0.0.1:50021"
_cache: dict = {"at": 0.0, "info": None}


def conf() -> dict:
    return {"voicevox_url": DEFAULT_URL, "enabled": True, **(config.load().get("voice") or {})}


def _url() -> str:
    return str(conf().get("voicevox_url") or DEFAULT_URL).rstrip("/")


async def info(refresh: bool = False) -> dict:
    """VOICEVOX が動いているか、話者の一覧。10 秒だけ覚えておく（毎回は聞かない）。"""
    if not conf().get("enabled", True):
        return {"available": False, "reason": "off", "speakers": []}
    if not refresh and _cache["info"] is not None and time.monotonic() - _cache["at"] < 10:
        return _cache["info"]
    try:
        async with httpx.AsyncClient(timeout=2.0) as c:
            ver = (await c.get(f"{_url()}/version")).json()
            sp = (await c.get(f"{_url()}/speakers")).json()
        speakers = [{"id": int(st["id"]), "name": s["name"], "style": st["name"]}
                    for s in sp for st in s.get("styles") or []
                    if "talk" in str(st.get("type", "talk"))]   # 話す声だけ（talk・streaming_talk）。歌う声は外す
        out = {"available": True, "version": str(ver), "speakers": speakers}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        out = {"available": False, "reason": "not_running", "speakers": []}
    _cache.update(at=time.monotonic(), info=out)
    return out


def speaker_name(inf: dict, sid: int | None) -> str:
    """クレジット表記に使う名前（「春日部つむぎ」）。分からなければ ""。"""
    for s in inf.get("speakers") or []:
        if s["id"] == sid:
            return s["name"]
    return ""


async def synth(text: str, speaker: int, params: dict | None = None) -> bytes:
    """text を speaker の声で読んだ WAV を返す。VOICEVOX が動いていなければ httpx.HTTPError。"""
    text = (text or "").strip()[:300]
    if not text:
        raise ValueError("読む文が空")
    async with httpx.AsyncClient(timeout=30.0) as c:
        r = await c.post(f"{_url()}/audio_query", params={"text": text, "speaker": speaker})
        r.raise_for_status()
        q = r.json()
        for k, v in (params or {}).items():
            if k in ("speedScale", "pitchScale", "intonationScale", "volumeScale") and isinstance(v, (int, float)):
                q[k] = v
        r = await c.post(f"{_url()}/synthesis", params={"speaker": speaker}, json=q)
        r.raise_for_status()
        return r.content
