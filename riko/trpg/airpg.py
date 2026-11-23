"""TRPG（AI が GM）: あなたが主人公、AI キャラが仲間、進行役（GM）が語る。状態・サイコロ・タグの読み取り。

- 判定はサイコロ 2 個（2d6）だけ。易 5・普 7・難 9 が目標値で、目標値以上は成功、+3 以上（と 12）は大成功、
  目標値未満は失敗、2 は大失敗（帯はコードが決める）。代償を払うのは大失敗だけ。数値のステータスは持たない
- 大事な持ち物の持ち主・伏線・迫る脅威は、コードが表で持つ（GM は [持物:]・[伏線:]/[回収:]・[脅威:] で変わったことだけ書く）
- 場所・目的・持ち物・状況は、数値ではなく文字で持つ（GM が [状態: 場所=…; 目的=…] で書き換える）
- ここ（コード）が持つのは状態・サイコロ・タグの読み取りだけ。語り・仲間のセリフは LLM（runner.py が回す）
"""
from __future__ import annotations

import json
import random
import re
import time

from . import case as casemod

# 題材（あなたが指定しなかったとき）
THEMES = [
    "古い遺跡の地下迷宮で、消えた探検隊の手がかりを探す",
    "嵐の夜、山奥の温泉宿で起きた小さな盗難事件の犯人を探す",
    "流れ着いた無人島から、のろしで助けを呼ぶ",
    "魔法学園の夜の校舎で、勝手に動き出した石像を止める",
    "宇宙ステーションで、止まりかけた生命維持装置を直す",
    "商店街の夏祭りの夜、迷子の狐の子を家まで送り届ける",
    "ゾンビだらけになったショッピングモールから脱出する",
    "竜が住むという雪山で、薬草を摘んで村に持ち帰る",
]
# 🍻 テーブルトークの舞台（空のときのおまかせ）
STATE_KEYS = ("場所", "目的", "ルール", "持ち物", "状況", "空気", "代償")
# ルール = いま進んでいる勝負・試練の決まり（何をすれば勝ち・終わりか）。後出しで変えない   # 空気 = 場の重さと、いま懸かっているもの（心の動きの手がかり）
# 代償 = 後を引く小さな代償（だれが・何を・あと何手）。コードが期限で消す（GM が解決の手を使わないように）

# 🗺 冒険の運営ルール（GM_SYSTEM はユーザーが手を入れているので触らず、ここで足す）
OPS = ("【運営】進行役の仕事は、時間軸・目標・道のり（マイルストン）の管理。凝った仕掛けより、分かりやすく前へ進める。"
       "分かりやすさ: 初めて聞く人にも、いま何のために何をしている場面かが分かるように語る。"
       "勝負・試練は、始める前にだれかの口で決まり（何を・どうすれば勝ち・いつ終わるか）を告げてから始め、[状態: ルール=…] に書く。"
       "告げていない決まりを後から出さない（余興・追加の条件・やり直しを勝手に足さない）。"
       "題材の芯: 出来事は題材の芯の行為で作る。題材に無い要素（毒・陰謀・謎の儀式・魔法の光・古代の秘密 など）は持ち込まない。"
       "伏線・謎・小道具で話を引っぱらない。"
       "目的は軸: [状態] の目的は、達成・失敗・主人公がはっきりやめると言ったときだけ変える（そのときは [進行] か [幕: …] も書く）。"
       "語り方の「毎回、何かが動く」はこう読む: 毎回、いまの道のりが 1 歩進むか、行く手がふさがる。新しい出来事は道のりへの障害か手がかりだけ。"
       "時間: 道のりのあいだの細かいやり取りは省いて、時間を飛ばしてよい（「その日の夕方、〜」）。押し問答は結果だけ語る。"
       "結末: 主人公が大きくしくじって目標への道が断たれたら（敗退など）、無理に続けず、なぜそうなったかをはっきり語って結末にし [終幕] を書く。"
       "人物: 登場キャラ（一行の表の子）は、関係が「仲間」でなければ主人公とは別々に動く個人。チームとして扱わない・まとめて行動させない。"
       "それぞれの様子や動きは語りの中で 1 文ずつ描けばよい。登場キャラに口を開かせるのは、その子の目的と主人公の目的がぶつかる・交わるときだけで、"
       "そのとき語りの最後に [話す: 名前] を書く（1 手に 1 人まで。いつもは書かない）。"
       "新しい名前つきの人物は 1 場面に 1 人まで。出すときは [人物: 名前=狙い]。"
       "持ち物: 物語で大事な物は初めて出たときに [持物: 名前=持ち主（どんな物か 20 文字）]。持ち主が変わる場面を語ったら [持物: 名前=新しい持ち主]。"
       "有利: 情報・準備・道具で、あとの山場に効く備えを手に入れた人がいたら [有利: 名前=何の備えか（20 文字）] を書く（その幕の山場でサイコロが有利になる）。"
       "何が手に入るかは決まっていない（武器でも技でも情報でもよい）。出どころの怪しい話・うますぎる話は、当てにならないガセのこともある:"
       " そのときは [有利: 名前=何の備えか（ガセ）] と書き、主人公たちには本物に見えるように語る（山場で当てにならないと判明する）。"
       "判定に失敗した手につかんだ備えは、コードが自動でガセにする。"
       "代償: 代償（損・ケガ・失う物）を払うのは大失敗のときだけ。成功・ふつうの失敗には付けない。代償から新しい問題・条件・義務を生まない。"
       "関係: 協力の度合いは一行の「関係」で決まる。仲間 以外は無償で手を貸さない。関係が変わるのは信頼・決裂の場面を語ったときだけで [関係: 名前=新しい関係]。")

# 場の重さ: 軽い場面は軽く、重い場面は重く。登場人物の心の動きが、場面の大事さに見合うように
GRAVITY = ("場の重さを読む: いま何が懸かっているか（命・関係・秘密・面子・夢・お金 など）と、それがそれぞれの人物にとって"
           "どれくらい大事かを考えて語る。重い場面ではそれに見合う緊張・ためらい・沈黙を描き、軽い場面は軽く。"
           "人物の胸の内（表情・間・しぐさ・言いよどみ）を 1 つは描く。"
           "[状態] には 空気=場の重さ（のんびり・浮かれ・気まずい・真剣・緊迫 など）と、いま懸かっているもの を書く。")

# 🍻 テーブルトークの人物: 事情はあっても出しゃばらない（主役はユーザー。GM の自我で筋を作らない）


# 群雄割拠: NPC も仲間も、それぞれの狙いで勝手に動いて物語を動かす（主人公を待たない）
AGENCY = ("場の人物（NPC・仲間・敵）は、それぞれ自分の狙い・欲・事情を持ち、自分から動く"
          "（出し抜く・取引を持ちかける・手を組む・裏切る・横取りする・噂を流す・乗り込んでくる・助けを求めてくる など）。"
          "ただし主人公を置いてけぼりにしない: 動くのは主人公の見ている前で、主人公に関わる形で、1 手に 1 人まで。"
          "主人公の知らない所で話を進めない。語りの最後は主人公に戻す（いま何が起きていて、主人公が何を選べるかが分かるように）。"
          "思惑のぶつかる人物や勢力が、同じ一つの出来事をめぐって張り合う群雄割拠の展開にする。"
          "ただし筋は一本: 人物の動きは、いま起きていること（ユーザーの言動・演出で決まったこと）を受けて、それに絡める。"
          "本筋と関係のない脇筋を、毎回並べて続けない。"
          "ユーザーの言動・演出で決まった結果は確定した事実。それと食い違う狙いや企みは、あきらめさせるか、新しい状況に合わせて"
          "変える（[人物] を書き直す）。決まったことを企みでひっくり返さない。"
          "だれかが動くときは、何をしようとしているのかが見ている人に分かるように描く（目的の分かるしぐさ・ひと言・周りの反応）。"
          "人物が増えすぎたら、退場・合流・決着で整理する。"
          "新しい人物を出したとき・だれかの狙いが変わったときは [人物: 名前=立場と狙い（30 文字）; 名前=…] を書く"
          "（主人公たちには見えない。進行役のメモ）。")
NPC_RE = re.compile(r"[\[［【]\s*人物\s*[:：]\s*([^\]］】]*)[\]］】]")


def parse_npcs(text: str) -> dict[str, str]:
    """[人物: 名前=立場と狙い; …] → {名前: 立場と狙い}。"""
    out: dict[str, str] = {}
    for body in NPC_RE.findall(text or ""):
        for part in re.split(r"[;；\n]", body):
            m = re.match(r"\s*([^=＝:：]{1,20}?)\s*[=＝:：]\s*(.+)", part)
            if m and m.group(2).strip():
                out[m.group(1).strip()] = m.group(2).strip()[:60]
    return out


# 🍻 テーブルトークで「演出:」から始めた言葉は、参加者の言動ではなく場面の外からの指示
# 導入: 始まってすぐは、状況確認・自己紹介・どうするかの相談。主人公が方針を決めるまで物語を動かさない
INTRO = ("【導入】まだ物語を動かさない。いまは状況確認（ここはどこか・何が見えるか・手持ち・自分たちの身の上）と、"
         "仲間どうしの自己紹介、これからどうするかの相談の場面。新しい事件・NPC の企み・時間切れの迫りは起こさない。"
         "勝負・試合・食事の本番もまだ始めない（目の前に出さない。始まるのはいつ・何をするのかを告げるだけ）。"
         "なぜここにいて、この先に何が待っていて、何をすれば勝ち・目的達成なのかは、分かるように具体的に伝える。"
         "主人公の問いかけや確かめたいことには、分かることを具体的に答える（見える物・聞こえる物・近くにある手がかり）。"
         "主人公がこれからの方針を決めたら、最後に [方針: 主人公が決めたこと（30 文字）] を書く（そこから物語が動き出す）。")


