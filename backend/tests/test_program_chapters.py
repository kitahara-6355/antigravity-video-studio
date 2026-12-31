"""概要欄のチャプターの点検（backend/program_package/chapters.py）。"""
import json
from itertools import pairwise

import numpy as np
import pytest

from backend.program_package import chapters as ch
from backend.program_package import qc_bench, qc_picture, qc_rules


def test_lines_with_a_time_become_chapters():
    text = "▼チャプター\n0:00 オープニング\n1:13 出会い\n1:02:05 エンディング\n#書道"
    assert ch.parse(text) == [(0, "オープニング"), (73, "出会い"), (3725, "エンディング")]


def test_good_chapters_pass():
    assert ch.problems([(0, "a"), (60, "b"), (120, "c")], 200) == []


def test_youtube_rules_are_enforced():
    assert any("3つ以上" in p for p in ch.problems([(0, "a"), (60, "b")], 200))
    assert any("0:00" in p for p in ch.problems([(5, "a"), (60, "b"), (120, "c")], 200))
    assert any("10秒" in p for p in ch.problems([(0, "a"), (5, "b"), (120, "c")], 200))
    assert any("後ろ" in p for p in ch.problems([(0, "a"), (120, "b"), (60, "c")], 200))
    assert any("長さ" in p for p in ch.problems([(0, "a"), (60, "b"), (300, "c")], 200))


# ---- 見せる前の点検（qc_rules）と、その試験台（qc_bench） ----
# 本物の固定は人名と字幕の全文を含むので置かない。作り物の回で確かめる。

LINES = ["僕は毎朝六時に起きます", "犬の散歩がいちばん好き", "雨の日は家で本を読んで", "駅前の店で豆腐を買う",
         "僕の弟は釣りに夢中です", "海まで自転車で四十分", "夏祭りの太鼓が聞こえた", "冬は鍋を囲んで話します",
         "庭の柿が今年も実った", "僕が焼いたパンを配る", "祖父が使っていた古い時計を\n町の店で直してもらう", "窓から富士山が見えます"]


def episode(seconds=600.0):
    """1枚 2.6 秒・間 0.2〜0.8 秒の字幕と、字幕の間だけ声がある音。カットは 200 秒と 400 秒。"""
    rng = np.random.default_rng(1)
    segments, t = [], 1.0
    while t < seconds - 4:
        text = LINES[len(segments) % len(LINES)]
        segments.append({"start": round(t, 3), "end": round(t + 2.6, 3), "text": text})
        t += 2.6 + rng.uniform(0.2, 0.8)
    seconds = segments[-1]["end"] + 1.0
    x = rng.normal(0, 0.003, int(seconds * qc_rules.RATE))
    for s in segments:
        a, b = int(s["start"] * qc_rules.RATE), int(s["end"] * qc_rules.RATE)
        x[a:b] += rng.normal(0, 0.1, b - a)
    cuts = [round((a["end"] + b["start"]) / 2, 3) for a, b in pairwise(segments)
            if a["end"] < 200 <= b["end"] or a["end"] < 400 <= b["end"]]
    edges = [0.0, *cuts, seconds]
    lock = {"segments": segments, "cut_points": cuts, "gone": [], "estimated": [dict(s) for s in segments],
            "ranges": [[a + 10 * i, b + 10 * i] for i, (a, b) in enumerate(pairwise(edges))]}
    spec = {"title": {"guest": "山川ミドリ"}, "ending": {"publish_date": "2027-01-01"},
            "name_pops": [{"name": "山川ミドリ", "at": 10.0}], "telops": [{"head": "太鼓", "at": 20.0}],
            "opening": {"cuts": [[1.0, 12.0]], "title_seconds": 3.5}, "thumbnail": {"text": {"line1": "毎朝六時の散歩", "line2": ""}}}
    return qc_rules.Material(lock=lock, audio=x.astype(np.float32), spec=spec, post="■ タイトル\n山で見つけた色 山川ミドリ\n\n■ 説明\n山川ミドリさんと話しました。\n\n▼ゲスト\n山川ミドリ\n\n▼チャプター")


@pytest.fixture(scope="module")
def normal():
    return episode()


def test_a_normal_episode_gets_no_warning(normal):
    assert {k: v for k, fn in qc_rules.CHECKS.items() if (v := fn(normal))} == {}


