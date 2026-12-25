"""仕上げ版の音だけを差し替える道具（backend/program_package/remix.py・2026-11-12）。

映像は写すだけ。番組 OP の曲の入れ替え・BGM（話している間は下げる）・音割れ止めを実測で確かめる。
"""
import re
import subprocess

import pytest

from backend.program_package import remix

SPEC = {"recording": "rec"}
TL = {"program": 4.0, "body": 6.0}
REAL_TIMELINE = remix.timeline


def _ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True, timeout=120)


@pytest.fixture
def episode(tmp_path):
    """12 秒の仕上げ版。頭 4 秒は前の曲（440Hz）、8 秒目までは無音、8 秒目から話し声の代わり（440Hz）。
    話し声は +6 dBFS まで出る（v62 の 7:34 の音割れの再現）。"""
    path = tmp_path / "ep.mp4"
    _ff("-f", "lavfi", "-i", "testsrc=size=320x180:rate=30", "-f", "lavfi",
        "-i", "aevalsrc='if(lt(t,4)+gte(t,8),2*sin(2*PI*440*t),0)':s=48000:c=stereo",
        "-t", "12", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(path))
    return path


@pytest.fixture
def tone(tmp_path):
    def make(freq, name):
        p = tmp_path / name
        _ff("-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000", "-t", "5", "-c:a", "aac", str(p))
        return p
    return make


@pytest.fixture(autouse=True)
def fixed_timeline(monkeypatch):
    monkeypatch.setattr(remix, "timeline", lambda spec: TL)


def level(path, a, b, band=None):
    """a〜b 秒の音の大きさ（dBFS の RMS）。band を付けるとその周波数の辺りだけ。"""
    f = f"atrim={a}:{b}" + (f",bandpass=f={band}:w=60" if band else "") + ",astats=metadata=0"
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "info", "-i", str(path), "-af", f, "-f", "null", "-"],
                       capture_output=True, text=True, check=True)
    m = re.findall(r"RMS level dB: (-?[\d.]+|-inf)", r.stderr)[-1]
    return -200.0 if m == "-inf" else float(m)


def peak(path):
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "info", "-i", str(path), "-af", "astats=metadata=0", "-f", "null",
                        "-"], capture_output=True, text=True, check=True)
    return float(re.findall(r"Peak level dB: (-?[\d.]+)", r.stderr)[-1])


def test_the_limiter_alone_stops_the_clipping_and_copies_the_picture(tmp_path, episode):
    assert peak(episode) > 3.0
    dst = remix.remix(SPEC, episode, {"op_music": None, "bgm": None}, "v67", tmp_path / "out")
    assert peak(dst) <= -0.5
    v = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_name,nb_frames",
                        "-of", "csv=p=0", str(dst)], capture_output=True, text=True, check=True).stdout
    src = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                          "stream=codec_name,nb_frames", "-of", "csv=p=0", str(episode)],
                         capture_output=True, text=True, check=True).stdout
    assert v == src
    assert abs(remix.duration(dst) - remix.duration(episode)) < 0.1


def test_a_peak_over_the_line_after_encoding_is_written_again_lower(tmp_path, episode, monkeypatch):
    seen, real = [1.2, -0.1], remix.graph
    limits = []
    monkeypatch.setattr(remix, "peak_of", lambda p: seen.pop(0))
    monkeypatch.setattr(remix, "graph", lambda audio, *a: limits.append(audio["peak_db"]) or real(audio, *a))
    remix.remix(SPEC, episode, {"op_music": None, "bgm": None}, "v67", tmp_path / "out")
    assert not seen and limits[0] == -1.5 and limits[1] < -1.5 - 0.7


def test_the_op_music_is_replaced_only_in_the_program_opening(tmp_path, episode, tone):
    dst = remix.remix(SPEC, episode, {"op_music": {"path": str(tone(1000, "op.m4a")), "volume": 0.5}}, "v67",
                      tmp_path / "out")
    assert level(dst, 0.5, 3.0, band=440) < -50        # 前の曲は消えた
    assert level(dst, 0.5, 3.0, band=1000) > -40       # 新しい曲が入った（sine は -21 dBFS・音量 0.5）
    assert level(dst, 9.0, 11.0, band=440) > -15       # 本編の声はそのまま
    assert level(dst, 9.0, 11.0, band=1000) < level(episode, 9.0, 11.0, band=1000) + 2  # 曲は番組 OP の外に出ない