# 📝 上の定数は内蔵の既定。差し替えは riko.core.prompts（RIKO_HOME/prompts/trpg/<名前>.md）
from ..core import prompts as _prompts  # noqa: E402

PROMPTS = {"trpg/ops": OPS, "trpg/gravity": GRAVITY, "trpg/agency": AGENCY,
           "trpg/intro": INTRO}
_prompts.register(PROMPTS)


def P(name: str) -> str:
    return _prompts.get("trpg/" + name, PROMPTS["trpg/" + name])


DIFF = {"易": 5, "普": 7, "難": 9}
DIFF_ALIASES = {"やさしい": "易", "簡単": "易", "かんたん": "易", "easy": "易",
                "ふつう": "普", "普通": "普", "normal": "普",
                "むずかしい": "難", "難しい": "難", "hard": "難"}
MAX_CHECKS = 3                                  # 主人公＋勝負に加わる 2 人

_TAG = r"[\[［【]\s*{}\s*[:：]\s*([^\]］】]*)[\]］】]"
CHECK_RE = re.compile(_TAG.format("判定"))
STATE_RE = re.compile(_TAG.format("状態"))
ACTION_RE = re.compile(_TAG.format("行動"))
END_RE = re.compile(r"[\[［【]\s*終幕\s*[\]］】]")
PROGRESS_RE = re.compile(r"[\[［【]\s*進行\s*[\]］】]")
POLICY_RE = re.compile(_TAG.format("方針"))  # 導入の終わり: 主人公が決めたこれからの方針
REPLAN_RE = re.compile(_TAG.format("幕"))   # 主人公が予定と違う道を選んだ → いまの幕の目標を書き換える
# 物語の運営（事実は状態に持ち、LLM は変わったときだけタグで申告する）
ITEM_RE = re.compile(_TAG.format("持物"))    # [持物: 名前=持ち主（どんな物か）] 大事な物とその持ち主
THREAD_RE = re.compile(_TAG.format("伏線"))  # [伏線: 内容] 未解決の謎・約束を開く
CLOSE_RE = re.compile(_TAG.format("回収"))   # [回収: 番号=どうなったか] 伏線を閉じる
THREAT_RE = re.compile(_TAG.format("脅威"))  # [脅威: 名前=残り段階] 迫る脅威。=解消 で消える
CONFLICT_RE = re.compile(r"[\[［【]\s*対立\s*[\]］】]")   # 仲間どうしの狙いがぶつかる場面を作った
STEP_RE = re.compile(r"[\[［【]\s*進む\s*[\]］】]")   # 道のりを 1 歩進める
EDGE_RE = re.compile(_TAG.format("有利"))      # [有利: 名前=何の備えか] その幕の勝負でサイコロが有利（3 個振って高い 2 個）
SPEAK_RE = re.compile(_TAG.format("話す"))     # [話す: 名前] この手で口を開く登場キャラ（目的が交わるときだけ）
CONTEST_ROUNDS = 3                             # 勝負は全員が 3 回ずつ振る
CONTEST_POINTS = {"大成功": 2, "成功": 1, "代償つき成功": 1, "失敗": 0, "大失敗": -1}
COST_RE = re.compile(_TAG.format("代償"))     # [代償: 名前=内容（あと N 手）] 後を引く小さな代償（2 つまで・期限で消える）
MAX_COSTS = 2
REL_RE = re.compile(_TAG.format("関係"))      # [関係: 名前=新しい関係] 信頼・決裂の場面があったときだけ
MAIN_RE = re.compile(r"[\[［【]\s*本筋\s*[\]］】]")      # この手で主目的そのものが進んだ
SIDE_RE = re.compile(r"[\[［【]\s*脇道\s*[\]］】]")      # この手は脇の話だった

# 一行の関係（主人公への構え）。狙い（そのキャラが何をしたいか）とは別の軸
RELS = {
    "仲間": "主人公を信頼している。頼まれれば力を貸し、危ないときはかばう。",
    "初対面": "この場で主人公と出会ったばかり。自己紹介と様子見から。頼みはまず値踏みし、理由や見返りを確かめる。",
    "顔見知り": "名前と顔は知っているが、深入りはしない。手を貸すには理由か対価が要る。",
    "ライバル": "同じ目的を競う相手。張り合うが敵ではない。利害が一致したときだけ組む。",
    "敵対": "主人公と目的がぶつかっている。交渉・駆け引き・対立が基本。協力は物語の転機が来るまでしない。",
    "雇い主／傭兵": "主人公に雇われている。契約の範囲では確実に働くが、範囲の外は追加の交渉（報酬）が要る。",
    "因縁・借り": "主人公と貸し借りがある。借りがあれば頼みを断りにくく、貸しがあれば強く出る（どちらかは語りで決まる）。",
}
REL_ODDS = {"仲間": 3, "初対面": 3, "顔見知り": 2, "ライバル": 1, "雇い主／傭兵": 1, "因縁・借り": 1}   # ランダムな仲間のくじ


def drift_ask(g: "Adventure") -> str:
    """毎手の注文の締め: 本筋か脇道かを申告させる。脇道が続いていたら、この手で主目的の場面に戻させる。"""
    goal = g.state.get("目的") or "いまの目的"
    s = ""
    if g.drift >= 2:
        s = (f"脇道が {g.drift} 手続いた。この手は必ず主目的「{goal}」そのものの場面に戻す（脇の話は 1 文で畳むか、"
             "主目的の障害としてつなぐ）。新しい人物・新しい謎は出さない。")
    return s + (f"最後に、主目的「{goal}」そのものの行動が実際に進んだときだけ [本筋]、"
                "それ以外（噂・寄り道・小道具の話）は [脇道] を書く。")


def rel_of(text: str, rng: random.Random | None = None, random_char: bool = False) -> dict:
    """関係の指定 → {"rel": 名前, "rel_note": 構え}。空なら 登録キャラは 仲間、ランダムな仲間はくじ。自由記述も可。"""
    t = (text or "").strip()[:40]
    if not t:
        t = (rng or random).choices(list(REL_ODDS), weights=list(REL_ODDS.values()))[0] if random_char else "仲間"
    k = next((k for k in RELS if t == k or t in re.split(r"[／・]", k)), "")
    if k:
        return {"rel": k, "rel_note": RELS[k]}
    return {"rel": t, "rel_note": f"主人公との関係は「{t}」。それに見合った距離感・態度で接する。"}
MAX_THREADS = 5
MAX_ITEMS = 12
MAX_THREATS = 2


def _kv(body: str) -> list[tuple[str, str]]:
    out = []
    for part in re.split(r"[;；\n]", body or ""):
        m = re.match(r"\s*([^=＝]{1,24}?)\s*[=＝]\s*(.+)", part)
        if m and m.group(2).strip():
            out.append((m.group(1).strip(), m.group(2).strip()))
    return out


def parse_items(text: str) -> list[tuple[str, str, str]]:
    """[持物: 紋の鍵=あなた（屋敷の地下の鍵）; 日誌=エリー] → [(物, 持ち主, 説明)]。"""
    out = []
    for body in ITEM_RE.findall(text or ""):
        for k, v in _kv(body):
            m = re.match(r"(.*?)\s*[（(]([^）)]*)[）)]\s*$", v)
            holder, note = (m.group(1).strip(), m.group(2).strip()) if m else (v, "")
            if holder:
                out.append((k[:20], holder[:20], note[:40]))
    return out


def parse_threads(text: str) -> tuple[list[tuple[str, str]], list[tuple[int, str]]]:
    """[伏線: 内容=正体] → 開く糸 [(内容, 正体)]、[回収: 番号=どうなったか] → 閉じる糸。
    正体（GM だけが知る答え）の無い伏線は ("内容", "")。"""
    opened = []
    for x in THREAD_RE.findall(text or ""):
        m = re.match(r"\s*(.+?)\s*[=＝]\s*(.+)", x)
        t, truth = (m.group(1), m.group(2)) if m else (x, "")
        if t.strip():
            opened.append((t.strip()[:60], truth.strip()[:80]))
    closed = []
    for body in CLOSE_RE.findall(text or ""):
        for k, v in _kv(body) or [(body, "")]:
            m = re.search(r"\d+", k)
            if m:
                closed.append((int(m.group(0)), v.strip()[:80]))
    return opened, closed


def parse_costs(text: str) -> list[tuple[str, str, int]]:
    """[代償: あなた=右手の火傷（あと 2 手）] → [(だれ, 内容, 手数)]。だれが無ければ ""。手数は 1〜3（既定 2）。"""
    out = []
    for body in COST_RE.findall(text or ""):
        for part in re.split(r"[;；\n]", body):
            part = part.strip()
            if not part:
                continue
            m = re.match(r"([^=＝]{1,16}?)\s*[=＝]\s*(.+)", part)
            who, what = (m.group(1).strip(), m.group(2).strip()) if m else ("", part)
            n = re.search(r"(\d+)\s*手", what.translate(str.maketrans("０１２３４５６７８９", "0123456789")))
            what = re.sub(r"\s*[（(][^）)]*手[^）)]*[）)]\s*$", "", what).strip()
            if what:
                out.append((who, what[:40], max(1, min(3, int(n.group(1)))) if n else 2))
    return out


