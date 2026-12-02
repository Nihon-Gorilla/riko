"""会話と記憶の保存（RIKO_HOME の中。キャラごとにファイル 1 つ）。

- chats/<id>.json : これまでの会話（新しい方から KEEP 件まで）。起動し直しても続きから話せる
- memory/<id>.md  : そのキャラが相手について覚えていること（自由文の箇条書き。画面から見る・直す・消すができる）
- memory/<id>.pending.json : まだ覚えていない会話（数往復たまったら、まとめ直すときに渡して空にする）
"""
from __future__ import annotations

import json
import os
import pathlib
import tempfile

from ..core import config
from ..core.characters import ID_RE

KEEP = 400            # 残す会話の件数（発言 1 つで 1 件）
MEMORY_MAX = 3000     # 覚えていることの文字数の上限


def _dir(name: str) -> pathlib.Path:
    d = config.home() / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _file(name: str, cid: str, ext: str) -> pathlib.Path:
    if not ID_RE.match(cid or ""):
        raise ValueError(f"キャラの id が違う: {cid!r}")
    return _dir(name) / f"{cid}{ext}"


def _write(f: pathlib.Path, text: str) -> None:
    """途中で落ちても壊れないように、別名に書いてから置き換える。"""
    fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=f".{f.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.write(text)
        os.replace(tmp, f)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------- 会話 ----------
def load_chat(cid: str) -> dict:
    """{"messages": [{"role", "content", ...}], "since_memory": 古い形の記録の「前に覚えてから増えた発言の数」（今は 0）}
    発言の "observed" は、記憶の側にもう渡したか（session.py）。"""
    f = _file("chats", cid, ".json")
    if not f.exists():
        return {"messages": [], "since_memory": 0}
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        msgs = [m for m in d.get("messages") or [] if isinstance(m, dict) and m.get("role") in ("user", "assistant")
                and isinstance(m.get("content"), str)]
        return {"messages": msgs[-KEEP:], "since_memory": int(d.get("since_memory") or 0),
                "legacy": "since_memory" in d}
    except (OSError, ValueError) as e:
        print(f"[riko] ⚠ 会話の記録を読めない（新しく始める）: {f.name}: {e}", flush=True)
        return {"messages": [], "since_memory": 0}


def save_chat(cid: str, messages: list[dict]) -> None:
    _write(_file("chats", cid, ".json"), json.dumps({"messages": list(messages)[-KEEP:]}, ensure_ascii=False, indent=1))


def delete_chat(cid: str) -> None:
    f = _file("chats", cid, ".json")
    if f.exists():
        f.unlink()


# ---------- 覚えていること ----------
def load_memory(cid: str) -> str:
    f = _file("memory", cid, ".md")
    try:
        return f.read_text(encoding="utf-8").strip() if f.exists() else ""
    except OSError:
        return ""


def save_memory(cid: str, text: str) -> str:
    text = (text or "").strip()[:MEMORY_MAX]
    f = _file("memory", cid, ".md")
    if text:
        _write(f, text + "\n")
    elif f.exists():
        f.unlink()
    return text


# ---------- まだ覚えていない会話（次にまとめ直すときに渡す） ----------
def load_pending(cid: str) -> list[dict]:
    f = _file("memory", cid, ".pending.json")
    try:
        d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
        return [m for m in d if isinstance(m, dict) and isinstance(m.get("content"), str)]
    except (OSError, ValueError):
        return []


def save_pending(cid: str, msgs: list[dict]) -> None:
    f = _file("memory", cid, ".pending.json")
    if msgs:
        _write(f, json.dumps(list(msgs)[-KEEP:], ensure_ascii=False, indent=1))
    elif f.exists():
        f.unlink()


def delete_all(cid: str) -> None:
    """キャラを消したとき: 会話も覚えていることも消す。"""
    delete_chat(cid)
    save_memory(cid, "")
    save_pending(cid, [])
