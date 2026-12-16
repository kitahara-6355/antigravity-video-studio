"""評議会の試し枠（攻め）と、全体を変える前の歯止め（憲法 第6条の5・2026-12-16）。

データはすべて合成。AI を呼ばない（0円）。試し枠はいちばん上を入れ替えない。歯止めは人ごとに見て、
1人でも選んだ物が見せる候補から落ちるなら「崩れる」と出す。決めるのは北原さん。
"""
import json

import pytest
from council import __main__ as council_cli
from council import core
from soul import guard, monthly
from soul import voice_ledger as vl


class Fixed(core.Member):
    """meta の点（p、または人ごとの pp）をそのまま付ける係。"""

    name = "fixed"
    role = "決まった点の係"

    def __init__(self, field="p", weight=1.0):
        self.field = field
        self.weight = weight

    def score(self, cand, context):
        return self.made(float(cand.meta.get(self.field, 5)), [f"{self.field}={cand.meta.get(self.field, 5)}"])


def _cands(*rows):
    return [core.Candidate.from_dict(dict(r), "thumbnail") for r in rows]


# ---- 試し枠 ----

def test_trial_candidate_takes_the_last_slot_not_the_top():
    cands = _cands({"key": "a", "p": 9}, {"key": "b", "p": 8}, {"key": "c", "p": 7}, {"key": "d", "p": 6},
                   {"key": "t", "p": 2, "trial": "2027-01:P1"})
    res = core.rank(cands, [Fixed()], keep=3)
    assert res["kept"] == ["a", "b", "t"]
    assert res["trial"] == ["t"]
    rows = {r["key"]: r for r in res["candidates"]}
    assert rows["t"]["trial_slot"] and "試し枠" in rows["t"]["why"] and "2027-01:P1" in rows["t"]["why"]
    assert not rows["c"]["kept"] and "試し枠（t）に場所をゆずった" in rows["c"]["why"]
    assert "[試し] t" in core.format_result(res)


def test_trial_slots_zero_and_keep_one_leave_the_ranking_alone():
    cands = _cands({"key": "a", "p": 9}, {"key": "b", "p": 8}, {"key": "t", "p": 1, "trial": "P1"})
    assert core.rank(cands, [Fixed()], keep=2, trial_slots=0)["kept"] == ["a", "b"]
    assert core.rank(cands, [Fixed()], keep=1)["kept"] == ["a"]


def test_trial_that_wins_on_points_is_not_counted_twice_and_blocked_trial_stays_out():
    class Block(Fixed):
        name = "rules"

        def score(self, cand, context):
            return self.made(5, ["x"], block="長すぎる" if cand.key == "t2" else "")

    cands = _cands({"key": "t1", "p": 9, "trial": "P1"}, {"key": "a", "p": 8}, {"key": "b", "p": 7},
                   {"key": "t2", "p": 1, "trial": "P2"})
    res = core.rank(cands, [Fixed(), Block()], keep=3)
    assert res["kept"] == ["t1", "a", "b"] and res["trial"] == ["t1"]
    assert not any(r["trial_slot"] for r in res["candidates"])


def test_trial_fills_an_empty_slot_without_bumping():
    cands = _cands({"key": "a", "p": 9}, {"key": "t", "p": 1, "trial": "P1"})
    res = core.rank(cands, [Fixed()], keep=3)
    assert res["kept"] == ["a", "t"] and res["dropped"] == []


def test_more_trial_slots_never_replace_the_top():
    cands = _cands({"key": "a", "p": 9}, {"key": "b", "p": 8}, {"key": "t1", "p": 2, "trial": "P1"},
                   {"key": "t2", "p": 1, "trial": "P2"}, {"key": "t3", "p": 0, "trial": "P3"})
    res = core.rank(cands, [Fixed()], keep=2, trial_slots=3)
    assert res["kept"][0] == "a" and len(res["kept"]) == 2 and res["trial"] == ["t1"]
    with pytest.raises(ValueError):
        core.rank(cands, [Fixed()], trial_slots=-1)


def test_rank_keeps_candidate_meta_for_later_backtest():
    res = core.rank(_cands({"key": "a", "p": 9, "smile": 0.8}), [Fixed()], keep=1)
    assert res["candidates"][0]["meta"]["smile"] == 0.8


def test_cli_trial_slots(tmp_path, capsys):
    f = tmp_path / "c.json"
    f.write_text(json.dumps({"kind": "title", "candidates": [
        {"key": "a", "text": "題字の書道家が語る"}, {"key": "b", "text": "書道の対談"},
        {"key": "c", "text": "筆の話をする"}, {"key": "t", "text": "墨", "trial": "P1"}]}), encoding="utf-8")
    assert council_cli.main(["rank", str(f), "--json", "--trial-slots", "0"]) == 0
    assert json.loads(capsys.readouterr().out)["trial"] == []


# ---- 歯止め ----

def _case(cid, person, chosen, **pts):
    return guard.Case.from_dict({"id": cid, "person": person, "chosen": chosen, "kind": "thumbnail",
                                 "candidates": [{"key": k, "kind": "thumbnail", "p": v[0], "q": v[1]}
                                                for k, v in pts.items()]})