def test_bgm_sits_under_the_body_and_ducks_while_someone_speaks(tmp_path, episode, tone):
    audio = {"bgm": {"path": str(tone(1000, "bgm.m4a")), "volume_db": -12, "fade": 0.5, "ranges": [[0.5, 5.8]]}}
    dst = remix.remix(SPEC, episode, audio, "v67", tmp_path / "out")
    quiet = level(dst, 7.0, 7.8, band=1000)     # 本編 1.0〜1.8 秒・誰も話していない
    talk = level(dst, 9.5, 11.0, band=1000)     # 本編 3.5〜5.0 秒・話している
    assert -45 < quiet < -25   # sine -21 dBFS に -12 dB
    assert talk < quiet - 6
    assert level(dst, 0.5, 3.0, band=1000) < level(episode, 0.5, 3.0, band=1000) + 2  # 番組 OP には敷かない


def test_no_ducking_keeps_the_bgm_level(tmp_path, episode, tone):
    audio = {"bgm": {"path": str(tone(1000, "bgm.m4a")), "volume_db": -12, "fade": 0.5, "ranges": [[0.5, 5.8]],
                     "duck": False}}
    dst = remix.remix(SPEC, episode, audio, "v67", tmp_path / "out")
    assert abs(level(dst, 7.0, 7.8, band=1000) - level(dst, 9.5, 11.0, band=1000)) < 3


def test_a_provisional_song_marks_the_name_and_short_ranges_are_refused(tmp_path, episode, tone):
    assert remix.output_name(SPEC, {"bgm": {"provisional": True}}, "v67") == "rec_v67_仮曲入り.mp4"
    assert remix.output_name(SPEC, {"bgm": {}}, "v67") == "rec_v67.mp4"
    with pytest.raises(ValueError):
        remix.graph({"bgm": {"path": "x", "fade": 3, "ranges": [[0, 4]]}}, TL, 12.0)


def test_clips_and_review_copy(tmp_path, episode):
    dst = remix.remix(SPEC, episode, {}, "v67", tmp_path / "out")
    c = remix.clip(dst, 6.0, 3.0, "0s")
    assert abs(remix.duration(c) - 3.0) < 0.6
    rv = remix.review_copy(dst)
    assert rv.name == "rec_v67_確認用360p.mp4"
    assert abs(remix.duration(rv) - remix.duration(dst)) < 0.2


def test_a_short_song_is_looped_with_a_crossfade_not_a_hard_jump(tmp_path, episode):
    """3 秒の曲（終わりの 0.5 秒で消える）を 5.8 秒の区間に敷くと、継ぎ目で重ねてつなぐ。
    -stream_loop だと継ぎ目で急に頭へ戻る（消えた所がそのまま穴になる）。"""
    song = tmp_path / "short.m4a"
    _ff("-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000", "-t", "3", "-af", "afade=t=out:st=2.5:d=0.5",
        "-c:a", "aac", str(song))
    audio = {"bgm": {"path": str(song), "volume_db": -6, "fade": 0.5, "duck": False, "loop_crossfade": 1.0,
                     "ranges": [[0.0, 5.8]]}}
    _, g = remix.graph({**audio, "bgm": {**audio["bgm"], "_len": 3.0}}, TL, 12.0)
    assert "acrossfade" in g and "stream_loop" not in g
    dst = remix.remix(SPEC, episode, audio, "v67", tmp_path / "out")
    # 曲の終わり（2.5〜3 秒で消える）を重ねてつなぐので、継ぎ目（本編 2.0〜2.5 秒＝仕上げ版 8.0〜8.5）でも鳴っている
    assert level(dst, 8.0, 8.5, band=1000) > -40


def test_ed_music_sits_only_on_the_ending(tmp_path, episode, tone, monkeypatch):
    """ED（最後の 3 秒＝9〜12 秒）だけに曲を敷く。BGM の既定の範囲は ED の手前で終わる。"""
    tl = {**TL, "ed": 3.0}
    monkeypatch.setattr(remix, "timeline", lambda spec: tl)
    audio = {"ed_music": {"path": str(tone(1000, "ed.m4a")), "volume": 0.5, "fade_in": 0.3, "fade_out": 0.5}}
    dst = remix.remix(SPEC, episode, audio, "v67", tmp_path / "out")
    assert level(dst, 9.6, 11.0, band=1000) > -40      # ED に曲が入った
    assert level(dst, 6.0, 8.5, band=1000) < level(episode, 6.0, 8.5, band=1000) + 2  # 本編には出ない
    inputs, _ = remix.graph({"bgm": {"path": "b", "fade": 0.5}, "ed_music": {"path": "e"}}, tl, 12.0)
    assert inputs[inputs.index("b") - 2] == "3.000"     # BGM は本編 0〜3 秒（12 − 6 − 3）
    with pytest.raises(ValueError):
        remix.graph({"ed_music": {"path": "e"}}, TL, 12.0)


