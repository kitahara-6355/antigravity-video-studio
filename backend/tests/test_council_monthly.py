"""案を絞る仕組み（評議会・段取り7）と、月1回の分析・成長の見える化（段取り9）。

どちらも AI を呼ばない（0円）。データはすべて合成。決めるのは人で、評議会は絞るだけ・捨てた候補も残す。
月の分析は人どうしの数を混ぜず、無い数を作らない。
"""
import json
from pathlib import Path

import pytest
from council import __main__ as council_cli
from council import core, members
from soul import monthly
from soul import voice_ledger as vl

REPO = Path(__file__).resolve().parents[2]


def _titles(*texts, context=None):
    cands, ctx = core.load_candidates({"kind": "title", "context": context or {},
                                       "candidates": [{"key": f"t{i}", "text": t} for i, t in enumerate(texts)]})
    return cands, ctx


def _score(row, member):
    return next(s for s in row["scores"] if s["member"] == member)


# ---- 評議会 ----

def test_keeps_three_and_records_every_candidate_with_reasons():
    cands, ctx = _titles("題字の書道家が語る「考えながら書かない」", "書道の対談", "テイク23の理由とは？",
                         "筆の話", "字の話", "墨の話", context={"headline": ["題字"]})
    res = core.rank(cands, context=ctx)
    assert len(res["kept"]) == 3
    assert sorted(res["kept"] + res["dropped"]) == sorted(c.key for c in cands)
    assert len(res["candidates"]) == 6  # 外した候補も残す
    for row in res["candidates"]:
        assert {s["member"] for s in row["scores"]} == {"rules", "reach", "taste", "numbers"}
        assert all(s["reason"] for s in row["scores"])
        assert row["why"]
    assert res["decided_by"].startswith("人")


def test_keep_count_can_change_and_ties_keep_input_order():
    cands, ctx = _titles("あ", "い", "う", "え")
    res = core.rank(cands, keep=2, context=ctx)
    assert res["kept"] == ["t0", "t1"]
    with pytest.raises(ValueError):
        core.rank(cands, keep=0)


def test_rules_block_long_title_even_if_it_would_score_high():
    long = "題字" + "あ" * 99
    cands, ctx = _titles(long, "短い案", "もう一つ", context={"headline": ["題字"]})
    res = core.rank(cands, context=ctx)
    row = next(r for r in res["candidates"] if r["key"] == "t0")
    assert not row["kept"] and "100 字まで" in row["blocked"]
    assert "t0" in res["dropped"]
    assert sorted(res["kept"]) == ["t1", "t2"]  # 足りなくても決まりに合わない物で埋めない


def test_rules_prefer_guest_achievement_at_the_head_and_check_quotes_against_transcript():
    cands, ctx = _titles("題字の書道家「考えながら書かない」", "書道家の話「作った言葉」",
                         context={"headline": ["題字"], "transcript": "考えながら 書かない ことです"})
    res = core.rank(cands, context=ctx)
    head, made_up = (next(r for r in res["candidates"] if r["key"] == k) for k in ("t0", "t1"))
    assert _score(head, "rules")["points"] > _score(made_up, "rules")["points"]
    assert "頭にゲストの実績「題字」" in _score(head, "rules")["reason"]
    assert "本編の字幕に無い" in _score(made_up, "rules")["reason"]


def test_taste_is_neutral_without_karte_and_uses_karte_when_given():
    cands, ctx = _titles("笑顔の二人", "硬い表情")
    res = core.rank(cands, context=ctx)
    for row in res["candidates"]:
        s = _score(row, "taste")
        assert s["points"] == core.NEUTRAL and "中立" in s["reason"]
    karte = {"likes": ["笑顔"], "dislikes": [{"word": "硬い"}]}
    res = core.rank(cands, context=ctx, karte=karte)
    rows = {r["key"]: _score(r, "taste") for r in res["candidates"]}
    assert rows["t0"]["points"] > core.NEUTRAL > rows["t1"]["points"]
    assert "好き「笑顔」" in rows["t0"]["reason"] and "苦手「硬い」" in rows["t1"]["reason"]


def test_taste_accepts_an_object_with_score_method():
    class Karte:
        def score(self, cand):
            return (8, "やわらかい色が好み") if cand["key"] == "t1" else None

    cands, ctx = _titles("a", "b")
    res = core.rank(cands, members=[members.TasteMember(Karte())], context=ctx)
    assert res["kept"][0] == "t1"
    assert _score(res["candidates"][0], "taste")["reason"] == "やわらかい色が好み"