FOUND_BY_RULES = ["filler", "connective", "stage_voice", "mojibake", "tag_left", "half_kana", "bad_break", "same_twice",
                  "mixed_spelling", "blank", "too_fast", "too_long", "overlap", "swapped", "shift_early", "shift_late",
                  "late_half", "lost_one", "lost_run", "stub", "repeat", "cut_word", "cut_word_no_notes", "mute_1", "mute_4", "half_quiet",
                  "distorted", "hum", "click", "dead_air", "overlay_same_time", "overlay_after_end", "date_none", "post_blank", "post_typo", "telop_flash", "telop_long",
                  "thump", "opening_long", "opening_still", "opening_wordless", "opening_quiet", "thumb_many", "thumb_other", "thumb_number", "thumb_late", "title_long", "title_no_guest"]


@pytest.mark.parametrize("defect", FOUND_BY_RULES)
def test_each_planted_mistake_is_found(normal, defect):
    chosen = [d for d in qc_bench.DEFECTS if d.id == defect]
    r = qc_bench.run(normal, qc_rules.CHECKS, seeds=2, defects=chosen)
    row = r["rows"][0]
    assert row["tried"] and row["found"] == row["tried"], row


def test_joins_are_seen_without_the_kept_notes(normal):
    """人の印を当てた後の固定には継ぎ目の控えが無い。2026-12-31 まで、継ぎ目の点検は何も見ずに合格していた。"""
    from backend import edit_standards
    bare = {k: v for k, v in normal.lock.items() if k != "cut_points"}
    assert edit_standards.cuts_of(bare) == pytest.approx(normal.lock["cut_points"], abs=0.01)
    assert edit_standards.cuts_of({"ranges": [[0, 10], [10, 20], [30, 40]]}) == [20.0]      # 続いた区間は継ぎ目ではない
    cut = bare["ranges"][0][1]
    across = {**bare, "segments": [{"start": cut - 1, "end": cut + 1, "text": "またぐ字幕"}]}
    assert len(edit_standards.check_no_cross_cut(across)) == 1


def test_a_check_that_could_not_look_says_so(normal):
    bare = {k: v for k, v in normal.lock.items() if k != "estimated"}
    assert qc_rules.lost_captions(qc_rules.Material(lock=bare))[0].startswith(qc_rules.UNSEEN)


def test_a_face_that_jumps_at_a_join_is_reported(monkeypatch):
    from backend.program_package import vision
    monkeypatch.setattr(vision, "probe", lambda p: (640, 360, 100.0))
    monkeypatch.setattr(qc_picture, "_around", lambda job: {10.0: (0.4, False), 20.0: (0.9, False), 30.0: (0.9, True), 40.0: None}[job[1]])
    found = qc_picture.jumps("x.mp4", [10.0, 20.0, 30.0, 40.0, 500.0])
    assert len(found) == 1 and found[0].startswith("0:20.0")       # 場面の替わり目・顔の無い所は数えない


def test_thumbnail_words_come_from_the_episode_and_the_title_is_compared_by_words(normal):
    spec = {k: v for k, v in normal.spec.items() if k != "thumbnail"}
    said = qc_rules.Material(lock=normal.lock, spec={**spec, "thumb_text": {"line1": "太鼓の宇宙飛行士", "line2": "987年"}})
    assert "宇宙飛行士・987年" in qc_rules.thumbnail_unsaid(said)[0]
    assert qc_rules._numbers("三〇年と30歳") == {"30年", "30歳"}
    title = "■ タイトル\n夏祭りの太鼓を自転車で聞く 山川ミドリ\n"
    same = qc_rules.Material(lock=normal.lock, spec={**spec, "thumb_text": {"line1": "自転車と太鼓", "line2": ""}}, post=title)
    assert "全部、題名にもある" in qc_rules.thumbnail_says_the_title(same)[0]
    other = qc_rules.Material(lock=normal.lock, spec={**spec, "thumb_text": {"line1": "自転車と豆腐", "line2": ""}}, post=title)
    assert qc_rules.thumbnail_says_the_title(other) == []