def test_ed_music_can_start_quietly_under_the_closing_words(tmp_path, episode, tone, monkeypatch):
    """第1回 v69（2026-11-26 美麗さん「EDは私の言葉の途中から」）: ED の画面（9 秒）の 2 秒前から -14dB で入れ、
    画面の 0.5 秒前から上げて、画面の頭で元の大きさ。"""
    tl = {**TL, "ed": 3.0}
    monkeypatch.setattr(remix, "timeline", lambda spec: tl)
    ed = {"path": str(tone(1000, "ed.m4a")), "volume": 0.5, "fade_in": 0.05, "fade_out": 0.5, "start": 2.0,
          "lead": 2.0, "lead_db": -14.0, "rise": 0.5}
    dst = remix.remix(SPEC, episode, {"ed_music": ed}, "v67", tmp_path / "out")
    full = level(dst, 9.6, 11.0, band=1000)
    low = level(dst, 7.2, 8.3, band=1000)
    assert full > -40
    assert -17 < low - full < -11                      # 締めの言葉の下では約 14dB 小さい
    assert level(dst, 6.2, 6.8, band=1000) < low - 10  # 先入れより前には出ない


def test_the_ed_screen_lands_on_the_song_start_even_with_a_lead():
    """曲の start 秒目が ED の画面の頭に来る。先入れの分だけ曲を前から鳴らし、足りなければ無音を前に置く。"""
    tl = {**TL, "ed": 20.0}
    inputs, g = remix.graph({"ed_music": {"path": "e", "start": 25.0, "lead": 18.0}}, tl, 60.0)
    assert inputs[inputs.index("-ss") + 1] == "7.000"   # 25 − 18
    assert "adelay=22000" in g                          # 60 − 20 − 18 秒から鳴る
    inputs, g = remix.graph({"ed_music": {"path": "e", "start": 5.0, "lead": 8.0}}, tl, 60.0)
    assert inputs[inputs.index("-ss") + 1] == "0.000" and "adelay=3000:all=1,volume" in g
    with pytest.raises(ValueError):                     # 本編より長い先入れは止める
        remix.graph({"ed_music": {"path": "e", "lead": 40.0}}, tl, 60.0)


def test_the_notice_screen_counts_as_part_of_the_ending_for_the_music(monkeypatch):
    """お知らせ画面（v70・7 秒）は ED の前に入るので、曲の上では ED の一部（ED の曲はお知らせの頭で元の大きさ）。"""
    monkeypatch.setattr(remix.ep, "program_length", lambda spec: 4.0)
    monkeypatch.setattr(remix.ep, "op_length", lambda spec: 6.0)
    assert REAL_TIMELINE({"ending": {"seconds": 20}})["ed"] == 20.0
    assert REAL_TIMELINE({"ending": {"seconds": 20}, "notice": {"lines": ["a"]}})["ed"] == 27.0


# ── 第1回と照らす門（compare.py・2026-12-18）─────────────────────────────
# 第2回 v1〜v3 は曲が台帳どおりかだけを確かめ、第1回の公開版と比べていなかった（OP の曲が違う、と 12-16 北原さん）。
# 書き出した本編の OP・ED の音が、どの曲の何秒目か、声との差は何 dB かを測り、見本と照らす。