def test_numbers_neutral_with_few_records_and_compares_same_features():
    cands, ctx = _titles("3つの理由", "書道の話")
    few = [{"kind": "title", "text": "1つ目", "ctr": 6.0}]
    row = core.rank(cands, context=ctx, metrics=few)["candidates"][0]
    assert _score(row, "numbers")["points"] == core.NEUTRAL and "少ない" in _score(row, "numbers")["reason"]
    past = [{"kind": "title", "text": "5つの話", "ctr": 8.0}, {"kind": "title", "text": "2回目の挑戦", "ctr": 7.0},
            {"kind": "title", "text": "書の話", "ctr": 3.0}, {"kind": "title", "text": "筆の話", "ctr": 2.0},
            {"kind": "short", "text": "無関係", "views": 100}]
    res = core.rank(cands, context=ctx, metrics=past)
    rows = {r["key"]: _score(r, "numbers") for r in res["candidates"]}
    assert rows["t0"]["points"] > rows["t1"]["points"]
    assert "数入りは過去2本で平均CTR 7.5%" in rows["t0"]["reason"]


def test_short_rules_block_over_60_seconds_and_reach_likes_hooks():
    cands, ctx = core.load_candidates({"kind": "short", "candidates": [
        {"key": "S1", "text": "テイク23", "seconds": 42, "hook": "失敗談", "catch": ["折れた筆", "芯を替えたら"]},
        {"key": "S2", "text": "長い話", "seconds": 75},
        {"key": "S3", "text": "普通の話", "seconds": 30, "starts_on_caption": False}]})
    res = core.rank(cands, context=ctx)
    rows = {r["key"]: r for r in res["candidates"]}
    assert "60秒を超えている" in rows["S2"]["blocked"] and not rows["S2"]["kept"]
    assert "ひと言で言える山（失敗談）" in _score(rows["S1"], "reach")["reason"]
    assert "字幕の出だしで始まらない" in _score(rows["S3"], "rules")["reason"]
    assert res["kept"][0] == "S1"


def test_short_rules_use_edit_standards_on_its_subtitles():
    side = {"segments": [{"start": 0.0, "end": 2.0, "text": "折れた筆を、替えた"}]}
    cands, ctx = core.load_candidates({"kind": "short", "candidates": [
        {"key": "S1", "text": "a", "seconds": 30, "subtitles": side}]})
    s = members.RulesMember().score(cands[0], ctx)
    assert "S01" in s.reason


def _thumbs(tmp_path, n=4):
    from PIL import Image
    out = []
    for i in range(n):
        p = tmp_path / f"cut_{i}.png"
        Image.new("RGB", (64, 36), (240, 230, 240)).save(p)
        out.append({"key": f"B{i}", "label": f"笑顔{i}", "path": str(p), "smile": 0.2 * i})
    return out


def test_thumbnail_names_must_match_and_question_fits_choice_pack(tmp_path):
    from subtitle_engine import choice_pack
    items = _thumbs(tmp_path)
    items.append({"key": "B9", "label": "名前違い", "path": items[0]["path"], "smile": 1.0, "names": ["ちがう名"]})
    cands, ctx = core.load_candidates({"kind": "thumbnail", "context": {"names": ["正しい名"]}, "candidates": items})
    res = core.rank(cands, context=ctx)
    assert "B9" in res["dropped"]
    assert res["kept"] == ["B3", "B2", "B1"]  # 笑顔の数値が高い順
    q = core.to_question(res, "thumb", "サムネはどれにしますか")
    assert q["kind"] == "image" and [o["key"] for o in q["options"]] == ["b3", "b2", "b1"]
    assert [o["council_key"] for o in q["options"]] == ["B3", "B2", "B1"]
    spec = {"title": "合成の回", "questions": [{"id": "thumb", "kind": "image", "title": "古い問い", "options": []},
                                              {"id": "scenes", "kind": "scenes", "title": "直したい場面は"}]}
    merged = core.merge_question(spec, q)
    assert [x["id"] for x in merged["questions"]] == ["thumb", "scenes"]
    choice_pack.check(merged)  # 選ぶ画面が読める形


def test_text_only_candidates_are_not_put_on_the_pick_screen():
    cands, ctx = _titles("a", "b", "c")
    with pytest.raises(ValueError, match="字だけ"):
        core.to_question(core.rank(cands, context=ctx), "title", "タイトルは")


def test_missing_thumbnail_file_is_blocked(tmp_path):
    cands, ctx = core.load_candidates({"kind": "thumbnail", "candidates": [
        {"key": "a", "path": str(tmp_path / "none.png")}]})
    assert members.RulesMember().score(cands[0], ctx).block


