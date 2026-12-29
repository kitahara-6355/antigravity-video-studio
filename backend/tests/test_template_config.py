import pytest
from backend.template_config import TemplateConfigProvider
from backend.template_constants import _DEFAULT_SUBTITLE_RULES

# 1行の文字数は 2026-10-06 に 15→18 へ変えた。数字は定義側の1か所だけに置く
DEFAULT_LINE = _DEFAULT_SUBTITLE_RULES["max_chars_per_line"]

def test_template_config_default():
    provider = TemplateConfigProvider()
    assert provider.template_id is None
    assert provider.is_active is False
    
    # デフォルト値の確認
    rules = provider.get_subtitle_rules()
    assert rules["chars_per_second"] == 4
    assert rules["max_chars_per_line"] == DEFAULT_LINE
    assert rules["max_lines"] == 2
    
    assert provider.get_max_chars_per_line() == DEFAULT_LINE
    assert provider.get_chars_per_second() == 4.0
    assert provider.get_min_display_seconds() == 1.2
    
    eng = provider.get_engagement_rules()
    assert eng["hook_window_seconds"] == 5
    assert eng["dead_air_max_seconds"] == 2.0
    
    assert provider.get_hook_window() == 5.0
    assert provider.get_dead_air_max() == 2.0
    assert provider.get_dopamine_interval() == 10.0
    
    q = provider.get_quality_benchmarks()
    assert q["ctr_target_percent"] == 5.0
    assert q["retention_target_percent"] == 50.0
    assert q["audio_loudness_lufs"] == -16.0
    
    assert provider.get_color_grading_filter() == ""
    
    margins = provider.get_safe_area_margins()
    assert margins["MarginV"] == 20  # 720 * 2 / 100 = 14.4 -> max(20, 14) -> 20
    assert margins["MarginL"] == 25  # 1280 * 2 / 100 = 25.6 -> max(20, 25) -> 25
    
    style = provider.get_subtitle_style()
    assert "FontSize=11" in style  # 16 を BIZ UDPゴシックで同じ見た目にした値（subtitle_font.size）
    
    # 2パス音声ノーマライズ
    assert "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json" == provider.get_loudnorm_pass1_filter()
    assert "loudnorm=I=-16:TP=-1.5:LRA=11:measured_I=-23.0" in provider.get_loudnorm_pass2_filter()
    assert "loudnorm=I=-16:TP=-1.5:LRA=11" == provider.get_loudnorm_filter()
    
    # ブランディング
    assert provider.get_branding_config() == {}
    
    # サマリー
    cfg = provider.get_pipeline_config()
    assert cfg["template_id"] is None
    assert cfg["theme_id"] is None

def test_set_active_template():
    provider = TemplateConfigProvider()
    
    # 正常系
    data = {
        "subtitle_rules": {"chars_per_second": 5, "safe_area_margin_percent": 10},
        "engagement_rules": {"hook_window_seconds": 6},
        "quality_benchmarks": {"audio_loudness_lufs": -24},
        "branding": {"logo_path": "logo.png"}
    }
    provider.set_active_template("nhk_documentary", data, "cool")
    assert provider.template_id == "nhk_documentary"
    assert provider.is_active is True
    
    rules = provider.get_subtitle_rules()
    assert rules["chars_per_second"] == 5.0
    assert rules["safe_area_margin_percent"] == 10.0
    
    # セーフエリア
    margins = provider.get_safe_area_margins()
    assert margins["MarginV"] == 72   # 720 * 10 / 100 = 72
    assert margins["MarginL"] == 128  # 1280 * 10 / 100 = 128
    
    # TP/LRA の NHK 放送基準
    # lufs <= -22 -> -1.5, 15
    assert "loudnorm=I=-24:TP=-1.5:LRA=15:print_format=json" == provider.get_loudnorm_pass1_filter()
    
    # ASMR 基準
    provider.set_active_template("asmr_relaxation", {}, "warm")
    assert "loudnorm=I=-16:TP=-2.0:LRA=20:print_format=json" == provider.get_loudnorm_pass1_filter()
    
    # カラーグレーディング
    provider.set_active_template("mrbeast_entertainment", {}, "warm")
    assert "eq=saturation=1.3" in provider.get_color_grading_filter()
    
    provider.set_active_template("hikakin_vlog", {}, "warm")
    assert "unsharp=" in provider.get_color_grading_filter()
    
    provider.clear()
    assert provider.template_id is None

def test_overrides_and_ai_analysis():
    provider = TemplateConfigProvider()
    
    # overrides
    provider.set_overrides({
        "subtitle_rules": {"chars_per_second": 8},
        "color_grading_filter": "override_filter",
        "branding": {"logo_height": 50}
    })
    rules = provider.get_subtitle_rules()
    assert rules["chars_per_second"] == 8.0
    assert provider.get_color_grading_filter() == "override_filter"
    assert provider.get_branding_config() == {"logo_height": 50}
    
    # ai_analysis
    provider.set_ai_analysis({
        "color_grading_filter": "ai_filter"
    })
    # AI が最優先
    assert provider.get_color_grading_filter() == "ai_filter"
    
    # 型異常
    provider.set_overrides("invalid")
    assert provider.get_subtitle_rules()["chars_per_second"] == 4.0
    
    provider.set_ai_analysis("invalid")
    assert provider.get_color_grading_filter() == ""

