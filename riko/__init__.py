"""リコのベース: キャラ登録・チャット・TRPG（AI が GM）。

部品は疎結合にしてある。依存は一方向（core ← chat / trpg ← web）。
- riko.core   設定・LLM の接続・プロンプトの登録・キャラの登録
- riko.chat   キャラとのテキストのチャット
- riko.trpg   TRPG（AI が GM。テーマは自分で入力）
- riko.web    ブラウザの画面（FastAPI）
ほかのアプリからは、必要な部品だけを import して使える（声・3D などは呼び出し側で足す）。
"""

__version__ = "0.1.0"
