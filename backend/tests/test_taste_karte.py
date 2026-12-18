"""好みカルテ（生の声の台帳から作る派生物）。

段取り4（2026-12-16〜）: 編集した人の選び方を、消さずに足した記録から人ごとに数え、次の回の候補の並びと
既定の答えに効かせる。1回学習したら記録が消えた失敗（D-44）を繰り返さないよう、台帳は読むだけ。
台帳はすべて合成（生の言葉は入れない）。
"""
import json
from datetime import date
from pathlib import Path

import pytest
from soul import taste_karte as tk
from soul import voice_ledger as vl

TODAY = date(2026, 12, 20)


def _fix(n, by="美麗", text="今日は、いい日です。", fix="今日は　いい日です", at="2026-12-17", ep="第2回", **kw):
    return vl.Event(id=f"{by}-f{n}", at=f"{at}T08:00:00+09:00", by=by, kind="fix", episode=ep, cap=n, text=text,
                    fix=fix, **kw)


def _keep(n, by="美麗", at="2026-12-17", ep="第2回"):
    return vl.Event(id=f"{by}-k{n}", at=f"{at}T08:00:00+09:00", by=by, kind="keep", episode=ep, cap=n, text="はい")


def _cut(n, kind="cut", why="撮り直す前のオープニング（1回分）", by="美麗", at="2026-12-17", ep="第2回"):
    note = ("カット候補: " if kind == "cut" else "カット候補を残す: ") + why
    return vl.Event(id=f"{by}-c{n}-{kind}", at=f"{at}T09:00:00+09:00", by=by, kind=kind, episode=ep, cap=100 + n,
                    note=note)


def _pick(n, option, label, q="thumb", by="美麗", at="2026-12-17", ep="第2回"):
    return vl.Event(id=f"{by}-p{n}", at=f"{at}T10:{n:02d}:00+09:00", by=by, kind="pick", episode=ep,
                    text="サムネはどれにしますか", fix=label, about=q, extra={"q": q, "option": option})


THUMBS = [{"key": "a", "label": "笑顔", "features": {"表情": "笑顔", "明るさ": 0.8}},
          {"key": "b", "label": "書く手", "features": {"表情": "真顔", "明るさ": 0.4}},
          {"key": "c", "label": "二人", "features": {"表情": "真顔", "明るさ": 0.5}}]


def _spec(ep):
    return {"episode": ep, "questions": [{"id": "thumb", "kind": "image", "title": "サムネ", "options": THUMBS}]}


# ── 直し方の型 ──

@pytest.mark.parametrize("text,fix,note,want", [
    ("今日は、いい日です。", "今日は　いい日です", "", ["punct"]),
    ("えー今日はいい日", "今日はいい日", "", ["filler"]),
    ("それから今日はいい日", "今日はいい日", "", ["connective"]),
    ("まなぶことが多い", "学ぶことが多い", "", ["to_kanji"]),
    ("学ぶことが多い", "まなぶことが多い", "", ["to_kana"]),
    ("やってるんです", "やっているんです", "", ["formal"]),
    ("やっているんです", "やってるんです", "", ["spoken"]),
    ("書は人なりと言います", "人柄が字に出るのです", "", ["paraphrase"]),
    ("今日は\nいい日です", "今日はいい\n日です", "", ["line"]),
    ("山田太朗先生です", "山田太郎先生です", "", ["mishear"]),
    ("同じ字", "同じ字", "", []),
    ("書は人なり", "書は人なり！", "意訳案から", ["paraphrase"]),
])
def test_classify_fix(text, fix, note, want):
    assert tk.classify_fix(text, fix, note) == want


def test_cut_reason_reads_the_note_written_by_the_screen():
    assert tk.cut_reason("カット候補: 撮り直す前のオープニング（2回分）") == "retake"
    assert tk.cut_reason("カット候補を残す: 「オッケーです」の後の撮影外のやり取り") == "after_ok"
    assert tk.cut_reason("カット希望") == "self"
    assert tk.cut_reason("") == "other"