def test_edge_cases_and_type_coercion():
    provider = TemplateConfigProvider()
    
    # None/invalid値が設定された場合
    data = {
        "subtitle_rules": {
            "chars_per_second": "invalid",
            "max_chars_per_line": None,
            "max_lines": "3",
            "safe_area_margin_percent": -5,
            "font_size_min_px": 5, # max(8, 5) -> 8
            "border_style": "invalid",
            "alignment": None
        },
        "engagement_rules": {
            "hook_window_seconds": "invalid",
            "dead_air_max_seconds": None,
            "reengagement_mark_seconds": "invalid",
            "dopamine_interval_seconds": -1
        },
        "quality_benchmarks": {
            "ctr_target_percent": "invalid",
            "retention_target_percent": -10,
            "audio_loudness_lufs": "invalid"
        }
    }
    
    provider.set_active_template("nhk_documentary", data)
    
    rules = provider.get_subtitle_rules()
    assert rules["chars_per_second"] == 4.0
    assert rules["max_chars_per_line"] == DEFAULT_LINE
    assert rules["max_lines"] == 3
    assert rules["safe_area_margin_percent"] == 2.0
    assert rules["font_size_min_px"] == 8
    assert rules["border_style"] == 4
    assert rules["alignment"] == 2
    
    eng = provider.get_engagement_rules()
    assert eng["hook_window_seconds"] == 5.0
    assert eng["dead_air_max_seconds"] == 2.0
    assert eng["reengagement_mark_seconds"] == 180.0
    assert eng["dopamine_interval_seconds"] == 10.0
    
    qb = provider.get_quality_benchmarks()
    assert qb["ctr_target_percent"] == 5.0
    assert qb["retention_target_percent"] == 50.0 # _safe_positive_float により、<= 0 はデフォルト値 50 になる
    assert qb["audio_loudness_lufs"] == -16.0
    
    # get_max_chars_per_line etc.
    assert provider.get_max_chars_per_line() == DEFAULT_LINE
    assert provider.get_chars_per_second() == 4.0
    assert provider.get_min_display_seconds() == 1.2
    
    # safe_area_margin_percent = "invalid"
    provider.set_overrides({"subtitle_rules": {"safe_area_margin_percent": "invalid"}})
    margins = provider.get_safe_area_margins()
    assert margins["MarginV"] == 20
    
    # safe_area_margin_percent = 60 (out of bounds)
    provider.set_overrides({"subtitle_rules": {"safe_area_margin_percent": 60}})
    margins = provider.get_safe_area_margins()
    assert margins["MarginV"] == 20
    
    # measured in loudnorm_pass2_filter is invalid
    provider.set_active_template("nhk_documentary", {})
    pass2 = provider.get_loudnorm_pass2_filter({
        "input_i": "invalid",
        "input_tp": None,
        "input_lra": "12.5",
        "input_thresh": -30
    })
    assert "measured_I=-23.0" in pass2
    assert "measured_TP=-1.0" in pass2
    assert "measured_LRA=12.5" in pass2
    assert "measured_thresh=-30" in pass2

def test_set_active_template_type_error():
    provider = TemplateConfigProvider()
    
    # template_data が辞書でない場合
    provider.set_active_template("some_id", None)
    assert provider.is_active is False
    assert provider.get_subtitle_rules()["chars_per_second"] == 4.0
    
    provider.set_active_template(123, "invalid_data", [])
    assert provider.template_id == "123"
    assert provider.is_active is False

def test_hook_and_retention_configs():
    provider = TemplateConfigProvider()
    
    th = provider.get_hook_strength_thresholds()
    assert th["hook_window_seconds"] == 5.0
    
    rc = provider.get_retention_prediction_config()
    assert rc["target_retention_percent"] == 50.0

