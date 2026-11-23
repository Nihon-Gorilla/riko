# riko — AI キャラとチャットして、TRPG で遊ぶ

自分の PC で動く、AI キャラの小さな家です。できることは 3 つ。

- **キャラ登録**: 名前と人物像（性格・話し方・守ること）を書くだけで、キャラが増えます。同梱はリコ・ミナ・ジンの 3 人
- **チャット**: 登録したキャラと、テキストで話せます
- **TRPG**: テーマを自分で入力すると、AI が進行役（GM）になって冒険が始まります。キャラ 2 人が仲間として付いてきます

TRPG の判定（2d6）と手数は、AI ではなくコードが決めます。筋書き（謎解きなら犯人）は裏で先に決まり、画面には出ません。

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

しくみ・キーの登録の詳しい手順・料金の目安・遊び方は、起動した riko の画面の右上「使い方」（http://127.0.0.1:8796/guide）にまとめてあります。

macOS・Linux では `.venv/bin/python -m riko` に読み替えてください。

## 料金の目安

既定のモデル（DeepSeek V4.1 Flash）で、チャットは 1 往復 1 回の呼び出しです。
TRPG は 1 手ごとに 3〜5 回（判定の問い・GM の語り・仲間の返事）呼びます。10 手の冒険で、およそ 40〜60 回です。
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
  "trpg": {"turns": 12}
}
```

DeepSeek 公式などほかの接続先を使うときは、`base_url`・`model`・`api_key_env` を変え、`"extra_body": {}` を足してください（`extra_body` の既定は OpenRouter 用です）。

- `riko-data/characters/*.json` … 自分で登録したキャラ
- `riko-data/prompts/trpg/gm_system.md` … 置くと、GM の基本の指示文を差し替えられます

## 3D のキャラ（VRM）

画面の左に、話している相手が 3D で出ます。返事の気持ちで表情が変わり、文字が流れているあいだ口が動きます（声はありません）。

- リコ・ミナ・ジンの 3D モデルは VRoid Project のサンプルモデルです（NOTICE を参照）
- モデルは大きい（3 体で約 75 MB）ので、リポジトリには入れていません。**初めて起動したときに、このリポジトリの Release から自動で取ってきます**（中身は SHA-256 で確かめます）。取ってこられないときも、チャットと TRPG はそのまま使えます
  - 取ってきたくないときは、環境変数 `RIKO_NO_DOWNLOAD=1` で起動します
- 自分のキャラには、キャラのタブの「VRM を登録」から `.vrm` を登録できます（`riko-data/vrm/` に置かれます）
- 3D は、パソコンの GPU で描きます。GPU が使えずブラウザが CPU で描いているときは、メモリを食いつぶさないように 3D を止めます（チャットと TRPG はそのまま使えます）

## TRPG の遊び方

1. TRPG のタブで、仲間を 1〜2 人選ぶ
2. テーマを書く（舞台と目的。例「嵐の夜、山奥の温泉宿で起きた小さな盗難事件の犯人を探す」）。「例: プリン事件」で見本が入ります
3. 始める → GM が最初の場面を語り、仲間が自己紹介します
4. 「あなたはどうする？」に、行動やセリフを書く。サイコロが要る行動なら、コードが振って結果が出ます

謎解きのテーマで遊ぶときは、テーマに「容疑者は最初に出した人物だけ。途中で新しい人物を足さない」のように範囲を書いておくと、話が散らかりにくくなります。

ネタバレを承知で筋書きを見たいときは `python -m riko --debug` で起動すると、ログに出ます。

## ほかのアプリから使う

部品は疎結合です（`riko.core` ← `riko.chat` / `riko.trpg` ← `riko.web`）。必要な部品だけ import できます。

```python
from riko.trpg.runner import Runner

async def on_line(who, name, text):   # 語り・セリフが出るたびに呼ばれる（声を出す・画面に出す）
    print(name, text)

r = Runner(on_line=on_line)
await r.op("new", members=["riko", "jin"], theme="夜の台所でプリンが消えた", turns=10)
await r.op("say", text="冷蔵庫を調べる")   # あなたの番になったら
```

プロンプトは `riko.core.prompts.override("trpg/gm_system", "...")` で差し替えられます。

## ライセンス

ソースコードは AGPL-3.0-or-later（LICENSE と NOTICE を参照）。

ただし、GM 役「はね」の素材（`riko/web/static/gm/`）は AGPL の対象外です。
フォークして使う・改造するのは自由で、そのときも GM 役として表示できます。
ただし、素材を取り出してほかの製品・作品に組み込むことと、素材そのものの改変は禁止です（`riko/web/static/gm/LICENSE.txt`）。
GM の見た目を変えたい場合は、`gm/` の素材を描き直すのではなく、自分で用意した別の素材に差し替えてください。