# ── 消さずに足す ──

def test_building_reads_the_ledger_and_never_changes_it(tmp_path):
    vl.append(tmp_path, [_fix(1), _fix(2), _keep(3)])
    path = vl.ledger_path(tmp_path, vl.DEFAULT_CUSTOMER, "美麗")
    before = path.read_bytes()
    k1 = tk.build(vl.read_all(tmp_path), person="美麗", today=TODAY)
    assert path.read_bytes() == before                       # 台帳は1バイトも変わらない
    assert tk.build(vl.read_all(tmp_path), person="美麗", today=TODAY) == k1  # 何度でも同じに作り直せる
    # 声が足されたら、カルテはその分も入れて作り直される（前の記録も残ったまま）
    vl.append(tmp_path, [_fix(4)])
    k2 = tk.build(vl.read_all(tmp_path), person="美麗", today=TODAY)
    assert path.read_bytes().startswith(before)
    assert k2["source"]["events"] == 4 and k2["captions"]["fixed"] == 3
    assert k2["source"]["ids_sha1"] != k1["source"]["ids_sha1"]


def test_every_tendency_carries_the_records_it_came_from():
    k = tk.build([_fix(1), _fix(2, ep="第3回"), _cut(5), _pick(1, "a", "笑顔")], person="美麗", today=TODAY,
                 choices=[_spec("第2回")])
    punct = k["captions"]["patterns"][0]
    assert punct["type"] == "punct" and punct["rules"] == ["S01"]
    assert [(e["id"], e["episode"], e["kind"]) for e in punct["evidence"]] == [
        ("美麗-f1", "第2回", "直した"), ("美麗-f2", "第3回", "直した")]
    assert all(e["at"].startswith("2026-12-17") for e in punct["evidence"])
    assert k["cuts"]["reasons"][0]["evidence"][0]["id"] == "美麗-c5-cut"
    assert k["picks"]["thumb"]["evidence"][0]["id"] == "美麗-p1"


def test_only_the_last_answer_of_a_caption_counts_and_undo_removes_it():
    evs = [_fix(1), vl.Event(id="u1", at="2026-12-17T08:30:00+09:00", by="美麗", kind="undo", episode="第2回", cap=1),
           _keep(2), _fix(2, at="2026-12-18")]
    k = tk.build(evs, person="美麗", today=TODAY)
    assert (k["captions"]["fixed"], k["captions"]["kept"]) == (1, 0)
    assert k["source"]["events"] == 4                         # 記録は全部数える（消さない）


# ── 人を混ぜない ──

def test_people_and_customers_are_never_mixed():
    evs = [_fix(n) for n in range(6)] + [_keep(n, by="北原") for n in range(6)]
    evs += [vl.Event(id="x1", at="2026-12-17", by="美麗", kind="keep", customer="別のお客様", cap=1)]
    birei = tk.build(evs, person="美麗", today=TODAY)
    kita = tk.build(evs, person="北原", today=TODAY)
    other = tk.build(evs, person="美麗", customer="別のお客様", today=TODAY)
    assert (birei["captions"]["fixed"], birei["captions"]["kept"]) == (6, 0)
    assert (kita["captions"]["fixed"], kita["captions"]["kept"]) == (0, 6)
    assert (other["captions"]["fixed"], other["captions"]["kept"]) == (0, 1)
    every = tk.build_all(evs, today=TODAY)
    assert [(x["customer"], x["person"]) for x in every] == [("別のお客様", "美麗"), ("美麗書院", "北原"),
                                                             ("美麗書院", "美麗")]
    assert every[2] == birei                                  # 全員分は1人分を並べただけ


# ── 少ない記録では言い切らない・新しい記録ほど重い ──

