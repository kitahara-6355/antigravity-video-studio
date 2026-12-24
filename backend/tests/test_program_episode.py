"""完成版に OP・章の見出し・テロップ・ED を足す道具（backend/program_package/episode.py）。"""
import json
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest
from PIL import ImageFont

from backend.program_package import chapters as ch
from backend.program_package import episode as ep

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "backend" / "config" / "episode" / "20250922_久木田ヒロノブ.json"



@pytest.fixture
def fonts(monkeypatch):
    # フォントは gitignore（Google Fonts から取る）で CI には無い。無いときは Pillow 内蔵の字形で
    # 代える（日本語は豆腐になるが、置き場所と大きさの検査はできる）
    if not all((ep.th.FONT_DIR / f).exists() for f in ep.th.FONTS.values()):
        monkeypatch.setattr(ep.th, "font", lambda key, size: ImageFont.load_default(size))


def spec():
    return json.loads(SPEC.read_text(encoding="utf-8"))


def test_op_length_counts_the_overlapping_joins(tmp_path):
    s = {"opening": {"cuts": [[0, 5], [10, 14]], "title_seconds": 3}}
    assert ep.op_length(s) == 5 + 4 + 3 - ep.FADE * 2
    # 番組 OP があれば前に足す（言葉3枚＋番組名、今回の OP とのつなぎ目も重ねる）
    prog = tmp_path / "program.json"
    prog.write_text(json.dumps({"slides": ["a", "b", "c"], "slide_seconds": 3, "title_seconds": 4.5}))
    s["program"] = str(prog)
    assert ep.program_length(s) == 3 * 3 + 4.5
    assert ep.op_length(s) == ep.program_length(s) + (5 + 4 + 3 - ep.FADE * 2) - ep.FADE


def test_every_chapter_gets_a_heading_including_the_first():
    s = spec()
    body = ch.parse((ROOT / s["package"]).read_text(encoding="utf-8"))
    shown = [title for title in (t for _, t in body) if title not in s["chapters_skip"]]
    assert shown[0] == body[0][1]  # 第1章も出す（2026-10-23 北原さん）
    assert s["chapter_seconds"] >= 8


def test_name_pops_for_host_and_guest_do_not_overlap():
    s = spec()
    pops = sorted((p["at"], p["at"] + p.get("seconds", 7.0)) for p in s["name_pops"])
    assert {p["name"] for p in s["name_pops"]} >= {"北原美麗", "久木田ヒロノブ"}
    for (_, a1), (b0, _) in pairwise(pops):
        assert a1 <= b0


def test_chapters_are_shifted_by_the_opening_and_still_valid():
    s = spec()
    s["package"] = str(ROOT / s["package"])
    op = ep.op_length(s)
    shifted = ep.shifted_chapters(s, op)
    body = ch.parse(Path(s["package"]).read_text(encoding="utf-8"))
    assert shifted[0] == (0, s["op_chapter"])
    assert [t for t, _ in shifted[1:]] == [round(t + op) for t, _ in body]
    assert not ch.problems(shifted, op + 2558.37 + s["ending"]["seconds"])


def test_stamp_format():
    assert ep.stamp(65.9) == "1:05"
    assert ep.stamp(3725) == "1:02:05"


def test_overlays_never_overlap_each_other():
    s = spec()
    body = ch.parse((ROOT / s["package"]).read_text(encoding="utf-8"))
    shows = [(t + 1.0, t + 1.0 + s["chapter_seconds"]) for n, (t, title) in enumerate(body, 1)
             if title not in s["chapters_skip"]]
    shows += [(tp["at"], tp["at"] + tp.get("seconds", 5.0)) for tp in s["telops"]]
    shows.sort()
    for (a0, a1), (b0, _) in pairwise(shows):
        assert a1 <= b0, (a0, b0)


def test_telop_stays_in_the_picture_and_above_the_subtitles(fonts):
    im = ep.telop_card("剣閃", "久木田先生が作った筆文字フォント\n「鬼滅の刃」で使われている")
    x0, y0, x1, y1 = im.getbbox()
    fx0, fy0, fx1, _ = ep.th.FRAME
    assert fx0 <= x0 and x1 <= fx1 and fy0 <= y0 and y1 < 200