def test_template_config_coverage_gap():
    from backend.template_config import _coerce_to_numeric, _coerce_to_positive_numeric
    
    # 1. _coerce_to_numeric のエッジケース
    assert _coerce_to_numeric(None, -16) == -16
    assert _coerce_to_numeric(10, -16) == 10
    assert _coerce_to_numeric(10.5, -16) == 10.5
    assert _coerce_to_numeric("invalid", -16) == -16
    assert _coerce_to_numeric("10.0", -16) == 10  # float から int への変換 (57行目カバー)
    
    # 2. _coerce_to_positive_numeric のエッジケース
    assert _coerce_to_positive_numeric(None, 4) == 4
    assert _coerce_to_positive_numeric(10, 4) == 10
    assert _coerce_to_positive_numeric(-5, 4) == 4
    assert _coerce_to_positive_numeric(0, 4) == 4
    assert _coerce_to_positive_numeric(10.5, 4) == 10.5
    assert _coerce_to_positive_numeric("invalid", 4) == 4
    assert _coerce_to_positive_numeric("-5.0", 4) == 4  # <= 0 の default 返却 (72行目カバー)
    assert _coerce_to_positive_numeric(0.0, 4) == 4

    provider = TemplateConfigProvider()
    
    # 3. get_subtitle_rules の max_lines や safe_area_margin_percent 境界テスト
    provider.set_active_template("test", {
        "subtitle_rules": {
            "max_lines": 3.5, # float decimal
            "safe_area_margin_percent": 60, # > 50 -> fallback to 2
        }
    })
    rules = provider.get_subtitle_rules()
    assert rules["max_lines"] == 3
    assert rules["safe_area_margin_percent"] == 2

    # 4. 例外ハンドラテスト (TypeError/ValueError)
    class BadStr:
        def __str__(self):
            raise ValueError("bad string conversion")
            
    # get_max_chars_per_line / get_chars_per_second / get_min_display_seconds の例外ルート
    provider.get_subtitle_rules = lambda: {
        "max_chars_per_line": object(),
        "chars_per_second": object(),
        "min_display_seconds": object()
    }
    assert provider.get_max_chars_per_line() == DEFAULT_LINE
    assert provider.get_chars_per_second() == 4.0
    assert provider.get_min_display_seconds() == 1.2
    
    # get_hook_window / get_dead_air_max / get_dopamine_interval の例外ルート
    provider.get_engagement_rules = lambda: {
        "hook_window_seconds": object(),
        "dead_air_max_seconds": object(),
        "dopamine_interval_seconds": object()
    }
    assert provider.get_hook_window() == 5.0
    assert provider.get_dead_air_max() == 2.0
    assert provider.get_dopamine_interval() == 10.0
    
    # get_color_grading_filter の例外ルート
    provider.clear()
    provider._active_template_id = BadStr()
    assert provider.get_color_grading_filter() == ""
    
    # get_safe_area_margins の例外ルート
    provider.get_subtitle_rules = lambda: {"safe_area_margin_percent": object()}
    margins = provider.get_safe_area_margins()
    assert margins["MarginV"] == 20
    
    # get_safe_area_margins での safe_pct < 0 ルート (348行目カバー)
    provider.get_subtitle_rules = lambda: {"safe_area_margin_percent": -5.0}
    margins = provider.get_safe_area_margins()
    assert margins["MarginV"] == 20
    
    # _get_loudnorm_params の例外ルート
    provider.get_quality_benchmarks = lambda: {"audio_loudness_lufs": object()}
    assert provider._get_loudnorm_params() == (-1.5, 11)
    
    # get_branding_config の template が dict でない場合の else ルート
    provider.clear()
    provider._active_template = "not_a_dict"
    assert provider.get_branding_config() == {}
    
    # get_branding_config の branding キーが dict でない場合のルート (504-505行目カバー)
    provider.set_active_template("test", {"branding": "not_a_dict"})
    assert provider.get_branding_config() == {}

def test_new_robust_guards():
    from backend.template_config import _coerce_to_numeric, _coerce_to_positive_numeric, TemplateConfigProvider
    import math

    # bool値の入力
    assert _coerce_to_numeric(True, -16) == -16
    assert _coerce_to_numeric(False, -16) == -16
    assert _coerce_to_positive_numeric(True, 4) == 4
    assert _coerce_to_positive_numeric(False, 4) == 4

    # NaN / Inf の入力
    assert _coerce_to_numeric(float("nan"), -16) == -16
    assert _coerce_to_numeric(float("inf"), -16) == -16
    assert _coerce_to_numeric(float("-inf"), -16) == -16
    assert _coerce_to_positive_numeric(float("nan"), 4) == 4
    assert _coerce_to_positive_numeric(float("inf"), 4) == 4
    assert _coerce_to_positive_numeric(float("-inf"), 4) == 4

    # 新規追加された字幕キーのキャスト検証
    provider = TemplateConfigProvider()
    provider.set_active_template("test", {
        "subtitle_rules": {
            "lead_frames": "invalid",
            "trail_frames": 4.5,
            "min_display_seconds": "invalid"
        }
    })
    rules = provider.get_subtitle_rules()
    assert rules["lead_frames"] == 3
    assert rules["trail_frames"] == 4
    assert rules["min_display_seconds"] == 1.2


# ─── 編集テンプレート（型を選ぶ自動編集・2026-12-25）─────────────────────────

