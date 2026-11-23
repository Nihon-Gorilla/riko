"""🔎 謎解きの事件の組み立て: 真実 → 人物の行動 → 行動の結果（跡・目撃）← プレイヤーの推理。

プレイヤーは、行動の結果（調べて見つかる跡・人が見たこと）と、人物の証言との食い違いから真実を割り出す。
- 1 段目（LLM）: 真実と、全員の時刻つきの行動。真相の担い手の、事件そのものの行動には hide（隠す）の印
- 2 段目（LLM）: 行動ごとに残る結果（どこに何の跡が残るか・だれが何を見たか）と、全員の証言
  （証言は、本人の行動のうち hide 以外だけを言う。担い手は hide の行動を言わず、もっともらしく言いつくろう）
- コードが確かめる: どの結果も、どれかの行動から出ている／hide は担い手にだけある／
  hide の行動から出た結果が 2 つ以上ある（1 つでは決まらず、組み合わせると担い手に絞れる）
遊ぶとき、GM に渡すのは「調べた場所の結果」「話を聞いた人の証言と、その人が見たこと」だけ。行動と真実は渡さない。
"""
from __future__ import annotations

import json
import re

HONORIFIC_RE = re.compile(r"(さん|くん|ちゃん|様|さま|氏)$")
EXAMINE_RE = re.compile(r"調べ|見る|見て|見せ|覗|のぞ|探|嗅|触|開け|確かめ|確認|チェック|見比べ|中身|跡")


