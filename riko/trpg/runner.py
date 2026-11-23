"""TRPG の進行（AI が GM）。状態・サイコロ・タグの読み取りは airpg.py、ここは LLM を回す。

流れ（1 本のタスク）:
  準備: 仲間を決める（登録キャラから 1〜2 人）→ 筋書き（最終目標・幕・舞台・真相の担い手）を裏で作る
  開幕: GM が題名と最初の場面を語る → 仲間が自己紹介と提案
  1 手: あなたの行動 → 判定が要るか GM に聞く（裏の短い問い）→ サイコロはコードが振る
        → GM が結果を語る → 仲間が 1〜2 人反応する（[行動: …] は次の手に入る）
  終幕: GM が [終幕] を書くか、手数の上限 → 結末 → 仲間がひとこと

ほかのアプリから使うとき:
- on_line(who, name, text) を渡すと、語り・セリフが 1 つ出るたびに呼ばれる（声を出す・画面に出す口）
- llm_factory(system) を渡すと、GM・仲間の LLM の作り方を差し替えられる
- 筋書き（真相）はログの DEBUG にだけ出す（RIKO_DEBUG=1 のとき）。画面の state() には出さない
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable

from ..core import characters, config
from ..core.llm import LLMClient
from . import airpg
from . import case as casemod
from .gm_pack import gm_system

log = logging.getLogger("riko.trpg")

OnLine = Callable[[str, str, str], Awaitable[None]]


def judge_prompt(g: airpg.Adventure, acts: str) -> str:
    """判定が要るかを GM に聞く問い（裏の短い呼び出し）。"""
    return (f"{g.context()}\n\n{acts}\n\nこれらの行動に、サイコロの判定が要るかを決める。\n"
            "判定するのは、失敗や代償に意味がある行動だけ: 戦う・逃げる・忍び込む・登る・盗む・競う（勝負の本番）・"
            "抵抗する相手を言いくるめる・だます・特技を使う・運任せ。\n"
            "判定しない（そのまま通る）: セリフ・言い返す・断る・問いただす・抗議する・説明を求める・話を聞く・"
            "作戦を話す・準備する・集中する・待つ・見る・歩く・片づける・相談する。迷ったら [判定なし]。"
            "だれかへの問い・文句・説明の要求・強がり・宣言（「平気だ」「勝つぞ」）は、だれの判定にもしない（言われた側にも振らない）。\n"
            "挑戦は全員に: 主人公が実際に体を動かす行動が勝負（競争・取り合い・早さ比べ・試合の本番）なら、その場で同じ勝負をしている"
            f"{'・'.join(p['name'] for p in g.ai()) or '仲間'}にも、同じ勝負の判定をそれぞれ振る"
            "（主人公だけが判定される、にしない）。\n"
            "難しさ: 易（ふつうはできる）・普（五分五分）・難（無茶）。得意なことなら 1 段やさしく、苦手なら 1 段むずかしく。\n"
            "難しさは、その行動そのものが、いまの状況でどれだけ大変かだけで決める。物語の目的や予定に沿っているか、"
            "予想外の寄り道か、では決めない（寄り道や奇策を難しくして潰さない）。主人公の行動は、ほとんど 易 か 普。"
            "難 は、だれが見ても無茶なときだけ（素手で竜を倒す など）。迷ったら、やさしいほう。\n"
            f"書式: [判定: 行動する人の名前 | 行動 | 易・普・難 のどれか] を最大 {airpg.MAX_CHECKS} つ。"
            "要らなければ [判定なし]。ほかは何も書かない。")


MYSTERY_RE = re.compile(r"犯人|容疑者|真相|推理|謎解き|ミステリー|だれが|誰が|事件")
ACCUSE_RE = re.compile(r"[\[［【]\s*名指し\s*[:：]\s*([^\]］】]*)[\]］】]")
HONORIFIC_RE = re.compile(r"(さん|くん|ちゃん|様|さま|氏)$")
QUESTION_RE = re.compile(r"[？?]|誰|だれ|どこ|いつ|何|なに|どう|なぜ|どんな|教えて|聞く|聞いて|確認|確かめ")
EMOTION_TAGS = ("普通", "嬉しい", "照れ", "呆れ", "ツッコミ", "心配", "驚き", "悲しい", "怒り")
EMO_RE = re.compile(r"^\s*[\[［]\s*(" + "|".join(EMOTION_TAGS) + r")\s*[\]］]\s*")
COMPANION_NOTE = ("「（システム通知: …）」で始まる入力は、相手の発言ではなく状況の説明。指示に沿って話す。\n"
                  "返事の一番最初に、気持ちのタグを 1 つだけ付ける: " + " ".join(f"[{x}]" for x in EMOTION_TAGS)
                  + "（例: [驚き]え、ほんとに？）。タグは画面の表情に使われる。")


class Companion:
    """一行の仲間（登録キャラ）。"""

    def __init__(self, cid: str, llm_factory: Callable):
        c = characters.get(cid) or {}
        self.id, self.name = cid, c.get("name") or cid
        self.llm = llm_factory(lambda: "\n\n".join(
            x for x in [(characters.get(cid) or {}).get("system_prompt", ""), COMPANION_NOTE] if x))


class Runner:
    def __init__(self, on_line: OnLine | None = None, llm_factory: Callable | None = None,
                 rng: random.Random | None = None):
        self.on_line = on_line
        self.llm_factory = llm_factory or LLMClient
        self.g = airpg.Adventure(rng)
        self.task: asyncio.Task | None = None
        self.fut: asyncio.Future | None = None
        self.stash: list[str] = []             # 語りの途中に来たあなたの発言（次の手として使う）
        self.chars: dict[str, Companion] = {}
        self.last_act: dict[str, int] = {}     # 仲間が最後に [行動] を起こした手（口ばかりにならないように）
        self.rels_next: list[dict] = []
        self.error = ""
        self.mystery = False                   # 謎解きか（決着は主人公の名指し。当たり外れはコードが真相と照らす）
        self.misses = 0                        # 外れた名指しの数
        self.free_q = 0                        # 手数に数えなかった質問の数
        self.gm_llm = self.llm_factory(gm_system)
        self.gm_llm.prompt_extra.append(self._party_boundaries)

    def conf(self) -> dict:
        return config.load().get("trpg") or {}

    def busy(self) -> bool:
        return bool(self.task and not self.task.done())

    def state(self) -> dict:
        v = self.g.view()
        v.pop("road", None)                    # 幕の道のりは筋書き（真相に触れうる）なので画面に出さない
        c = self.g.case or {}
        v["clues"] = casemod.found_lines(c)
        v["heard"] = [f"{n}「{t}」" for n, t in (c.get("heard") or {}).items()]
        return {**v, "busy": self.busy() and not self.g.waiting, "error": self.error}

    # ---------- 操作 ----------

    async def op(self, op: str, text: str = "", members: list[str] | None = None, theme: str = "",
                 turns: int = 0, rels: list[dict] | None = None) -> dict:
        if op == "quit":
            if self.busy():
                self.task.cancel()
                try:
                    await self.task
                except BaseException:          # noqa: BLE001
                    pass
            self.g.phase, self.g.waiting = "idle", None
            return self.state()
        if op == "new":
            if self.busy():
                raise RuntimeError("冒険の途中。やめてから始め直して")
            members = [m for m in dict.fromkeys(members or []) if characters.get(m)]
            if not members:
                raise RuntimeError("仲間を 1 人以上選んで")
            self.stash, self.last_act, self.error = [], {}, ""
            self.mystery, self.misses, self.free_q = bool(MYSTERY_RE.search(theme or "")), 0, 0
            self.rels_next = [r for r in (rels or []) if isinstance(r, dict)]
            self.task = asyncio.create_task(self._guard(self._run(members, theme, turns)))
            return self.state()
        if op == "say":
            text = (text or "").strip()
            if not text:
                raise RuntimeError("空っぽ")
            if self.fut and not self.fut.done():
                self.fut.set_result(text[:500])
            elif self.busy():
                self.stash.append(text[:500])  # 語りの途中 → 次の手に回す
            else:
                raise RuntimeError("冒険は始まっていない")
            return self.state()
        raise RuntimeError(f"知らない操作: {op}")

    async def _guard(self, coro) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception as e:                 # noqa: BLE001
            log.exception("冒険の進行でエラー")
            self.error = f"{type(e).__name__}: {e}"[:300]
            self.g.say("gm", f"（進行でエラー: {type(e).__name__}。やめて始め直して）")
        finally:
            self.g.waiting = None
            if self.g.phase not in ("over", "idle"):
                self.g.phase = "over"
            self._save_log()

    def _save_log(self) -> None:
        """遊んだ記録を全部 RIKO_HOME/logs/ に残す（筋書き・設定書・真相を含む。ネタバレ注意。あとで追うため）。"""
        g = self.g
        if not g.full:
            return
        try:
            d = config.home() / "logs"
            d.mkdir(parents=True, exist_ok=True)
            f = d / f"trpg-{time.strftime('%Y%m%d-%H%M%S', time.localtime(g.started_at or time.time()))}.json"
            f.write_text(json.dumps({"theme": g.theme, "title": g.title, "turn": g.turn, "mystery": self.mystery,
                                     "misses": self.misses, "bible": g.bible, "case": g.case, "plan": g.plan,
                                     "final": g.final, "rolls": g.rolls, "log": g.full},
                                    ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as e:
            log.warning("記録を残せなかった: %s", e)

    def _party_boundaries(self) -> str:
        """一行の仲間の境界（キャラの boundaries）。GM はこれを越える展開・描写・判定の結果を作らない。"""
        rows = []
        for p in (self.g.ai() if self.g else []):
            b = (characters.get(p["id"]) or {}).get("boundaries") or []
            if b:
                rows.append(f"- {p['name']}: " + "／".join(b))
        if not rows:
            return ""
        return ("## 仲間の境界（本人が決めていること。GM はこれを越える展開・描写・判定の結果を作らない。"
                "越えそうな流れは、場面を切り替えるか、その仲間が自分で断る形にする）\n" + "\n".join(rows))

    # ---------- LLM・出力 ----------

    async def _emit(self, who: str, text: str) -> None:
        if self.on_line and text:
            try:
                await self.on_line(who, self.g.name(who) if who != "gm" else "GM", text)
            except Exception:                  # noqa: BLE001
                log.exception("on_line でエラー")

    async def _ask(self, llm, prompt: str, max_tokens: int = 400, timeout: float = 60) -> str:
        out = ""

        async def _go():
            nonlocal out
            async for d in llm.stream(prompt, max_tokens=max_tokens):
                out += d
        try:
            await asyncio.wait_for(_go(), timeout=timeout)
        except Exception as e:                 # noqa: BLE001
            log.warning("LLM の呼び出しでエラー: %s: %s", type(e).__name__, e)
            if not out:
                self.error = f"LLM: {type(e).__name__}: {e}"[:300]
        return out.strip()

    def _gm_text(self, raw: str) -> str:
        return airpg.clip(airpg.strip_tags(raw), int(self.conf().get("gm_max_chars", 300)))

    async def _gm_say(self, text: str) -> None:
        text = self._gm_text(text)
        if text:
            self.g.say("gm", text)
            await self._emit("gm", text)

    async def _gm(self, ask: str, max_tokens: int = 420, long: bool = False) -> str:
        """GM に語らせる（文脈つき＋山場の予定）。状態を読み取って、語りを出す。戻り値 = 生の返事。"""
        g = self.g
        pace = g.pacing()
        g.thread_note = ""                     # 受け付けなかった伏線は、この手の注意で伝えた
        prompt = (f"{g.context(18, secret=True)}\n\n{pace}\n\n{ask}\n"
                  + ("（語りは 2 段落まで・500 文字以内。" if long else "（語りは 1 段落・3〜4 文・200 文字以内を厳守。")
                  + "仲間のセリフは書かない。仲間の行動と様子だけ。"
                  "タグは語りの最後にまとめて書く）")
        raw = await self._ask(self.gm_llm, prompt, max_tokens + 120)
        said = airpg.clip(airpg.strip_tags(raw), 1200) if long else self._gm_text(raw)
        if said:
            g.say("gm", said)
        g.apply_state(airpg.parse_state(raw), raw)   # 目的は 達成・失敗・放棄 の印が無ければ書き換えない
        if g.dropped_goal:
            log.debug("目的の書き換えを無視（達成・失敗・放棄の印なし）: %s", g.dropped_goal)
            g.dropped_goal = ""
        tagged = {n for n, _, _ in airpg.parse_items(raw)}
        for line in g.apply_ops(raw):          # 持ち物の持ち主・伏線・脅威・対立
            log.debug(line)
        act = next((x["text"] for x in reversed(g.log) if x["who"] == "user"), "")
        told = [k for k in g.items if k not in tagged and (k in raw or k in act)]
        if told:                               # 表の物が語りに出たのにタグが無い → 持ち主が変わっていないか裏で確かめる
            await self._item_check(told, act, airpg.strip_tags(raw))
        if g.settle(raw):                      # 導入が終わった（主人公が方針を決めた）→ ここから物語が動く
            log.debug("導入おわり。方針: %s", g.policy or "（手数で区切った）")
        g.apply_npcs(airpg.parse_npcs(raw))    # 人物と狙いを覚えて、次の語りで動かす
        await self._emit("gm", said)
        return raw

    def _meet_note(self) -> str:
        """開幕の注文: 初対面の子とはこの場面で出会う。敵対の子は相手側として出てよい。"""
        g = self.g
        new = [p["name"] for p in g.ai() if p.get("rel") == "初対面"]
        foe = [p["name"] for p in g.ai() if p.get("rel") == "敵対"]
        out = ""
        if new:
            out += (f"{'・'.join(new)}とは初対面: 最初から横にいる前提にせず、この場面で出会う"
                    "（どういういきさつで顔を合わせたかを描く）。")
        if foe:
            out += f"{'・'.join(foe)}は主人公と目的がぶつかる相手: 同行させず、障害・交渉相手としてその場にいる形でもよい。"
        others = [p["name"] for p in g.ai() if p.get("rel") and p["rel"] not in ("仲間", "初対面", "敵対")]
        if others:
            out += f"{'・'.join(others)}とは一行の「関係」どおりの間柄で居合わせる（なぜ一緒にいるかを描く）。"
        return out

    async def _item_check(self, names: list[str], act: str, told: str) -> None:
        """所持品の表の物について、いまの手で持ち主・在りかが変わったかだけを短く聞く（GM がタグを書き忘れたときの保険）。"""
        g = self.g
        table = "\n".join(f"- {k}: {g.items[k]['holder']}" for k in names if k in g.items)
        raw = await self._ask(self.gm_llm, (
            f"所持品の表（この手の前）:\n{table}\n\n主人公の行動: {act[:200]}\n語り: {told[:500]}\n\n"
            "この手で、表の物の持ち主・在りかが変わったか（渡した・受け取った・奪った・落とした・壊れた）。"
            "変わった物だけ [持物: 名前=新しい持ち主か在りか] を書く。主人公は「あなた」。変わっていなければ [変化なし]。ほかは何も書かない。"),
            120, 20)
        for line in g.apply_ops(raw):
            log.debug("%s（確認）", line)

    def _case_facts(self, act: str) -> str:
        """この手で聞いた証言・調べた跡を、事件から取り出して GM に渡す（riko/trpg/case.py の facts）。"""
        return casemod.facts(self.g.case, act)

    def _free_question(self, act: str) -> bool:
        """手数に数えない質問か: 確認・相談の質問で、物を調べず、顔ぶれに聞き込まず、名指しでもないもの
        （例:「名札ってなに？」「どうやって調べる？」「ジン、どう思う？」）。続けて 3 つまで。"""
        if self.free_q >= 3 and self.g.turn > 0:
            self.free_q = 0                    # 質問ばかりが続いたら、この手は数える
            return False
        if not QUESTION_RE.search(act) or casemod.EXAMINE_RE.search(act):
            return False
        people = [casemod.short(p["name"]) for p in ((self.g.case or {}).get("people")
                                                     or (self.g.bible or {}).get("people") or [])]
        return not any(n and n in act for n in people)

    def _plan_client(self):
        """筋書きと設定書を作る 2 回だけ、考える処理を入れる（矛盾の少ない設定にするため）。"""
        if self.llm_factory is not LLMClient or not self.conf().get("plan_reasoning", True):
            return self.gm_llm
        c = dict(config.load()["llm"])
        eb = dict(c.get("extra_body") or {})
        if "reasoning" not in eb:
            return self.gm_llm
        eb["reasoning"] = {"enabled": True}
        c.update(extra_body=eb, timeout_s=240)
        return LLMClient(gm_system, conf=c)

    async def _reveal(self) -> None:
        """🔎 名指しが当たらないまま終わった → 真相を明かす（本当の行動と動機は、ここで初めて GM に渡す）。"""
        c, b = self.g.case, self.g.bible or {}
        culprit = b.get("culprit") or ""
        await self._gm(f"時間切れ。主人公は犯人を当てられなかった。真相を明かして物語を締めくくる。\n真相の担い手: {culprit}\n"
                       + casemod.truth_lines(c)
                       + "だれが・なぜ・どの跡や証言の食い違いが決め手だったかを、ここまでに出た手がかりと結んで語り、笑える後日談で終える。"
                         "最後に [終幕] を書く。", 900, long=True)

    async def _accusation(self, act: str) -> str:
        """謎解きで、主人公の発言が顔ぶれのだれかを犯人だと名指ししているか（裏の短い問い）。名指しした人の名前か ""。"""
        people = [x["name"] for x in ((self.g.bible or {}).get("people") or [])]
        short = {n: HONORIFIC_RE.sub("", n) for n in people}
        if not any(s and s in act for s in short.values()):
            return ""
        raw = await self._ask(self.gm_llm, (
            f"顔ぶれ: {'、'.join(people)}\n主人公の発言: {act[:300]}\n\n"
            "この発言は、顔ぶれのだれかを「やった人（犯人）」だと名指ししているか。"
            "話を聞く・問いかける・疑っているだけ・確かめたいだけは、名指しではない。"
            "名指しなら [名指し: 名前] だけ、違えば [なし] だけを書く。"), 40, 20)
        m = ACCUSE_RE.search(raw)
        name = HONORIFIC_RE.sub("", m.group(1).strip()) if m else ""
        return next((n for n, s in short.items() if name and (s in name or name in s)), "")

    async def _companion(self, pid: str, ask: str) -> None:
        """仲間が話す（その子の LLM）。[行動: …] は次の手で GM が扱う。"""
        g, c = self.g, self.chars.get(pid)
        if not c:
            return
        me = next((p for p in g.party if p["id"] == pid), {})
        rel = (f"主人公との関係: {me['rel']}（{me.get('rel_note', '')}）"
               "話しかけ方・距離感・自己紹介・頼みごとへの返事は、この関係に従う。物語の中で関係が変わるまで、急に馴れ馴れしくしない。\n"
               if me.get("rel") else "")
        cool = bool(me.get("rel")) and me.get("rel") != "仲間"
        if cool:                               # 敵対・ライバル・初対面など: 協力は取引。無償の世話焼きはしない
            rel += ("協力を申し出るなら取引として（対価・条件を必ず添える）。無償の世話焼き・看病・代わりの交渉は申し出ない。"
                    "張り合いは口調だけでなく、自分の得のための行動で示す（先に進める・出し抜く・邪魔する・取引を持ちかける）。\n")
        said = [x["text"] for x in g.log if x["who"] == pid][-3:]
        mine = " ／ ".join(said)
        idle = g.turn - self.last_act.get(pid, 0) >= 3 and not g.intro()
        prompt = (f"（システム通知: 冒険ごっこの最中。あなたは主人公（ユーザー）と同じ一行にいる{c.name}。\n{g.context(10)}\n{rel}"
                  + (f"あなたのひそかな狙い（自分だけが知っている。言いふらさず、行動ににじませる）: {g.aim_of(c.name)}\n"
                     if g.aim_of(c.name) else "")
                  + "）"
                  + "話す前に心の中で読む（書かない）: ①いまの空気と、何が懸かっているか ②それが自分にとってどれくらい大事か"
                    "（自分の性格・立場・秘めた望み・相手との関係から） ③いま一番強い気持ち（不安・意地・嬉しさ・後ろめたさ・引っかかり など）。"
                    "重い場面ではふざけない（ふざける性格なら、ふざけ方に動揺や本音がにじむ）。軽い場面は軽く。"
                    "気持ちは説明せず、言葉選び・言いよどみ・はぐらかし・急な真顔ににじませる。\n"
                  f"{c.name}として、{ask} 1〜2 文、70 文字以内。自分の名前を前置きに書かない。地の文やト書きは書かない。"
                  "具体的に: 持ち物・得意なこと・いまの状況を使った案を出すか、気持ちを素直に言う（性格の長所も欠点も出す）。"
                  "主人公の案に、いつも賛成しなくてよい。"
                  "あなたは当事者。いま自分が置かれた状況と、もう決まった結果は事実として受け止め、その中で反応する"
                  "（起きたことをなかったことにしない・都合よく解釈しない。外から論評・実況・ツッコミだけで済ませない）。"
                  + (("いまは謎解き。犯人の名前・推理の結論は言わない（当てるのは主人公）。主人公より先に調べ終えたことにしない。"
                      "言うのは、語りに出た事実への気づきや疑問、気持ちを 1 つだけ。語りに出ていない事実（記録・音・時刻など）を作らない。"
                      "その場所にふつう無い仕組み（開閉の記録・防犯カメラ・センサーなど）を当てにしない。"
                      "主人公に聞かれたら、まずその問いに素直に答える。")
                     if self.mystery else
                     ("あなたにも自分の望み・損得・意地がある。流れを待たず、自分から物語を動かしてよい"
                      "（提案・抜け駆け・交渉・反対・NPC と手を組む・こっそり何かする）。"
                      "動くときは、何をしたいのかがセリフから分かるように言う（隠したい本音があっても、表向きの目的は口にする）。"))
                  + ("自分の狙いのためなら、主人公に断らず [行動: やること] で動いてよい（主人公の見ている前で）。"
                     if cool else
                     "ただし主人公を置いてけぼりにしない: 勝手に行動するより、まず主人公に提案・相談する。"
                     "[行動: やること] を書くのは、主人公が同意したことか、その場でとっさにすること（かばう・叫ぶ・つかむ）だけ。")
                  + "答えを先回りしない: 案を出すなら 1 つまで、その案の危うさや自分の都合も隠さず添える（決めるのは主人公）。"
                    "持ち物は所持品の表どおり（自分が持っていない物を持っているように言わない）。"
                    "勝負の決まりは「いまの状態」のルールどおり。決まりを勝手に作って、もう決まったように言わない"
                    "（変えたいなら「〜にしない？」と持ちかける）。"
                  + ("いまは導入: 状況を確かめ、自己紹介し、どうするか主人公と相談する場面。先走って事件を起こさない。"
                     if g.intro() else "")
                  + ("しばらく口ばかりで動いていない: 今回は感想ではなく、自分の狙いに沿った行動を 1 つ起こし、"
                     "[行動: やること] を書く（セリフはひと言でよい）。" if idle else "")
                  # 繰り返しの禁止は最後に置く（いちばん効く）
                  + (f"\n【繰り返さない】あなたが最近言ったこと: {mine}\nここに出た申し出・心配・話題（例: 同じ怪我や小道具・"
                     "同じ交渉の申し出）は、状況が変わっていないかぎり二度と口にしない。書き出し・口ぐせの言い回しも変える。"
                     "断られた提案は形を変えても出さない。" if mine else ""))
        raw = await self._ask(c.llm, prompt, 200, 40)
        for act in airpg.ACTION_RE.findall(raw)[:1]:
            if act.strip():
                g.pending_actions.append({"who": pid, "name": c.name, "text": act.strip()[:80]})
                self.last_act[pid] = g.turn
        m = EMO_RE.match(raw)
        emo = m.group(1) if m else ""
        line = airpg.strip_tags(raw[m.end():] if m else raw).strip()[:120]
        if line:
            g.say(pid, line)
            if emo:
                g.log[-1]["emo"] = emo         # 画面の表情に使う（語りの文には残さない）
            await self._emit(pid, line)

    async def _input(self, kind: str, prompt: str) -> str:
        if self.stash:
            return self.stash.pop(0)
        self.fut = asyncio.get_running_loop().create_future()
        self.g.waiting = {"kind": kind, "prompt": prompt}
        try:
            return await self.fut
        finally:
            self.g.waiting = None

    # ---------- 準備 ----------

    async def _intro_talk(self) -> None:
        """導入: 仲間がひとりずつ自己紹介と状況への第一印象 → どうするかを主人公に 1 つ提案して、意見を聞く。"""
        g = self.g
        if not g.intro():
            return
        ai = g.ai()
        for p in ai:
            await self._companion(p["id"], "まず自己紹介する（名前・何ができるか・ここにいるいきさつを、性格どおりに）。"
                                  "それから、いまの状況で気づいたこと・気になることを 1 つ言う。")
        if ai:
            p = ai[-1]
            await self._companion(p["id"], "これからどうするか、主人公に 1 つ提案して、主人公の考えを聞く"
                                  "（勝手に決めない。主人公に問いかけて終える）。")

    async def _setup(self, members: list[str], theme: str, turns: int) -> None:
        g = self.g
        n_slots = max(1, min(2, int(self.conf().get("party", 2))))
        self.chars, party = {}, []
        for cid in members[:n_slots]:
            c = characters.get(cid) or {}
            self.chars[cid] = Companion(cid, self.llm_factory)
            brief = c.get("tagline") or ""
            party.append({"id": cid, "name": c.get("name") or cid, "kind": "cast",
                          "brief": brief + (f"。冒険では: {c['rpg']}" if c.get("rpg") else "")})
        rel_cast = {r.get("id"): str(r.get("rel") or "") for r in self.rels_next if r.get("id")}
        for p in party:
            p.update(airpg.rel_of(rel_cast.get(p["id"], "")))
        g.new(party, theme, turns or int(self.conf().get("turns", 12)), gm="ai")
        g.note = "筋書きを考えている…"
        await self._make_plan()
        if self.mystery and g.bible and g.bible.get("culprit"):
            g.note = "事件の設定を固めている…"
            await self._make_case()
        g.note = ""

    async def _make_case(self) -> None:
        """🔎 謎解きの事件を、真実 → 人物の行動 → 行動の結果（跡・目撃）の順に組み立てて固定する（riko/trpg/case.py）。
        プレイヤーは、結果と証言の食い違いから真実を割り出す。GM には調べた結果と聞いた証言だけを、その手に渡す。"""
        g = self.g
        b = g.bible
        names = [x["name"] for x in b.get("people") or []]
        people = "、".join(x["name"] + (f"（{x['role']}）" if x.get("role") else "") for x in b.get("people") or [])
        party = "、".join(p["name"] for p in g.ai())
        culprit = b["culprit"]
        stage1 = (
            f"題材「{g.theme}」の謎解きの「真実」と「全員の行動」を決める。真相の担い手は {culprit}（変えない）。"
            f"顔ぶれ: {people}。主人公と仲間（{party}）は調べる側で、容疑者にしない。"
            + (f"舞台の範囲: {b['scope']}。" if b.get("scope") else "") + "\n"
            "決まりごと:\n"
            "- 題材の前提（物の数・場所・時刻・目的）と、一つも食い違わない。現実のその場所にふつうにある物・仕組みだけ。\n"
            "- 場所は 2〜4 か所。それぞれ、ふつうに置いてある物を 3〜5 個（物の名前だけ。中身・状態・跡は書かない）。\n"
            "- truth: だれが・何を・いつ・なぜ、を 1 文で。\n"
            "- 全員について、事件の前後の行動を時刻つきで 2〜4 個（どこで・何をしたか）。同じ時刻に同じ場所にいた人がいれば、"
            "お互いに見えたはず、と分かるように書く。いま（now）どこで何をしているかも書く（同じ作業を 2 人にさせない）。\n"
            f"- {culprit} の行動の 1 つは事件そのもの（食べた・盗んだ など）で、hide を true にする。"
            "ほかの行動・ほかの人の行動はすべて hide を false。\n"
            f"- {culprit} が、いちばん疑われやすい人（事件の場所にずっといた人・一人だけ居合わせた人）にならないようにする。"
            f"事件の時間帯の前後に、{culprit} 以外にも 2 人以上が事件の場所に来ている（それぞれ自分の用事で）。\n"
            f"- 犯行（hide の行動）は人目を避けて、ひとりのときにやる: その時刻の前後 10 分は、その場所に {culprit} 以外だれもいない"
            "（ほかの人が来るのは、それより前か後）。\n"
            'JSON だけを書く: {"truth": "真実（60 文字）", "motive": "なぜ（30 文字）", '
            '"premise": "主人公たちも知っている前提（60 文字）", "now": "19:00", "deadline": "19:45", '
            '"places": [{"name": "場所", "things": ["物", ...]}, ...], '
            '"people": [{"name": "名前", "role": "立場", "now": "いまどこで何をしているか（30 文字）", '
            '"actions": [{"time": "18:20", "place": "場所", "do": "したこと（30 文字）", "hide": false}, ...]}, ...]}')
        planner = self._plan_client()
        big = planner is not self.gm_llm
        for k in range(3):                     # つながりが合わなければ作り直す（最後は考える処理なし）
            cl = planner if k < 2 else self.gm_llm
            raw1 = await self._ask(cl, stage1, 8000 if (big and k < 2) else 1600, 240 if (big and k < 2) else 120)
            c1 = casemod.parse_stage1(raw1, names, culprit)
            if not c1:
                log.warning("事件の 1 段目（真実と行動）の形が合わない → 作り直す")
                continue
            raw2 = await self._ask(self.gm_llm, casemod.build_stage2_prompt(c1, g.theme), 1600, 120)  # 2 段目はコードが確かめるので考える処理なし

            c2 = casemod.parse_stage2(raw2, c1)
            if c2:
                g.case = c2
                g.bible["rules"] = []          # 謎解きは事件の組み立てが正。筋書きの「生活の決まり」は使わない（不自然な決まりで手数を食うため）
                log.debug("事件: %s", json.dumps(c2, ensure_ascii=False))
                return
            log.warning("事件の 2 段目（結果と証言）のつながりが合わない → 作り直す")
        log.warning("事件を組み立てられなかった（筋書きだけで進める）")

    async def _make_plan(self) -> None:
        """筋書き 1 段目: 最終目標 → 幕構成（各幕で果たすこと・その幕の山場）。幕の中の起承転結は、幕に入るときに _expand_act で展開する。"""
        g = self.g
        scope, _ = airpg.plan_scope(g.max_turns)   # 長さで、どこからどこまで遊ぶかを決める
        if self.mystery:                       # 謎解きは長さによらず、調べる過程から遊ぶ（決着は名指しで、コードが判定する）
            scope = ("謎解き。幕は 1 つ: 状況確認 → 聞き込みと現場検証 → 主人公による名指し。"
                     "山場（contest）は空にする（決着は主人公が犯人を名指ししたときに、コードが当たり外れを決める）。")
        party ="、".join(f"{p['name']}（{p.get('brief') or '仲間'}・{p.get('rel') or '仲間'}）" for p in g.ai())
        here = {p["name"] for p in g.ai()}
        taken = [c["name"] for c in characters.all_chars().values() if c["name"] not in here]
        prompt = (
            f"題材「{g.theme}」で、主人公（ユーザー）が遊ぶ物語の幕構成を作る。登場キャラ: {party}。\n"
            "手順: ①この物語の最終目標を 1 つ決める。②最終目標に届くまでを、段階を踏む幕に分ける"
            "（各幕は最終目標への 1 段。前の幕で得たもの・育ったものが次の幕で効くようにつなぐ）。"
            "各幕の goal は「〜を探る」「〜に挑む」のような向かう先だけを書き、何が手に入るか・うまくいくかは決めない"
            "（例: 「魔王の弱点を探る」なら、勇者の剣が見つかっても、弱点の魔法を覚えても、役に立たないガセ情報をつかんでもよい。遊んでみて決まる）。"
            "例: 勇者もの「魔王を倒す」なら スキルの発現と成長 → 本格的な戦いの経験 → 魔王の弱点探し → 最終決戦。"
            "大会ものなら 予選 → 本戦 → 決勝。探偵ものなら 聞き込み → 証拠集め → 犯人との対決。\n"
            f"遊ぶ範囲: {scope}\n"
            "- 題材の芯も決める: この題材で遊ぶ人が楽しみにしている中心の行為（競技・探索と戦い・推理・距離を縮めること など）と、"
            "ジャンルの手ざわり（熱血・ほのぼの・ホラー・ミステリー など）。\n"
            "- 各幕の終わりに山場（その幕の決着）があるなら contest に書き、kind を決める: 競う（ライバルや登場キャラと点を競う）か、"
            "挑む（主人公と仲間で手ごわい相手・難所に立ち向かう）。山場の無い幕（導入・その後）は contest を空にする。\n"
            "- 題材に無い要素（毒・陰謀・謎の儀式・魔法の光・古代の秘密 など、題材がそういう話でないもの）・伏線・どんでん返しを持ち込まない。\n"
            "- 舞台も先に決める（stage）: 物語が動く場所の範囲、そこにいることになっている人の全員（仲間と主人公以外。"
            "題材の当事者になる人を 2〜5 人。名前・立場・欲や事情で「〜したい」の狙い）、主人公たちがここにいる理由と関係、"
            "あとで手がかりになりうる生活の決まり（共有・当番・鍵 など 1〜3 個）。この顔ぶれの外の人は物語の当事者にならない。\n"
            "- 生活の決まりと手がかりは、現実のその場所にふつうにあるものだけにする（記録装置・開閉の記録・鳴る仕掛け・センサーなど、"
            "ふつうは無い都合のいい仕組みを作らない）。手がかりは、目で見て・聞いて分かる物・跡・人の証言にする。\n"
            "- 顔ぶれの役・狙いは、全員を同じくらいの詳しさ・同じ書き方で書く（真相の担い手だけ怪しく・詳しくしない）。\n"
            + (f"- 顔ぶれの名前に、次の名前は使わない（別のキャラの名前）: {'、'.join(taken)}\n" if taken else "")
            + "- 謎解きなら、手がかりはすべて真相の担い手につながるように置く（ほかの人を疑わせる手がかりは 1 つまで）。\n"
            "- 題材が謎解き（だれがやったか・何が起きたか）なら、真相の担い手を people の中から 1 人決めて culprit に書く"
            + ("（題材に主人公自身が犯人もありうると書いてあるので、culprit を「主人公」にしてもよい。そのときは主人公の記憶や行動のあいまいさを"
               "舞台の決まりや理由に含める）" if airpg.SELF_CULPRIT_RE.search(g.theme or "") else "（主人公と仲間は選ばない）")
            + "。謎解きでなければ culprit は空。凝ったトリックは作らない（だれが・なぜ だけ決める）。\n"
            'JSON だけを書く: {"final": "最終目標（30 文字）", "core": "題材の芯の行為（20 文字）", '
            '"genre": "ジャンルの手ざわり（15 文字）", "avoid": "持ち込まない要素（30 文字）", '
            '"acts": [{"name": "幕の名前（10 文字）", "goal": "この幕で果たすこと＝最終目標への 1 段（40 文字）", '
            '"contest": "幕の終わりの山場（25 文字。無ければ空）", "kind": "競う か 挑む"}, ...], '
            '"stage": {"scope": "舞台の範囲（30 文字）", "why": "主人公たちがここにいる理由と関係（50 文字）", '
            '"people": [{"name": "名前", "role": "立場（20 文字）", "aim": "狙い（30 文字）"}, ...], '
            '"rules": ["生活の決まり（25 文字）", ...]}, "culprit": "真相の担い手の名前（謎解きでなければ空）"}')
        planner = self.gm_llm                  # 筋書きは考える処理なし（準備を短く。事件の 1 段目だけ考える）
        big = planner is not self.gm_llm       # 考える処理を入れたときは、考える分の長さと時間も取る
        raw = await self._ask(planner, prompt, 6000 if big else 1100, 240 if big else 90)
        if not airpg.parse_plan(raw):          # 読めなかった（空・途中で切れた・JSON が壊れた）→ 1 回だけ作り直す
            log.warning("筋書きの JSON が読めなかった（%d 字）→ 作り直す", len(raw))
            raw = await self._ask(self.gm_llm, prompt, 1100, 90)
        g.plan = airpg.parse_plan(raw)
        bible = airpg.parse_bible(raw, g.theme)
        if bible:                              # 顔ぶれから仲間と主人公を外す（LLM が入れてしまうことがある）
            party = {p["name"] for p in g.party} | {"あなた", "主人公"}
            bible["people"] = [x for x in bible["people"] if x["name"] not in party]
            if bible.get("culprit") in party - {"あなた"}:
                bible["culprit"] = ""
            if not bible["people"]:
                bible = {}
        g.apply_bible(bible)
        if self.mystery:
            for a in g.plan:                   # 謎解きはサイコロの勝負で決着させない
                a["contest"], a["kind"] = "", ""
            people = [x["name"] for x in (g.bible.get("people") or [])] if g.bible else []
            if g.bible and people and g.bible.get("culprit") not in people + ["あなた"]:
                g.bible["culprit"] = g.rng.choice(people)   # 真相の担い手が決まらなかった → コードが顔ぶれから選ぶ
                log.debug("真相の担い手をコードが選んだ")
        if g.bible:                            # ネタバレ（真相の担い手）を含むので DEBUG だけ
            log.debug("舞台: %s ／ 顔ぶれ: %s ／ 真相の担い手: %s", g.bible.get("scope") or "",
                      "、".join(x["name"] for x in g.bible["people"]), g.bible.get("culprit") or "なし")
        g.core, g.genre, g.avoid = airpg.parse_core(raw)
        g.final = airpg.parse_final(raw)
        if g.plan:
            log.debug("最終目標: %s ／ 幕構成: %s", g.final, " → ".join(f"{b['name']}（{b['goal']}）" for b in g.plan))
            await self._expand_act()
        else:
            log.warning("筋書きを作れなかった（手数の目安で終える）")

    async def _expand_act(self) -> None:
        """筋書き 2 段目: いまの幕に入るときに、その幕の起承転結のマイルストーンを、ここまでの展開を踏まえて決める。
        山場のある幕は 起・承・転 の 3 歩（結 = 山場）、山場の無い幕は 起・承・転・結 の 4 歩。"""
        g = self.g
        if not g.plan:
            return
        k = min(g.beat, len(g.plan) - 1)
        a = g.plan[k]
        n = 3 if a.get("contest") else 4
        done = "、".join(f"{b['name']}（{b['goal']}）" for b in g.plan[:k]) or "まだ無し（これが最初の幕）"
        raw = await self._ask(self.gm_llm, (
            f"{g.context(12)}\n\n最終目標: {g.final or g.state.get('目的') or g.theme}\n"
            f"済んだ幕: {done}\nいまの幕: 第{k + 1}幕「{a['name']}」— この幕で果たすこと: {a['goal']}"
            + (f"。幕の終わりの山場（結）: {a['contest']}（{a.get('kind')}）" if a.get("contest") else "") + "\n\n"
            f"この幕の道のり（マイルストン）を起承転結で {n} 歩、主人公がやることとして具体的に決める。"
            "ここまでの流れ（主人公が選んだこと・手に入れたもの・登場キャラとの関係）を踏まえる。"
            "道のりは主人公がやること（探す・聞く・挑む・取り合う）で書き、何が手に入るか・うまくいくかは決めない（遊んでみて決まる）。\n"
            "起 = この幕の状況に入る・目標を知る。承 = 山場の手ごわさ・くせを知り、手がかりや準備を探す。"
            "転 = ライバルや邪魔者と取り合いになる・思わぬ壁にぶつかる（どちらか一方しか手に入らない など）。"
            + ("結 = 幕の山場（上に書いたもの。道のりには含めない）。" if a.get("contest") else "結 = この幕の決着（何を果たして次へ進むか）。")
            + "手がかりや準備を手に入れると、山場が有利になる流れにする。題材に無い要素・伏線は持ち込まない。\n"
            f'JSON だけを書く: {{"steps": ["起: …（25 文字）", "承: …", "転: …"{", " + chr(34) + "結: …" + chr(34) if n == 4 else ""}]}}'),
            400, 40)
        steps = airpg.parse_steps(raw)
        if steps:
            a["steps"] = steps[:n]
            g.step = 0
            log.debug("第%d幕「%s」の道のり: %s", k + 1, a["name"], " → ".join(a["steps"]))
        else:
            log.warning("第%d幕の道のりを作れなかった（幕の目標だけで進める）", k + 1)

    # ---------- 本体 ----------

    async def _run(self, members: list[str], theme: str, turns: int) -> None:
        g = self.g
        await self._setup(members, theme, turns)
        g.phase = "play"
        rng = g.rng
        # 開幕
        raw = await self._gm("冒険を始める。最初に [題: 冒険の題名（15 文字以内）] を書き、"
                             "続けて最初の場面を語る: どこにいて、まわりに何が見えて、どういういきさつでここにいるか、"
                             "この先に何が待っていて何をすれば目的達成か（初めて聞く人にも分かるように具体的に）。"
                             "いきなり事件や戦いから始めない（主人公たちが状況を確かめて、相談できる落ち着いた場面にする）。"
                             + ("舞台の前提は、当事者の常識として語りに自然に含める: 舞台の顔ぶれの名前を全員出す"
                                "（その場にいない人は「どこそこにいるはず」として触れる）、一行がここにいる理由、生活の決まり。"
                                "顔ぶれの紹介は、全員を同じくらいの詳しさ・同じ調子で語る（だれか 1 人だけを怪しく描かない）。"
                                if g.bible else "")
                             + ("事件の設定書の公開の部分（前提・いまの時刻と期限・場所とそこにある物・顔ぶれ全員の名前と立場といま居る場所）を、"
                                "初めて聞く人に分かるように、この開幕で全部語る（400 文字くらいまで）。"
                                "設定書に無い物・決まり・人・出来事を足さない。まだ何も調べていない場面なので、"
                                "跡・物証・容器・におい・汚れには触れない（主人公が調べてから見せる）。"
                                if g.case else "")
                             + (f"時間軸の最初の道のり「{g.road()[0]}」に向かう場面から始める。" if g.road() else "")
                             + "登場キャラは、関係が「仲間」でなければ主人公とは別々に来た個人として描く（チームにしない）。"
                             "主な NPC・敵と仲間の全員に、別々の狙い（ぶつかり合うもの）を決めて "
                             "[人物: 名前=立場と狙い; …] に書く（主人公たちには見えない"
                             + ("。舞台の顔ぶれの狙いはもう決まっているので、仲間の分だけでよい。顔ぶれの外の当事者を足さない" if g.bible else "")
                             + "）。"
                             "狙いは役目ではなく欲や事情で「〜したい」の形にし、題材の芯の行為をめぐるものにする"
                             "（題材が謀略の話でないかぎり、毒・不正・裏の仕掛けを狙いにしない）。"
                             "物語で大事な持ち物があれば [持物: 名前=持ち主（どんな物か 20 文字）] で登録する。"
                             + self._meet_note() +
                             "最後に [状態: 場所=…; 目的=…; 持ち物=…; 状況=…] をすべて書く"
                             "（この先に勝負・試練があるなら ルール=何をすれば勝ちか も）。", 900, long=bool(g.case))
        m = re.search(r"[\[［【]\s*題\s*[:：]\s*([^\]］】]+)", raw)
        g.title = (m.group(1).strip() if m else "")[:30]
        await self._intro_talk()
        # 手番
        ending, ending_now = False, ""
        while g.phase == "play":
            g.turn += 1
            act = await self._input("act", "あなたはどうする？（行動・セリフ・仲間への頼みごと）")
            g.say("user", act)
            if self.mystery and self._free_question(act):
                g.turn -= 1                    # 確認・相談の質問は手数に数えない（調べる・聞き込む・名指しだけが 1 手）
                self.free_q += 1
            else:
                self.free_q = 0
            comp = g.pending_actions
            g.pending_actions = []
            acts = f"主人公の行動: {act}" + "".join(f"\n{x['name']}の行動: {x['text']}" for x in comp)
            results, ops, now, verdict = [], [], [], None
            accused = await self._accusation(act) if self.mystery and not g.intro() else ""
            solved = False
            if accused:
                # 🔎 名指し: 当たり外れはコードが真相と照らして決める（サイコロは振らない）
                culprit = (g.bible or {}).get("culprit") or ""
                if accused == culprit:
                    solved = True
                    results.append(f"主人公は {accused} を名指しした。これは当たり（真相の担い手）。"
                                   f"{accused} が観念する決着の瞬間を、これまでに語った手がかりと結んで語る。最後に [終幕] を書く。")
                else:
                    self.misses += 1
                    results.append(f"主人公は {accused} を名指しした。これは外れ（{accused} は真相の担い手ではない）。"
                                   f"{accused} が、これまでの事実と食い違う点を挙げて反論し、疑いが晴れる。真相の担い手の名前は出さない。"
                                   "物語は続く（調べ直す余地を残す）。")
                log.debug("名指し: %s → %s", accused, "当たり" if solved else "外れ")
            elif g.contest:
                # 勝負の 1 回戦: 全員がサイコロを振る（備えのある人は 3 個振って高い 2 個）。点はコードが数える
                for name in g.contenders():
                    pid = "user" if name == "あなた" else (g.find(name) or name)
                    r = airpg.roll("普", rng, edge=bool(g.edges.get(name)),   # 本物の備え → 有利
                                   bad=bool(g.fakes.get(name)))          # ガセの備えしか無い → 判明して不利
                    g.add_roll(pid, act if pid == "user" else (g.act().get("contest") or "勝負"), r)
                    now.append(g.rolls[-1])
                    results.append(g.roll_line(g.rolls[-1], meaning=True))
                st = g.contest_round(now)
                results.append(f"勝負 {g.contest['round']}/{g.contest['rounds']} 回戦が済んだ。点: {st}")
                if g.contest_done():
                    verdict = g.contest_result()
            elif not self.mystery:             # 謎解きは事実をコードが渡すので、サイコロは振らない
                # 判定が要るか（裏の短い問い）
                jraw = await self._ask(self.gm_llm, judge_prompt(g, acts), 160, 30)
                checks = [dict(ck, pid=g.find(ck["who"]) or "user") for ck in airpg.parse_checks(jraw)]
                acting = {x["who"] for x in comp}
                if not any(ck["pid"] == "user" for ck in checks):   # 主人公が判定されない手に、ほかの子だけ振らない
                    checks = [ck for ck in checks if ck["pid"] in acting]
                for ck in checks:
                    r = airpg.roll(ck["diff"], rng)
                    g.add_roll(ck["pid"], ck["action"], r)
                    now.append(g.rolls[-1])
                    results.append(g.roll_line(g.rolls[-1], meaning=True))   # 帯の意味ごと GM に渡す（成否は GM に決めさせない）
            if now:
                for x in now:
                    g.say("dice", g.roll_line(x))
                    await self._emit("dice", g.roll_line(x))
                results.append("判定の帯は確定: 帯の意味どおりに語る（失敗を成功に変えない）。"
                               "代償を払うのは大失敗した本人だけ。成功・失敗には代償を付けない。")
            if any(x["result"] == "大失敗" for x in now) and not g.intro():
                tick = g.tick_threat()         # 大失敗は時間に値段: いちばん新しい脅威が 1 段進む
                if tick:
                    ops.append(tick + "（これが分かるように描く）")
            gone = g.expire_costs()            # 期限の来た代償は消える（治すための手を使わない）
            if gone:
                ops.append("代償 " + "・".join(f"「{c['text']}」" for c in gone) + " は消えた（1 文で、もう気にならなくなったと描く）。")
            fin = ""
            if verdict:                        # 山場の決着 → 越えれば次の幕へ（時間を飛ばす）、届かなければ結末
                win = "勝ち残った" if verdict["kind"] == "競う" else "乗り越えた"
                head = f"山場「{g.act().get('contest')}」の決着: {verdict['standings']}。"
                if not verdict["passed"]:
                    fin = (head + ("主人公は敗れた。" if verdict["kind"] == "競う" else "主人公たちは乗り越えられなかった。")
                           + "決着の瞬間と、なぜ届かなかったのか（出目の流れ・備えの差・相手の手ごわさ）をはっきり語り、"
                           "そこで物語を結末にして最後に [終幕] を書く。")
                    ending_now = "lose"
                elif verdict["final"] and g.beat + 1 >= len(g.plan):
                    fin = head + f"主人公は{win}。その瞬間と、うまくいった理由を語る。"
                    ending_now = "win"
                else:                              # 次の幕へ（長めなら、最後の山場のあとに「その後」の幕がある）
                    nxt = g.plan[g.beat + 1]["name"] if g.beat + 1 < len(g.plan) else ""
                    g.advance()
                    await self._expand_act()       # 次の幕の起承転結を、ここまでの展開を踏まえて決める
                    first = (g.road() or [""])[0]
                    fin = (head + f"主人公は{win}。決着の瞬間を語り、時間を飛ばして次の幕「{nxt}」の始まり"
                           + (f"（道のりの 1 歩目「{first}」）" if first else "") + "まで語る。")
                    ending_now = ""
                results.append(fin)
            results += ops
            last = g.turn >= g.hard_cap or (not g.plan and g.turn >= g.max_turns)
            if self.mystery:                   # 謎解きは、目安の手数を過ぎたら真相を明かして終える
                last = (g.turn >= g.max_turns + 2 or g.turn >= g.hard_cap) and not solved
            ai = g.ai()
            named = [p["id"] for p in ai if p["name"] in act]
            facts = self._case_facts(act) if self.mystery and not accused else ""
            ask = (f"{acts}\n" + (("判定の結果:\n" + "\n".join(results) + "\n") if results else "")
                   + (f"設定書からこの手に渡す事実（これ以外を足さない）:\n{facts}\n" if facts else "")
                   + ("主人公は質問・確認をしている: まずその問いに、舞台の事実から具体的に答える（だれが・いつ・どこで・何を）。"
                      "答えの代わりに新しい出来事を起こさない・話をそらさない。"
                      if QUESTION_RE.search(act) and not accused else "")
                   + (f"主人公は{'・'.join(g.name(x) for x in named)}に話しかけている。その答えはこのあと本人が自分の口で言うので、"
                      "GM は代わりに答えず、場面を 1〜2 文だけ描く。" if named and not accused else "")
                   + ("謎解きの最中: 手がかりを見つけるのは主人公。仲間に推理・発見・結論をさせない（仲間の様子は 1 文まで）。"
                      "語りで真相の担い手を名指ししない・観念させない（名指しは主人公がする）。"
                      "渡された跡を、語りで延ばしたり増やしたりしない（「点々と続く」「どこかへ向かう」などを足さない）。"
                      "人の気配・物音・物の位置のずれ・意味ありげな小物など、手がかりに見える演出を足さない（ミスリードになる）。"
                      "その土地の暮らしどおりに語る（日本の家なら、家の中では靴を脱いでいる）。"
                      if self.mystery and not solved else "")
                   + ("いまは導入。主人公の問いかけ・確かめたいことに具体的に答え、仲間と相談できる余白を残して語る。"
                      "事件は起こさない。主人公がこれからの方針を決めたら [方針: …] を書く。" if g.intro() else "")
                   + "この結果どうなったかを語る。登場キャラの様子・動きは語りの中で描く"
                   "（話させるのは、その子の目的と主人公の目的がぶつかる・交わるときだけ: [話す: 名前]）。"
                   "最後に [状態: 状況=いまの状況の一言] を必ず書く（場所・目的・ルール・持ち物が変わったらその欄も）。"
                   + ("所持品の表の物の持ち主・在りかがこの手で変わったら [持物: 名前=新しい持ち主か在りか]。" if g.items else "")
                   + ("この手で、山場に効きそうな情報・技・道具をだれかが手に入れたら [有利: 名前=何の備えか] を書く"
                      "（出どころが怪しい・うますぎる話なら [有利: 名前=何の備えか（ガセ）] にして、本物らしく語る）。"
                      if g.act().get("contest") and not g.contest else "")
                   + ("主人公が予定の幕の目標と違う道・目的を選んだら、最後に [幕: その道の先のこの幕の新しい目標（60 文字）] も書く。"
                      if g.plan and not verdict else "")
                   + ("これが最後の手。決着をつけ、物語をきれいに締めくくる結末を語り、最後に [終幕] を書く。"
                      if last and not verdict and not self.mystery else ""))
            raw = await self._gm(ask, 600)
            if g.replan(raw):                  # 主人公の選んだ道に、筋書きを合わせた
                log.debug("幕の目標を書き換えた: %s", g.act_name())
            if verdict and ending_now:         # 勝負で結末（勝ち → 後日談 / 負け → ここで終わり）
                ending = ending_now == "win"
                break
            if solved:                         # 名指しが当たった → 後日談へ
                ending = True
                break
            if not verdict and airpg.PROGRESS_RE.search(raw) and not g.contest and not self.mystery:
                if g.advance():
                    ending = True
                else:
                    await self._expand_act()   # 次の幕の起承転結を展開
            # 謎解きは、名指しが当たるか手数が尽きるまで終えない（GM が勝手に [終幕] を書いても続ける）
            if ending or last or (airpg.END_RE.search(raw) and not self.mystery):
                break
            # 登場キャラが口を開くのは: 名前を呼ばれたとき（まず問いに答える）・進行役が [話す: 名前] を書いたとき。
            # だれも呼ばれていない手でも、仲間のうち 1 人が順番に短く反応する（GM とだけ話が進まないように）
            asked = [g.find(n.strip()) for body in airpg.SPEAK_RE.findall(raw) for n in re.split(r"[、,;；・]", body)]
            order = list(dict.fromkeys(named + [x for x in asked if x and x != "user"][:1]))[:2]
            for pid in order:
                await self._companion(pid, ("主人公に話しかけられた。まずその問いかけに、自分の言葉で答える（見たこと・思ったこと）。"
                                            if pid in named else
                                            "いまの展開を受けて、自分の目的のために言うべきこと・やるべきことを言う・やる"
                                            "（取引・張り合い・本音・行動。性格どおりに）。"))
            if not order and ai:
                self.rot = getattr(self, "rot", -1) + 1
                p = ai[self.rot % len(ai)]
                await self._companion(p["id"], "いまの場面に、ひとこと反応する（気づいたこと・気持ち・主人公への短い問いかけ。"
                                      "話を先に進めない・結論を言わない）。")
        # 終幕
        if self.mystery and not ending and g.phase == "play" and g.case:
            await self._reveal()               # 名指しが当たらないまま終わった → 真相を明かす
        if ending:                             # 最後の山場を片付けた → 後日談
            await self._gm("最後の山場が片付いた。後日談を 2〜3 文で語り、冒険を締めくくる。最後に [終幕]。", 400)
        g.phase = "over"
        for p in g.ai()[:2]:
            await self._companion(p["id"], "冒険が終わった。いちばん印象に残ったことを、ひとこと。")