def parse_threats(text: str) -> list[tuple[str, int | None]]:
    """[脅威: 雪崩=3] → [("雪崩", 3)]。[脅威: 雪崩=解消] → [("雪崩", None)]（消す）。"""
    out = []
    for body in THREAT_RE.findall(text or ""):
        for k, v in _kv(body):
            if any(w in v for w in ("解消", "消え", "去っ", "なし")):
                out.append((k[:16], None))
                continue
            m = re.search(r"\d+", v.translate(str.maketrans("０１２３４５６７８９", "0123456789")))
            if m:
                out.append((k[:16], max(0, min(6, int(m.group(0))))))
    return out


# 見た目の似た NPC を同じ人にまとめる（ランタンの男と庭師見習い、のような二重登録を防ぐ）


# 長さ: 目安の手数。上限はその 2 倍（山場の予定どおりに進まなくても、どこかで必ず結末にする）
LENGTHS = {"short": 10, "normal": 20, "long": 40}


def plan_scope(max_turns: int) -> tuple[str, str]:
    """長さの設定 → 筋書きで遊ぶ範囲と、1 幕の道のりの歩数。
    短め = いちばんの山場（決勝）だけ / ふつう = 山場までの勝負の流れ / 長め = 始まる前（導入）とその後まで全部。"""
    if max_turns <= 12:
        return ("短め。物語のいちばんの山場（クライマックス）の 1 幕だけを遊ぶ。そこまでの道のりは済んだことにして、"
                "山場の直前から始める（例: 大会ものなら決勝だけ、冒険ものなら最深部の主との対決だけ、"
                "探偵ものなら犯人を追い詰める場面だけ）。幕は 1 つ。", "2〜3")
    if max_turns <= 24:
        return ("ふつう。題材の本筋だけを遊ぶ: 目的に向かう主な出来事・勝負・試練の流れ（例: 大会ものなら 予選 → 本戦 → 決勝、"
                "冒険ものなら 森を抜ける → 砦に入る → 主と対決、探偵ものなら 聞き込み → 証拠集め → 対決）。"
                "始まる前のいきさつ・後日談の幕は作らない。幕は 2〜3 つ。", "2〜3")
    return ("長め。全部を遊ぶ: 最初に、本筋が始まる前の導入の幕（なぜ挑むのか・旅立ちや参加までの準備。勝負は無くてよい）、"
            "次に本筋の幕（目的に向かう主な出来事・勝負・試練の流れ）、最後に、決着のその後の幕"
            "（勝負は無くてよい。得たもので何をするか・ライバルや出会った人とのその後）。幕は 4〜5 つ。", "3〜4")
NO_CHECK_RE = re.compile(r"[\[［【]\s*判定なし\s*[\]］】]")


def norm_diff(s: str) -> str:
    s = (s or "").strip()
    if s in DIFF:
        return s
    for k, v in DIFF_ALIASES.items():
        if k in s.lower():
            return v
    return "普"


# 判定の帯（コードで決める。GM は帯に従って語るだけ）: 目標値以上は「成功」、+3 以上は「大成功」
# （普 なら 2d6 の 10+ 大成功・7〜9 成功・6 以下 失敗。易・難 は帯が 2 ずつずれる）。代償を払うのは大失敗だけ
BANDS = {
    "大成功": "目的が進み、さらに得が 1 つ（情報・立場・資源のどれか）。",
    "成功": "やろうとしたことができて目的が進む。代償は付けない。",
    "失敗": "うまくいかず、目的は進まない（行く手がふさがる・機会を逃す）。代償・損は付けない。主人公の前提（目的・関係）は変えない。",
    "大失敗": "失敗して代償を 1 つ払い（持ち物を落とす・時間を食う・相手に警戒される など。行動した本人の行動から出る）、"
            "そのうえ笑えるハプニングが起きる（全年齢。だれも大けがをしない）。代償は新しい問題・交渉ごと・条件・義務にしない。"
            "後を引くときだけ [代償: 名前=内容（あと 1〜2 手）]。",
}


def band(total: int, target: int) -> str:
    """出目と目標値 → 帯。同じ出目・同じ難しさなら必ず同じ帯。"""
    if total >= 12:
        return "大成功"
    if total <= 2:
        return "大失敗"
    m = total - target
    return "大成功" if m >= 3 else "成功" if m >= 0 else "失敗"


def ok(res: str) -> bool:
    return res in ("大成功", "成功", "代償つき成功")   # 代償つき成功 = 前の回想に残っている名前


def roll(diff: str, rng: random.Random, edge: bool = False, bad: bool = False) -> dict:
    """2d6 の判定。12 は必ず大成功、2 は必ず大失敗。帯は band() で決める。
    edge（有利）: 3 個振って高い 2 個。bad（不利。ガセの備えが判明したとき）: 3 個振って低い 2 個。"""
    d = norm_diff(diff)
    dice = [rng.randint(1, 6) for _ in range(3 if (edge or bad) else 2)]
    two = sorted(dice)[:2] if (bad and not edge) else sorted(dice)[-2:]
    total, target = sum(two), DIFF[d]
    return {"dice": dice, "total": total, "target": target, "diff": d, "result": band(total, target),
            "edge": edge, "bad": bad and not edge}


def parse_checks(text: str) -> list[dict]:
    """[判定: 誰 | 行動 | 易/普/難] を最大 MAX_CHECKS 個。"""
    out = []
    for body in CHECK_RE.findall(text or ""):
        parts = [p.strip() for p in re.split(r"[|｜]", body)]
        if len(parts) < 2 or not parts[0]:
            continue
        who, action = parts[0], parts[1]
        out.append({"who": who, "action": action, "diff": norm_diff(parts[2] if len(parts) > 2 else "")})
    return out[:MAX_CHECKS]


def parse_state(text: str) -> dict:
    """[状態: 場所=…; 目的=…; 持ち物=…; 状況=…] → 書き換える欄だけの dict。"""
    upd: dict[str, str] = {}
    for body in STATE_RE.findall(text or ""):
        for part in re.split(r"[;；\n]", body):
            m = re.match(r"\s*([^=＝:：]+)\s*[=＝:：]\s*(.*)", part)
            if m and m.group(1).strip() in STATE_KEYS:
                upd[m.group(1).strip()] = m.group(2).strip()[:120]
    for k in STATE_KEYS:   # 崩れた書き方 [場所: …][持ち物: …] も拾う
        for body in re.findall(_TAG.format(k), text or ""):
            v = re.split(r"[;；]", body)[0].strip()
            if v and k not in upd:
                upd[k] = v[:120]
    return upd


