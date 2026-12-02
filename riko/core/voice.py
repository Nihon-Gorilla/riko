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


PARAM_KEYS = ("speedScale", "pitchScale", "intonationScale", "volumeScale")


async def query_synth(base: str, text: str, speaker: int, params: dict | None = None, *,
                      client: httpx.AsyncClient | None = None, tweak=None, extra: dict | None = None,
                      on_reconnect=None, timeout: float = 30.0, log=print,
                      keys: tuple[str, ...] = PARAM_KEYS) -> tuple[dict, bytes]:
    """VOICEVOX で 1 文を読む（audio_query → 調整 → synthesis）→ (読み方の情報, WAV)。公開版・開発版で共通。
    params: 速さ・高さ・抑揚・音量など（keys に挙げた欄だけ当てる。既定は PARAM_KEYS）。tweak(q): 読み方の情報を最後に書き換える口。extra: 足す欄（出力の形など）。
    client を渡すと使い回す。接続が途中で切れたら（たまに起きる）、新しい接続で 1 回だけやり直す（on_reconnect を呼ぶ）。"""
    async def once(c: httpx.AsyncClient):
        r = await c.post(f"{base}/audio_query", params={"text": text, "speaker": speaker})
        r.raise_for_status()
        q = r.json()
        for k in keys:
            v = (params or {}).get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                q[k] = v
        if tweak:
            tweak(q)
        q.update(extra or {})
        r = await c.post(f"{base}/synthesis", params={"speaker": speaker}, json=q)
        r.raise_for_status()
        return q, r.content

    async def fresh():
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as c:
            return await once(c)
    try:
        return await (once(client) if client is not None else fresh())
    except (httpx.ReadError, httpx.RemoteProtocolError, httpx.WriteError) as e:
        if log:
            log(f"[tts] VOICEVOX の接続が切れた（{type(e).__name__}）→ つなぎ直して 1 回やり直す")
        if on_reconnect:
            on_reconnect()
        return await fresh()


async def synth(text: str, speaker: int, params: dict | None = None) -> bytes:
    """text を speaker の声で読んだ WAV を返す。VOICEVOX が動いていなければ httpx.HTTPError。"""
    text = (text or "").strip()[:300]
    if not text:
        raise ValueError("読む文が空")
    return (await query_synth(_url(), text, speaker, params))[1]
