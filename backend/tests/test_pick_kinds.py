"""選ぶ画面の新しい問いの型（文字の案・スライダー・テンプレート選び）と、カットの強さのスライダー。

2026-12-16 北原さん「予定は全て前倒しで」。評議会のタイトルの候補を文字の案で、カットの候補を
まとめて決める強さをスライダーで、番組の型をテンプレートの絵で、美麗さんがスマホで選べるようにした。
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import cut_plan
import pytest
from PIL import Image
from soul import voice_ledger as vl
from subtitle_engine import choice_pack as cp
from subtitle_engine import choice_template as ct

PICK_HTML = Path(__file__).resolve().parents[2] / ".claude" / "skills" / "caption-review" / "pick.html"


def _text_q(**kw):
    q = {"id": "title", "kind": "text", "title": "タイトルはどれにしますか", "hint": "案から選ぶ",
         "options": [{"id": "t1", "text": "書は人なり", "note": "評議会の一番"}, {"id": "t2", "text": "筆でつなぐ縁"}],
         "allow_free": True}
    q.update(kw)
    return q


def _slider_q(**kw):
    q = {"id": "cut_level", "kind": "slider", "title": "どこまで切りますか", "min": 0, "max": 100, "step": 5,
         "default": 50, "unit": "%", "labels": {"0": "切らない", "100": "強く切る"},
         "preview": [{"at": 0, "text": "切りません"}, {"at": 50, "text": "約12分になります"}]}
    q.update(kw)
    return q


# ── check（形を確かめる）──

def test_check_accepts_text_and_slider():
    cp.check({"questions": [_text_q(), _slider_q()]})
    cp.check({"questions": [_text_q(options=[{"id": "t1", "text": "ひとつだけ"}])]})  # allow_free なら1つから


@pytest.mark.parametrize("q, msg", [
    (_text_q(allow_free=False, options=[{"id": "t1", "text": "a"}]), "2つ以上"),
    (_text_q(options=[{"id": "t1", "text": "a"}, {"id": "t1", "text": "b"}]), "重なって"),
    (_text_q(options=[{"id": "T1", "text": "a"}, {"id": "t2", "text": "b"}]), "重なって"),
    (_text_q(options=[{"id": "t1", "text": " "}, {"id": "t2", "text": "b"}]), "text がありません"),
    (_text_q(options=[{"id": "t1", "text": "あ" * 201}, {"id": "t2", "text": "b"}]), "長すぎ"),
    (_text_q(options=[{"id": "t1", "text": "a", "path": "x.png"}, {"id": "t2", "text": "b"}]), "path"),
    (_text_q(allow_free="yes"), "allow_free"),
    (_slider_q(min=100, max=0), "min < max"),
    (_slider_q(step=0), "min < max"),
    (_slider_q(step=7), "割り切れません"),
    (_slider_q(default=52), "default"),
    (_slider_q(default=120), "default"),
    (_slider_q(max="100"), "数で"),
    (_slider_q(default=True), "数で"),
    (_slider_q(labels={"150": "はみ出し"}), "labels"),
    (_slider_q(labels={"50": ""}), "labels"),
    (_slider_q(preview=[{"at": 50}]), "preview"),
    (_slider_q(preview=[{"at": -5, "text": "x"}]), "preview"),
    (_slider_q(options=[{"key": "a"}]), "要りません"),
])
def test_check_refuses_bad_text_and_slider(q, msg):
    with pytest.raises(ValueError, match=msg):
        cp.check({"questions": [q]})


def test_image_template_must_name_the_template():
    q = {"id": "template", "kind": "image", "title": "テンプレートは",
         "options": [{"key": "a", "label": "a", "path": "a.png", "template": ""},
                     {"key": "b", "label": "b", "path": "b.png", "template": "nhk_documentary"}]}
    with pytest.raises(ValueError, match="template"):
        cp.check({"questions": [q]})


# ── make（text と slider は素材を書き出さず、そのまま入れる）──

def test_make_puts_text_and_slider_as_they_are(tmp_path):
    calls = []
    spec = {"title": "上野さんの回", "questions": [_text_q(), _slider_q()]}
    doc = json.loads(cp.make(spec, tmp_path / "out", base=tmp_path, run=calls.append).read_text(encoding="utf-8"))
    assert calls == []  # ffmpeg は呼ばない
    assert doc["questions"] == spec["questions"]
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [cp.CHOICES]


def test_upload_skips_text_options(tmp_path, monkeypatch):
    out = tmp_path / "out"
    cp.make({"questions": [_text_q(), _slider_q()]}, out)
    put = []
    monkeypatch.setattr(cp.rp, "access_token", lambda: "tok")
    monkeypatch.setattr(cp, "_put", lambda token, pack, name, data, mime: put.append(name) or "fid")
    cp.upload(out, "PACK")
    assert put == [cp.CHOICES]  # 置くのは問いの控えだけ
    doc = json.loads((out / cp.CHOICES).read_text(encoding="utf-8"))
    assert [o["id"] for o in doc["questions"][0]["options"]] == ["t1", "t2"]  # 案の id を Drive の id で上書きしない


# ── テンプレートの問い ──

def test_template_question_draws_samples_and_passes_check(tmp_path):
    q = ct.template_question(tmp_path)
    assert q["kind"] == "image" and q["title"] == ct.TITLE
    ids = [o["template"] for o in q["options"]]
    assert ids == list(ct.PRODUCTION_TEMPLATES)
    assert all(o["key"] == o["template"] for o in q["options"])
    assert not any(o.get("note") for o in q["options"])  # 字幕が無ければおすすめは付けない
    for o in q["options"]:
        with Image.open(o["path"]) as im:
            assert im.size == ct.SIZE
            # 背景は薄い色（北原さんの好み: 暗い背景にしない）
            assert sum(im.getpixel((im.width - 5, 5))) > 600
    cp.check({"questions": [q]})


def test_template_question_uses_stills_and_recommendation(tmp_path):
    still = tmp_path / "nhk.png"
    Image.new("RGB", (64, 36), "white").save(still)
    segs = [{"text": "ささやき", "start": i * 20.0, "end": i * 20.0 + 1.0} for i in range(10)]
    q = ct.template_question(tmp_path / "out", segments=segs, total_sec=200, stills={"nhk_documentary": str(still)})
    first = q["options"][0]
    assert first.get("note") == ct.RECOMMENDED_NOTE
    assert sum(1 for o in q["options"] if o.get("note")) == 1
    nhk = next(o for o in q["options"] if o["template"] == "nhk_documentary")
    assert nhk["path"] == str(still)
    assert not (tmp_path / "out" / "template_nhk_documentary.png").exists()
    doc = json.loads(cp.make({"questions": [q]}, tmp_path / "pack", run=lambda c: Path(c[-1]).write_bytes(b"j"))
                     .read_text(encoding="utf-8"))
    assert {o["template"] for o in doc["questions"][0]["options"]} == set(ct.PRODUCTION_TEMPLATES)
    assert "path" not in json.dumps(doc)


def test_template_question_limits_to_named_templates(tmp_path):
    q = ct.template_question(tmp_path, templates=["hikakin_vlog", "nhk_documentary", "nope"])
    assert [o["key"] for o in q["options"]] == ["hikakin_vlog", "nhk_documentary"]
    with pytest.raises(ValueError, match="ありません"):
        ct.template_question(tmp_path, templates=["nope"])


# ── カットの強さのスライダー ──

CANDS = [
    {"id": "cut1", "s": 0.0, "e": 60.0, "first": 0, "last": 9, "rec": "cut", "auto": True, "why": "撮り直す前"},
    {"id": "cut2", "s": 300.0, "e": 330.0, "first": 50, "last": 55, "rec": "cut", "why": "言い直し"},
    {"id": "cut3", "s": 500.0, "e": 590.0, "first": 80, "last": 90, "rec": "ask", "why": "脱線"},
    {"id": "cut4", "s": 900.0, "e": 960.0, "first": 120, "last": 130, "rec": "keep", "why": "おまけ"},
]
TOTAL = 1200.0  # 20分


def test_slider_ends_cut_nothing_or_everything():
    assert cut_plan.resolve_cuts(CANDS, 0) == []
    assert set(cut_plan.resolve_cuts(CANDS, 100)) == {"cut1", "cut2", "cut3", "cut4"}
    assert cut_plan.slider_length(CANDS, TOTAL, 0) == TOTAL
    assert cut_plan.slider_length(CANDS, TOTAL, 100) == TOTAL - 240


def test_slider_cuts_the_surest_first_and_length_shrinks():
    assert cut_plan.resolve_cuts(CANDS, 25) == ["cut1"]  # 自動の候補（S32）が一番先
    assert cut_plan.resolve_cuts(CANDS, 50) == ["cut1", "cut2"]
    assert cut_plan.resolve_cuts(CANDS, 75) == ["cut1", "cut2", "cut3"]
    lengths = [cut_plan.slider_length(CANDS, TOTAL, v) for v in range(0, 101, 5)]
    assert lengths == sorted(lengths, reverse=True)
    assert cut_plan.slider_length(CANDS, TOTAL, 50) == 1110.0


def test_one_by_one_answers_win_over_the_slider():
    marks = [{"cap": 80, "cut": True, "cutTo": 90}, {"cap": 0, "note": "カット候補を残す: 撮り直す前"}]
    dec = cut_plan.decisions_from_marks(CANDS, marks)
    assert dec == {"cut3": "cut", "cut1": "keep"}
    assert set(cut_plan.resolve_cuts(CANDS, 0, dec)) == {"cut3"}
    assert "cut1" not in cut_plan.resolve_cuts(CANDS, 100, dec)
    # 1つずつ選んだ候補には新しい印を出さない（印はもうある）
    marks_out = cut_plan.slider_marks(CANDS, 100, dec, by="美麗")
    assert [m["cap"] for m in marks_out] == [50, 120]
    assert all(m["cut"] and m["by"] == "美麗" for m in marks_out)
    assert marks_out[0]["cutTo"] == 55


def test_preview_words_and_question_shape():
    pv = cut_plan.slider_preview(CANDS, TOTAL)
    assert [p["at"] for p in pv] == list(range(0, 101, 5))
    assert pv[0]["text"] == "切りません（約20分のまま）"
    assert pv[-1]["text"] == "約16分になります（4か所を切ります）"
    q = cut_plan.cut_slider_question(CANDS, TOTAL)
    assert q["kind"] == "slider" and q["default"] == cut_plan.recommended_value(CANDS)
    assert set(cut_plan.resolve_cuts(CANDS, q["default"])) == {"cut1", "cut2"}  # 勧めた2つをちょうど切る
    assert q["labels"][str(q["default"])] == "おすすめ"
    cp.check({"questions": [q]})
    with pytest.raises(ValueError, match="候補がありません"):
        cut_plan.cut_slider_question([], TOTAL)


def test_slider_marks_feed_apply_marks():
    from subtitle_engine import prereview
    segs = [{"start": float(i), "end": float(i) + 0.8, "text": f"字{i}"} for i in range(10)]
    sidecar = {"segments": segs, "ranges": [[0.0, 10.0]]}
    cands = [{"id": "cut1", "s": 3.0, "e": 5.8, "first": 3, "last": 5, "rec": "cut"}]
    out, log = prereview.apply_marks(sidecar, cut_plan.slider_marks(cands, 100))
    assert [s["text"] for s in out["segments"]] == ["字0", "字1", "字2", "字6", "字7", "字8", "字9"]
    assert log["seconds_after"] < log["seconds_before"]


# ── 生の声の記録から答えを読む ──

def _rows(payloads):
    rows = [vl.VOICE_HEAD]
    for i, p in enumerate(payloads):
        rows.append([f"v{i}", "2026-12-16", "美麗", "美麗書院", "上野さんの回", "選んだ", "", "", "", "",
                     json.dumps({"type": "pick", "id": f"v{i}", "by": "美麗", **p}, ensure_ascii=False)])
    return rows


def test_pick_answer_reads_text_slider_and_old_picks():
    evs = vl.rows_to_events(_rows([
        {"q": "title", "qTitle": "タイトル", "option": "t1", "optionLabel": "書は人なり", "answer": {"pick": "t1"}},
        {"q": "title", "qTitle": "タイトル", "option": "", "optionLabel": "自分の案", "answer": {"free": "自分の案"}},
        {"q": "cut_level", "qTitle": "カット", "option": "", "optionLabel": "60%", "answer": {"value": 60}},
        {"q": "thumb", "qTitle": "サムネ", "option": "a", "optionLabel": "笑顔"},
        {"q": "thumb", "qTitle": "サムネ", "option": "", "optionLabel": "ほかの案", "note": "どれも違う"},
    ]))
    assert [vl.pick_answer(e) for e in evs] == [{"pick": "t1"}, {"free": "自分の案"}, {"value": 60}, {"pick": "a"}, {}]
    assert evs[2].fix == "60%"
    with pytest.raises(ValueError, match="選んだ声"):
        vl.pick_answer(vl.Event(id="x", at="", by="美麗", kind="comment"))


# ── 画面（pick.html）──

def _scripts():
    return re.findall(r"<script([^>]*)>(.*?)</script>", PICK_HTML.read_text(encoding="utf-8"), re.DOTALL)


def test_page_has_text_and_slider_and_keeps_old_kinds():
    html = PICK_HTML.read_text(encoding="utf-8")
    for name in ("function textQ", "function sliderQ", '"saveAnswer"', "imageQ(box, q)", "audioQ(box, q)", "sceneQ(box, q)"):
        assert name in html
    code = (PICK_HTML.parent / "webapp" / "Code.js").read_text(encoding="utf-8")
    assert "function saveAnswer(" in code and "o.id && o.file" in code


@pytest.mark.skipif(not shutil.which("node"), reason="node がありません")
def test_page_scripts_parse_and_slider_words(tmp_path):
    for i, (_, body) in enumerate(_scripts()):
        f = tmp_path / f"s{i}.js"
        f.write_text(body, encoding="utf-8")
        subprocess.run(["node", "--check", str(f)], check=True, capture_output=True)
    kinds = next(body for attrs, body in _scripts() if 'id="pick-kinds"' in attrs)
    q = _slider_q(labels={"0": "切らない", "35": "おすすめ", "100": "強く切る"})
    probe = tmp_path / "probe.js"
    probe.write_text(kinds + "\nconst K = globalThis.PickKinds, q = " + json.dumps(q, ensure_ascii=False) + ";\n"
                     "console.log(JSON.stringify({a: K.sliderText(q, 60), b: K.sliderText(q, 35), c: K.snap(q, 62), "
                     "d: K.snap(q, 130), e: K.previewAt(q, 45), m: K.labelMarks(q)}));\n", encoding="utf-8")
    r = json.loads(subprocess.run(["node", str(probe)], check=True, capture_output=True, text=True).stdout)
    assert r["a"] == {"value": "60%", "named": "", "preview": "約12分になります"}
    assert r["b"]["named"] == "おすすめ"
    assert r["c"] == 60 and r["d"] == 100
    assert r["e"] == "切りません"
    assert [m["left"] for m in r["m"]] == [0, 35, 100]


def test_a_kept_candidate_does_not_push_the_default_to_the_top():
    """「残す」と決めた候補に「切る」の勧めがあっても、既定の目盛りを 100（全部切る）にしない。"""
    cands = [{"id": "a", "rec": "cut", "s": 0, "e": 9}, {"id": "b", "rec": "cut", "s": 10, "e": 15},
             {"id": "c", "rec": "keep", "s": 20, "e": 22}]
    v = cut_plan.recommended_value(cands, decisions={"a": "keep"})
    assert v < 100 and cut_plan.resolve_cuts(cands, v, {"a": "keep"}) == ["b"]