def test_few_records_do_not_speak_strongly():
    one = tk.build([_fix(1), _cut(5)], person="美麗", today=TODAY)
    p = one["captions"]["patterns"][0]
    assert p["share"] == 1.0 and p["word"] == "まだ言い切れない" and p["confidence"] < 0.4
    assert one["cuts"]["reasons"][0]["cut_rate"] < 1.0       # 1件で 100% と言わない
    assert tk.suggest_default(one, {"text": "今日は、いい日。", "options": [{"t": "今日は　いい日"}]}) is None
    assert tk.suggest_default(one, {"kind": "cut", "why": "撮り直す前のオープニング"}) is None
    many = tk.build([_fix(n) for n in range(10)] + [_cut(n) for n in range(5)], person="美麗", today=TODAY)
    assert many["captions"]["patterns"][0]["word"] == "はっきり"
    d = tk.suggest_default(many, {"text": "今日は、いい日。", "options": [{"t": "今日は、よい日。"}, {"t": "今日は　いい日"}]})
    assert d["answer"] == "option" and d["option"] == 1 and d["pattern"] == "punct" and d["rules"] == ["S01"] and d["evidence"]
    # どちらの候補も同じ型（句読点を外す）なら決めない
    assert tk.suggest_default(many, {"text": "今日は、いい日。",
                                     "options": [{"t": "今日は　いい日です"}, {"t": "今日は　いい日"}]}) is None
    c = tk.suggest_default(many, {"kind": "cut", "why": "撮り直す前のオープニング（2回分）"})
    assert c["answer"] == "cut" and c["rules"] == ["S32"]


def test_newer_records_weigh_more():
    assert tk.age_weight("2026-12-20", TODAY, 90) == 1.0
    assert tk.age_weight("2026-09-21", TODAY, 90) == pytest.approx(0.5)
    # 古い回はいつも残していた、最近は切る → 既定は「切る」に傾く
    evs = [_cut(n, kind="keep_cut", at="2026-03-01") for n in range(5)] + [_cut(10 + n) for n in range(5)]
    k = tk.build(evs, person="美麗", today=TODAY, cfg=tk.load_config() | {"half_life_days": 60})
    row = k["cuts"]["reasons"][0]
    assert (row["cut"], row["keep"]) == (5, 5) and row["cut_rate"] > 0.75
    same = tk.build(evs, person="美麗", today=TODAY, cfg=tk.load_config() | {"half_life_days": 0})
    assert same["cuts"]["reasons"][0]["cut_rate"] == 0.5      # 半減期 0 は重さを付けない（同じ重さ）


# ── 候補に効かせる口: カルテが無いときは今までと同じ ──

def test_without_a_karte_everything_stays_as_before():
    cands = [dict(o) for o in THUMBS]
    assert tk.rank_candidates(None, cands, "thumb") == cands
    assert tk.rank_candidates({}, cands, "thumb") == cands
    assert tk.suggest_default(None, {"why": "撮り直す前"}) is None
    sheet = {"captions": [{"i": 0, "t": "今日は、いい日"}], "flags": [{"i": 0, "options": [{"t": "a"}, {"t": "b"}]}],
             "cuts": [{"id": "cut1", "why": "撮り直す前のオープニング"}]}
    assert tk.apply_to_sheet(None, sheet) == sheet
    spec = _spec("第2回")
    assert tk.apply_to_choices(None, spec) == spec


def test_picks_reorder_the_next_candidates_by_what_was_chosen():
    evs = [_pick(1, "a", "笑顔", ep="第2回"), _pick(2, "a", "笑顔", ep="第3回"), _pick(3, "a", "笑顔", ep="第4回")]
    k = tk.build(evs, person="美麗", today=TODAY, choices=[_spec(e) for e in ("第2回", "第3回", "第4回")])
    sec = k["picks"]["thumb"]
    assert sec["n"] == 3 and sec["tags"]["表情=笑顔"] > 0 and sec["numeric"]["明るさ"] > 0
    nxt = [{"key": "x", "label": "暗い真顔", "features": {"表情": "真顔", "明るさ": 0.2}},
           {"key": "y", "label": "明るい笑顔", "features": {"表情": "笑顔", "明るさ": 0.9}}]
    assert [c["key"] for c in tk.rank_candidates(k, nxt, "thumb")] == ["y", "x"]
    assert [c["key"] for c in nxt] == ["x", "y"]              # 元の列は変えない
    # 違う問い（曲）には効かない
    assert tk.rank_candidates(k, nxt, "music") == nxt
    # 1回だけの答えでは並びを変えない
    k1 = tk.build(evs[:1], person="美麗", today=TODAY, choices=[_spec("第2回")])
    assert tk.rank_candidates(k1, nxt, "thumb") == nxt
    # 選ぶ画面の問いにも当てられる
    out = tk.apply_to_choices(k, {"questions": [{"id": "thumb", "options": nxt}]})
    assert [o["key"] for o in out["questions"][0]["options"]] == ["y", "x"]