def test_a_weak_smile_on_the_finished_thumbnail_is_reported(tmp_path):
    from PIL import Image

    from backend.program_package import vision
    path = tmp_path / "サムネ.png"
    Image.new("RGB", (1280, 720)).save(path)

    class Eye:
        def __init__(self, n):
            self.n = n

        def faces(self, img):
            return [{"box": b} for b in ([100, 100, 300, 350], [900, 100, 1100, 350], [600, 10, 620, 30])[:self.n]]

    class Expr:
        def measure(self, img, f):
            happy = 6.0 if f["box"][0] < 600 else -1.0
            return {"logit": [happy if i == vision.HAPPY else 0.0 for i in range(len(vision.EXPRESSIONS))]}
    assert [x[:6] for x in vision.thumb_faces(path, Eye(3), Expr())] == ["サムネの右の"]
    assert "1 人" in vision.thumb_faces(path, Eye(1), Expr())[0]


def test_a_harsh_s_sound_is_found_in_the_film_sound(tmp_path):
    """声の高さの音に、短い高い音（サ行）を小さく混ぜた物は通し、強く混ぜた物は止める。"""
    import wave
    rate, rng = qc_rules.HISS_RATE, np.random.default_rng(3)
    t = np.arange(20 * rate) / rate
    s_sound = rng.normal(0, 1, len(t)) * (t % 0.5 < 0.06)
    found = {}
    for loud in (0.02, 0.5):
        path = tmp_path / f"{loud}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes((np.clip(0.1 * np.sin(2 * np.pi * 400 * t) + loud * s_sound, -1, 1) * 32767).astype("<i2").tobytes())
        found[loud] = qc_rules.hiss(qc_rules.Material(lock={}, clip=path))
    assert found[0.02] == [] and "サ行" in found[0.5][0]


def test_joins_without_a_breath_are_reported(normal):
    """継ぎ目が多い回で、間を残した物は通し、全部詰めた物は止める。"""
    rows = normal.lock["segments"]
    cuts = [round((a["end"] + b["start"]) / 2, 3) for a, b in pairwise(rows)][10:30]
    many = qc_rules.Material(lock={**normal.lock, "cut_points": cuts}, audio=normal.audio)
    assert qc_rules.tight_joins(many) == []
    assert "詰めすぎ" in qc_rules.tight_joins(qc_bench._tight(many, None))[0]


def test_a_long_stretch_without_any_change_is_reported(normal):
    long = {**normal.lock, "ranges": [[0.0, 1500.0]]}
    assert any("画が変わらない" in f for f in qc_rules.flow(qc_rules.Material(lock=long, spec=normal.spec)))


def look_rows(**change):
    """2分ぶんの、ふつうに映っている2人。change は後ろ半分の右の人だけに効かせる。"""
    ok = {"dark": 1.2, "burn": 0.0, "eye": 0.33, "size": 0.18, "sharp": 45.0, "skin": [55.0, 143.0, 136.0],
          "half": 1.0}
    turn = {False: 0.1, True: -0.1}      # 左の人は右を、右の人は左を向く
    return [{"t": t, "faces": [{"right": False, "turn": turn[False], **ok}, {"right": True, "turn": turn[True], **ok, **(change if t >= 60 else {})}]}
            for t in np.arange(0, 120, qc_picture.EVERY)]


def _film_of(path, vf, size="640x360"):
    import subprocess
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=10:d=30", "-vf", vf,
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def test_black_bars_and_stretching_that_the_material_does_not_have_are_reported(tmp_path):
    from backend.program_package import avsync
    ranges = [[0.0, 30.0]]
    raw = _film_of(tmp_path / "raw.mp4", "drawbox=x=0:w=60:h=ih:c=black:t=fill")      # 素材にもともとある左の縁
    assert avsync.framing(raw, ranges, _film_of(tmp_path / "same.mp4", "drawbox=x=0:w=60:h=ih:c=black:t=fill")) == []
    bars = _film_of(tmp_path / "bars.mp4", "drawbox=x=0:w=60:h=ih:c=black:t=fill,scale=640:300,pad=640:360:0:30,setsar=1")
    assert "上・下" in avsync.framing(raw, ranges, bars)[0]
    wide = _film_of(tmp_path / "wide.mp4", "drawbox=x=0:w=60:h=ih:c=black:t=fill,scale=480:360,setsar=1")
    assert "縦横比" in avsync.framing(raw, ranges, wide)[0]


def test_ordinary_faces_get_no_warning():
    assert qc_picture.judge(look_rows()) == []