def _draft(**more):
    return {"title": "米を書く", "name": "名前", "material": "raw.mp4", "items": [
        {"kind": "talk", "start": 1.0, "end": 3.0, "text": "字は生まれつきだと諦めていませんか？"},
        {"kind": "hand", "start": 5.0, "end": 25.0,
         "steps": [{"at": 5.0, "text": "点"}, {"at": 9.0, "text": "横と縦"}, {"at": 18.0, "text": "はらい"}]},
        {"kind": "talk", "start": 26.0, "end": 28.0, "text": "3つの決まりで書けます"},
        {"kind": "talk", "start": 28.5, "end": 30.0, "text": "書いてみましょう"}], **more}


def test_edit_templates_all_fit_the_portal():
    from backend.program_package import edit_templates as et
    every = et.load_all()
    assert list(every)[0] == "talk_birei" and len(every) == 18
    assert [p for t in every.values() for p in et.problems(t)] == []
    media = {k: {"poster": "P" + k, "sample": "S" + k} for k in every if k != "howto_step"}
    data = et.portal(every, media)
    assert (data["kind"], data["version"]) == ("avs.edit_templates", 1)
    assert "howto_step" not in [r["id"] for r in data["templates"]]       # 絵の無い型は出さない
    assert not any("caption" in r or "engine" in r for r in data["templates"])


def test_edit_templates_find_the_first_four_by_the_old_id():
    from backend.program_package import edit_templates as et
    from backend.template_constants import PRODUCTION_TEMPLATES
    assert {et.load(k)["legacy"] for k in PRODUCTION_TEMPLATES} == set(PRODUCTION_TEMPLATES)
    with pytest.raises(et.TemplateError):
        et.load("no_such")


@pytest.mark.parametrize("key", ["doc_quiet", "talk_pop", "howto_step", "quiet_craft", "challenge_fast",
                                 "short_pop", "short_craft", "short_steps", "qa_talk", "news_brief", "vlog_day",
                                 "product_intro", "short_item", "short_person", "short_shop", "short_before", "short_voice"])
def test_edit_template_shots_are_gapless_and_stay_in_the_material(key):
    from backend.program_package import edit_templates as et
    rows = et.shots(et.load(key), _draft(), 30.0)
    at = 0
    for s in rows:
        assert s.at == at and 0 <= s.start < s.end <= 30.0
        at += s.n
    # 次の発話の声が入らない
    first = next(s for s in reversed(rows) if s.kind == "talk" and s.text == "3つの決まりで書けます")
    assert first.end <= 28.5


def test_edit_template_pace_and_steps():
    from backend.program_package import edit_templates as et
    quiet, fast = (et.shots(et.load(k), _draft(pick={k: [0]}), 30.0) for k in ("doc_quiet", "talk_pop"))
    assert et.total(quiet) > et.total(fast)                                 # 静かな型は間を残す
    steps = [s for s in et.shots(et.load("howto_step"), _draft(), 30.0) if s.kind == "hand"]
    assert [s.step for s in steps] == [0, 1, 2]
    assert steps[1].end == 18.0 and steps[1].start >= 9.0                   # 手順は書き上がりの側を残す
    assert et.shots(et.load("challenge_fast"), _draft(), 30.0)[0].kind == "hook"


def test_edit_template_strong_word_and_draft_from_lock():
    from backend.program_package import edit_templates as et
    assert et.strong_of({"text": "3つの決まりで書けます"}) == "3つ"
    assert et.strong_of({"text": "なんでも", "strong": "も"}) == "も"
    assert et.strong_of({"text": "はい"}) == ""
    lock = {"ranges": [[10, 14], [20, 25]], "segments": [{"start": 1, "end": 3, "text": "あ\nい"},
                                                         {"start": 5, "end": 8, "text": "う"}]}
    items = et.draft_of(lock, "raw.mp4")["items"]
    assert [(i["start"], i["end"], i["text"]) for i in items] == [(11, 13, "あい"), (21, 24, "う")]


def test_edit_template_caption_wrap_keeps_the_strong_word():
    from backend.program_package.template_look import wrap
    assert wrap("ルールが分かれば、もうどんな文字が来ても大丈夫！", 15) == ["ルールが分かれば、", "もうどんな文字が来ても大丈夫！"]
    lines = wrap("これは生まれつきだと思うことはありませんか", 12, "生まれつき")
    assert any("生まれつき" in line for line in lines) and "".join(lines) == "これは生まれつきだと思うことはありませんか"


def test_edit_template_of_the_talk_show_is_left_to_its_own_tool(tmp_path, capsys):
    from backend.program_package import edit_templates as et
    f = tmp_path / "d.json"
    f.write_text("{}", encoding="utf-8")
    assert et.main(["render", "talk_birei", "--draft", str(f), "--out", str(tmp_path / "o.mp4")]) == 1
    assert "kai init" in capsys.readouterr().err


