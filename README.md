# riko — AI キャラを登録して、チャットする

自分の PC で動く、AI キャラの小さな家です。できることは 2 つ。

- **キャラ登録**: 名前と人物像（性格・話し方・守ること）を書くだけで、キャラが増えます。同梱はリコ・ミナ・ジンの 3 人
- **チャット**: 登録したキャラと、テキストで話せます（🎙 で声でも話しかけられます）。話している相手が 3D で出て、表情が変わり、ときどき手を振るなどの動きもします。顔・上半身・全身の寄りと背景（同梱 4 種か、自分の画像・360° の写真）は「🎬 見え方」で選べます。「🕺 動き」で動きを試せて、自分の VRM アニメーション（.vrma）に名前を付けて足すと、キャラも返事の中でその動きを使います。[VOICEVOX](https://voicevox.hiroshiba.jp/) を起動しておけば、返事を声で読み上げます
- **みんなで話す**: 「📣 呼ぶ」で、ほかのキャラを 2 人まで場に呼べます。名前を呼んだ子が返事をし、ときどきキャラどうしで掛け合います
- **会話の保存と記憶**: 会話は保存され、次に開いても続きから話せます。キャラは、あなたについて覚えておくこと（名前・好きなもの・約束など）を、話しながらまとめていきます（「👥 キャラ」の「🧠 記憶」で見る・直す・消すができます）

TRPG（AI が進行役になって遊ぶ）は開発中です。この版には入っていません。

LLM は自分で用意します（OpenAI 互換の API。既定は OpenRouter 経由の DeepSeek）。料金は使った分だけ、自分のアカウントにかかります。

## 動かす（Windows の PowerShell）

1. **Python 3.10 以上**を入れる（https://www.python.org/ 。入れるときに「Add python.exe to PATH」にチェック）
2. **API キーを取る**: https://openrouter.ai/ でアカウントを作り、少額をチャージして、Keys からキーを作る
3. このリポジトリを取ってきて、入れる

```powershell
git clone https://github.com/Nihon-Gorilla/riko.git
cd riko
python -m venv .venv
.venv\Scripts\pip install -e .
```

4. 起動する

```powershell
.venv\Scripts\python -m riko
```

ブラウザで http://127.0.0.1:8796/ が開きます。初めてのときは「はじめの設定」が出るので、2. のキーを貼り付けて「保存して確かめる」を押せば完了です（キーは確認用の窓口に 1 回問い合わせて確かめます。料金はかかりません）。止めるときは PowerShell で Ctrl+C。

> キーは、この PC のホームフォルダの `.riko/api_key` に保存されます（このリポジトリのフォルダの外なので、コミットされません）。画面には末尾 4 文字しか出しません。
> 環境変数 `OPENROUTER_API_KEY` にキーを入れて起動した場合は、そちらが優先されます。

しくみ・キーの登録の詳しい手順・料金の目安・遊び方は、起動した riko の画面の右上「❔ 使い方」（http://127.0.0.1:8796/guide）にまとめてあります。

macOS・Linux では `.venv/bin/python -m riko` に読み替えてください。

## 料金の目安

既定のモデル（DeepSeek V4.1 Flash）で、チャットは 1 往復 1 回の呼び出しです。
（金額は実測してから書きます）

## 設定

設定とデータは `riko-data/`（起動したフォルダの中。環境変数 `RIKO_HOME` で変えられる）に置かれます。

- `riko-data/config.json` … 接続先・モデルなど。書いた所だけ既定を上書きします

```json
{
  "llm": {
    "base_url": "https://openrouter.ai/api/v1",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "api_key_env": "OPENROUTER_API_KEY"
  },
  "chat": {"history_turns": 12, "memory": true, "memory_every_turns": 6}
}
```

DeepSeek 公式などほかの接続先を使うときは、`base_url`・`model`・`api_key_env` を変え、`"extra_body": {}` を足してください（`extra_body` の既定は OpenRouter 用です）。

- `chat.memory` … キャラが覚えていることを、`memory_every_turns` 往復ごと（と「↺ リセット」の前）にまとめ直します。まとめるたびに LLM を 1 回呼びます。止めるときは `false`
- `riko-data/characters/*.json` … 自分で登録したキャラ
- `riko-data/chats/*.json` … 保存した会話（キャラごと。「↺ リセット」で消えます）
- `riko-data/memory/*.md` … キャラが覚えていること（キャラごと。手で直してもかまいません）
- `riko-data/prompts/chat/rules.md` … 置くと、チャットの決まりの文を差し替えられます

## 3D のキャラ（VRM）

画面の左に、話している相手が 3D で出ます。返事の気持ちで表情が変わり、話しているあいだ口が動きます。

- リコ・ミナ・ジンの 3D モデルは VRoid Project のサンプルモデルです（NOTICE を参照）
- モデルは大きい（3 体で約 75 MB）ので、リポジトリには入れていません。**初めて起動したときに、このリポジトリの Release から自動で取ってきます**（中身は SHA-256 で確かめます）。取ってこられないときも、チャットはそのまま使えます
  - 取ってきたくないときは、環境変数 `RIKO_NO_DOWNLOAD=1` で起動します
- 自分のキャラには、「👥 キャラ」の「VRM を登録」から `.vrm` を登録できます（`riko-data/vrm/` に置かれます）
- 3D は、パソコンの GPU で描きます。GPU が使えずブラウザが CPU で描いているときは、メモリを食いつぶさないように 3D を止めます（チャットはそのまま使えます）

## 声（VOICEVOX。任意）

[VOICEVOX](https://voicevox.hiroshiba.jp/)（無料の読み上げソフト）を自分の PC で起動しておくと、キャラの返事を声で読み上げます。起動していなければ、文字だけで話します。riko には VOICEVOX は入っていないので、使うときは別に入れてください。

- VOICEVOX を起動してから riko の画面を開く（あとから起動したときは、画面を開き直すか、画面に戻ると気づきます）
- 画面の上に「🔊 声」が出ます。押すと読み上げを止め、もう一度押すと戻ります
- 声はキャラごとに選べます（「👥 キャラ」の「直す」→「声」。「試しに聞く」で確かめられます）。同梱のリコ・ミナ・ジンには、はじめから声を付けてあります
- 画面の右下に「声: VOICEVOX:（声の名前）」と出ます。VOICEVOX の声を使うときのクレジット表記です
- 声ごとに利用規約があります。読み上げた声を録音して動画などに使うときは、[VOICEVOX のキャラクターごとの規約](https://voicevox.hiroshiba.jp/)を確かめてください
- VOICEVOX の場所を変えているときは、`riko-data/config.json` に `"voice": {"voicevox_url": "http://127.0.0.1:50021"}` を書きます。声をまったく使わないときは `"voice": {"enabled": false}`

## ほかのアプリから使う

部品は疎結合です（`riko.core` ← `riko.chat` ← `riko.web`）。必要な部品だけ import できます。

```python
from riko.chat.session import ChatSession

chat = ChatSession("riko")
async for piece in chat.send("こんばんは"):   # 返事は少しずつ届く（声を出す・画面に出すのは呼び出し側で）
    print(piece, end="")
```

会話は `riko-data/chats/` に保存され、`chat.stop()` で返事を途中で止められます（そこまでの返事が残る）。
プロンプトは `riko.core.prompts.override("chat/rules", "...")` で差し替えられます（覚えることのまとめ方は `chat/memory_prompt`）。
画面の土台（`riko/web/static/shell.js`）は、上の帯・字幕・ログ・パネル・入力欄を作るだけの部品です。ボタンやパネルを足して、ほかの機能を載せられます。

## ライセンス

ソースコードは AGPL-3.0-or-later（LICENSE と NOTICE を参照）。
