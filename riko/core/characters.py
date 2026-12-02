"""キャラの登録。1 人 = JSON 1 つ。

置き場所は 2 つ。
- 同梱のキャラ（riko/characters/*.json）: リコ・ミナ・ジン。読むだけ
- 自分で登録したキャラ（RIKO_HOME/characters/*.json）: 作る・直す・消すができる。同梱と同じ id なら、こちらが勝つ

形: {"id": "riko", "name": "リコ", "tagline": "一言の紹介", "system_prompt": "人物像（性格・話し方・守ること）",
     "rpg": "遊びでの得意・役割（任意。いまの画面では使わない）", "boundaries": ["本人が決めていること", ...]（任意）,
     "vrm": "VRM のファイル名（任意。RIKO_HOME/vrm/ か、同梱の riko/assets/vrm/ から探す）",
     "voicevox_speaker": VOICEVOX の話者・スタイルの ID（任意。VOICEVOX を起動しているときだけ読み上げる）}

ここに無い欄も消さずに残す（ほかのアプリが自分の欄を足して使えるように。開発版の origin・cast など）。
vrm と voicevox_speaker は、上の段に無ければ "cast" の中も見る（開発版の形）。読むときは vrm_name() / speaker() を使う。
ファイル 1 つの読み書き（read_file / write_file）は、置き場所を渡して使える（開発版の personas/ など）。
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import tempfile

from . import config

BUILTIN = pathlib.Path(__file__).resolve().parent.parent / "characters"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")      # 新しく作るキャラの id
READ_ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")        # 読むときはこちら（前からあるファイルも読めるように）
VRM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.vrm$")
BUILTIN_VRM = pathlib.Path(__file__).resolve().parent.parent / "assets" / "vrm"
FIELDS = ("id", "name", "tagline", "system_prompt", "rpg", "boundaries", "vrm", "voicevox_speaker")   # 共通の欄


def user_dir() -> pathlib.Path:
    d = config.home() / "characters"
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_file(f: pathlib.Path) -> dict | None:
    """キャラのファイルを 1 つ読む（欄は全部残す）。id が無ければファイル名、name が無ければ id。読めなければ None。"""
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        print(f"[riko] ⚠ キャラを読めない: {f.name}: {e}", flush=True)
        return None
    if not isinstance(d, dict):
        print(f"[riko] ⚠ キャラの形が違う: {f.name}", flush=True)
        return None
    d.setdefault("id", f.stem)
    d.setdefault("name", d["id"])
    if not READ_ID_RE.match(str(d["id"])) or not str(d["name"]).strip():
        print(f"[riko] ⚠ キャラの形が違う（id・name）: {f.name}", flush=True)
        return None
    return d


def write_file(f: pathlib.Path, d: dict) -> None:
    """キャラのファイルを書く（途中で落ちても壊れないように、別名に書いてから置き換える）。"""
    f.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=f".{f.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.write(json.dumps(d, ensure_ascii=False, indent=2))
        os.replace(tmp, f)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def vrm_name(c: dict) -> str:
    """キャラの VRM のファイル名（上の段か、cast の中）。"""
    v = (c or {}).get("vrm") or ((c or {}).get("cast") or {}).get("vrm") or ""
    return str(v).strip()


def speaker(c: dict) -> int | None:
    """キャラの VOICEVOX の声（上の段か、cast の中）。決めていなければ None。"""
    for src in ((c or {}), ((c or {}).get("cast") or {})):
        sp = src.get("voicevox_speaker")
        if isinstance(sp, int) and not isinstance(sp, bool):
            return sp
    return None


_read = read_file


def all_chars() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for src, builtin in ((BUILTIN, True), (user_dir(), False)):
        for f in sorted(src.glob("*.json")):
            d = _read(f)
            if d:
                out[d["id"]] = {**d, "builtin": builtin}
    return out


def get(cid: str) -> dict | None:
    return all_chars().get(cid)


def save(d: dict) -> dict:
    """自分のキャラとして保存する（同梱のキャラを直すと、同じ id で自分の側に写しができる）。"""
    cid = str(d.get("id") or "").strip()
    if not ID_RE.match(cid):
        raise ValueError("id は半角の小文字・数字・_・- で 32 文字まで（先頭は英数字）")
    name = str(d.get("name") or "").strip()
    if not name:
        raise ValueError("名前が空")
    out = {"id": cid, "name": name[:30], "tagline": str(d.get("tagline") or "")[:80],
           "system_prompt": str(d.get("system_prompt") or "")[:6000]}
    if d.get("rpg"):
        out["rpg"] = str(d["rpg"])[:200]
    vrm = vrm_name(d)
    if vrm and VRM_RE.match(vrm):
        out["vrm"] = vrm
    sp = d.get("voicevox_speaker")
    if isinstance(sp, int) and not isinstance(sp, bool) and 0 <= sp < 100000:
        out["voicevox_speaker"] = sp
    b = [str(x).strip()[:100] for x in (d.get("boundaries") or []) if str(x).strip()]
    if b:
        out["boundaries"] = b[:10]
    f = user_dir() / f"{cid}.json"
    old = read_file(f) or {}
    keep = {k: v for k, v in old.items() if k not in FIELDS and k != "builtin"}   # 知らない欄は残す
    out = {**keep, **out}
    write_file(f, out)
    return {**out, "builtin": False}


def delete(cid: str) -> bool:
    """自分の側のキャラを消す（同梱のキャラは消せない。直した写しを消すと、同梱の元に戻る）。"""
    if not ID_RE.match(cid or ""):
        return False
    f = user_dir() / f"{cid}.json"
    if f.exists():
        f.unlink()
        return True
    return False


def vrm_dir() -> pathlib.Path:
    d = config.home() / "vrm"
    d.mkdir(parents=True, exist_ok=True)
    return d


def vrm_path(cid: str) -> pathlib.Path | None:
    """キャラの VRM のファイル。自分の置き場所（RIKO_HOME/vrm）が先、無ければ同梱。どちらにも無ければ None。"""
    c = get(cid) or {}
    name = vrm_name(c)
    if not VRM_RE.match(name):
        return None
    for d in (vrm_dir(), BUILTIN_VRM):
        f = d / name
        if f.is_file():
            return f
    return None


def save_vrm(cid: str, data: bytes) -> dict:
    """VRM を登録する（RIKO_HOME/vrm/<id>.vrm に置き、キャラの vrm 欄を書き換える）。"""
    c = get(cid)
    if not c:
        raise ValueError(f"キャラがいない: {cid}")
    if data[:4] != b"glTF":
        raise ValueError("VRM（glTF のバイナリ）ではないファイル")
    if len(data) > 100 * 1024 * 1024:
        raise ValueError("100 MB を超える VRM は置けない")
    name = f"{cid}.vrm"
    (vrm_dir() / name).write_bytes(data)
    return save({**c, "vrm": name})