def test_edit_template_render_has_the_planned_length(tmp_path, monkeypatch):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg が無い")
    from PIL import Image
    from backend.program_package import edit_templates as et, template_render as tr
    raw = tmp_path / "raw.mp4"
    made = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4", "-f", "lavfi",
                           "-i", "sine=440:d=4", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(raw)])
    if made.returncode:
        pytest.skip("この ffmpeg では素材を作れない")
    monkeypatch.setattr(tr.look.thumbnail, "ensure_fonts", lambda: False)
    monkeypatch.setattr(tr, "overlays", lambda t, d, rows, i: [(Image.new("RGBA", (1920, 1080)), 0, rows[i].n, True)])
    draft = {"title": "", "material": str(raw), "items": [{"kind": "talk", "start": 0.5, "end": 1.5, "text": "あ"},
                                                          {"kind": "hand", "start": 2.0, "end": 3.0}]}
    t = et.load("quiet_craft")
    out = tr.render(t, draft, tmp_path / "out.mp4")
    assert abs(tr.duration(out) - et.total(et.shots(t, draft, 4.0))) < 0.15


def test_edit_template_vertical_caption_uses_three_even_lines():
    from backend.program_package.template_look import wrap
    lines = wrap("字の上手下手は生まれつきだと諦めていませんか？", 9, "生まれつき", 3)
    assert len(lines) == 3 and "".join(lines) == "字の上手下手は生まれつきだと諦めていませんか？"
    assert max(map(len, lines)) <= 10 and any("生まれつき" in line for line in lines)


def test_edit_template_cover_keeps_the_focus_inside_the_frame():
    from backend.program_package.template_render import cover
    text, (fx, fy) = cover((1920, 1080), (1080, 1920), (0.48, 0.27))
    assert text.startswith("scale=3414:1920") and "crop=1080:1920" in text
    assert abs(fx - 0.5) < 0.01 and abs(fy - 0.27) < 0.01
    assert "crop=1080:1920:0:0" in cover((1920, 1080), (1080, 1920), (0.0, 0.5))[0]       # 端では枠の外へ出ない


def test_edit_template_title_per_template_and_question_card():
    from backend.program_package import edit_templates as et
    draft = _draft(titles={"qa_talk": "生まれつき？"})
    rows = et.shots(et.load("qa_talk"), draft, 30.0)
    assert rows[0].kind == "card" and rows[0].text == "生まれつき？" and rows[0].n == 60
    assert et.title_of(et.load("doc_quiet"), draft) == "米を書く"


def test_edit_template_draft_from_a_raw_take_finds_the_hand_scene():
    from backend.program_package import edit_templates as et
    face = [{"box": [560, 100, 660, 220], "score": 0.9}]
    frames = [{"t": float(t), "faces": [] if 5 <= t < 20 else face} for t in range(30)]
    segs = [{"start": 1, "end": 4, "text": "はじめ\nます"}, {"start": 21, "end": 25, "text": "できました"}]
    d = et.draft_from(segs, frames, 30.0, "raw.mp4", steps=["点", "横", "縦"])
    assert [i["kind"] for i in d["items"]] == ["talk", "hand", "talk"]
    hand = d["items"][1]
    assert 4.0 <= hand["start"] < 6 and 19 < hand["end"] <= 21
    assert [s["text"] for s in hand["steps"]] == ["点", "横", "縦"]
    assert d["items"][0]["text"] == "はじめます" and d["items"][0]["focus"] == [0.477, 0.222]


def test_edit_template_draft_drops_the_silence_around_a_caption():
    from backend.program_package import edit_templates as et
    out = et.tighten([{"start": 1.0, "end": 6.0, "text": "あ"}, {"start": 8.0, "end": 9.0, "text": "い"}],
                     [(0.0, 1.05), (1.8, 3.0), (3.4, 5.2)])
    assert [(s["start"], s["end"]) for s in out] == [(1.8, 5.2), (8.0, 9.0)]


def test_edit_template_never_writes_into_the_finished_folder(tmp_path):
    from backend.program_package import edit_templates as et, template_render as tr
    with pytest.raises(et.TemplateError):
        tr.render(et.load("doc_quiet"), _draft(), tmp_path / "vault-outputs" / "final" / "a.mp4")


def _writing(paused=(10, 25), strokes=3, size=(90, 160)):
    """白い紙に横線を上から順に書く、手元の動き（1画1秒）。"""
    import numpy as np
    clips, paper = [], np.full((*size, 3), 220, np.uint8)
    clips += [paper.copy()] * 10
    for k in range(strokes):
        for i in range(1, 11):
            paper[15 + 22 * k:21 + 22 * k, 20:20 + 12 * i] = 10
            clips.append(paper.copy())
        clips += [paper.copy()] * (paused[k] if k < len(paused) else 10)
    return np.stack(clips)