def test_an_outside_scorer_plugs_in_for_music():
    """曲の好みの推定（#119 の taste_model）がマージされたら、点を返す関数として渡してつなぐ。"""
    songs = [{"key": "a", "label": "静か"}, {"key": "b", "label": "華やか"}]
    ranked = tk.rank_candidates(None, songs, "music", scorer=lambda c: 1.0 if c["key"] == "b" else 0.0)
    assert [s["key"] for s in ranked] == ["b", "a"]
    out = tk.apply_to_choices(None, {"questions": [{"id": "music", "options": songs}]},
                              scorers={"music": lambda c: 1.0 if c["key"] == "b" else 0.0})
    assert [o["key"] for o in out["questions"][0]["options"]] == ["b", "a"]


def test_apply_to_sheet_adds_defaults_and_orders_options():
    k = tk.build([_fix(n) for n in range(8)] + [_cut(n) for n in range(5)], person="美麗", today=TODAY)
    sheet = {"captions": [{"i": 0, "t": "今日は、いい日。"}],
             "flags": [{"i": 0, "options": [{"t": "今日は、よい日。"}, {"t": "今日は　いい日"}]}],
             "cuts": [{"id": "cut1", "why": "撮り直す前のオープニング（1回分）"}, {"id": "cut2", "why": "脱線"}]}
    out = tk.apply_to_sheet(k, sheet)
    assert [o["t"] for o in out["flags"][0]["options"]] == ["今日は　いい日", "今日は、よい日。"]
    assert out["flags"][0]["default"]["option"] == 0
    assert out["cuts"][0]["default"]["answer"] == "cut" and "default" not in out["cuts"][1]
    assert "default" not in sheet["flags"][0]                 # 元の控えは変えない


def test_pick_without_question_file_uses_the_chosen_label():
    evs = [_pick(1, "a", "笑顔", ep="第2回"), _pick(2, "a", "笑顔", ep="第3回")]
    k = tk.build(evs, person="美麗", today=TODAY)
    assert k["picks"]["thumb"]["tags"] == {"label=笑顔": pytest.approx(0.5, abs=0.01)}
    nxt = [{"key": "x", "label": "書く手"}, {"key": "y", "label": "笑顔"}]
    assert [c["key"] for c in tk.rank_candidates(k, nxt, "thumb")] == ["y", "x"]


# ── CLI と外への口 ──

def test_cli_build_show_apply(tmp_path, capsys):
    root = tmp_path / "voice"
    vl.append(root, [_fix(n) for n in range(8)] + [_cut(n) for n in range(5)]
              + [vl.Event(id="cm", at="2026-12-17", by="美麗", kind="comment", note="（合成）", about="サムネ")])
    out = tmp_path / "karte" / "美麗.json"
    assert tk.main(["build", str(root), "--who", "美麗", "--out", str(out), "--today", "2026-12-20"]) == 0
    k = json.loads(out.read_text(encoding="utf-8"))
    assert k["kind"] == tk.KIND and k["comments"] == {"サムネ": 1}
    assert "（合成）" not in out.read_text(encoding="utf-8")   # ひとことの中身は写さない
    capsys.readouterr()
    assert tk.main(["show", str(out)]) == 0
    text = capsys.readouterr().out
    assert "句読点を外す（S01）" in text and "既定は「切る」" in text and "決めるのは人" in text
    sheet = tmp_path / "sheet.json"
    sheet.write_text(json.dumps({"captions": [], "flags": [], "cuts": [{"id": "c", "why": "撮り直す前のオープニング"}]}),
                     encoding="utf-8")
    assert tk.main(["apply", str(out), str(sheet), "--out", str(tmp_path / "s2.json")]) == 0
    assert json.loads((tmp_path / "s2.json").read_text(encoding="utf-8"))["cuts"][0]["default"]["answer"] == "cut"