def _song_wav(path, seed, seconds=30, rate=16000):
    """曲の代わり: 3 kHz より下に絞った乱数の音（決まった seed で毎回同じ）。"""
    import wave

    import numpy as np
    x = np.random.default_rng(seed).standard_normal(seconds * rate)
    x = np.convolve(x, np.ones(4) / 4, mode="same")
    x = (0.3 * x / np.abs(x).max() * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(x.tobytes())
    return path


@pytest.fixture
def program_cut(tmp_path):
    """30 秒の本編: 頭 6 秒は曲 A の 3 秒目から、6〜24 秒は声の代わり（300Hz）、最後の 6 秒は曲 A の 5 秒目から。"""
    a = _song_wav(tmp_path / "a.wav", 1)
    b = _song_wav(tmp_path / "b.wav", 2)
    out = tmp_path / "cut.mp4"
    _ff("-f", "lavfi", "-i", "color=c=white:size=320x180:rate=30:d=30",
        "-ss", "3", "-t", "6", "-i", str(a),
        "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=16000:d=18",
        "-ss", "5", "-t", "6", "-i", str(a),
        "-filter_complex", "[1:a][2:a][3:a]concat=n=3:v=0:a=1[a]", "-map", "0:v", "-map", "[a]",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-t", "30", str(out))
    return out, a, b


def _audio(op, ed, op_start=3.0, ed_start=5.0):
    return {"op_music": {"path": str(op), "start": op_start}, "ed_music": {"path": str(ed), "start": ed_start, "fade_out": 0}}


def test_compare_finds_which_second_of_the_song_is_playing_in_the_op_and_ed(program_cut):
    from backend.program_package import compare
    video, a, _ = program_cut
    m = compare.measure(video, {"program": 6.0, "ed": 6.0}, _audio(a, a, op_start=2.0, ed_start=6.0))
    assert m["format"] == {"width": 320, "height": 180}
    assert m["op"]["corr"] > 0.8 and abs(m["op"]["song_at"] - 3.0) < 0.05  # 台帳の 2 秒目の近くを探し、3 秒目を見つける
    assert m["ed"]["corr"] > 0.8 and abs(m["ed"]["song_at"] - 5.0) < 0.05
    assert m["op"]["minus_voice_db"] < 0  # 乱数の曲は 300Hz の声より小さく作ってある


def test_compare_stops_a_different_song_and_a_shifted_entry_against_the_reference(program_cut):
    from backend.program_package import compare
    video, a, b = program_cut
    good = compare.measure(video, {"program": 6.0, "ed": 6.0}, _audio(a, a))
    ref = {"format": {"width": 320, "height": 180},
           "op": {"track": "a.wav", "song_at": 3.0, "minus_voice_db": good["op"]["minus_voice_db"]},
           "ed": {"track": "a.wav", "song_at": 5.0, "minus_voice_db": good["ed"]["minus_voice_db"]}}
    assert compare.failed(compare.check(good, ref)) == []
    wrong = compare.measure(video, {"program": 6.0, "ed": 6.0}, _audio(b, a))  # OP に別の曲（第2回 v1 の誤り）
    ids = {r["id"] for r in compare.failed(compare.check(wrong, ref))}
    assert {"op_track", "op_corr"} <= ids and not ids & {"ed_track", "ed_corr", "ed_song_at"}
    shifted = dict(good, op=dict(good["op"], song_at=4.0), format={"width": 1280, "height": 720})
    ids = {r["id"] for r in compare.failed(compare.check(shifted, ref))}
    assert ids == {"op_song_at", "format"}


def test_compare_command_exit_codes(tmp_path):
    import json

    from backend.program_package import compare
    m = {"format": {"width": 1920, "height": 1080}, "op": {"track": "x", "corr": 0.9, "song_at": 8.5, "minus_voice_db": -3}}
    ref = {"format": {"width": 1920, "height": 1080}, "op": {"track": "x", "song_at": 8.5, "minus_voice_db": -3.5}}
    (tmp_path / "m.json").write_text(json.dumps(m), encoding="utf-8")
    (tmp_path / "r.json").write_text(json.dumps(ref), encoding="utf-8")
    assert compare.main(["check", str(tmp_path / "m.json"), "--ref", str(tmp_path / "r.json")]) == 0
    ref["ed"] = {"track": "y", "song_at": 0, "minus_voice_db": -6}  # 見本にある ED が無い
    (tmp_path / "r.json").write_text(json.dumps(ref), encoding="utf-8")
    assert compare.main(["check", str(tmp_path / "m.json"), "--ref", str(tmp_path / "r.json")]) == 1


def test_本編の声は1分ごとの中央値で測り笑い声の1分に引きずられない(monkeypatch):
    from backend.program_package import compare
    """真ん中の 60 秒だけで測ると、そこが笑い声の回で声が 2dB 以上大きく出て、曲の釣り合いが狂った（2026-12-23）。"""
    n = compare.RATE * 60
    body = compare.np.concatenate([compare.np.full(n, v, dtype="float32") for v in (0.1, 0.1, 0.9, 0.1, 0.1)])
    asked = []
    monkeypatch.setattr(compare, "pcm", lambda path, start=0.0, dur=None, rate=compare.RATE: (asked.append((start, dur)), body)[1])
    assert abs(compare.voice_level("x.mp4", 10.0, 20.0, 330.0) - (-20.0)) < 0.1
    assert asked == [(10.0, 300.0)]  # OP と ED は声に数えない
