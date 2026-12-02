"""設定。データの置き場所（RIKO_HOME）の config.json と、環境変数から読む。

API キーは config.json に書かない。読む順は、環境変数（既定は OPENROUTER_API_KEY）→ キーだけを書いたファイル（api_key_file）
→ 画面の「はじめの設定」で登録したキー（ユーザーのホームの ~/.riko/api_key。リポジトリの外）。
"""
from __future__ import annotations

import json
import os
import pathlib

DEFAULTS: dict = {
    "llm": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "deepseek/deepseek-v4.1-flash-1017",
        "api_key_env": "OPENROUTER_API_KEY",   # キーを入れておく環境変数の名前
        "api_key_file": "",                     # 環境変数の代わりに、キーだけを書いたファイルのパス（このフォルダの外に置く）
        "temperature": 0.9,
        "timeout_s": 90,
        # 接続先ごとの追加の指定（OpenRouter では考える処理を切って速くする。ほかの接続先では {} にする）
        "extra_body": {"reasoning": {"enabled": False}},
        "loop_guard": True,     # 同じ話を繰り返していたら、最後の発言の側に注意を付ける
        # 自分の PC の llama-server につなぐときだけ true: 返事のあとに次のターンの頭を先に計算して、次の返事を速くする
        "prefix_warm": False,
    },
    # memory: 相手について覚えていることを、memory_every_turns 往復ごと（とリセットの前）にまとめ直す（LLM を 1 回呼ぶ）
    "chat": {"history_turns": 12, "max_tokens": 300, "memory": True, "memory_every_turns": 6},
    "voice": {"voicevox_url": "http://127.0.0.1:50021", "enabled": True},   # 声（VOICEVOX を起動しているときだけ）
}


def home() -> pathlib.Path:
    """データの置き場所。環境変数 RIKO_HOME、無ければ今のフォルダの riko-data。"""
    p = pathlib.Path(os.environ.get("RIKO_HOME") or (pathlib.Path.cwd() / "riko-data"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


_override: dict = {}


def load() -> dict:
    """既定 ＋ RIKO_HOME/config.json ＋ set_override() で渡したもの（ほかのアプリから使うとき）。"""
    conf = dict(DEFAULTS)
    f = home() / "config.json"
    if f.exists():
        try:
            conf = _merge(conf, json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            print(f"[riko] ⚠ config.json を読めない（既定で続ける）: {e}", flush=True)
    return _merge(conf, _override)


def set_override(d: dict) -> None:
    """ほかのアプリから、設定を上書きする（ファイルには書かない）。"""
    global _override
    _override = dict(d or {})


# 画面の「はじめの設定」で選べる接続先（OpenAI 互換）
PRESETS: dict[str, dict] = {
    "openrouter": {"label": "OpenRouter（おすすめ）", "base_url": "https://openrouter.ai/api/v1",
                   "model": "deepseek/deepseek-v4.1-flash-1017", "extra_body": {"reasoning": {"enabled": False}},
                   "key_url": "https://openrouter.ai/keys", "check": "/key"},
    "deepseek": {"label": "DeepSeek 公式", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat",
                 "extra_body": {}, "key_url": "https://platform.deepseek.com/api_keys", "check": "/models"},
    "custom": {"label": "ほかの OpenAI 互換", "base_url": "", "model": "", "extra_body": {}, "key_url": "",
               "check": "/models"},
}


def key_file() -> pathlib.Path:
    """画面から登録したキーの置き場所。リポジトリの外（ユーザーのホーム）に置く。RIKO_KEY_FILE で変えられる。"""
    return pathlib.Path(os.environ.get("RIKO_KEY_FILE") or (pathlib.Path.home() / ".riko" / "api_key"))


def _read(p: pathlib.Path) -> str:
    try:
        return p.expanduser().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def key_source(llm_conf: dict) -> str:
    """キーをどこから読んでいるか: "env"（環境変数）・"file"（config の api_key_file）・"saved"（画面で登録）・""（無し）。"""
    if (os.environ.get(llm_conf.get("api_key_env") or "OPENROUTER_API_KEY") or "").strip():
        return "env"
    if llm_conf.get("api_key_file") and _read(pathlib.Path(llm_conf["api_key_file"])):
        return "file"
    if _read(key_file()):
        return "saved"
    return ""


def api_key(llm_conf: dict) -> str:
    """API キー。環境変数 → config の api_key_file → 画面で登録したキー（~/.riko/api_key）の順。無ければ ""。"""
    src = key_source(llm_conf)
    if src == "env":
        return os.environ[llm_conf.get("api_key_env") or "OPENROUTER_API_KEY"].strip()
    if src == "file":
        return _read(pathlib.Path(llm_conf["api_key_file"]))
    if src == "saved":
        return _read(key_file())
    return ""


def masked(key: str) -> str:
    return ("…" + key[-4:]) if len(key) >= 8 else ("…" if key else "")


def save_key(key: str) -> pathlib.Path:
    """キーをホームのファイルに保存する（このユーザーだけが読めるようにする）。"""
    f = key_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(key.strip(), encoding="utf-8")
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass
    return f


def delete_key() -> bool:
    f = key_file()
    if f.exists():
        f.unlink()
        return True
    return False


def save_llm(update: dict) -> None:
    """接続先（base_url・model・extra_body）を RIKO_HOME/config.json に書く（ほかの設定は残す）。キーは書かない。"""
    f = home() / "config.json"
    try:
        cur = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        cur = {}
    llm = dict(cur.get("llm") or {})
    llm.update({k: v for k, v in update.items() if k in ("base_url", "model", "extra_body")})
    cur["llm"] = llm
    f.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