def test_chapter_heading_sits_just_under_the_top_of_the_picture(fonts):
    # 美麗さんの頭に近づかないよう上に詰める（2026-10-23 北原さん）。絵の外（黒い縁）には出ない
    x0, y0, _, y1 = ep.chapter_card(7, "フォント「剣閃」と「鬼滅の刃」").getbbox()
    assert ep.th.FRAME[1] <= y0 and y1 <= 140 and x0 >= ep.th.FRAME[0]


def test_first_chapter_heading_can_sit_at_the_top_right(fonts):
    # 美麗さん一人の場面は頭が左上に来るので、第1章は右上に寄せる（2026-10-23 北原さん）
    x0, _, x1, _ = ep.chapter_card(1, "オープニング・ゲスト紹介", right=True).getbbox()
    assert x1 <= ep.th.FRAME[2] and x0 > ep.W / 2
    assert 1 in spec()["chapters_right"]


def test_name_pops_stay_off_the_heads(fonts):
    # 久木田さんの名前が頭に掛かっていた（2026-10-23 北原さん）。頭の来る所（avoid）に1画素も掛けない
    pops = spec()["name_pops"]
    guest = next(p for p in pops if p["name"] == "久木田ヒロノブ")
    assert guest["avoid"]
    for p in pops:
        assert not ep.pop_hits(p), p["name"]


def test_gift_deadline_is_two_weeks_after_publishing():
    # 締切は動画公開から2週間後（2026-10-23 北原さん）。公開日が決まるまでは【未定】
    e = spec()["ending"]
    assert e["deadline_days"] == 14
    assert any("{deadline}" in s for s in e["gift_lines"])
    assert "【未定】" in " ".join(ep.gift_lines({**e, "publish_date": None}))
    assert "締切 11月14日（土）まで" in ep.gift_lines({**e, "publish_date": "2026-10-31"})


def test_the_picture_frame_can_differ_per_episode(monkeypatch, fonts):
    """第2回は絵の外の黒い縁が第1回と違い、章の見出しが黒い縁に掛かった（2026-12-17 北原さん）。
    指定の frame（絵のある所）があれば、見出しはその中に収める。"""
    monkeypatch.setattr(ep.th, "FRAME", ep.th.FRAME)
    monkeypatch.setattr(ep, "CHAPTER_Y", ep.CHAPTER_Y)
    frame = [100, 74, 1165, 645]
    ep.use_frame({"frame": frame})
    for right in (False, True):
        a = np.asarray(ep.chapter_card(10, "揮毫「一生懸命」", right))[..., 3]
        ys, xs = np.where(a)
        assert xs.min() >= frame[0] and xs.max() < frame[2] and ys.min() >= frame[1] and ys.max() < frame[3]
    ep.use_frame({})  # 指定が無ければ変えない
    assert list(ep.th.FRAME) == frame


def _ff(*args):
    import subprocess
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True, timeout=180)


def _probe(path):
    import subprocess
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    j = json.loads(r.stdout)
    return j["streams"][0]["width"], j["streams"][0]["height"], float(j["format"]["duration"])


