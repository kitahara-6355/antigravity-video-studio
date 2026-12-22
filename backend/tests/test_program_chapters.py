"""概要欄のチャプターの点検（backend/program_package/chapters.py）。"""
import json
from itertools import pairwise

import numpy as np
import pytest

from backend.program_package import chapters as ch
from backend.program_package import qc_bench, qc_rules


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
            "name_pops": [{"name": "山川ミドリ", "at": 10.0}], "telops": [{"head": "太鼓", "at": 20.0}]}
    return qc_rules.Material(lock=lock, audio=x.astype(np.float32), spec=spec, post="山川ミドリさんと話しました。\n\n▼ゲスト\n山川ミドリ\n\n▼チャプター")


@pytest.fixture(scope="module")
def normal():
    return episode()


def test_a_normal_episode_gets_no_warning(normal):
    assert {k: v for k, fn in qc_rules.CHECKS.items() if (v := fn(normal))} == {}


FOUND_BY_RULES = ["filler", "connective", "stage_voice", "mojibake", "tag_left", "half_kana", "bad_break", "same_twice",
                  "mixed_spelling", "blank", "too_fast", "too_long", "overlap", "swapped", "shift_early", "shift_late",
                  "late_half", "lost_one", "lost_run", "stub", "repeat", "cut_word", "mute_1", "mute_4", "half_quiet",
                  "distorted", "hum", "click", "dead_air", "overlay_same_time", "overlay_after_end", "date_none", "post_blank", "post_typo"]


@pytest.mark.parametrize("defect", FOUND_BY_RULES)
def test_each_planted_mistake_is_found(normal, defect):
    chosen = [d for d in qc_bench.DEFECTS if d.id == defect]
    r = qc_bench.run(normal, qc_rules.CHECKS, seeds=2, defects=chosen)
    row = r["rows"][0]
    assert row["tried"] and row["found"] == row["tried"], row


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
