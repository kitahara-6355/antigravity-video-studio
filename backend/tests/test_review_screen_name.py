"""字幕の画面と選ぶ画面の名前の欄（2026-12-16 の点検）。

字幕の画面は名前の既定が「北原」、選ぶ画面は「美麗」で、名前を変え忘れると別の人の答えとして残っていた。
仕上げ（solo_finish/apply.py）は名前が「美麗」の答えだけを使うので、黙って誰かの名前にしない。
- この端末で前に選んだ名前を覚える（localStorage の avs.who。2つの画面で同じ）
- 覚えていないときは名前を空のままにし、最初の答えを保存する前に選んでもらう（needWho が選ぶまで待つ）
画面は手で動かせないので、HTML を読んで決まりが守られているかを見る。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".claude" / "skills" / "caption-review"
CAPTION = (SKILL / "caption_review.html").read_text(encoding="utf-8")
PICK = (SKILL / "pick.html").read_text(encoding="utf-8")


def _func(src: str, name: str) -> str:
    """function name(...) { ... } の1行目から、次の function までを返す（中身の確かめ用）。"""
    m = re.search(r"function " + name + r"\(.*?(?=\n  (?:async )?function |\n  const |\n  let |\n  if \()", src, re.DOTALL)
    assert m, name
    return m.group(0)


def _who_select(src: str) -> str:
    m = re.search(r'<select id="who".*?</select>', src, re.DOTALL)
    assert m
    return m.group(0)


# ── どちらの画面にも同じ決まり ──

def test_name_select_starts_empty_and_offers_both_names():
    for src in (CAPTION, PICK):
        sel = _who_select(src)
        first = re.search(r"<option[^>]*>", sel).group(0)
        assert 'value=""' in first and "disabled" in first and "selected" in first
        assert 'value="美麗"' in sel and 'value="北原"' in sel


def test_who_has_no_silent_default_name():
    for src in (CAPTION, PICK):
        body = _func(src, "who")
        assert 'localStorage.getItem("avs.who")' in body
        assert "北原" not in body and "美麗" not in body


def test_chosen_name_is_remembered_on_the_device():
    for src in (CAPTION, PICK):
        assert 'localStorage.setItem("avs.who", v)' in _func(src, "setWho")


def test_name_dialog_asks_before_the_first_save():
    for src in (CAPTION, PICK):
        assert re.search(r'<dialog[^>]*id="whoDlg"', src)
        for name in ("美麗", "北原"):
            assert f'data-who="{name}"' in src
        need = _func(src, "needWho")
        assert "openWho()" in need and "W.wait" in need
        assert "if (!who()) openWho();" in src  # 覚えていない端末では開いたときに聞く


# ── 字幕の画面 ──

def test_caption_saves_wait_for_a_name():
    write = _func(CAPTION, "write")
    assert "prev.then(needWho).then(" in write
    assert 'gas("saveVoice", G.pack, text, await needWho(), V.about)' in CAPTION
    # 名前を選ぶ前に作った印にも、選んだ名前が付く
    assert 'if (kind === "set" && body && !body.by) body.by = who();' in CAPTION


def test_caption_name_change_goes_through_set_who():
    assert 'if (ev.target.id === "who") setWho(ev.target.value);' in CAPTION
    assert '|| "北原"' not in CAPTION


# ── 選ぶ画面 ──

def test_pick_every_save_uses_the_chosen_name():
    calls = re.findall(r'gas\("(?:savePick|saveAnswer|saveScene|saveVoice)"[^;]*;', PICK)
    assert len(calls) == 5
    for call in calls:
        assert "who()" not in call, call
        assert "await needWho()" in call or call.endswith(", by);"), call
    assert PICK.count("const by = await needWho();") == 2
    assert '|| "美麗"' not in PICK


def test_pick_redraws_with_the_chosen_names_answers():
    assert "W.redraw = true" in _func(PICK, "setWho")
    assert "if (W.redraw)" in _func(PICK, "progress")


# ── 文の直し ──

def test_pick_intro_and_skill_say_questions_are_listed_on_one_page():
    plan = (ROOT / "backend" / "solo_finish" / "plan.py").read_text(encoding="utf-8")
    skill = (ROOT / ".claude" / "skills" / "solo-finish" / "SKILL.md").read_text(encoding="utf-8")
    for text in (plan, skill):
        assert "1画面に1つずつ" not in text
    assert "問いは上から順に並んでいます。押すとその場で保存されます" in plan


def test_webapp_says_merging_to_main_is_the_main_way():
    code = (SKILL / "webapp" / "Code.js").read_text(encoding="utf-8")
    build = (SKILL / "webapp" / "build.sh").read_text(encoding="utf-8")
    assert "（clasp で送る）" not in code
    for text in (code, build):
        assert "main に入れると" in text and "clasp は予備" in text   # 2027-02-01 から Claude は直接送れない