def test_hand_steps_find_where_each_stroke_starts():
    from backend.program_package import hand_steps as hs
    got = hs.label(_writing(), 100.0, strokes=[("横", 50.0), ("縦", 50.0), ("右", 50.0)])
    assert len(got) == 1 and [s["text"] for s in got[0]["steps"]] == ["横をまっすぐ", "縦をまっすぐ", "右へはらう"]
    assert all(abs(s["at"] - at) < 0.5 for s, at in zip(got[0]["steps"], (101.0, 103.0, 106.5)))
    named = hs.label(_writing(), 0.0, names=["いち", "に", "さん"], strokes=[("横", 50.0)] * 3)
    assert [s["text"] for s in named[0]["steps"]] == ["いち", "に", "さん"]


def test_hand_steps_without_a_known_character_use_plain_names():
    from backend.program_package import hand_steps as hs
    got = hs.label(_writing(), 0.0, title="お稽古の日")
    assert [s["text"] for s in got[0]["steps"]] == ["書きはじめ", "まんなか", "しあげ"]
    import numpy as np
    dark = np.concatenate([_writing(), np.full((20, 90, 160, 3), 20, np.uint8)])       # 後ろの別の場面は混ぜない
    assert [s["at"] for s in hs.label(dark, 0.0)[0]["steps"]] == [s["at"] for s in got[0]["steps"]]
    assert hs.label(np.full((40, 90, 160, 3), 220, np.uint8), 0.0) == []           # 書いていない場面


def test_hand_steps_name_strokes_from_the_title():
    from backend.program_package import hand_steps as hs
    assert [hs.char_of(t) for t in ("米を書く", "「花」の一画目", "永の書き方", "お稽古の日", "美文字の法則")] == \
        ["米", "花", "永", None, None]
    kinds = ["点", "点", "横", "縦", "左", "右"]
    assert [hs.name_of(kinds[a:b], a + 1) for a, b in hs.groups(kinds)] == ["点をふたつ", "横と縦", "左右にはらう"]
    svg = ('<path id="a-s1" kvg:type="㇐" d="M10,10c10,0,20,0,30,0"/>'
           '<path id="a-s2" kvg:type="㇒" d="M50,10C48,14,45,18,42,20"/>')
    assert [(k, round(n)) for k, n in hs.parse_strokes(svg)] == [("横", 30), ("点", 13)]


def test_edit_template_draft_takes_the_measured_steps():
    from backend.program_package import edit_templates as et
    frames = [{"t": float(t), "faces": []} for t in range(30)]
    cut = [{"kind": "hand", "start": 1.0, "end": 9.0}, {"kind": "hand", "start": 9.0, "end": 20.0,
                                                          "steps": [{"at": 9.5, "text": "横と縦"}]}]
    assert et.draft_from([], frames, 30.0, "raw.mp4", steps=["点"], labelled=lambda h: cut)["items"] == cut
    kept = et.draft_from([], frames, 30.0, "raw.mp4", labelled=lambda h: [])["items"]
    assert len(kept) == 1 and "steps" not in kept[0]


def test_edit_template_shop_templates_have_points_labels_and_a_closing_card():
    from backend.program_package import edit_templates as et, template_render as tr
    draft = _draft(points=["生まれつき", "3つの決まり"], info=["お店の場所"])
    for key in ("product_intro", "short_item", "short_person", "short_shop", "short_before", "short_voice"):
        t = et.load(key)
        rows = et.shots(t, draft, 30.0)
        assert rows[-1].kind == "close" and abs(rows[-1].seconds - t["close"]["seconds"]) < 0.05
        assert rows[-1].end <= 30.0
    assert not [s for s in et.shots(et.load("short_shop"), _draft(title=""), 30.0) if s.kind == "close"]
    seen = []

    class Pen:
        def points(self, names, said, title, side):
            seen.append(list(said))
    t = et.load("product_intro")
    rows = et.shots(t, draft, 30.0)
    spans = [tr._side(Pen(), t, t["side"], draft, rows, i, "題") for i in range(len(rows) - 1)]
    assert seen[0] == [] and seen[1] == ["生まれつき"] and seen[-1] == ["生まれつき", "3つの決まり"]
    for i, out in enumerate(spans):                             # 絵の切れ目が無い
        assert [a for _, a, _, _ in out] == [0, *[b for _, _, b, _ in out[:-1]]] and out[-1][2] == rows[i].n


def test_edit_template_strong_word_keeps_the_whole_number():
    from backend.program_package import edit_templates as et
    assert et.strong_of({"text": "価格は10,000円です"}) == "10,000円"
    assert et.strong_of({"text": "2026-12に始まる"}) == "2026-12"


def test_edit_template_stops_on_times_outside_the_material_and_merges_equal_steps():
    from backend.program_package import edit_templates as et
    with pytest.raises(et.TemplateError, match="素材の中にありません"):
        et.shots(et.load("doc_quiet"), _draft(), 20.0)
    d = _draft()
    d["items"][1]["steps"][1]["at"] = 5.0
    rows = [s for s in et.shots(et.load("howto_step"), d, 30.0) if s.kind == "hand"]
    assert [s.step for s in rows] == [1, 2] and all(s.n > 5 for s in rows)