@pytest.mark.parametrize("notice", [None, {"seconds": 1.5, "lines": ["一行目", "二行目", "三行目"]}])
def test_notice_sits_between_the_body_and_the_ending_and_the_file_is_1080p(tmp_path, fonts, notice):
    """第1回 v70: 本編の後・ED の前に 7 秒のお知らせ画面。v69 から 1080p（2026-11-28「1080p だけ」）。
    手で足していた 2 つを、指定（notice・height）だけで同じに作れることを確かめる。"""
    src = tmp_path / "body.mp4"
    _ff("-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30", "-f", "lavfi", "-i", "sine=f=440:sample_rate=48000",
        "-t", "4", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", str(src))
    theme = {"light": [214, 178, 196], "deep": [92, 52, 78]}
    s = {"source": str(src), "opening": {"cuts": [[0.0, 1.0]], "title_seconds": 1.0}, "ending": {"seconds": 1.0}}
    if notice:
        s["notice"] = notice
        ep.notice_card(s, theme).save(tmp_path / "notice.png")
    for name in ("title", "ending"):
        ep.th.background(theme).save(tmp_path / f"{name}.png")
    graph, inputs = ep._graph({**s, "_theme": theme}, [], 4.0, tmp_path)
    out = tmp_path / "out.mp4"
    _ff(*inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast",
        "-pix_fmt", "yuv420p", "-c:a", "aac", str(out))
    w, h, d = _probe(out)
    assert (w, h) == (1920, 1080)
    want = ep.op_length(s) + 4.0 + ep.notice_seconds(s) + 1.0
    assert abs(d - want) < 0.2


def test_a_notice_line_too_long_for_a_phone_is_refused(fonts):
    with pytest.raises(SystemExit, match="長すぎ"):
        ep.notice_card({"notice": {"lines": ["あ" * 60]}}, {"light": [214, 178, 196], "deep": [92, 52, 78]})


def test_the_ending_uses_the_endscreen_picture_when_given(tmp_path):
    from PIL import Image
    p = tmp_path / "ED.png"
    Image.new("RGB", (1920, 1080), (10, 200, 30)).save(p)
    im = ep.ending_image({"ending": {"image": str(p)}}, None, None)
    assert im.size == (ep.W, ep.H) and im.getpixel((5, 5)) == (10, 200, 30)


def test_the_endscreen_picture_is_laid_at_full_size_after_going_up_to_1080p(tmp_path, fonts):
    """ED の下絵（1920x1080）は縮めて上げると字が甘くなる。上げた後に元の大きさで重ね直す（第1回 v67〜v72 と同じ）。"""
    import numpy as np
    from PIL import Image, ImageDraw
    src = tmp_path / "body.mp4"
    _ff("-f", "lavfi", "-i", "color=c=gray:size=1280x720:rate=30", "-f", "lavfi", "-i", "sine=f=440:sample_rate=48000",
        "-t", "2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", str(src))
    ed = Image.new("RGB", (1920, 1080), (250, 250, 250))
    d = ImageDraw.Draw(ed)
    for x in range(100, 1800, 4):  # 2px の細い縞。縮めて上げるとつぶれる
        d.line([(x, 300), (x, 700)], fill=(0, 0, 0), width=2)
    edp = tmp_path / "ED.png"
    ed.save(edp)
    theme = {"light": [214, 178, 196], "deep": [92, 52, 78]}
    s = {"source": str(src), "opening": {"cuts": [[0.0, 0.5]], "title_seconds": 0.5},
         "ending": {"seconds": 1.5, "image": str(edp)}}
    ep.th.background(theme).save(tmp_path / "title.png")
    ep.ending_image(s, None, None).save(tmp_path / "ending.png")
    graph, inputs = ep._graph({**s, "_theme": theme}, [], 2.0, tmp_path)
    out = tmp_path / "out.mp4"
    _ff(*inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast",
        "-crf", "10", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out))
    frame = tmp_path / "last.png"
    _ff("-sseof", "-0.3", "-i", str(out), "-frames:v", "1", str(frame))
    got = np.asarray(Image.open(frame).convert("L"), dtype=float)[300:700, 100:1800]
    want = np.asarray(ed.convert("L"), dtype=float)[300:700, 100:1800]
    assert np.abs(got - want).mean() < 25  # 縮めて上げた絵だと縞が灰色につぶれて 100 を超える


# ---- 揮毫の門（backend/program_package/kigou.py・2026-12-18） ----------------------------------
# 字幕は作り物。回の中身（本物の字幕）はリポジトリに入れない。

def _kigou_lock(ranges, texts):
    return {"ranges": ranges, "segments": [{"start": a, "end": b, "text": t} for a, b, t in texts]}


_TALK = [(0.0, 5.0, "今日は書いていただく日です"), (60.0, 64.0, "ではこの字を書いていただきたいと思います"),
         (64.1, 66.0, "よろしくお願いします")]


def test_kigou_stops_a_cut_in_the_middle_of_the_writing_and_a_short_voice():
    """第2回 v1（2026-12-16 北原さん）: 書きながら話したので無言の場面と分からず、途中を切り「あっ」も字幕にした。"""
    from backend.program_package import kigou
    lock = _kigou_lock([[0, 90], [95, 200]],  # 素材 90〜95 秒を切った → 本編 90 秒
                       [*_TALK, (85.0, 86.0, "あっ"), (120.0, 122.0, "書きました"), (123.0, 124.0, "じゃーん")])
    r = kigou.check(lock)
    assert [sp["body"] for sp in r["spans"]] == [[74.0, 120.0]]  # 頼みの 10 秒後から、見せる言葉まで
    assert sorted(x["kind"] for x in r["ng"]) == ["cut", "voice"]
    assert any(x["kind"] == "cut" and x["at"] == 90.0 for x in r["ng"])


