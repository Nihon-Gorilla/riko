"""謎解きの事件: 真実 → 行動 → 結果（跡・目撃）のつながりの検査と、調べる・聞くの受け渡し（API を使わない）。"""
import json
import os
import tempfile
import unittest

os.environ["RIKO_HOME"] = tempfile.mkdtemp(prefix="riko-test-")

from riko.trpg import case  # noqa: E402

NAMES = ["サチ", "ケンタ"]


def stage1(**over):
    d = {"truth": "ケンタが18:40に台所でひとりでプリンを食べた", "motive": "腹が減った", "premise": "プリンが1つ消えた",
         "now": "19:00", "deadline": "19:45",
         "places": [{"name": "台所", "things": ["冷蔵庫", "ゴミ箱", "流し"]}, {"name": "居間", "things": ["ソファ"]}],
         "people": [
             {"name": "サチ", "role": "母", "now": "居間で編み物", "actions": [
                 {"time": "18:10", "place": "台所", "do": "流しで手を洗った", "hide": False},
                 {"time": "18:55", "place": "台所", "do": "皿を出した", "hide": False}]},
             {"name": "ケンタ", "role": "兄", "now": "居間でゲーム", "actions": [
                 {"time": "18:30", "place": "居間", "do": "ゲームをしていた", "hide": False},
                 {"time": "18:40", "place": "台所", "do": "プリンを食べた", "hide": True},
                 {"time": "18:52", "place": "台所", "do": "水を飲んだ", "hide": False}]}]}
    d.update(over)
    return json.dumps(d, ensure_ascii=False)


def stage2(**over):
    d = {"traces": [{"from": "p2a2", "where": "台所のゴミ箱", "what": "プリンの空き容器"},
                    {"from": "p2a2", "where": "ケンタの指先", "what": "カラメルがこびりついている"},
                    {"from": "p1a1", "where": "流し", "what": "濡れたタオル"}],
         "witness": [{"who": "サチ", "saw": "p2a3", "what": "18:52にケンタが台所で水を飲んでいた"}],
         "says": {"サチ": "18:10に手を洗った。55分に皿を出しに来た", "ケンタ": "ずっと居間でゲームしてた"}}
    d.update(over)
    return json.dumps(d, ensure_ascii=False)


def built():
    return case.parse_stage2(stage2(), case.parse_stage1(stage1(), NAMES, "ケンタ"))


class CaseTest(unittest.TestCase):
    def test_build_ok(self):
        c1 = case.parse_stage1(stage1(), NAMES, "ケンタ")
        self.assertTrue(c1)
        self.assertEqual([a["id"] for a in c1["people"][1]["actions"]], ["p2a1", "p2a2", "p2a3"])   # id はコードが付ける
        self.assertEqual(len(built()["results"]), 4)

    def test_hide_only_culprit(self):
        self.assertEqual(case.parse_stage1(stage1(), NAMES, "サチ"), {})   # 隠す行動が担い手以外にある → だめ

    def test_crime_moved_to_when_alone(self):
        d = json.loads(stage1())
        d["people"][0]["actions"][1]["time"] = "18:45"              # サチが犯行の 5 分後に台所へ → 人目がある
        c = case.parse_stage1(json.dumps(d, ensure_ascii=False), NAMES, "ケンタ")
        h = next(a for p in c["people"] for a in p["actions"] if a["hide"])
        others = [case._minutes(a["time"]) for a in c["people"][0]["actions"] if a["place"] == "台所"]
        self.assertTrue(all(abs(case._minutes(h["time"]) - x) > 10 for x in others))   # ひとりの時刻へずらした
        self.assertIn(h["time"], c["truth"])                                             # 真実の文の時刻も合わせた

    def test_results_must_come_from_actions(self):
        c1 = case.parse_stage1(stage1(), NAMES, "ケンタ")
        bad = stage2(traces=[{"from": "x9", "where": "冷蔵庫", "what": "謎の粉"},
                             {"from": "p1a1", "where": "流し", "what": "濡れたタオル"}])
        self.assertEqual(case.parse_stage2(bad, c1), {})   # 出どころの無い跡は数えない → 隠した行動の結果が足りない

    def test_need_two_results_from_hidden(self):
        c1 = case.parse_stage1(stage1(), NAMES, "ケンタ")
        one = stage2(traces=[{"from": "p2a2", "where": "台所のゴミ箱", "what": "プリンの空き容器"},
                             {"from": "p1a1", "where": "流し", "what": "濡れたタオル"}])
        self.assertEqual(case.parse_stage2(one, c1), {})   # 隠した行動の結果が 1 つだけ → だめ

    def test_no_witness_of_the_crime(self):
        c1 = case.parse_stage1(stage1(), NAMES, "ケンタ")
        c = case.parse_stage2(stage2(witness=[{"who": "サチ", "saw": "p2a2", "what": "ケンタが食べていた"}]), c1)
        self.assertFalse([r for r in c["results"] if r["kind"] == "witness"])   # 犯行そのものの目撃は通さない

    def test_witness_rules(self):
        c1 = case.parse_stage1(stage1(), NAMES, "ケンタ")
        own = case.parse_stage2(stage2(witness=[{"who": "ケンタ", "saw": "p2a3", "what": "自分を見た"}]), c1)
        self.assertFalse([r for r in own["results"] if r["kind"] == "witness"])   # 自分の行動は目撃にならない
        far = case.parse_stage2(stage2(witness=[{"who": "サチ", "saw": "p2a1", "what": "ケンタがゲームしていた"}]), c1)
        self.assertFalse([r for r in far["results"] if r["kind"] == "witness"])   # 18:30 にサチは何もしていない

    def test_sightings(self):
        c = built()
        s = case.sightings(c, "サチ")
        self.assertTrue(any("ケンタを見かけた" in x and "水を飲んだ" in x for x in s))   # 18:55 と 18:52 の台所
        self.assertFalse(any("18:40" in x for x in s))                                  # 犯行の時刻はひとり

    def test_facts(self):
        c = built()
        t = case.facts(c, "サチさんに話を聞く")
        self.assertIn("55分に皿を出しに来た", t)
        self.assertIn("ケンタが台所で水を飲んでいた", t)      # その人が見たことも渡す
        self.assertNotIn("プリンを食べた", t)               # 本当の行動（犯行）は渡さない
        self.assertIn("繰り返させない", case.facts(c, "サチ、もう一度"))
        self.assertIn("プリンの空き容器", case.facts(c, "ゴミ箱の中を調べる"))
        self.assertIn("カラメル", case.facts(c, "ケンタの指先を見せてもらう"))   # 付いた先の跡は、その人を調べると出る
        self.assertIn("跡は無い", case.facts(c, "ソファを調べる"))
        lines = case.found_lines(c)
        self.assertIn("台所のゴミ箱: プリンの空き容器", lines)
        self.assertIn("プリンを食べた", case.truth_lines(c))   # 真相を明かすときだけ全員の行動を渡す


if __name__ == "__main__":
    unittest.main()
