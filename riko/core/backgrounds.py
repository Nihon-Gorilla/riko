"""背景の画像（自分で足したもの）。RIKO_HOME/backgrounds/ に置く。

横:縦 = 2:1 の画像は 360° の写真として周りに貼り、それ以外は画面の後ろに敷く（見分けるのは画面の側）。
同梱の背景（スタジオ・青空・夕方・夜）は画像を使わず、画面の側で色だけで描く。
"""
from __future__ import annotations

import pathlib
import re

from . import config

MAX_BYTES = 40 * 1024 * 1024
_MAGIC = {b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png"}


def bg_dir() -> pathlib.Path:
    d = config.home() / "backgrounds"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _kind(data: bytes) -> str:
    for head, ext in _MAGIC.items():
        if data.startswith(head):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


def safe_name(name: str) -> str:
    """ファイル名から、置き場所の外を指せない名前を作る（拡張子は外す）。"""
    stem = pathlib.Path(name or "").stem
    stem = re.sub(r"[^\w\-ぁ-んァ-ヶ一-龠ー]+", "_", stem).strip("._")[:60]
    return stem or "bg"


def items() -> list[dict]:
    return [{"name": f.name} for f in sorted(bg_dir().iterdir(), key=lambda p: p.stat().st_mtime)
            if f.is_file() and f.suffix.lower() in (".jpg", ".png", ".webp")]


def path(name: str) -> pathlib.Path | None:
    f = bg_dir() / pathlib.Path(name).name
    return f if f.is_file() and f.suffix.lower() in (".jpg", ".png", ".webp") else None


def save(name: str, data: bytes) -> str:
    """画像を置いて、置いた名前を返す。同じ名前があれば番号を付ける。"""
    if not data:
        raise ValueError("空のファイル")
    if len(data) > MAX_BYTES:
        raise ValueError("40 MB を超える画像は置けない")
    ext = _kind(data)
    if not ext:
        raise ValueError("jpg・png・webp の画像を選んで")
    stem, n = safe_name(name), 1
    f = bg_dir() / f"{stem}{ext}"
    while f.exists():
        n += 1
        f = bg_dir() / f"{stem}-{n}{ext}"
    f.write_bytes(data)
    return f.name


def delete(name: str) -> bool:
    f = path(name)
    if not f:
        return False
    f.unlink()
    return True