def _made(tmp_path, *args):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg が無い")
    out = tmp_path / "made.mp4"
    if subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(out)], check=False).returncode:
        pytest.skip("この ffmpeg では素材を作れない")
    return out


def test_edit_template_reads_a_phone_video_the_way_it_is_shown(tmp_path):
    from backend.program_package import template_render as tr
    flat = _made(tmp_path, "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=1", "-c:v", "libx264")
    assert tr.measure(flat)[0] == (320, 180) and not tr.has_sound(flat)
    turned = tmp_path / "turned.mp4"
    import subprocess
    if subprocess.run(["ffmpeg", "-v", "error", "-display_rotation", "90", "-i", str(flat), "-c", "copy", str(turned)],
                      check=False).returncode:
        pytest.skip("この ffmpeg では回す印を付けられない")
    assert tr.measure(turned)[0] == (180, 320)
    import numpy as np
    assert np.abs(tr.sound({"audio": {}}, {"material": str(flat)}, _rows(), None)).max() == 0        # 音の無い動画


def _rows():
    from backend.program_package.edit_templates import Shot
    # 1つの発話を、コマに丸めると長さがずれる所で2つに分けた形
    return [Shot("talk", 0.1, 0.612, 15, 0, first=True, last=False), Shot("talk", 0.612, 1.124, 15, 15, first=False)]


def test_edit_template_split_talk_has_no_click(tmp_path):
    import numpy as np
    from backend.program_package import template_render as tr
    tone = _made(tmp_path, "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2", "-f", "lavfi", "-i", "sine=440:d=2",
                 "-c:v", "libx264", "-c:a", "aac", "-shortest")
    x = tr.sound({"audio": {}}, {"material": str(tone)}, _rows(), None)[:, 0]
    step = np.abs(np.diff(x))
    assert step[23500:24500].max() < step[10000:20000].max() * 1.1 and abs(x[0]) < 1e-3


def test_edit_template_split_talk_keeps_the_picture_on_the_voice():
    from backend.program_package import edit_templates as et
    d = _draft(items=[{"kind": "talk", "start": 1.013, "end": 21.02, "text": "長い話"}])
    rows = [s for s in et.shots(et.load("challenge_fast"), d, 30.0) if s.kind == "talk"]
    assert len(rows) > 5
    for s in rows:                                              # 絵の時刻と、通しで流れる声の時刻が同じ
        assert abs((s.start - rows[0].start) - (s.at - rows[0].at) / et.FPS) < 1e-6


def test_edit_template_points_warn_when_they_are_never_said():
    from backend.program_package import edit_templates as et
    t = et.load("short_item")
    assert et.cautions(t, _draft(points=["生まれつき"])) == []
    assert "毎日使える" in et.cautions(t, _draft(points=["毎日使える"]))[0]
    with pytest.raises(et.TemplateError, match="4つまで"):
        et.cautions(t, _draft(points=list("あいうえお")))


def test_hand_steps_keep_the_given_names_even_when_fewer_strokes_are_seen():
    from backend.program_package import hand_steps as hs
    names = ["一", "二", "三", "四", "五"]
    steps = hs.label(_writing(), 0.0, names=names)[0]["steps"]
    assert [s["text"] for s in steps] == names
    assert all(a["at"] < b["at"] for a, b in zip(steps, steps[1:]))


def test_edit_template_label_moves_below_a_two_line_title():
    from backend.program_package import edit_templates as et, template_render as tr
    seen = []

    class Pen:
        h = 1920

        def __getattr__(self, name):
            return lambda *a: seen.append(a[1]["y"]) if name == "tag" else None
    d = _draft()
    d["items"][0]["label"] = "店内"
    t = et.load("short_shop")
    for title in ("短い題", "とても長いお店の名前をここに"):
        d["title"] = title
        with pytest.MonkeyPatch.context() as m:
            m.setattr(tr.look, "Canvas", lambda shape: Pen())
            tr.overlays(t, d, et.shots(t, d, 30.0), 0)
    assert seen[0] == t["label"]["y"] and seen[1] > seen[0] + 0.05


def test_edit_template_shop_videos_carry_the_pr_mark_on_every_frame():
    from backend.program_package import edit_templates as et, template_render as tr
    seen = []

    class Pen:
        h = 1920

        def __getattr__(self, name):
            return lambda *a: seen.append(a[0]) if name == "notice" else None
    ads = ("product_intro", "short_item", "short_shop", "short_before", "short_voice")
    for key in et.load_all():
        t = et.load(key)
        assert et.pr_of(t, {}) == ("PR" if key in ads else "")
        assert et.pr_of(t, {"customer": True}) == "PR" and et.pr_of(t, {"customer": True, "pr": False}) == ""
    t, d = et.load("short_shop"), _draft(pr="広告")
    rows = et.shots(t, d, 30.0)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(tr.look, "Canvas", lambda shape: Pen())
        for i, s in enumerate(rows):                        # 終わりの札まで、切れの頭から尻まで
            assert tr.overlays(t, d, rows, i)[-1][1:] == (0, s.n, False)
    assert seen == ["広告"] * len(rows)
    assert "PR" in et.cautions(t, _draft(pr=False))[0] and et.cautions(et.load("vlog_day"), _draft()) == []


