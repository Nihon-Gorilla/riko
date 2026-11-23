"""プロンプトの登録と差し替え。

部品は自分の既定の文面を register() で登録し、使うときに get() で引く。
差し替えたいときは、RIKO_HOME/prompts/<名前>.md を置くか、ほかのアプリから override() を呼ぶ。
例: RIKO_HOME/prompts/trpg/gm_system.md
"""
from __future__ import annotations

from . import config

_defaults: dict[str, str] = {}
_overrides: dict[str, str] = {}


def register(d: dict[str, str]) -> None:
    _defaults.update(d)


def override(name: str, text: str | None) -> None:
    """文面を差し替える（None で元に戻す）。"""
    if text is None:
        _overrides.pop(name, None)
    else:
        _overrides[name] = text


def get(name: str, default: str = "") -> str:
    if name in _overrides:
        return _overrides[name]
    f = config.home() / "prompts" / f"{name}.md"
    if f.is_file():
        try:
            return f.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return _defaults.get(name, default)


def names() -> list[str]:
    return sorted(_defaults)
