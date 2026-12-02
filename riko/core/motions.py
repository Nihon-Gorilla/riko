"""動き（VRM アニメーション .vrma）。同梱のものと、自分で足したもの。

- 同梱: riko/web/static/motions/（LICENSE.txt を見る）。動作のタグ [動作:手を振る] などで使う
- 自分で足したもの: RIKO_HOME/motions/<file>.vrma と index.json（名前 → ファイル）。名前はそのまま動作のタグの名前になり、
  キャラが返事の中で [動作:名前] と書くと、その動きをする
"""
from __future__ import annotations

import json
import re
import uuid

from . import config

# 動作のタグの名前 → 同梱の動きのファイル（画面の avatar.js の GESTURES とそろえる）
BUILTIN = {"手を振る": "Goodbye", "拍手": "Clapping", "ジャンプ": "Jump", "考える": "Thinking", "見回す": "LookAround",
           "伸び": "Relax", "眠い": "Sleepy"}
MAX_BYTES = 20 * 1024 * 1024
MAX_USER = 40
NAME_RE = re.compile(r"^[^\[\]［］【】:：\s<>\"'&]{1,12}$")


def _dir():
    d = config.home() / "motions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _index() -> list[dict]:
    try:
        d = json.loads((_dir() / "index.json").read_text(encoding="utf-8"))
        return [x for x in d if isinstance(x, dict) and x.get("name") and x.get("file")]
    except (OSError, ValueError):
        return []


def _write(items: list[dict]) -> None:
    (_dir() / "index.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


def user_items() -> list[dict]:
    return [x for x in _index() if (_dir() / x["file"]).is_file()]


def items() -> list[dict]:
    """画面に出す一覧: [{name, url, builtin}]（同梱が先）。"""
    out = [{"name": n, "url": f"/static/motions/{f}.vrma", "builtin": True} for n, f in BUILTIN.items()]
    out += [{"name": x["name"], "url": f"/api/motions/file/{x['file']}", "builtin": False} for x in user_items()]
    return out


def tag_names() -> list[str]:
    """自分で足した動きの名前（返事の [動作:名前] で使える）。"""
    return [x["name"] for x in user_items()]


def path(file: str):
    """自分で足した動きのファイル（置き場所の外は指せない）。"""
    safe = re.sub(r"[^a-z0-9_-]", "", (file or "").removesuffix(".vrma"))[:64]
    f = _dir() / f"{safe}.vrma"
    return f if safe and f.is_file() else None


def is_vrma(data: bytes) -> bool:
    """glTF のバイナリで、VRM アニメーションの拡張（VRMC_vrm_animation）が入っているか。"""
    if len(data) < 20 or data[:4] != b"glTF":
        return False
    n = int.from_bytes(data[12:16], "little")
    head = data[20:20 + n]
    return b"VRMC_vrm_animation" in head


def add(name: str, data: bytes) -> dict:
    name = (name or "").strip()
    if not NAME_RE.match(name):
        raise ValueError("名前は 12 文字まで（括弧・コロン・空白は使えない）")
    if name in BUILTIN or any(x["name"] == name for x in user_items()):
        raise ValueError(f"「{name}」はもうある")
    if len(user_items()) >= MAX_USER:
        raise ValueError(f"足せる動きは {MAX_USER} 個まで")
    if not data or len(data) > MAX_BYTES:
        raise ValueError("空か、20 MB を超えるファイル")
    if not is_vrma(data):
        raise ValueError("VRM アニメーション（.vrma）ではないファイル")
    file = f"m-{uuid.uuid4().hex[:12]}.vrma"
    (_dir() / file).write_bytes(data)
    _write(user_items() + [{"name": name, "file": file}])
    return {"name": name, "url": f"/api/motions/file/{file}", "builtin": False}


def delete(name: str) -> bool:
    now = user_items()
    gone = next((x for x in now if x["name"] == name), None)
    if not gone:
        return False
    _write([x for x in now if x is not gone])
    try:
        (_dir() / gone["file"]).unlink()
    except OSError:
        pass
    return True