def test_edit_template_customer_draft_never_calls_the_outside_listener(monkeypatch, tmp_path):
    from backend import customer_mode
    from backend.program_package import edit_templates as et, face_runtime, template_render as tr, vision
    from backend.subtitle_engine import aligner, coverage, gemini_transcriber, local_listeners
    monkeypatch.setenv(customer_mode.ENV, "")
    monkeypatch.setattr(customer_mode, "enter", lambda: monkeypatch.setenv(customer_mode.ENV, "1"))
    monkeypatch.setattr(face_runtime, "tools", lambda **k: [object()])
    monkeypatch.setattr(vision, "scan", lambda *a, **k: {"source_size": (1920, 1080), "frames": [], "duration": 9.0})
    monkeypatch.setattr(tr, "has_sound", lambda p: True)
    monkeypatch.setattr(aligner, "tokens_for", lambda p: [("あ", 1.0)])
    monkeypatch.setattr(aligner, "align_captions", lambda s, t: None)
    monkeypatch.setattr(coverage, "speech_intervals", lambda p: ([(0.0, 9.0)], None))

    def outside(*a, **k):
        raise AssertionError("声を外へ送ろうとした")
    monkeypatch.setattr(gemini_transcriber, "transcribe", outside)

    def waiting(p):
        raise local_listeners.ReadingNeeded("表を読んでください")
    monkeypatch.setattr(local_listeners, "transcribe", waiting)
    raw, out = str(tmp_path / "raw.mp4"), tmp_path / "draft.json"
    assert et.main(["draft", "--customer", "--material", raw, "--out", str(out)]) == 1 and not out.exists()
    monkeypatch.setattr(local_listeners, "transcribe", lambda p: [{"start": 0.0, "end": 9.0, "text": "お店の話"}])
    assert et.main(["draft", "--customer", "--material", raw, "--out", str(out)]) == 0
    import json
    made = json.loads(out.read_text(encoding="utf-8"))
    assert made["customer"] is True and made["items"][0]["text"] == "お店の話"
    assert et.pr_of(et.load("talk_pop"), made) == "PR"


def test_edit_template_long_speech_becomes_short_captions():
    from backend.program_package import edit_templates as et
    text = "図形とリズムとプロポーションをキーワードとしてお伝えしていきます。さあ一緒に楽しく学んでまいりましょう。"
    rows = et.short_captions([{"start": 1.0, "end": 11.0, "text": text}, {"start": 12.0, "end": 13.0, "text": "短い"}])
    assert "".join(r["text"] for r in rows) == text + "短い" and rows[0]["start"] == 1.0 and rows[-2]["end"] == 11.0
    pytest.importorskip("budoux")
    assert len(rows) > 2 and max(len(r["text"]) for r in rows) <= 28


def test_edit_template_finished_work_rests_and_stays_in_the_frame():
    from backend.program_package import edit_templates as et, template_look as look, template_render as tr
    t = et.load("short_craft")
    last = [s for s in et.shots(t, _draft(), 30.0) if s.kind == "hand"][-1]
    assert last.seconds - (last.end - last.start) / last.speed == pytest.approx(t["hand"]["rest"], abs=0.05)
    real = round((last.end - last.start) / last.speed * et.FPS)
    assert real < last.n and f"trim=end_frame={real}," in tr.picture(t, last)       # 次の場面のコマで止めない
    quiet = et.load("quiet_craft")
    x, y, w, h = tr.frame(quiet)["pic"]                     # 黒い帯の間に収めて、頭を隠さない
    assert (x, w, 2 * y + h) == (0, 1920, 1080) and y == pytest.approx(1080 * quiet["bars"], abs=2)
    assert tr.frame(et.load("doc_quiet")) is None
    assert look.wrap("さあ、一緒に楽しく学んでまいりましょう！", 9, "楽しく", 3)[0] != "さあ、"
    person = et.load("short_person")
    rows = et.shots(person, _draft(), 30.0)
    i = next(i for i, s in enumerate(rows) if s.kind == "hand")
    assert tr._side(None, person, person["side"], _draft(), rows, i, "題") == []


def test_edit_template_draft_does_not_play_the_same_voice_twice():
    from backend.program_package import edit_templates as et
    said = [{"start": 17.45, "end": 21.06, "text": "お伝えします"}, {"start": 20.75, "end": 24.1, "text": "次の話"}]
    assert [i["end"] for i in et.draft_from(said, [], 25.0, "raw.mp4")["items"] if i["kind"] == "talk"] == [20.75, 24.1]