def _cases():
    # 美麗さんは q が高い物を選ぶ。佐藤さんは p が高い物を選ぶ
    out = []
    for i in range(3):
        out.append(_case(f"m{i}", "美麗", "x", a=(9, 1), b=(8, 1), c=(7, 1), x=(1, 9)))
        out.append(_case(f"s{i}", "佐藤", "a", a=(9, 1), b=(8, 1), c=(7, 1), x=(1, 9)))
    return out


def test_backtest_flags_the_person_whose_picks_would_drop():
    before = lambda person: [Fixed("q") if person == "美麗" else Fixed("p")]
    after = lambda person: [Fixed("p")]
    rep = guard.backtest(_cases(), before, after)
    people = {p["person"]: p for p in rep["people"]}
    assert people["美麗"]["verdict"] == "崩れる" and people["美麗"]["before"] == 1.0 and people["美麗"]["after"] == 0.0
    assert people["美麗"]["lost"] == ["m0", "m1", "m2"]
    assert people["佐藤"]["verdict"] == "崩れない"
    assert rep["ok"] is False and rep["decide"] == "北原さん"
    md = guard.to_markdown(rep)
    assert "崩れる" in md and "北原さん" in md


def test_backtest_ok_when_nobody_drops_and_few_records_are_not_judged():
    same = lambda person: [Fixed("q") if person == "美麗" else Fixed("p")]
    rep = guard.backtest(_cases(), same, same)
    assert rep["ok"] and all(p["verdict"] == "崩れない" for p in rep["people"])
    few = guard.backtest(_cases()[:2], same, lambda person: [Fixed("p")])
    assert all(p["verdict"].startswith("記録が少ない") for p in few["people"]) and few["ok"]


def test_config_weights_and_karte_by_person_keep_personal_taste():
    ms = guard.members_for({"weights": {"reach": 2.5}, "karte": {"likes": ["全体"]},
                            "karte_by_person": {"美麗": {"likes": ["筆"]}}}, "美麗")
    taste = next(m for m in ms if m.name == "taste")
    assert taste.karte == {"likes": ["筆"]}
    assert next(m for m in ms if m.name == "reach").weight == 2.5
    other = next(m for m in guard.members_for({"karte": {"likes": ["全体"]}}, "佐藤") if m.name == "taste")
    assert other.karte == {"likes": ["全体"]}


def test_case_validation():
    with pytest.raises(ValueError):
        guard.Case.from_dict({"id": "c", "person": "美麗", "chosen": "z", "candidates": [{"key": "a", "kind": "title"}]})
    with pytest.raises(ValueError):
        guard.load_cases([{"id": "c", "person": "p", "chosen": "a", "candidates": [{"key": "a", "kind": "title"}]}] * 2)


def _pick(eid, at, q, option, by="美麗", episode="上野さんの回"):
    return vl.Event(id=eid, at=at, by=by, kind="pick", episode=episode, text=q, fix=option,
                    extra={"q": q, "option": option})


def test_cases_from_records_link_pick_to_council_and_count_trials():
    res = core.rank(_cands({"key": "a", "p": 9}, {"key": "b", "p": 8}, {"key": "c", "p": 7},
                           {"key": "t", "p": 1, "trial": "P1"}), [Fixed()], keep=3)
    log = [{"id": "council:1", "episode": "上野さんの回", "result": res}]
    spec = {"questions": [core.to_question(
        {"candidates": [dict(r, path=f"/x/{r['key']}.png") for r in res["candidates"]]}, "thumb", "サムネは")]}
    events = [_pick("v1", "2026-12-17T08:00:00+09:00", "thumb", "a"),
              _pick("v2", "2026-12-17T08:01:00+09:00", "thumb", "t"),  # 選び直し: 最後を使う
              _pick("v3", "2026-12-17T08:02:00+09:00", "other", "a")]  # つながらない声は使わない
    cases = guard.cases_from_records(log, events, [spec])
    assert len(cases) == 1 and cases[0].chosen == "t" and cases[0].trial == ["t"]
    assert cases[0].candidates[3]["meta"]["trial"] == "P1"
    tr = guard.trial_results(cases)
    assert tr["people"][0]["rate"] == 1.0 and tr["proposals"] == [{"shown": 1, "chosen": 1, "rate": 1.0, "id": "P1"}]


def test_cli_backtest_from_case_file(tmp_path, capsys):
    cases = [{"id": f"c{i}", "person": "美麗", "chosen": "a", "kind": "title",
              "candidates": [{"key": "a", "text": "題字の書道家が語る"}, {"key": "b", "text": "書道の対談"}]}
             for i in range(3)]
    (tmp_path / "cases.json").write_text(json.dumps(cases), encoding="utf-8")
    (tmp_path / "after.json").write_text(json.dumps({"weights": {"reach": 1.0}}), encoding="utf-8")
    md = tmp_path / "out.md"
    assert guard.main(["backtest", "--cases", str(tmp_path / "cases.json"), "--after", str(tmp_path / "after.json"),
                       "--keep", "2", "--md", str(md)]) == 0
    assert "崩れない" in capsys.readouterr().out and "歯止め" in md.read_text(encoding="utf-8")
    assert guard.main(["backtest", "--after", str(tmp_path / "after.json")]) == 1


def test_monthly_proposals_say_to_check_before_adopting():
    assert "guard" in monthly.CHECK_BEFORE and "試し枠" in monthly.CHECK_BEFORE