def test_record_appends_without_rewriting_and_keeps_dropped(tmp_path):
    cands, ctx = _titles("a", "b", "c", "d")
    res = core.rank(cands, context=ctx)
    log = tmp_path / "log"
    first = core.record(log, res, episode="合成の回")
    again = core.record(log, res, episode="合成の回")
    assert first["added"] and not again["added"]
    other = core.rank(cands, keep=2, context=ctx)
    core.record(log, other, episode="合成の回")
    lines = (log / core.LOG_NAME).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["result"]["dropped"] == ["t3"]
    with pytest.raises(ValueError, match="リポジトリの中"):
        core.record(REPO / "tmp_council", res)


def test_unknown_kind_and_duplicate_keys_are_refused():
    with pytest.raises(ValueError):
        core.load_candidates({"kind": "poster", "candidates": [{"key": "a"}]})
    with pytest.raises(ValueError):
        core.load_candidates({"kind": "title", "candidates": [{"key": "a"}, {"key": "a"}]})


def test_cli_rank_prints_reasons_records_and_writes_spec(tmp_path, capsys):
    items = _thumbs(tmp_path)
    (tmp_path / "c.json").write_text(json.dumps({"kind": "thumbnail", "candidates": items}, ensure_ascii=False),
                                     encoding="utf-8")
    (tmp_path / "spec.json").write_text(json.dumps({"questions": []}), encoding="utf-8")
    rc = council_cli.main(["rank", str(tmp_path / "c.json"), "--record", str(tmp_path / "log"),
                           "--spec", str(tmp_path / "spec.json"), "--qid", "thumb", "--question", "サムネは"])
    out = capsys.readouterr().out
    assert rc == 0 and "美麗さんに見せる 3 つ" in out and "番組の決まり係" in out
    spec = json.loads((tmp_path / "spec_council.json").read_text(encoding="utf-8"))
    assert len(spec["questions"][0]["options"]) == 3
    assert (tmp_path / "log" / core.LOG_NAME).exists()


# ---- 月1回の分析 ----

def _ev(i, by, kind, at, episode="回1", customer="合成書院", **kw):
    return vl.Event(id=f"e{by}{i}", at=at, by=by, kind=kind, customer=customer, episode=episode, **kw)


def _ledger(tmp_path):
    root = tmp_path / "voice"
    evs = []
    # 編集A: 前の月はゆっくり・取り消し多め、今月は速い
    for i in range(6):
        evs.append(_ev(i, "編集A", "undo" if i % 2 else "keep", f"2026-11-10T10:{i * 2:02d}:00+09:00", episode="回0"))
    for i in range(8):
        kind = "fix" if i < 3 else "keep"
        evs.append(_ev(10 + i, "編集A", kind, f"2026-12-05T10:00:{i * 10:02d}+09:00", text="上の" if kind == "fix" else "",
                       fix="上野" if kind == "fix" else ""))
    # 編集B: 今月だけ。カットの候補を残しがち・選ぶのに時間がかかる
    for i in range(4):
        evs.append(_ev(i, "編集B", "keep_cut", f"2026-12-06T09:0{i}:00+09:00", episode="回1"))
    for i in range(4):
        evs.append(_ev(10 + i, "編集B", "pick", f"2026-12-06T09:{10 + i * 2:02d}:00+09:00", episode="回1",
                       text="サムネは", fix=f"案{i}"))
    evs.append(_ev(20, "編集B", "comment", "2026-12-06T09:30:00+09:00", note="曲が大きい", about="音楽"))
    evs.append(_ev(21, "編集B", "comment", "2026-12-06T09:31:00+09:00", note="曲を変えたい", about="音楽"))
    vl.append(root, evs)
    return root


EPISODES = [
    {"episode": "回1", "customer": "合成書院", "date": "2026-12-06", "days": 8, "versions": 3, "to_check": 45,
     "work_minutes": {"編集A": 10, "編集B": 9}},
    {"episode": "回2", "customer": "合成書院", "date": "2026-12-20", "work_minutes": {"編集A": 7, "編集B": None}},
    {"episode": "回X", "customer": "合成書院", "date": "2026-11-20", "days": 12},
]


def test_monthly_does_not_mix_people(tmp_path):
    rep = monthly.build(_ledger(tmp_path), "2026-12", EPISODES)
    people = {p["person"]: p for p in rep["people"]}
    assert set(people) == {"編集A", "編集B"}
    a, b = people["編集A"], people["編集B"]
    assert a["count"] == 8 and b["count"] == 10  # 前の月の声は今月に入れない
    assert "このまま" in a["kinds"] and "残す" not in a["kinds"]
    assert "残す" in b["kinds"] and "直した" not in b["kinds"]
    assert a["fix_rate"] == 0.375 and b["fix_rate"] is None
    assert [m["episode"] for m in a["work_minutes"]] == ["回1", "回2"]
    assert all(c["id"].startswith("e編集B") for c in b["comments"]) and not a["comments"]
    assert rep["overall"]["voices"] == 18