def _plan_obj(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        d = json.loads(m.group(0))
    except Exception:                         # noqa: BLE001
        return {}
    return d if isinstance(d, dict) else {}


def parse_final(text: str) -> str:
    """筋書きの JSON から最終目標。"""
    return str(_plan_obj(text).get("final") or "").strip()[:60]


def parse_steps(text: str) -> list[str]:
    """幕の起承転結の展開（{"steps": [...]} か配列）→ ["起: …", …]。読めなければ []。"""
    arr = _plan_obj(text).get("steps")
    if not isinstance(arr, list):
        m = re.search(r"\[.*\]", text or "", re.S)
        try:
            arr = json.loads(m.group(0)) if m else []
        except Exception:                     # noqa: BLE001
            arr = []
    return [str(x).strip()[:60] for x in arr if isinstance(x, (str, int)) and str(x).strip()][:5]


def parse_core(text: str) -> tuple[str, str, str]:
    """筋書きの JSON から 題材の芯・ジャンル・持ち込まない要素。無ければ ("", "", "")。"""
    d = _plan_obj(text)
    return tuple(str(d.get(k) or "").strip()[:60] for k in ("core", "genre", "avoid"))  # type: ignore[return-value]


SELF_CULPRIT_RE = re.compile(r"(自分|主人公|あなた)(自身)?が(犯人|真犯人|黒幕)")


def parse_bible(text: str, theme: str = "") -> dict:
    """🏠 舞台バイブル: 筋書きの JSON の "stage" と "culprit"。
    → {"scope", "why", "people": [{"name", "role", "aim"}], "rules": [...], "culprit"}。読めなければ {}。
    culprit は住人の名前のときだけ残す。主人公（"あなた"）は、題材に「自分が犯人」もありうると書いてあるときだけ。"""
    d = _plan_obj(text)
    st = d.get("stage")
    if not isinstance(st, dict):
        return {}
    people, seen = [], set()
    for x in st.get("people") or []:
        if not isinstance(x, dict):
            continue
        n = str(x.get("name") or "").strip()[:20]
        if n and n not in seen:
            seen.add(n)
            people.append({"name": n, "role": str(x.get("role") or "").strip()[:40],
                           "aim": str(x.get("aim") or "").strip()[:60]})
    rules = [str(r).strip()[:50] for r in (st.get("rules") or []) if isinstance(r, (str, int)) and str(r).strip()][:5]
    c = str(d.get("culprit") or "").strip()
    if c in ("主人公", "あなた", "自分"):
        c = "あなた" if SELF_CULPRIT_RE.search(theme or "") else ""
    elif c not in seen:
        c = ""
    if not people:
        return {}
    return {"scope": str(st.get("scope") or "").strip()[:60], "why": str(st.get("why") or "").strip()[:100],
            "people": people[:6], "rules": rules, "culprit": c}


def parse_plan(text: str) -> list[dict]:
    """GM が最初に作る山場の予定（{"acts": [...]} か JSON の配列）→ [{"name", "goal"}]。読めなければ []。"""
    arr = _plan_obj(text).get("acts")
    if not isinstance(arr, list):
        m = re.search(r"\[.*\]", text or "", re.S)
        if not m:
            return []
        try:
            arr = json.loads(m.group(0))
        except Exception:                     # noqa: BLE001
            return []
    out = []
    for x in arr if isinstance(arr, list) else []:
        if isinstance(x, dict) and str(x.get("name") or "").strip():
            steps = [str(s).strip()[:40] for s in (x.get("steps") or []) if str(s).strip()][:5]
            out.append({"name": str(x["name"]).strip()[:30], "goal": str(x.get("goal") or "").strip()[:160],
                        "steps": steps, "contest": str(x.get("contest") or "").strip()[:60],
                        "kind": "挑む" if "挑" in str(x.get("kind") or "") else "競う"})
    return out[:8]


def _ascii(s: str) -> bool:
    return all(ord(ch) < 128 for ch in s)


def clip(text: str, limit: int = 300) -> str:
    """長すぎる語りを、文の切れ目で limit 文字以内に切る（段落の改行はつなぐ）。"""
    text = re.sub(r"\s*\n+\s*", "", text or "").strip()
    if len(text) <= limit:
        return text
    cut = max(text.rfind(ch, 0, limit) for ch in "。！？!?」")
    return text[:cut + 1] if cut > limit // 3 else text[:limit]


def strip_tags(text: str) -> str:
    for rx in (CHECK_RE, STATE_RE, ACTION_RE, END_RE, NO_CHECK_RE, PROGRESS_RE, REPLAN_RE, POLICY_RE, NPC_RE):
        text = rx.sub("", text or "")
    # 語り・セリフに角かっこは要らない → 崩れたタグ（[場所: …] など）も消す。かっこの無い「画面: english tags…」も
    text = re.sub(r"[\[［【][^\]］】]*[\]］】]", "", text)
    text = re.sub(r"[\[［【][^\]］】]*$", "", text)   # 返事が途中で切れて閉じていないタグ（読み上げない）
    text = re.sub(r"\s*(場面|画面|シーン|場所|服|絵)\s*[:：]\s*[A-Za-z].*$", "", text, flags=re.S)
    return text.strip()


class Adventure:
    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.phase = "idle"                   # idle | setup | play | over
        self.theme = ""
        self.title = ""
        self.party: list[dict] = []           # {"id", "name", "kind": "user" | "cast" | "random", "brief"}
        self.state: dict[str, str] = {k: "" for k in STATE_KEYS}
        self.log: list[dict] = []             # {"who", "name", "text"}（GM は who="gm"）
        self.rolls: list[dict] = []           # 判定の記録 {"who", "action", **roll}
        self.pending_actions: list[dict] = [] # 仲間が宣言した行動 {"who", "name", "text"}（次の GM の処理に入れる）
        self.turn = 0
        self.max_turns = 20                   # 目安の手数（山場の配分に使う）。上限はこの 2 倍
        self.plan: list[dict] = []            # 山場の予定 [{"name", "goal"}]（GM だけが見る。画面には今の幕の名前だけ）
        self.beat = 0                         # いまの山場
        self.beat_turn = 0                    # いまの山場に入った手
        self.waiting: dict | None = None      # あなたの番 {"kind", "prompt"}（runner が入れる）
        self.note = ""                        # 準備中の表示（仲間を作っている、など）
        self.started_at = 0.0
        self.banter = False
        self.gm = "ai"                        # 進行役: "ai"（あなたは主人公）か "user"（あなたが GM、仲間はプレイヤー）
                                              # か "free"（🍻 テーブルトーク: 筋書きなし・判定なし。舞台と人だけ決めて、おわりまで）
        self.full: list[dict] = []            # 📖 回想に残す全部の記録（log は直近 80 行だけ）
        # 場の人物: {名前: {"aim": 狙い（進行役だけが見る。群雄割拠の手綱）, "alias": [呼び名]}}
        self.npcs: dict[str, dict] = {}
        # 場所: {場所（[状態] の場所）: {"block": 英語の固定記述, "seed": 場所ごとの種, "n": 何枚描いたか}}
        self.settled = False                  # 導入が済んだか（主人公が方針を決めた）。済むまで事件・企みを起こさない
        self.policy = ""                      # 主人公が決めた方針
        self.stance = "join"                  # 🍻 あなたは "join"（場面にいる参加者）か "direct"（場面の外から舞台を動かす演出）
        # 物語の運営（🗺 冒険）: 事実はここに持ち、GM はタグで変わったことだけ申告する
        self.items: dict[str, dict] = {}      # {物: {"holder": 持ち主, "note": どんな物か}}
        self.item_log: list[dict] = []        # 持ち主が変わった記録 {"turn", "item", "from", "to"}
        self.threads: list[dict] = []         # 伏線 {"id", "text", "turn", "closed": bool, "result"}
        self.threats: dict[str, dict] = {}    # 迫る脅威 {名前: {"left": 残り段階, "max": 最初の段階}}
        self.npc_new: list[dict] = []         # 新しく出た名前つきの人物 {"turn", "beat", "name"}（予算の目安）
        self.dropped_goal = ""                # 直近に無視した目的の書き換え（ログ用）
        self.conflict_done = False            # 仲間どうしの狙いのぶつかり合いを、もう表に出したか
        self.final = ""                       # 物語の最終目標（筋書きの 1 段目で決める。幕はこれを段階に分けたもの）
        self.step = 0                         # いまの幕の道のり（起承転結のマイルストン）の何歩目か
        self.edges: dict[str, list[str]] = {} # 有利（その幕の勝負で 3 個振って高い 2 個）{名前: [何の備えか]}
        self.fakes: dict[str, list[str]] = {} # ガセの備え（本人には本物に見える。山場で判明し、ほかに本物が無ければ不利）
        self.contest: dict | None = None      # 勝負の最中 {"round", "rounds", "score": {名前: 点}, "log"}
        self.core = ""                        # 題材の芯の行為（大食いバトルなら「食べる勝負」）。山場はすべてこれで作る
        self.genre = ""                       # ジャンルの手ざわり（熱血スポーツ・ほのぼの など）
        self.avoid = ""                       # 持ち込まない要素（毒・陰謀・謎の光 など、題材に無いもの）
        self.ticked = ""                      # この手でコードが進めた脅威（GM の [脅威:] と二重に進めない）
        self.rel_log: list[dict] = []         # 関係が変わった記録 {"turn", "name", "from", "to"}
        self.costs: list[dict] = []           # 後を引く代償 {"who", "text", "until": この手まで残る}（MAX_COSTS まで）
        self.cost_log: list[dict] = []        # 代償の記録 {"turn", "who", "text", "until"}
        self.drift = 0                        # 主目的から離れた脇道が続いている手数（[脇道] で +1、[本筋] で 0）
        self.thread_note = ""                 # 前の手で受け付けなかった伏線（正体なし・枠切れ）→ 次の手で GM に伝える
        self.refused: list[str] = []          # この apply_ops で受け付けなかった伏線（ログ用）
        self.story: list[str] = []            # 🍻 ユーザーが決めたあらすじの段（この順に進める。GM は筋を足さない）
        self.story_step = 0                   # あらすじのいまの段（[進む] で 1 つ進む）
        # 🏠 舞台バイブル: 筋書きと一緒に決める舞台の範囲・住人の全員・ここにいる理由・生活の決まり。
        # 当事者の常識として主人公たちにも見せる（culprit = 真相の担い手は進行役だけ）
        self.bible: dict = {}
        # 🔎 謎解きの事件の設定書（開幕の前に作って固定する）。公開の部分は全員に、秘密の部分は進行役だけに見せる
        self.case: dict = {}

    def new(self, party: list[dict], theme: str = "", max_turns: int = 20, gm: str = "ai", stance: str = "join") -> None:
        rng = self.rng
        self.__init__(rng)
        self.gm = gm if gm in ("user", "free") else "ai"
        self.stance = "direct" if (self.gm == "free" and stance == "direct") else "join"
        self.theme = (theme or "").strip()[:300] or ("" if self.gm == "user" else rng.choice(THEMES))
        me = ({"id": "user", "name": "GM", "kind": "gm", "brief": "進行役（ユーザー）"} if self.gm == "user"
              else {"id": "user", "name": "演出", "kind": "director", "brief": "演出（場面の外から舞台を動かす）"}
              if self.stance == "direct"
              else {"id": "user", "name": "あなた", "kind": "user", "brief": "参加者" if self.gm == "free" else "主人公"})
        self.party = [me] + party
        self.max_turns = max(4, min(60, int(max_turns or 20)))
        self.phase = "setup"
        self.started_at = time.time()

    # ---------- 参照 ----------

    def ai(self) -> list[dict]:
        return [p for p in self.party if p["id"] != "user"]

    def name(self, pid: str) -> str:
        return next((p["name"] for p in self.party if p["id"] == pid), pid)

    def find(self, text: str) -> str:
        """名前（の一部）から仲間の id。あなたは「あなた・主人公・自分」。見つからなければ ""。"""
        t = (text or "").strip()
        if not t:
            return ""
        if any(w in t for w in ("あなた", "主人公", "自分", "ユーザー", "プレイヤー")) or t.upper() == "GM":
            return "user"
        sp = lambda s: re.sub(r"[\s・]", "", s or "")   # 「夜見 れな」と「夜見れな」を同じ人にする
        for p in self.ai():
            n, tt = sp(p["name"]), sp(t)
            if n and tt and (n in tt or tt in n):
                return p["id"]
        return ""

    # ---------- 記録 ----------

    def say(self, who: str, text: str) -> None:
        text = (text or "").strip()
        if text:
            name = "GM" if who == "gm" else "🎲" if who == "dice" else self.name(who)
            self.log.append({"who": who, "name": name, "text": text[:400]})
            self.log = self.log[-80:]
            self.full.append(self.log[-1])
            self.full = self.full[-3000:]

    def npc_key(self, name: str) -> str:
        """名前・呼び名（英字は大文字小文字を問わない）から、レジストリの名前。無ければ ""。"""
        n = (name or "").strip()
        if not n:
            return ""
        for k, v in self.npcs.items():
            if n == k or n.lower() in [a.lower() for a in v.get("alias") or []]:
                return k
        # 「司会のガルド」と「ガルド」のように呼び名が重なる人物は同じ人
        return next((k for k in self.npcs if min(len(k), len(n)) >= 2 and (k in n or n in k)), "")

    def _npc(self, name: str) -> tuple[str, dict]:
        """名前の人物の記録（無ければ作る）。重なる名前は短いほうにまとめる。"""
        k = self.npc_key(name)
        if not k:
            self.npcs[name] = {"aim": "", "look": "", "alias": [], "count": 0}
            if not self.find(name):            # 仲間の狙いは数えない
                self.npc_new.append({"turn": self.turn, "beat": self.beat, "name": name})
                self.npc_new = self.npc_new[-40:]
            while len(self.npcs) > 12:     # 古い人から忘れる（見た目の決まった人・舞台の住人は残す）
                cand = [x for x, v in self.npcs.items() if not v.get("bible")] or list(self.npcs)
                old = next((x for x in cand if not self.npcs[x].get("look")), cand[0])
                self.npcs.pop(old)
            return name, self.npcs[name]
        if name != k and len(name) < len(k) and not _ascii(name):
            self.npcs[name] = self.npcs.pop(k)
            k = name
        return k, self.npcs[k]

    def apply_npcs(self, upd: dict) -> None:
        """人物の狙いを覚える。"""
        for k, v in (upd or {}).items():
            _, e = self._npc(k)
            e["aim"] = v
            self.npcs[_] = self.npcs.pop(_)        # 新しく動いた人を後ろへ

    def apply_bible(self, b: dict) -> None:
        """🏠 舞台バイブルを持つ。住人は開幕の前から「いる」ので、未対面でも人物の表に入れる
        （あとから出る名前つきの人物 = npc_new が、存在の新しい発明だけになる）。"""
        self.bible = dict(b or {})
        party = {p["name"] for p in self.party}
        for x in self.bible.get("people") or []:
            if x["name"] in party:
                continue
            self.npcs[x["name"]] = {"aim": "、".join(v for v in (x.get("role"), x.get("aim")) if v)[:60],
                                    "look": "", "alias": [], "count": 0, "bible": True}

    def bible_line(self, secret: bool = False) -> str:
        """舞台の前提（当事者の常識。GM・仲間に毎回見せる）。secret = 真相の担い手も（進行役だけ）。"""
        b = self.bible
        if not b:
            return ""
        people = "、".join(x["name"] + (f"（{x['role']}）" if x.get("role") else "") for x in b.get("people") or [])
        s = ("舞台の前提（当事者ならだれでも知っている常識。主人公たちも知っている）:\n"
             + (f"- 範囲: {b['scope']}\n" if b.get("scope") else "")
             + f"- いることになっている人: {people}（いま姿が見えなくても、いることは前提）\n"
             + (f"- 一行がここにいる理由: {b['why']}\n" if b.get("why") else "")
             + ("- 生活の決まり: " + "／".join(b["rules"]) + "\n" if b.get("rules") else "")
             + "- この顔ぶれの外の名前つき人物を、物語の当事者（疑わしい人・鍵を握る人）として新しく出さない"
               "（名前の無い通りすがりの端役はよい）。\n")
        if secret and b.get("culprit"):
            who = "主人公自身（本人は気づいていない）" if b["culprit"] == "あなた" else b["culprit"]
            s += (f"- 真相の担い手（進行役だけが知る。語り・仲間の口から明かさない）: {who}。"
                  "手がかりはこの人の行動につながるように序盤から置き、詰める段階で別の人物を発明しない。\n")
        return s + self.case_line(secret)

    def case_line(self, secret: bool = False) -> str:
        """🔎 事件の設定書。公開の部分（前提・時刻・場所と物・全員の居場所）はだれでも知っている。
        secret = 各人の本当の行動・証言・手がかり・動機も（進行役だけ）。"""
        c = self.case
        if not c:
            return ""
        s = ("事件の設定書（ここに書いてあることだけが、この世界の事実）:\n"
             + (f"- 前提: {c['premise']}\n" if c.get("premise") else "")
             + (f"- 時刻: いまは {c['now']}" + (f"、期限は {c['deadline']}" if c.get("deadline") else "") + "\n" if c.get("now") else "")
             + "".join(f"- 場所「{p['name']}」にある物: {'、'.join(p['things'])}\n" for p in c.get("places") or [])
             + "".join(f"- {p['name']}（{p.get('role', '')}）: いまは{p.get('now', '')}\n" for p in c.get("people") or []))
        found = casemod.found_lines(c)
        if found:
            s += "見つけた手がかり（主人公たちはもう知っている）:\n" + "".join(f"- {x}\n" for x in found)
        heard = c.get("heard") or {}
        if heard:
            s += "もう聞いた証言:\n" + "".join(f"- {n}: 「{t}」\n" for n, t in heard.items())
        if secret:
            # 本当の行動・動機・まだ見つけていない手がかりは、進行役にも渡さない（漏れと作り足しを防ぐ）。
            # 証言と手がかりは、主人公が聞いた・調べたその手に、コードが 1 つずつ渡す
            s += ("設定書の使い方（進行役）: 事実は設定書と、この手でコードが渡す証言・手がかりだけ。"
                  "書いていない物・跡・人・出来事・記録・時刻を足さない。"
                  "人の居場所と作業は設定書どおり（同じ作業を別の人にさせない）。"
                  "主人公や仲間が設定書と違うこと（物の数・時刻・居場所など）を言ったら、乗らずに、語りの中でやんわり正す。\n")
        return s

    def aim_of(self, name: str) -> str:
        k = self.npc_key(name)
        return (self.npcs.get(k) or {}).get("aim", "") if k else ""

    def registry(self) -> dict:
        """📖 回想に残す: 人物（狙い・見た目・呼び名・登場回数）と場所（固定記述・種）。"""
        return {"npcs": self.npcs, "items": self.items, "item_log": self.item_log,
                "threads": self.threads, "threats": self.threats, "rel_log": self.rel_log, "cost_log": self.cost_log,
                "rels": {p["name"]: p.get("rel", "") for p in self.ai()},
                "core": {"core": self.core, "genre": self.genre, "avoid": self.avoid, "final": self.final},
                "story": self.story,
                "plan": self.plan, "bible": self.bible}

    def apply_state(self, upd: dict, raw: str | None = None) -> None:
        """状態を書き換える。raw（GM の生の返事）を渡すと、🗺 冒険の目的は 達成・失敗・放棄 の印
        （[進行]・[幕:]・[方針:]）が一緒に無いかぎり書き換えない（目的が展開に流されないように）。"""
        upd = dict(upd or {})
        if (raw is not None and self.gm == "ai" and self.settled and upd.get("目的")
                and upd["目的"] != self.state.get("目的") and self.state.get("目的")
                and not (PROGRESS_RE.search(raw) or REPLAN_RE.search(raw) or POLICY_RE.search(raw))):
            self.dropped_goal = upd.pop("目的")
        if self.items:
            upd.pop("持ち物", None)               # 持ち物は所持品の表から作る
        if "代償" in upd:                         # 代償は表で持つ（[状態: 代償=…] で書かれても表に入れる）
            v = upd.pop("代償")
            if v and v not in ("なし", "-", "無し") and raw is not None:
                self.add_costs([("", v, 2)])
        for k, v in upd.items():
            if k in self.state:
                self.state[k] = v

    # ---------- 物語の運営（持ち物・伏線・脅威） ----------

    def _holder(self, h: str) -> str:
        pid = self.find(h)
        if pid == "user":
            return "あなた"
        if pid:
            return self.name(pid)
        return self.npc_key(h) or h

    def apply_items(self, rows: list[tuple[str, str, str]]) -> list[dict]:
        """[持物:] → 所持品の表を更新。持ち主が変わったものだけ記録して返す。"""
        moved = []
        for name, holder, note in rows or []:
            holder = self._holder(holder)
            e = self.items.get(name)
            if not e:
                if len(self.items) >= MAX_ITEMS:
                    continue
                self.items[name] = {"holder": holder, "note": note}
                moved.append({"turn": self.turn, "item": name, "from": "", "to": holder})
            else:
                if note and not e.get("note"):
                    e["note"] = note
                if e["holder"] == holder:
                    continue
                moved.append({"turn": self.turn, "item": name, "from": e["holder"], "to": holder})
                e["holder"] = holder
        self.item_log = (self.item_log + moved)[-80:]
        if self.items:
            self.state["持ち物"] = "、".join(f"{k}（{v['holder']}）" for k, v in self.items.items())[:120]
        return moved

    def open_threads(self) -> list[dict]:
        return [t for t in self.threads if not t["closed"]]

    def mystery_budget(self) -> int:
        """導入が済んでから新しく開ける謎・仕掛けの数（20 手で 1 つ）。導入までに開いた伏線は数えない。"""
        return max(1, self.max_turns // 20)

    def mysteries_left(self) -> int:
        used = sum(1 for t in self.threads if t.get("late"))
        return self.mystery_budget() - used

    def apply_threads(self, opened: list, closed: list[tuple[int, str]]) -> tuple[list[dict], list[dict]]:
        """伏線を閉じてから開く。正体の無い伏線・開いているのが MAX_THREADS 本を超える伏線・
        導入のあとで謎の枠を使い切った伏線は受け付けない（理由は thread_note に残して、次の手で GM に伝える）。"""
        shut = []
        for i, result in closed or []:
            t = next((x for x in self.threads if x["id"] == i and not x["closed"]), None)
            if t:
                t["closed"], t["result"], t["closed_turn"] = True, result, self.turn
                shut.append(t)
        new, refused = [], []
        for x in opened or []:
            text, truth = (x, "") if isinstance(x, str) else x
            if any(text == t["text"] for t in self.open_threads()):
                continue
            late = self.settled and self.gm == "ai"
            why = ("正体が無い" if not truth else "開いている伏線が多すぎる" if len(self.open_threads()) >= MAX_THREADS
                   else "新しい謎の枠を使い切った" if late and self.mysteries_left() <= 0 else "")
            if why:
                refused.append(f"「{text}」（{why}）")
                continue
            t = {"id": len(self.threads) + 1, "text": text, "truth": truth, "turn": self.turn, "closed": False,
                 "result": "", "late": late}
            self.threads.append(t)
            new.append(t)
        if refused:                            # 次の手の pacing で GM に伝えたら消す（runner が消す）
            self.thread_note = ("前の手の伏線 " + "・".join(refused) + " は登録しなかった。その謎を物語の前提にしない"
                                "（出すなら正体を決めて、枠の中で）。")
        self.refused = refused
        return new, shut

    def add_costs(self, rows: list[tuple[str, str, int]]) -> list[dict]:
        """後を引く代償を足す（同じものは足さない）。MAX_COSTS を超えたら古いものから消える。"""
        new = []
        for who, text, n in rows or []:
            if any(text == c["text"] or text in c["text"] or c["text"] in text for c in self.costs):
                continue
            if who and not (self.find(who) or self.npc_key(who)):
                who = ""                       # [代償: 濡れ袖=…] のように「だれ」の欄に代償の名前を書いたとき
            who = self._holder(who) if who else ""
            c = {"who": who, "text": text, "until": self.turn + n}
            self.costs.append(c)
            new.append(c)
        self.costs = self.costs[-MAX_COSTS:]
        self.cost_log = (self.cost_log + [{"turn": self.turn, **c} for c in new])[-60:]
        self._cost_state()
        return new

    def expire_costs(self) -> list[dict]:
        """手番の初めに: 期限の過ぎた代償を消す。消えたものを返す（GM が 1 文で描く）。"""
        gone = [c for c in self.costs if c["until"] < self.turn]
        self.costs = [c for c in self.costs if c["until"] >= self.turn]
        self._cost_state()
        return gone

    def _cost_state(self) -> None:
        self.state["代償"] = "、".join(f"{c['text']}（{c['who'] + '・' if c['who'] else ''}あと {c['until'] - self.turn + 1} 手）"
                                     for c in self.costs)

    def apply_rels(self, upd: list[tuple[str, str]]) -> list[dict]:
        """[関係: 名前=新しい関係] → 一行の関係を書き換えて、記録する。"""
        out = []
        for name, rel in upd or []:
            pid = self.find(name)
            p = next((x for x in self.party if x["id"] == pid), None) if pid and pid != "user" else None
            if not p:
                continue
            r = rel_of(rel)
            if r["rel"] == p.get("rel"):
                continue
            out.append({"turn": self.turn, "name": p["name"], "from": p.get("rel", ""), "to": r["rel"]})
            p.update(r)
        self.rel_log = (self.rel_log + out)[-40:]
        return out

    def apply_threats(self, rows: list[tuple[str, int | None]]) -> None:
        """脅威を置く・進める・消す。いちど置いた脅威の残りは、減らす（進める）ほうにしか変えない。"""
        for name, left in rows or []:
            k = next((x for x in self.threats if x in name or name in x), name)
            if left is None:
                self.threats.pop(k, None)
            elif k == self.ticked:
                continue                       # この手はもうコードが進めた（GM がもう 1 段進めて二重にならないように）
            elif k in self.threats:
                self.threats[k]["left"] = min(self.threats[k]["left"], left)
            elif len(self.threats) < MAX_THREATS and left > 0:
                self.threats[k] = {"left": left, "max": left}

    def tick_threat(self) -> str:
        """失敗したとき: いちばん新しい脅威を 1 段進める。進んだ脅威の説明（無ければ ""）。"""
        live = [k for k, v in self.threats.items() if v["left"] > 0]
        if not live:
            return ""
        k = live[-1]
        self.threats[k]["left"] -= 1
        self.ticked = k
        left = self.threats[k]["left"]
        return (f"脅威「{k}」が 1 段進んだ（残り {left}。表はもう書き換えたので、この脅威の [脅威:] は書かない）"
                + ("。もう猶予はない: それが起きる。" if left <= 0 else "。"))

    def apply_ops(self, raw: str) -> list[str]:
        """GM の返事から 持ち物・伏線・脅威・対立 を読む。変わったことを 1 行ずつ返す（ログ用）。"""
        out = []
        for m in self.apply_items(parse_items(raw)):
            out.append(f"🎒 {m['item']}: {m['from'] or '（新規）'} → {m['to']}")
        new, shut = self.apply_threads(*parse_threads(raw))
        out += [f"🧵 伏線 {t['id']}. {t['text']}" for t in new]
        out += [f"🧵 回収 {t['id']}. {t['text']} → {t['result']}" for t in shut]
        before = {k: v["left"] for k, v in self.threats.items()}
        self.apply_threats(parse_threats(raw))
        self.ticked = ""
        out += [f"⏳ {k}: 残り {v['left']}/{v['max']}" for k, v in self.threats.items() if before.get(k) != v["left"]]
        if CONFLICT_RE.search(raw or "") and not self.conflict_done:
            self.conflict_done = True
            out.append("⚔ 仲間どうしの狙いがぶつかった")
        for body in EDGE_RE.findall(raw or ""):        # 有利: 勝負に効く備え
            for k, v in _kv(body):
                n = self._holder(k)
                # ガセ: 進行役が（ガセ）と書いたか、この手でその人の判定が失敗・大失敗だった（つかんだ情報・品が当てにならない）
                failed = any(r.get("turn") == self.turn and r.get("name") == n and not ok(r["result"]) for r in self.rolls)
                fake = bool(re.search(r"[（(]\s*ガセ\s*[)）]|ガセ", v)) or failed
                v = re.sub(r"\s*[（(]\s*ガセ\s*[)）]", "", v).strip()[:30]
                book = self.fakes if fake else self.edges
                have = self.edges.get(n, []) + self.fakes.get(n, [])
                if n and v and v not in have and len(have) < 2:   # 1 人 2 つまで（有利は 1 段だけ）
                    book.setdefault(n, []).append(v)
                    out.append(f"✨ 有利: {n} {v}" + ("（ガセ）" if fake else ""))
        steps = len(STEP_RE.findall(raw or ""))
        if steps and self.gm == "free":        # 🍻 あらすじを 1 段進める（1 手に 1 段まで）
            if self.story and self.story_step < len(self.story):
                self.story_step += 1
                out.append(f"📜 あらすじ {self.story_step}/{len(self.story)}")
            steps = 0
        if steps and not self.contest:
            msg = self.next_step(min(steps, 2))
            if msg:
                out.append(msg)
        for c in self.add_costs(parse_costs(raw)):
            out.append(f"🩹 代償: {c['who'] + ' ' if c['who'] else ''}{c['text']}（{c['until']} 手目まで）")
        for m in self.apply_rels([kv for body in REL_RE.findall(raw or "") for kv in _kv(body)]):
            out.append(f"🤝 {m['name']}: {m['from']} → {m['to']}")
        if self.refused:
            out.append("🧵 受け付けなかった伏線: " + "・".join(self.refused))
        if MAIN_RE.search(raw or ""):
            self.drift = 0
        elif SIDE_RE.search(raw or ""):
            self.drift += 1
            out.append(f"↪ 脇道 {self.drift} 手目")
        return out

    def ledger(self, secret: bool = False) -> str:
        """GM・仲間に毎回見せる運営の表（所持品・伏線・脅威）。secret = 伏線の正体も（進行役だけ）。"""
        out = []
        if self.items:
            out.append("所持品の表（持ち物の事実。これに合わない持ち方を語らない）:\n"
                       + "\n".join(f"- {k}: {v['holder']}" + (f"（{v['note']}）" if v.get("note") else "")
                                   for k, v in self.items.items()))
        names = list(dict.fromkeys(list(self.edges) + list(self.fakes)))
        if names:                              # ガセかどうかは進行役にだけ見せる（本人たちには本物に見える）
            out.append("山場に効く備え（有利。この幕の山場でサイコロを 3 個振って高い 2 個）:\n" + "\n".join(
                f"- {k}: " + "、".join(self.edges.get(k, []) + [x + ("（ガセ。進行役だけが知る）" if secret else "")
                                                                for x in self.fakes.get(k, [])]) for k in names))
        op = self.open_threads()
        if op:
            out.append("開いている伏線（番号つき）:\n" + "\n".join(
                f"- {t['id']}. {t['text']}" + (f"（正体・進行役だけが知る: {t['truth']}）" if secret and t.get("truth") else "")
                for t in op))
        if self.threats:
            out.append("迫る脅威:\n" + "\n".join(f"- {k}: 残り {v['left']} / {v['max']} 段" for k, v in self.threats.items()))
        return ("\n" + "\n".join(out)) if out else ""

    def budget_note(self) -> str:
        """人物の予算と、狙いの決まっていない人物（GM へのひと言）。"""
        notes = []
        n = sum(1 for x in self.npc_new if x["beat"] == self.beat and x["name"] in self.npcs)
        if n >= 1:
            notes.append(f"この幕ではもう {n} 人、新しい名前つきの人物を出した。次は、もう出ている人物の再登場で動かす。")
        if self.bible:
            outside = [x["name"] for x in self.npc_new if x["name"] in self.npcs][-3:]
            if outside:
                notes.append("舞台の顔ぶれの外の人物: " + "、".join(outside)
                             + "。端役にとどめ、疑わしい人・鍵を握る人にしない（当事者は顔ぶれの中から）。")
        party = {p["name"] for p in self.party}
        aimless = [k for k, v in self.npcs.items() if k not in party and not v.get("aim")]
        if aimless:
            notes.append("狙いの決まっていない人物: " + "、".join(aimless[:4]) + " → [人物: 名前=狙い] で決める。")
        names = party | set(self.npcs) | {"あなた"}
        loose = [f"{k}（{v['holder']}）" for k, v in self.items.items()
                 if v["holder"] not in names and not self.npc_key(v["holder"]) and "壊れ" not in v["holder"]]
        if loose:
            notes.append("人物の表に無い持ち主: " + "、".join(loose[:3]) + "。人なら、鍵の物を持たせる前に [人物: 名前=狙い] で登録する"
                         "（場所なら要らない）。")
        if self.thread_note:
            notes.append(self.thread_note)
        if self.drift >= 2:
            notes.append(f"脇道が {self.drift} 手続いている。この手で主目的（{self.state.get('目的') or '目的'}）"
                         "そのものにつなぐか、脇の話を畳む。")
        return "".join(notes)

    def add_roll(self, who: str, action: str, r: dict) -> None:
        self.rolls.append({"who": who, "name": self.name(who), "action": action[:80], "turn": self.turn, **r})
        self.rolls = self.rolls[-30:]

    # ---------- 山場の進み具合 ----------

    @property
    def hard_cap(self) -> int:
        return self.max_turns * 2

    def per_beat(self) -> float:
        return self.max_turns / max(1, len(self.plan))

    INTRO_MAX = 2                            # 方針が決まらなくても、この手数で導入を終える

    def settle(self, text: str) -> bool:
        """[方針: …] → 導入を終えて、物語を動かし始める。決まらなくても INTRO_MAX 手で終える。"""
        if self.settled:
            return False
        found = [x.strip() for x in POLICY_RE.findall(text or "") if x.strip()]
        if found:
            self.policy = found[-1][:80]
            if "目的" in self.state:
                self.state["目的"] = self.policy
        if found or self.turn >= self.INTRO_MAX:
            self.settled = True
            self.beat_turn = self.turn         # 導入の手数は、最初の幕の長さに数えない
            return True
        return False

    def intro(self) -> bool:
        """いま導入中か（🗺 冒険・🍻 参加しているテーブルトーク。あなたが GM・演出だけのときは無い）。
        🗺 冒険で「仲間」でない子がいるときは導入（相談の場面）を挟まず、道のりの 1 歩目から始める。"""
        if self.gm == "ai" and any(p.get("rel") and p["rel"] != "仲間" for p in self.ai()):
            return False
        if self.story:                         # 🍻 あらすじがある = 始まり方はユーザーが決めた（導入の相談は挟まない）
            return False
        return not self.settled and self.gm != "user" and self.stance != "direct"

    def replan(self, text: str) -> bool:
        """[幕: 新しい目標] → いまの幕の目標を、主人公の選んだ道に合わせて書き換える（筋書きより主人公の意志）。"""
        goals = [g.strip() for g in REPLAN_RE.findall(text or "") if g.strip()]
        if not goals or not self.plan:
            return False
        k = min(self.beat, len(self.plan) - 1)
        self.plan[k]["goal"] = goals[-1][:160]
        return True

    def advance(self) -> bool:
        """[進行]: 今の山場を片付けて次へ。最後の山場が片付いたら True（結末へ）。"""
        if not self.plan:
            return False
        self.beat += 1
        self.beat_turn = self.turn
        self.step, self.edges, self.fakes, self.contest = 0, {}, {}, None   # 道のり・備え・勝負は幕ごと
        return self.beat >= len(self.plan)

    def act_name(self) -> str:
        if not self.plan:
            return ""
        k = min(self.beat, len(self.plan) - 1)
        return f"第{k + 1}幕 {self.plan[k]['name']}"

    def pacing(self) -> str:
        """GM への配分の注意（予定の山場・今どこか・急ぐか）。導入中は導入の注意だけ。"""
        if self.intro():
            return P("intro") + P("gravity")
        return self._pacing() + (f"\n主人公が決めた方針: {self.policy}（物語はこれを軸に進める）" if self.policy else "")

    def _pacing(self) -> str:
        ops = "\n" + P("ops") + self.budget_note()
        if not self.plan:
            left = self.max_turns - self.turn
            end = "そろそろ結末へ向かう。" if left <= 2 else ""
            return P("gravity") + end + ops
        k = min(self.beat, len(self.plan) - 1)
        acts = "\n".join(f"{'→' if i == k else ('済' if i < k else '・')} 第{i + 1}幕 {b['name']}: {b['goal']}"
                         for i, b in enumerate(self.plan))
        near = self.turn >= self.hard_cap - 2
        return (P("gravity") + "\n時間軸（主人公たちには見せない）:\n" + (f"最終目標: {self.final}\n" if self.final else "")
                + acts + "\n" + self.road_line()
                + "\n" + self.contest_note()
                + "\n道のりの今の 1 歩を主人公が果たしたら、語りの最後に [進む] を書く（あいだは時間を飛ばしてよい。"
                  "主人公が一気に先へ行ったら [進む] を 2 つ書いてよい）。道のりに無い寄り道を長引かせない。"
                  "\n山場（🏁）の無い幕は、幕の目標を果たしたら [進行]。山場のある幕は、山場の決着をコードが数えて次の幕へ進める。道のりの最後の 1 歩で、山場の決まり（何を・どうすれば勝ち／乗り越え）をだれかの口で告げる。"
                  "\n予定は目安で、主人公の意志が上。主人公が予定と違う道を選んだら [幕: 新しい目標（60 文字）] で付いていく。"
                  "成功した行動は必ず実現させる。"
                + ("\nもうすぐ手数の上限: この手か次の手で結末へ向かう。" if near else "") + ops)

    # ---------- 道のり（マイルストン）と勝負 ----------

    def act(self) -> dict:
        return self.plan[min(self.beat, len(self.plan) - 1)] if self.plan else {}

    def road(self) -> list[str]:
        """いまの幕の道のり（最後が山場なら「🏁 競う／挑む: …」）。"""
        a = self.act()
        return list(a.get("steps") or []) + ([f"結🏁 {a.get('kind') or '競う'}: {a['contest']}"] if a.get("contest") else [])

    def road_line(self) -> str:
        r = self.road()
        if not r:
            return ""
        marks = [("✓" if i < self.step else "▶" if i == self.step else "・") + x for i, x in enumerate(r)]
        return "いまの幕の道のり: " + " → ".join(marks)

    def at_contest(self) -> bool:
        a = self.act()
        return bool(a.get("contest")) and self.step >= len(a.get("steps") or [])

    def next_step(self, n: int = 1) -> str:
        """[進む]: 道のりを n 歩進める。勝負の手前まで来たら勝負を始める。ログ用の一言を返す。"""
        r = self.road()
        if not r or n <= 0:
            return ""
        self.step = min(self.step + n, len(r) - 1 if self.act().get("contest") else len(r))
        if self.at_contest() and not self.contest:
            self.start_contest()
            return f"🏁 山場へ: {self.act()['contest']}"
        return f"🚩 道のり {min(self.step, len(r))}/{len(r)}"

    def contenders(self) -> list[str]:
        """山場に出る人。競う = 主人公と登場キャラ全員（点を競う）。挑む = 主人公と「仲間」の子（力を合わせる）。"""
        if self.act().get("kind") == "挑む":
            return ["あなた"] + [p["name"] for p in self.ai() if (p.get("rel") or "仲間") == "仲間"]
        return ["あなた"] + [p["name"] for p in self.ai()]

    def start_contest(self) -> None:
        names = self.contenders()
        kind = self.act().get("kind") or "競う"
        need = -(-CONTEST_ROUNDS * len(names) * 6 // 10)    # 挑む: 合計でこの点に届けば乗り越える（1 人 1 回 0.6 点ぶん）
        self.contest = {"round": 0, "rounds": CONTEST_ROUNDS, "score": {n: 0 for n in names}, "log": [],
                        "kind": kind, "need": need}

    def contest_round(self, rolls: list[dict]) -> str:
        """山場の 1 回戦ぶんの判定を数える。点: 大成功 2・成功 1・失敗 0・大失敗 -1。点の一行を返す。"""
        c = self.contest
        if not c:
            return ""
        c["round"] += 1
        for r in rolls:
            n = "あなた" if r["who"] == "user" else self.name(r["who"])
            c["score"][n] = c["score"].get(n, 0) + CONTEST_POINTS.get(r["result"], 0)
        c["log"].append({r["who"]: r["result"] for r in rolls})
        return self.standings()

    def standings(self) -> str:
        c = self.contest or {}
        score = c.get("score") or {}
        if c.get("kind") == "挑む":
            return (f"合計 {sum(score.values())} 点（乗り越えるのに {c.get('need')} 点）　"
                    + "　".join(f"{n} {v} 点" for n, v in score.items()))
        rank = sorted(score.items(), key=lambda x: -x[1])
        return "　".join(f"{n} {v} 点" for n, v in rank)

    def contest_done(self) -> bool:
        return bool(self.contest) and self.contest["round"] >= self.contest["rounds"]

    def contest_result(self) -> dict:
        """決着。競う: 最後の山場は 1 位タイまで、ほかは最下位でなければ通過。挑む: 合計が必要な点に届けば乗り越える。"""
        c = self.contest
        score = c["score"]
        final = not any(a.get("contest") for a in self.plan[self.beat + 1:])   # このあと山場の幕が無い = 最後の山場
        if c.get("kind") == "挑む":
            ok = sum(score.values()) >= c.get("need", 0)
        else:
            best, worst = max(score.values()), min(score.values())
            me = score.get("あなた", 0)
            ok = me >= best if final else (me > worst or best == worst)
        return {"standings": self.standings(), "passed": ok, "final": final, "kind": c.get("kind") or "競う"}

    def contest_note(self) -> str:
        if not self.contest:
            return ""
        c = self.contest
        how = ("ライバルと点を競っている" if c.get("kind") != "挑む"
               else "主人公たちが力を合わせて立ち向かっている（合計の点で乗り越えられるかが決まる）")
        fake = [f"{k}の「{'、'.join(v)}」" for k, v in self.fakes.items() if not self.edges.get(k)]
        reveal = ("ガセの備え: " + "・".join(fake) + "。山場の 1 回戦で、それが当てにならないと判明する場面を描く"
                  "（その人はサイコロが不利になっている）。" if fake and c["round"] <= 1 else "")
        return (reveal + f"いまは山場の最中（{how}。{c['round']}/{c['rounds']} 回戦が済んだ）。点: {self.standings()}。"
                "毎手、出る人全員がサイコロを振る（コードが振って数える）。語りは、出目の結果どおりに山場の流れ（だれが押した・だれが詰まった）を描く。"
                "山場と関係ない出来事を挟まない。")

    def conflict_note(self) -> str:
        """物語の半ばで、仲間どうしの狙いのぶつかり合いを 1 回は表に出させる（まだのうち）。"""
        if len(self.ai()) < 2 or self.conflict_done:
            return ""
        mid = (len(self.plan) // 2 == self.beat) if self.plan else (self.max_turns // 3 <= self.turn <= self.max_turns * 2 // 3)
        if not mid:
            return ""
        return ("いまは物語の半ば。まだなら、仲間どうしの狙いがぶつかって両方は取れない場面を作る"
                "（主人公がどちらかを選ぶことになる）。作ったら語りの最後に [対立] を書く。")

    # ---------- LLM へ渡す文脈 ----------

    def _user_role(self) -> str:
        if self.stance == "direct":
            return "演出・ユーザー（場面の外にいる。登場人物からは見えない）"
        return {"user": "進行役・ユーザー", "free": "参加者・ユーザー"}.get(self.gm, "主人公・ユーザー")

    def context(self, n: int = 14, secret: bool = False) -> str:
        party = "\n".join(f"- {p['name']}（{self._user_role() if p['id'] == 'user' else p.get('brief') or '仲間'}）"
                          + (f" 関係: {p['rel']}（{p.get('rel_note', '')}）" if p.get("rel") and p["id"] != "user" else "")
                          + (f" 装備: {p['gear']}" if p.get("gear") else "") for p in self.party)
        st = "\n".join(f"- {k}: {v or '（まだ無し）'}" for k, v in self.state.items())
        lg = "\n".join(f"{x['name']}: {x['text']}" for x in self.log[-n:]) or "（まだ無し）"
        aims = {k: v.get("aim", "") for k, v in self.npcs.items() if v.get("aim")}
        npcs = ("\n場の人物とそれぞれの狙い（進行役のメモ。主人公たちには見せない）:\n"
                + "\n".join(f"- {k}: {v}" for k, v in aims.items())) if secret and aims else ""
        return (f"{'舞台' if self.gm == 'free' else '題材'}: {self.theme}\n" + self.core_line() + self.bible_line(secret)
                + f"一行:\n{party}\nいまの状態:\n{st}{self.ledger(secret)}{npcs}\nここまでの流れ:\n{lg}")

    def core_line(self) -> str:
        """題材の芯（GM・仲間に毎回見せる）: 物語はこの行為を軸にし、題材に無い要素を持ち込まない。"""
        if not self.core:
            return ""
        return (f"題材の芯: {self.core}" + (f"（{self.genre}）" if self.genre else "")
                + "。出来事・山場・仲間の案は、すべてこの芯の行為をめぐるものにする"
                + (f"。持ち込まない: {self.avoid}" if self.avoid else "") + "\n")

    def roll_line(self, r: dict, meaning: bool = False) -> str:
        d = r["dice"]
        dice = (f"{'・'.join(map(str, d))}の低い 2 個（ガセの備えが判明して不利）" if r.get("bad")
                else f"{'・'.join(map(str, d))}の高い 2 個（有利）" if len(d) > 2 else f"{d[0]}+{d[1]}")
        s = f"{self.name(r['who'])}の「{r['action']}」: {dice}={r['total']}（{r['diff']}・{r['target']}以上）→ {r['result']}"
        return s + (f"（{BANDS[r['result']]}）" if meaning and r["result"] in BANDS else "")

    def summary(self) -> str:
        names = "、".join(p["name"] for p in self.ai())
        if self.gm == "free":
            return (f"テーブルトーク（筋書きなしのごっこ遊び）をした。舞台は「{self.theme}」。"
                    + (f"ユーザーは演出で、場面を動かして{names}を眺めた。" if self.stance == "direct" else f"一緒にいたのは{names}。")
                    + f"{self.turn} 回やり取りした。" + (f"最後の場面: {next((x['text'] for x in reversed(self.log) if x['who'] == 'gm'), '')[:120]}"))
        if self.gm == "user":
            last = next((x["text"] for x in reversed(self.log) if x["who"] == "user"), "")
            return (f"TRPG ごっこをした。ユーザーが GM で、プレイヤーは{names}。"
                    + (f"題材は「{self.theme}」。" if self.theme else "") + f"{self.turn} 場面遊んだ。"
                    + (f"最後の GM の語り: {last[:120]}" if last else ""))
        last = next((x["text"] for x in reversed(self.log) if x["who"] == "gm"), "")
        return (f"冒険ごっこ（AIRPG）をした。題材は「{self.theme}」。仲間は{names}。"
                f"{self.turn} 手で{'終幕まで行った' if self.phase == 'over' else '途中でやめた'}。"
                + (f"最後の場面: {last[:120]}" if last else ""))

    def view(self) -> dict:
        return {"phase": self.phase, "theme": self.theme, "title": self.title, "turn": self.turn, "act": self.act_name(),
                "acts": len(self.plan), "beat": self.beat,
                "max_turns": self.max_turns, "party": self.party,
                "state": {k: v for k, v in self.state.items() if k not in ("代償", "ルール") or self.gm == "ai"},
                "items": {k: v["holder"] for k, v in self.items.items()},
                "road": self.road_line().replace("いまの幕の道のり: ", ""),
                "final": self.final,
                "contest": (f"{self.contest['round']}/{self.contest['rounds']} 回戦　{self.standings()}" if self.contest else ""),
                "edges": {k: "、".join(self.edges.get(k, []) + self.fakes.get(k, []))      # 画面ではガセも本物に見える
                          for k in dict.fromkeys(list(self.edges) + list(self.fakes))},
                "threads": [f"{t['id']}. {t['text']}" for t in self.open_threads()],
                "threats": {k: [v["left"], v["max"]] for k, v in self.threats.items()},
                "log": self.log[-30:], "rolls": self.rolls[-6:], "waiting": self.waiting, "note": self.note,
                "gm": self.gm, "stance": self.stance, "pending": self.pending_actions[-6:],
                "intro": self.intro(), "policy": self.policy}
