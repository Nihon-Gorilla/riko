"""同梱キャラの 3D モデル（VRM）を、初回に GitHub の Release から取ってくる。

モデルは大きい（3 体で約 75 MB）ので、リポジトリには入れず Release に置いてある。
起動したときに RIKO_HOME/vrm/ に無いものだけを取ってきて、SHA-256 が合うときだけ置く（途中で切れたものは残さない）。
取ってくる先は config の assets.base_url で変えられる（自分でミラーを置くとき）。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import pathlib

import httpx

from . import characters, config

log = logging.getLogger("riko.assets")

BASE_URL = "https://github.com/Nihon-Gorilla/riko/releases/download/models-v1/"
# ファイル名 → (SHA-256, 大きさ)
MODELS: dict[str, tuple[str, int]] = {
    "AvatarSample_A.vrm": ("2a0ccd84880b03d7b65503d8b6287f7a97f3bb4fab70a5fd0a47b433c97827f5", 26781812),
    "AvatarSample_B.vrm": ("7fca4a77fdc60ab2c78a9907430744562626180125fa386eb74fb2ea15c2e518", 28333772),
    "AvatarSample_C.vrm": ("6ad4acb74c2ea91b46a2c6755243efd9da4e0857635b659acd55d0de5832330a", 20015220),
}

# 画面に出す進み具合
status: dict = {"state": "idle", "detail": "", "done": 0, "total": 0}


def _have(name: str) -> bool:
    return any((d / name).is_file() for d in (characters.vrm_dir(), characters.BUILTIN_VRM))


def missing() -> list[str]:
    return [n for n in MODELS if not _have(n)]


def _sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


async def _fetch(cl: httpx.AsyncClient, url: str, dst: pathlib.Path, want_sha: str) -> None:
    tmp = dst.with_suffix(dst.suffix + ".part")
    try:
        async with cl.stream("GET", url) as r:
            if r.status_code != 200:
                raise RuntimeError(f"{r.status_code}")
            with tmp.open("wb") as f:
                async for chunk in r.aiter_bytes(1 << 20):
                    f.write(chunk)
                    status["done"] += len(chunk)
        got = await asyncio.to_thread(_sha256, tmp)
        if got != want_sha:
            raise RuntimeError("中身が違う（SHA-256 が合わない）")
        tmp.replace(dst)
    finally:
        if tmp.exists():
            tmp.unlink()


async def ensure_models() -> dict:
    """足りないモデルを取ってくる。何度呼んでもよい（あるものは取りに行かない）。"""
    need = missing()
    if not need:
        status.update(state="ok", detail="", done=0, total=0)
        return status
    base = (config.load().get("assets") or {}).get("base_url") or BASE_URL
    status.update(state="downloading", detail="", done=0, total=sum(MODELS[n][1] for n in need))
    log.info("3D モデルを取ってくる（%d 個・約 %d MB）: %s", len(need), status["total"] // (1 << 20), base)
    errors = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=120), follow_redirects=True) as cl:
        for n in need:
            try:
                await _fetch(cl, base.rstrip("/") + "/" + n, characters.vrm_dir() / n, MODELS[n][0])
            except Exception as e:             # noqa: BLE001
                errors.append(f"{n}: {e}")
                log.warning("3D モデルを取ってこられなかった: %s: %s", n, e)
    if errors:
        status.update(state="error", detail="、".join(errors)[:300])
    else:
        status.update(state="ok", detail="")
        log.info("3D モデルがそろった")
    return status
