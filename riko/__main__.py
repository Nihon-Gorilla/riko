"""起動: python -m riko [--port 8796] [--host 127.0.0.1] [--no-browser] [--debug]"""
from __future__ import annotations

import argparse
import logging
import os
import threading
import webbrowser


def main() -> None:
    ap = argparse.ArgumentParser(prog="riko", description="リコのベース（キャラ登録・チャット・TRPG）")
    ap.add_argument("--host", default="127.0.0.1", help="待ち受けるアドレス（既定は自分の PC の中だけ）")
    ap.add_argument("--port", type=int, default=8796)
    ap.add_argument("--no-browser", action="store_true", help="ブラウザを開かない")
    ap.add_argument("--debug", action="store_true", help="TRPG の筋書き（真相を含む）をログに出す。ネタバレ注意")
    a = ap.parse_args()
    debug = a.debug or os.environ.get("RIKO_DEBUG") == "1"
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO, format="[%(name)s] %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from .core import config
    c = config.load()["llm"]
    if not config.api_key(c):
        print(f"⚠ API キーが見つからない。環境変数 {c.get('api_key_env')} に入れてから起動して（README を参照）。", flush=True)
    print(f"データの置き場所: {config.home()}", flush=True)
    print(f"モデル: {c.get('model')}（{c.get('base_url')}）", flush=True)

    import uvicorn
    url = f"http://{a.host}:{a.port}/"
    if not a.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"画面: {url}（止めるときは Ctrl+C）", flush=True)
    uvicorn.run("riko.web.app:app", host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