def _obj(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _s(v, n: int) -> str:
    return str(v or "").strip()[:n]


def short(name: str) -> str:
    return HONORIFIC_RE.sub("", name or "")


def parse_stage1(text: str, names: list[str], culprit: str) -> dict:
    """1 段目: 真実と行動。行動の id はコードが付ける（p1a1 …）。形が合わなければ {}。"""
    d = _obj(text)
    people = []
    for i, x in enumerate(d.get("people") or []):
        if not isinstance(x, dict) or _s(x.get("name"), 20) not in names:
            continue
        acts = []
        for j, a in enumerate(x.get("actions") or []):
            if isinstance(a, dict) and _s(a.get("do"), 80):
                acts.append({"id": f"p{len(people) + 1}a{len(acts) + 1}", "time": _s(a.get("time"), 10),
                             "place": _s(a.get("place"), 20), "do": _s(a.get("do"), 80), "hide": bool(a.get("hide"))})
        people.append({"name": _s(x.get("name"), 20), "role": _s(x.get("role"), 30), "now": _s(x.get("now"), 60),
                       "actions": acts[:5]})
    places = [{"name": _s(p.get("name"), 20), "things": [_s(t, 20) for t in (p.get("things") or []) if _s(t, 20)][:6]}
              for p in d.get("places") or [] if isinstance(p, dict) and _s(p.get("name"), 20)][:4]
    if {p["name"] for p in people} != set(names) or not places:
        return {}
    hidden = [a for p in people for a in p["actions"] if a["hide"]]
    if not hidden or any(a["hide"] for p in people if p["name"] != culprit for a in p["actions"]):
        return {}                              # 隠す行動は、真相の担い手にだけある
    truth = _s(d.get("truth"), 120)
    for h in hidden:                           # 犯行は人目のないときだけ（同じ場所・前後 10 分に、ほかのだれもいない）
        others = [_minutes(a["time"]) for p in people if p["name"] != culprit for a in p["actions"]
                  if _same_place(h["place"], a["place"])]
        others = [x for x in others if x is not None]
        th = _minutes(h["time"])
        if th is None or all(abs(th - x) > 10 for x in others):
            continue
        # 人目がある → 同じ場所がひとりになる時刻へずらす（近い順に 5 分刻み。いまの時刻より前）
        now = _minutes(_s(d.get("now"), 10)) or th + 60
        mine = {_minutes(a["time"]) for a in next(p for p in people if p["name"] == culprit)["actions"] if a is not h}
        cands = sorted((t for t in range(th - 60, now - 4, 5)
                        if all(abs(t - x) > 10 for x in others) and t not in mine), key=lambda t: abs(t - th))
        if not cands:
            return {}
        old, new = h["time"], f"{cands[0] // 60}:{cands[0] % 60:02d}"
        h["time"] = new
        truth = truth.replace(old, new).replace(old.replace(":", "時") + "分", new.replace(":", "時") + "分")
    return {"truth": truth, "motive": _s(d.get("motive"), 60), "premise": _s(d.get("premise"), 100),
            "now": _s(d.get("now"), 10), "deadline": _s(d.get("deadline"), 10), "culprit": culprit,
            "places": places, "people": people}


def actions(case: dict) -> dict[str, dict]:
    return {a["id"]: {**a, "who": p["name"]} for p in case.get("people") or [] for a in p.get("actions") or []}


def _minutes(t: str) -> int | None:
    m = re.search(r"(\d{1,2})[:：時](\d{2})?", t or "")
    return int(m.group(1)) * 60 + int(m.group(2) or 0) if m else None


def _was_near(case: dict, who: str, act: dict) -> bool:
    """目撃した人は、その行動の時刻の前後 10 分に、自分も何かをしていたか（そこに居合わせられたか）。
    時刻が読めないときは通す。"""
    t = _minutes(act.get("time", ""))
    if t is None:
        return True
    mine = [_minutes(a.get("time", "")) for p in case["people"] if p["name"] == who for a in p["actions"]]
    mine = [x for x in mine if x is not None]
    return not mine or any(abs(x - t) <= 10 for x in mine)


def parse_stage2(text: str, case: dict) -> dict:
    """2 段目: 結果（跡・目撃）と証言。つながりを確かめて、1 段目に足した dict を返す。合わなければ {}。"""
    d = _obj(text)
    acts = actions(case)
    names = [p["name"] for p in case["people"]]
    results = []
    for x in d.get("traces") or []:
        if isinstance(x, dict) and _s(x.get("from"), 10) in acts and _s(x.get("where"), 40) and _s(x.get("what"), 60):
            results.append({"id": f"r{len(results) + 1}", "kind": "trace", "from": _s(x.get("from"), 10),
                            "where": _s(x.get("where"), 40), "what": _s(x.get("what"), 60)})
    for x in d.get("witness") or []:
        who = _s(x.get("who"), 20) if isinstance(x, dict) else ""
        frm = _s(x.get("saw"), 10) if isinstance(x, dict) else ""
        if who in names and frm in acts and acts[frm]["who"] != who and _s(x.get("what"), 60) \
                and not acts[frm]["hide"] and _was_near(case, who, acts[frm]):   # 犯行そのものの目撃は通さない
            results.append({"id": f"r{len(results) + 1}", "kind": "witness", "from": frm, "where": who,
                            "what": _s(x.get("what"), 60)})
    says = {n: _s((d.get("says") or {}).get(n), 100) for n in names} if isinstance(d.get("says"), dict) else {}
    if not all(says.get(n) for n in names):
        return {}
    hidden = {a for a, v in acts.items() if v["hide"]}
    if len([r for r in results if r["from"] in hidden]) < 2 or len(results) < 3:
        return {}                              # 隠した行動の結果が 2 つ以上ないと、組み合わせて絞れない
    return {**case, "results": results[:8], "says": says}


def build_stage2_prompt(case: dict, theme: str) -> str:
    rows = "\n".join(f"- {a['id']}: {a['who']} {a['time']} {a['place']}で「{a['do']}」" + ("（隠す）" if a["hide"] else "")
                     for a in actions(case).values())
    things = "／".join(f"{p['name']}: {'、'.join(p['things'])}" for p in case["places"])
    return (f"題材「{theme}」の謎解き。真実: {case['truth']}\n全員の行動（これが事実。変えない）:\n{rows}\n場所と物: {things}\n\n"
            "この行動から、次を作る。\n"
            "- traces（跡）: 行動のあとに、その場所・物に残る跡。from に、それを生んだ行動の id。"
            "現実に残るものだけ（器・ゴミ・汚れ・湿り・位置のずれ・におい など）。鑑識（指紋の照合など）や記録装置は使わない。"
            "「（隠す）」の行動からは、組み合わせると担い手に絞れる跡か目撃を、合わせて 2 つ以上。\n"
            "  ・その土地の暮らしどおりにする（日本の家なら、家の中は靴を脱ぐ。室内の床に残るのは靴下・素足・スリッパの跡）。\n"
            "  ・だれかの体・服・持ち物に付いたはずの跡（踏んだ・触った・こぼした）なら、付いた先の跡"
            "（その人の靴下の裏・指先・袖など。where に「名前の物」と書く）も必ず traces に入れる。付いた先を置けない跡は書かない。\n"
            "  ・途中で行き先が分からなくなる跡（点々と続いて消える・どこかへ向かう足あと）は作らない。\n"
            "  ・ほかの行動からの跡も 1〜2 個入れるが、事件と関係ないと分かるふつうの生活の跡（料理・掃除・片付け）にして、"
            "ほかの人を強く疑わせない。\n"
            "- witness（目撃）: だれかが、ほかの人の行動を見たこと。who は見た人、saw は見られた行動の id、what は見たことの言い方。"
            "見た人がその時刻にその場所の近くにいたことが、その人の行動と合っていること。"
            "「（隠す）」の行動そのものは、だれも見ていない（saw に使わない）。見てよいのは、その前後のふつうの行動"
            "（どこかへ向かう・戻ってくる・何かを持っている、など）だけで、それ一つで真相が決まらない言い方にする。\n"
            "- says（証言）: 全員の、聞かれたときの言い分。本人の行動のうち「（隠す）」以外だけを言う。"
            "隠す行動のある人は、それを言わず、ほかの言い分でもっともらしく取りつくろう（跡や目撃と食い違うように）。"
            "見ていないことは知らない。\n"
            'JSON だけを書く: {"traces": [{"from": "行動の id", "where": "場所の物（20 文字）", "what": "残っている跡（30 文字）"}, ...], '
            '"witness": [{"who": "見た人", "saw": "行動の id", "what": "見たこと（30 文字）"}, ...], '
            '"says": {"名前": "証言（50 文字）", ...}}')


def _same_place(a: str, b: str) -> bool:
    return bool(a and b) and (a in b or b in a)


def sightings(case: dict, name: str) -> list[str]:
    """その人が、自分の行動のときに居合わせて見かけた人（同じ場所・前後 10 分）。コードが行動から計算する。
    隠す行動は、その場にいたことだけが見える（何をしていたかは、目撃の結果に無いかぎり見えない）。"""
    mine = [a for p in case.get("people") or [] if p["name"] == name for a in p.get("actions") or []]
    out = []
    for a in mine:
        ta = _minutes(a.get("time", ""))
        for o in actions(case).values():
            if o["who"] == name or not _same_place(a.get("place", ""), o.get("place", "")):
                continue
            to = _minutes(o.get("time", ""))
            if ta is None or to is None or abs(ta - to) > 10:
                continue
            seen = f"{o['time']}ごろ{o['place']}で{o['who']}を見かけた" + ("" if o["hide"] else f"（{o['do']}）")
            if seen not in out:
                out.append(seen)
    return out[:6]


def _thing_keys(where: str, things: set[str]) -> set[str]:
    keys = {t for t in things if t in where} | {where}
    return keys | {k for k in re.split(r"[のと・、\s]", where) if len(k) >= 2}


def facts(case: dict, act: str) -> str:
    """この手で主人公が話を聞いた人の証言（と、その人が見たこと）・調べた物の跡を取り出し、GM に渡す文にする。
    見つけた結果は case["found"]、聞いた証言は case["heard"] に残る。"""
    if not case:
        return ""
    out = []
    heard = case.setdefault("heard", {})
    found = case.setdefault("found", [])
    results = case.get("results") or []
    for p in case.get("people") or []:
        sn = short(p["name"])
        if not sn or sn not in act:
            continue
        seen = [r for r in results if r["kind"] == "witness" and r["where"] == p["name"]]
        if p["name"] in heard:
            out.append(f"{p['name']}はもう証言した（「{case['says'][p['name']]}」）。同じ言葉を繰り返させない。"
                       "新しく聞かれたことには、証言と食い違わない範囲で短く答えるか、知らない・はぐらかす。"
                       "証言に無い新しい事実（時刻・行動・物）は言わせない。"
                       + ("だれかを見かけたかと聞かれたら、次を素直に言う: " + "／".join(sightings(case, p["name"]))
                          if sightings(case, p["name"]) else ""))
            continue
        heard[p["name"]] = case["says"][p["name"]]
        line = (f"この手で{p['name']}が答える。{p['name']}が言うのは次の中身だけ: 「{case['says'][p['name']]}」")
        near = sightings(case, p["name"])
        if near:                               # だれを見かけたかは、聞かれれば素直に言う（隠しすぎて手数を食わないように）
            line += "。だれかを見かけたかと聞かれたら、次を素直に言う: " + "／".join(near)
        if seen:
            line += "。それに加えて、見たこととして: " + "／".join(f"「{r['what']}」" for r in seen)
            for r in seen:
                if r["id"] not in found:
                    found.append(r["id"])
        out.append(line + "（言い回しは変えてよい。ここに無いこと・ほかの人の行動は「見ていない・知らない」と言う）。")
    if EXAMINE_RE.search(act):
        things = {t for pl in case.get("places") or [] for t in pl.get("things") or []}
        hit = [r for r in results if r["kind"] == "trace" and any(k in act for k in _thing_keys(r["where"], things))]
        for r in hit:
            if r["id"] not in found:
                found.append(r["id"])
            out.append(f"主人公が調べた「{r['where']}」に残っているのは: {r['what']}。これを語りで見せる（ほかの跡・物は足さない）。")
        if not hit:
            out.append("主人公が調べた物には、跡は無い。その物のふつうの様子だけを 1〜2 文で描く"
                       "（新しい跡・物・記録・におい・位置のずれ・向きを作らない。怪しく見せない）。")
    return "\n".join(out)


def found_lines(case: dict) -> list[str]:
    """見つけた結果（跡と目撃）。画面と GM の文脈に出す。"""
    by = {r["id"]: r for r in case.get("results") or []}
    out = []
    for i in case.get("found") or []:
        r = by.get(i)
        if r:
            out.append(f"{r['where']}: {r['what']}" if r["kind"] == "trace" else f"{r['where']}が見た: {r['what']}")
    return out


def truth_lines(case: dict) -> str:
    """真相を明かすときだけ GM に渡す: 真実・動機・全員の行動。"""
    rows = "".join(f"- {a['who']} {a['time']} {a['place']}: {a['do']}\n" for a in actions(case).values())
    return (f"真実: {case.get('truth', '')}\n" + (f"動機: {case['motive']}\n" if case.get("motive") else "")
            + f"全員の行動:\n{rows}")