@pytest.mark.parametrize(("change", "why"), [
    ({"dark": 0.6}, "逆光"), ({"burn": 0.05}, "白く飛んで"), ({"eye": 0.15}, "詰まって"), ({"eye": 0.5}, "空きすぎ"),
    ({"size": 0.08}, "小さすぎる"), ({"size": 0.4}, "寄りすぎ"), ({"sharp": 5.0}, "ピント"),
    ({"half": 0.4}, "片側だけ暗い"), ({"turn": 0.1}, "外側を向いて")])
def test_a_badly_shown_face_is_reported_once_with_the_side(change, why):
    found = qc_picture.judge(look_rows(**change))
    assert len(found) == 1 and why in found[0] and "右の人" in found[0]


def test_a_color_change_and_an_empty_picture_are_reported():
    rows = look_rows(skin=[40.0, 143.0, 136.0])
    assert any("肌の色" in f for f in qc_picture.judge(rows))
    gone = [{**r, "faces": [] if 30 <= r["t"] < 60 else r["faces"]} for r in look_rows()]
    assert any("誰の顔も映らない" in f for f in qc_picture.judge(gone))


def test_every_one_of_the_100_mistakes_says_how_it_is_guarded():
    from pathlib import Path

    from backend.program_package import finish, vision, voices
    d = json.loads((Path(qc_rules.__file__).parents[1] / "config" / "qc_failures_100.json").read_text(encoding="utf-8"))
    assert [r["no"] for r in d["items"]] == list(range(1, 101))
    names = {**qc_bench.OLD, **qc_rules.CHECKS}
    for r in d["items"]:
        assert r["status"] in d["status"], r
        if r["status"] in ("check", "part"):   # 名前を変えて、点検が黙って外れるのを止める
            by = r["by"]
            mod, _, func = by.partition(".")
            if mod in ("finish", "voices"):
                assert hasattr({"finish": finish, "voices": voices}[mod], func), r
                continue
            assert by in names or (by.startswith("vision.") and hasattr(vision, {"thumbs": "thumb_candidates"}.get(by[7:], by[7:]))), r