def test_cli_refuses_to_mix_customers_and_to_write_inside_the_repo(tmp_path, capsys):
    root = tmp_path / "voice"
    vl.append(root, [_keep(1), vl.Event(id="x1", at="2026-12-17", by="美麗", kind="keep", customer="別のお客様", cap=1)])
    assert tk.main(["build", str(root), "--who", "美麗"]) == 1
    assert "--customer" in capsys.readouterr().err
    assert tk.main(["build", str(root), "--who", "美麗", "--customer", "美麗書院",
                    "--out", str(tk.REPO / "backend" / "data" / "karte.json")]) == 1
    assert "リポジトリの中" in capsys.readouterr().err


def test_prereview_karte_option_changes_nothing_without_strong_tendencies(tmp_path):
    from subtitle_engine import prereview
    sidecar = {"ranges": [[0.0, 20.0]], "segments": [{"start": 0.0, "end": 3.0, "text": "山田先生です"},
                                                       {"start": 3.0, "end": 6.0, "text": "脳卒中"}]}
    sheet = {"run": "r", "label": "l", "video": "v.mp4", "captions": [], "flags": [
        {"i": 1, "score": 4, "why": "x", "by": ["音声認識"], "tier": 2, "options": [{"t": "脳外科", "by": ["音声認識"]}]}]}
    files = {}
    for name, data in (("sc", sidecar), ("sh", sheet), ("rd", {"items": [], "cuts": []})):
        files[name] = tmp_path / f"{name}.json"
        files[name].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    weak = tmp_path / "weak.json"
    weak.write_text(json.dumps(tk.build([_fix(1)], person="美麗", today=TODAY), ensure_ascii=False), encoding="utf-8")

    def run(*extra):
        out = tmp_path / f"out{len(extra)}.json"
        assert prereview.main(["--sidecar", str(files["sc"]), "--sheet", str(files["sh"]), "--reading", str(files["rd"]),
                               "--out-sidecar", str(tmp_path / "osc.json"), "--out-sheet", str(out),
                               "--out-log", str(tmp_path / "log.json"), *extra]) == 0
        return json.loads(out.read_text(encoding="utf-8"))

    assert run("--karte", str(weak)) == run()


def test_choice_pack_keeps_features_for_the_karte(tmp_path):
    from subtitle_engine import choice_pack as cp
    for n in ("a.png", "b.png"):
        (tmp_path / n).write_bytes(b"x")
    spec = {"questions": [{"id": "thumb", "kind": "image", "title": "サムネ", "options": [
        {"key": "a", "label": "笑顔", "path": "a.png", "features": {"表情": "笑顔"}, "tags": ["明るい"]},
        {"key": "b", "label": "書く手", "path": "b.png"}]}]}

    def fake(cmd):
        Path(cmd[-1]).write_bytes(b"x")

    doc = json.loads(cp.make(spec, tmp_path / "out", base=tmp_path, run=fake).read_text(encoding="utf-8"))
    a, b = doc["questions"][0]["options"]
    assert a["features"] == {"表情": "笑顔"} and a["tags"] == ["明るい"] and "features" not in b