def test_monthly_does_not_invent_missing_numbers(tmp_path):
    rep = monthly.build(_ledger(tmp_path), "2026-12", EPISODES)
    eps = {r["episode"]: r for r in rep["overall"]["episodes"]}
    assert set(eps) == {"回1", "回2"}  # 11月の回は入れない
    assert eps["回1"]["work_minutes_total"] == 19 and eps["回1"]["within_target"] is False
    two = eps["回2"]
    assert two["days"] is None and two["versions"] is None and two["to_check"] is None
    assert two["work_minutes_total"] is None and two["within_target"] is None  # 1人分が空なので合計を作らない
    assert rep["overall"]["episodes_within_target"] == 0 and rep["overall"]["episodes_with_minutes"] == 1
    md = monthly.to_markdown(rep)
    assert "| 回2 | 2026-12-20 | — | — | — | — | — |" in md
    empty = monthly.build(tmp_path / "none", "2026-12")
    assert empty["people"] == [] and empty["overall"]["episodes_within_target"] is None


def test_monthly_growth_and_slow_parts_per_person(tmp_path):
    rep = monthly.build(_ledger(tmp_path), "2026-12", EPISODES)
    people = {p["person"]: p for p in rep["people"]}
    a, b = people["編集A"], people["編集B"]
    assert any("1件を決める間が 120秒 → 10秒" in s for s in a["better"])
    assert any("取り消しの割合が 50% → 0%" in s for s in a["better"])
    assert any("1本の作業時間が 10分 → 7分" in s for s in a["better"])
    assert b["better"] == ["比べる前の記録がまだありません"]
    assert any("「選んだ」は1件に 120秒" in s for s in b["slower"])


def test_monthly_proposals_have_evidence_and_leave_the_decision_to_kitahara(tmp_path):
    rep = monthly.build(_ledger(tmp_path), "2026-12", EPISODES)
    props = rep["proposals"]
    assert props and all(p["decide"] == "北原さん" and p["evidence"] and p["why"] for p in props)
    targets = " ".join(p["target"] for p in props)
    assert "辞書" in targets and "カットの候補" in targets and "評議会" in targets
    fix = next(p for p in props if "辞書" in p["target"])
    assert sorted(fix["evidence"]) == ["e編集A10", "e編集A11", "e編集A12"]
    assert any("合計 19分" in p["why"] for p in props)
    assert any("要確認が 45 件" in p["why"] for p in props)
    assert any("「音楽」に 2 件" in p["why"] for p in props)


def test_monthly_writes_light_html_and_never_overwrites(tmp_path):
    root = _ledger(tmp_path)
    vl.append(root, [_ev(99, "<b>x</b>", "keep", "2026-12-07T10:00:00+09:00")])
    rep = monthly.build(root, "2026-12", EPISODES)
    out = tmp_path / "out"
    files = monthly.write(rep, out)
    page = Path(files["growth.html"]).read_text(encoding="utf-8")
    assert "width=device-width" in page and "background:#fff" in page
    assert "<b>x</b>" not in page and "&lt;b&gt;x&lt;/b&gt;" in page
    assert "上手くなったこと" in page and "時間がかかっていること" in page
    again = monthly.write(rep, out)
    assert again["growth.html"].endswith("growth_2026-12_2.html")
    assert Path(files["monthly.json"]).exists() and Path(again["monthly.md"]).exists()
    with pytest.raises(ValueError, match="リポジトリの中"):
        monthly.write(rep, REPO / "tmp_monthly")


def test_monthly_cli(tmp_path, capsys):
    root = _ledger(tmp_path)
    (tmp_path / "eps.json").write_text(json.dumps(EPISODES, ensure_ascii=False), encoding="utf-8")
    rc = monthly.main(["report", str(root), "--month", "2026-12", "--out", str(tmp_path / "out"),
                       "--episodes", str(tmp_path / "eps.json")])
    assert rc == 0 and "人 2 人" in capsys.readouterr().out
    assert monthly.main(["report", str(root), "--month", "12月", "--out", str(tmp_path / "out")]) == 1


def test_a_voice_in_the_first_morning_belongs_to_the_new_month():
    """選ぶ画面の記録は UTC。日本時間 1/1 の朝1時の声を 12 月に数えない。"""
    assert monthly._month_of("2026-12-31T16:00:00.000Z") == "2027-01"
    assert monthly._month_of("2026-12-31T14:59:00.000Z") == "2026-12"
    assert monthly._month_of("2026-12-31T23:00:00+09:00") == "2026-12"
    assert monthly._month_of("2026-12-31") == "2026-12"