def _two_voices(levels=(0.1, 0.1), seconds=60):
    """2秒ずつ交互に話す2人。声の特徴の代わりに、音の高さを使う。"""
    from backend.program_package import voices
    n = 2 * voices.RATE
    t = np.arange(n) / voices.RATE
    return np.concatenate([levels[i % 2] * np.sin(2 * np.pi * (200, 600)[i % 2] * t) for i in range(seconds // 2)]).astype(np.float32)


def _pitch(x):
    f = np.abs(np.fft.rfft(x))
    rate = len(x) / 16000
    return np.array([f[int(200 * rate)], f[int(600 * rate)], 1e-3]) / np.linalg.norm(f)


def test_two_voices_of_different_loudness_are_told_apart():
    from backend.program_package import voices
    same = voices.track(_two_voices(), embed=_pitch)
    apart = voices.track(_two_voices((0.1, 0.03)), embed=_pitch)
    assert voices.uneven(same, []) < 1 < voices.APART < voices.uneven(apart, [])
    assert voices.uneven(apart, [[0.0, 1.5]]) == 0.0     # 測れるほど残っていない


def test_a_voice_that_turns_muffled_is_found_where_it_is():
    """途中の2分だけ、高い音が消える（マイクが外れた・電話のような声になった）。"""
    from backend.program_package import voices
    rng = np.random.default_rng(4)
    n = 360 * voices.RATE
    x = rng.normal(0, 0.05, n).astype(np.float32)
    t = np.arange(1.0, 358.0, 0.6)
    who = voices.Track(t, np.where((t // 3) % 2 < 1, 0.5, -0.5), np.full(len(t), -26.0))
    assert voices.tone_changes(who, x, []) == []
    part = np.fft.rfft(x[120 * voices.RATE:240 * voices.RATE])
    part[np.fft.rfftfreq(120 * voices.RATE, 1 / voices.RATE) > 1500] *= 0.03
    x[120 * voices.RATE:240 * voices.RATE] = np.fft.irfft(part)
    assert [w for w, _ in voices.tone_changes(who, x, [])] == [120.0]


def _lag_rows(picture, sound=0.0, fine=0.9):
    return [{"at": float(k), "corr": 0.9, "lag": None if p is None else p - sound, "fine": fine} for k, p in enumerate(picture)]


def test_the_place_of_a_picture_is_found_and_a_still_picture_is_not_guessed():
    from backend.program_package import avsync
    rng = np.random.default_rng(5)
    moving = rng.normal(0, 20, (120, 8, 8)).astype(np.float32)
    assert avsync.picture_lag(moving[24:84], moving) == pytest.approx(24 / avsync.FPS)
    assert avsync.picture_lag(np.repeat(moving[:1], 60, 0), np.repeat(moving[:1], 120, 0)) is None


def test_the_mouth_and_the_voice_must_agree_and_unmeasured_is_not_ok():
    from backend.program_package import avsync
    assert avsync.problems(_lag_rows([0.02, None, -0.02])) == []
    assert "声が遅い" in avsync.problems(_lag_rows([0.0, 0.1]))[0] and "声が早い" in avsync.problems(_lag_rows([-0.1]))[0]
    assert "測れる所が無い" in avsync.problems(_lag_rows([None, None]))[0]
    assert avsync.soft(_lag_rows([0.0], fine=0.9)) == [] and avsync.soft(_lag_rows([0.0], fine=0.5))


def test_the_points_to_look_at_follow_the_kept_ranges():
    from backend.program_package import avsync
    got = avsync.points([[10.0, 30.0], [100.0, 101.0], [200.0, 260.0]], 6)
    assert len(got) == 6 and got[0] == (0.5, 10.5)
    for at, src in got:
        assert src - at == pytest.approx(10.0 if at < 20 else 179.0)


def test_one_voice_is_not_split_into_two():
    from backend.program_package import voices
    t = np.arange(30 * voices.RATE) / voices.RATE
    with pytest.raises(voices.VoicesError):
        voices.track((0.1 * np.sin(2 * np.pi * 200 * t)).astype(np.float32), embed=_pitch)


def test_music_that_covers_the_voice_is_found_where_it_is():
    from backend.program_package import compare
    rng = np.random.default_rng(3)
    n = 180 * compare.RATE
    talking = (np.arange(n) // compare.RATE) % 3 < 2       # 2秒話して1秒休む
    before = rng.normal(0, 1, n) * np.where(talking, 0.1, 0.001)
    music = rng.normal(0, 1, n) * np.where(np.arange(n) < 60 * compare.RATE, 0.006, 0.03)   # 1分から後だけ大きい
    parts = compare.music_under(before, before + music, 0, 180)
    assert [d < compare.MUSIC_UNDER for _, d in parts] == [False, True, True]


def test_the_side_of_a_time_shift_is_reported(normal):
    late = {**normal.lock, "segments": [{**s, "start": s["start"] + 0.6, "end": s["end"] + 0.6} for s in normal.segments]}
    found = qc_rules.caption_sync(qc_rules.Material(lock=late, audio=normal.audio))
    assert found and all("0.6 秒遅い" in f for f in found)


def test_silence_that_cannot_be_measured_is_not_called_ok(normal):
    noise = np.random.default_rng(2).normal(0, 0.01, len(normal.audio)).astype(np.float32)
    assert any("測れない" in f for f in qc_rules.caption_sync(qc_rules.Material(lock=normal.lock, audio=noise)))


def test_the_command_says_what_it_did_not_look_at(normal, tmp_path, capsys):
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps(normal.lock, ensure_ascii=False), encoding="utf-8")
    assert qc_rules.main(["--lock", str(lock)]) == 0
    assert "映像: 見ていない" in capsys.readouterr().out


def test_the_calligraphy_chapter_is_not_placed_at_an_earlier_same_line():
    """同じ言い回しが前の雑談にもあるとき、章は見せる言葉の直前の頼みに立てる。"""
    segs = [{"start": 100, "end": 102, "text": "書いていただけますか"},
            {"start": 900, "end": 902, "text": "書いていただけますか"},
            {"start": 960, "end": 962, "text": "できました"}]
    assert (900.0, "揮毫") in ch.skeleton(segs)


def test_the_description_lists_a_missing_guest_instead_of_failing():
    from backend.program_package import description as de

    template = {"head": "頭", "guest_line": "{nth}{intro}{guest}", "closing_line": "{word_kind}{word}",
                "gift": "{call}{word}{deadline}"}
    spec = {"title": {"episode": "第3回"}, "ending": {"gift_title": "色紙"}}
    got = de.build(spec, template, "番組", {}, 10.0, [])
    assert any("post.call" in p for p in got["problems"])