def test_kigou_lets_the_preparation_be_trimmed_and_the_talk_after_the_reveal_be_cut():
    """北原さんが通した v2: 頼みの直後（筆を取る所）と、見せた後は切ってよい。前振りの「書いていただく」は始まりにしない。"""
    from backend.program_package import kigou
    lock = _kigou_lock([[0, 68], [75, 125], [130, 200]],
                       [*_TALK, (115.0, 117.0, "今書いていただいたんですけど"), (118.0, 120.0, "書きました")])
    r = kigou.check(lock)
    assert r["ng"] == [] and r["unsure"] == []
    assert r["spans"][0]["from"].startswith("ではこの字を")


def test_kigou_does_not_pass_silently_when_the_reveal_is_not_found():
    from backend.program_package import kigou
    r = kigou.check(_kigou_lock([[0, 100], [101, 3000]], [*_TALK, (2000.0, 2001.0, "ありがとうございました")]))
    assert r["ng"] == [] and len(r["unsure"]) == 1


def test_kigou_command_exit_codes(tmp_path):
    from backend.program_package import kigou
    p = tmp_path / "x.lock.json"
    p.write_text(json.dumps(_kigou_lock([[0, 90], [95, 200]], [*_TALK, (120.0, 122.0, "書きました")]),
                            ensure_ascii=False), encoding="utf-8")
    assert kigou.main(["check", str(p)]) == 1
    assert kigou.main(["check", str(p), "--span", "0", "10"]) == 0


def test_only_the_part_under_a_changed_telop_is_made_again(tmp_path, fonts, monkeypatch):
    """44分の回でテロップを1つ直すと、1080p の書き出しを全部やり直していた。掛かる小分けだけを作り直す。"""
    import numpy as np

    from backend import render_parts as rp
    src = tmp_path / "body.mp4"
    store = tmp_path / "body.parts"
    parts = [rp.Part(0, 90, 0), rp.Part(90, 90, 90), rp.Part(180, 90, 180)]
    for k, p in zip("abc", parts, strict=True):
        store.mkdir(exist_ok=True)
        _ff("-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:duration=3,hue=h={p.at}", "-c:v", "libx264", "-preset",
            "ultrafast", "-pix_fmt", "yuv420p", "-video_track_timescale", "15360", str(store / f"{k}.mp4"))
    _ff("-f", "lavfi", "-i", "sine=f=440:sample_rate=48000:duration=9", "-ac", "2", "-c:a", "aac", str(tmp_path / "a.m4a"))
    rp.join([store / f"{k}.mp4" for k in "abc"], 270, tmp_path / "a.m4a", src)
    rp.record(src, store, parts, list("abc"))
    monkeypatch.setattr(ep, "ENCODE", ["-c:v", "libx264", "-crf", "20", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-r", "30"])
    theme = {"light": [214, 178, 196], "deep": [92, 52, 78]}
    s = {"source": str(src), "opening": {"cuts": [[0.0, 1.0]], "title_seconds": 1.0}, "ending": {"seconds": 1.0},
         "telops": [{"at": 4.0, "seconds": 1.5, "head": "言葉", "body": "説明"}], "_theme": theme}
    for name in ("title", "ending"):
        ep.th.background(theme).save(tmp_path / f"{name}.png")

    def make(body: str, dst: Path) -> dict:
        s["telops"][0]["body"] = body
        ep.telop_card("言葉", body).save(tmp_path / "tp00.png")
        assert ep._by_parts(s, [], tmp_path, dst)
        return {f.name: f.stat().st_mtime_ns for f in (dst.parent / "parts").glob("*.mp4")}

    out = tmp_path / "out" / "x.mp4"
    out.parent.mkdir()
    first = make("説明", out)
    assert _probe(out)[:2] == (1920, 1080) and len(rp.frame_times(out)) == round((ep.op_length(s) + 9 + 1) * 30)
    graph, inputs = ep._graph(s, [], 9.0, tmp_path)
    whole = tmp_path / "whole.mp4"
    _ff(*inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]", *ep.ENCODE, "-c:a", "aac", str(whole))

    def look(path):
        import subprocess
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vf", "fps=2,scale=160:90", "-pix_fmt",
                            "rgb24", "-f", "rawvideo", "-"], capture_output=True, check=True)
        return np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, 90, 160, 3).astype(int)

    a, b = look(out), look(whole)
    assert len(a) == len(b) and max(np.abs(x - y).mean() for x, y in zip(a, b, strict=True)) < 4  # 色も ED も全編と同じ
    second = make("直した説明", out)
    assert len(set(second) - set(first)) == 1 and all(second[k] == v for k, v in first.items() if k in second)