def test_text_options_match_by_id_and_slider_answers_are_not_counted_as_picks():
    titles = [{"id": "t1", "text": "書は人なり", "tags": ["格言"]}, {"id": "t2", "text": "字が変わると人生が変わる"}]
    spec = {"episode": "第2回", "questions": [{"id": "title", "kind": "text", "title": "タイトル", "options": titles}]}
    text_pick = vl.Event(id="美麗-t1", at="2026-12-17T10:00:00+09:00", by="美麗", kind="pick", episode="第2回",
                         text="タイトルはどれにしますか", fix="書は人なり", about="title",
                         extra={"q": "title", "option": "t1", "answer": {"pick": "t1"}})
    slider = vl.Event(id="美麗-s1", at="2026-12-17T10:01:00+09:00", by="美麗", kind="pick", episode="第2回",
                      text="切る強さ", fix="60", about="cut_level", extra={"q": "cut_level", "answer": {"value": 60}})
    k = tk.build([text_pick, slider], person="美麗", today=TODAY, choices=[spec])
    assert k["picks"]["title"]["evidence"][0]["id"] == "美麗-t1"
    assert "格言" in json.dumps(k["picks"]["title"], ensure_ascii=False)
    assert "cut_level" not in k["picks"]


def _shelf():
    songs = [{"id": "piano", "roles": ["op"], "tags": ["ピアノ", "静か"],
              "features": {"bpm": 80, "brightness": 0.4, "density": 0.3, "steadiness": 0.8, "dynamics_db": 3}},
             {"id": "taiko", "roles": ["op"], "tags": ["和楽器", "壮大"],
              "features": {"bpm": 130, "brightness": 0.7, "density": 0.8, "steadiness": 0.6, "dynamics_db": 9}},
             {"id": "pop", "roles": ["op"], "tags": ["ギター", "華やか"],
              "features": {"bpm": 120, "brightness": 0.8, "density": 0.6, "steadiness": 0.7, "dynamics_db": 6}}]
    return {"songs": songs}


def test_music_likes_from_the_pair_answers_reorder_the_music_question(tmp_path):
    """#119 の作り直し（2026-12-19）: 二択で学んだ曲の好みを、選ぶ画面の問い music の並びに足す。"""
    from program_package import taste_model as tm
    answers = [{"topic": "op", "a": "piano", "b": "taiko", "pick": "a", "at": "2026-12-01"}] * 4
    sc = tm.scorer(_shelf(), answers, "op")
    assert sc({"song": "piano"}) > sc({"song": "taiko"})
    assert sc({"label": "名前だけ"}) == 0.0
    # 棚に無い曲も、特徴と印から見込む（ピアノ・静かな曲が上）
    new_piano = {"key": "n1", "tags": ["ピアノ"], "features": {"bpm": 78}}
    new_taiko = {"key": "n2", "tags": ["和楽器"], "features": {"bpm": 135}}
    assert sc(new_piano) > sc(new_taiko)
    # 答えが無ければ全部 0 で、元の並びのまま
    assert tm.scorer(_shelf(), [], "op")({"song": "piano"}) == 0.0

    spec = {"questions": [{"id": "thumb", "options": [{"key": "a"}, {"key": "b"}]},
                          {"id": "music", "options": [{"key": "1", "song": "taiko"}, {"key": "2", "song": "pop"},
                                                      {"key": "3", "song": "piano"}]}]}
    for name, obj in (("karte.json", {}), ("spec.json", spec), ("shelf.json", _shelf()), ("ans.json", answers)):
        (tmp_path / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out.json"
    assert tk.main(["apply", str(tmp_path / "karte.json"), str(tmp_path / "spec.json"), "--out", str(out),
                    "--music-shelf", str(tmp_path / "shelf.json"), "--music-answers", str(tmp_path / "ans.json")]) == 0
    got = json.loads(out.read_text(encoding="utf-8"))["questions"]
    assert [o["key"] for o in got[0]["options"]] == ["a", "b"]          # 曲以外の問いは変えない
    keys = [o["key"] for o in got[1]["options"]]
    assert keys[0] == "3" and keys.index("3") < keys.index("1")         # ピアノが和楽器より上
    # 片方だけ渡したら止める
    assert tk.main(["apply", str(tmp_path / "karte.json"), str(tmp_path / "spec.json"), "--out", str(out),
                    "--music-shelf", str(tmp_path / "shelf.json")]) == 1
