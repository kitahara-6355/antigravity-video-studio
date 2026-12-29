"""完成版から縦長の Shorts を切り出す道具（backend/program_package/shorts.py）。"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import ImageFont

from backend.program_package import shorts as sh

SEGS = [
    {"start": 10.0, "end": 13.0, "text": "一つめ"},
    {"start": 13.5, "end": 18.0, "text": "二つめ\nの行"},
    {"start": 20.0, "end": 24.0, "text": "三つめ"},
]
SPEC = Path(__file__).resolve().parents[1] / "config" / "shorts" / "20250922_久木田ヒロノブ.json"



@pytest.fixture
def fonts(monkeypatch):
    # フォントは gitignore（Google Fonts から取る）で CI には無い。無いときは Pillow 内蔵の字形で
    # 代える（日本語は豆腐になるが、置き場所と大きさの検査はできる）
    if not all((sh.th.FONT_DIR / f).exists() for f in sh.th.FONTS.values()):
        monkeypatch.setattr(sh.th, "font", lambda key, size: ImageFont.load_default(size))


def test_cue_times_snap_to_the_whole_subtitle():
    # "0:13" は2つめの字幕の出だし → 終わりはその字幕の終わりまで
    assert sh.snap(["0:10", "0:13"], SEGS) == (10.0 - sh.LEAD, 18.0 + sh.TAIL)


def test_plain_seconds_are_used_as_they_are():
    assert sh.snap([11.0, 19.5], SEGS) == (11.0, 19.5)


def test_an_output_range_is_traced_back_to_the_raw():
    ranges = [(0.0, 10.0), (15.0, 30.0)]  # 10〜15秒は切ってある
    assert sh.raw_pieces(8.0, 12.0, ranges) == [(8.0, 10.0), (15.0, 17.0)]
    assert sh.raw_pieces(2.0, 5.0, ranges) == [(2.0, 5.0)]


def test_subtitles_are_moved_onto_the_clip_timeline():
    cues = sh.clip_cues([(12.0, 15.0), (20.0, 22.0)], SEGS)
    # 1つめの区間: 一つめ(12-13) と 二つめ(13.5-15)、2つめの区間は 3秒後から 三つめ
    assert [(round(a, 2), round(b, 2), t) for a, b, t in cues] == [
        (0.0, 1.0, "一つめ"), (1.5, 3.0, "二つめ\nの行"), (3.0, 5.0, "三つめ")]


def test_ass_time_format():
    assert sh.ass_time(3725.5) == "1:02:05.50"


def test_every_clip_fits_a_short():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    keys = [c["key"] for c in spec["clips"]]
    assert len(keys) == len(set(keys))
    for c in spec["clips"]:
        assert len(c["title"]) == 2 and c["parts"]


def test_a_framed_panel_keeps_the_picture_shape_and_centre():
    x, y, w, h = sh.panel({"inset": 40})
    assert (x, w) == (40, sh.W - 80) and h % 2 == 0
    assert abs(w / h - sh.W / sh.VIDEO_H) < 0.01
    assert y + h / 2 == sh.VIDEO_Y + sh.VIDEO_H / 2
    assert sh.panel(None) == (0, sh.VIDEO_Y, sh.W, sh.VIDEO_H)


def test_the_frame_surrounds_the_picture(fonts):
    im = sh.card(["あ", "い"], "う", sh.LILAC, {"inset": 40, "width": 14, "shadow": True})
    x, y, w, h = sh.panel({"inset": 40})
    gold = sh.GOLD_FRAME
    assert im.getpixel((x - 8, y + h // 2)) == gold and im.getpixel((x + w + 6, y + h // 2)) == gold
    assert im.getpixel((sh.W // 2, y - 8)) == gold


def test_every_short_has_a_post_text_in_posting_order():
    # Shorts を先に投稿用に仕上げる（2026-10-25 北原さん）。順番の全部に投稿文があり、YouTube の上限内
    from backend.program_package import shorts_kit as kit
    s = json.loads(SPEC.read_text(encoding="utf-8"))
    assert not kit.problems(s)
    t = kit.post_text(s, "S1")
    assert "#Shorts" in t["description"] and "【本編の公開後に URL を入れる】" in t["description"]
    assert kit.post_text({**s, "posts": {**s["posts"], "main_url": "https://youtu.be/x"}}, "S1")["description"].count("https://youtu.be/x") == 1


def _kit_spec(order):
    return {"recording": "r", "layout": "frame",
            "clips": [{"key": k, "title": ["一", k], "parts": [[0, 5]]} for k in ("S1", "S2")],
            "post_order": {"order": order, "pace": "2日おき"},
            "posts": {"footer": [], "tags": ["#Shorts"],
                      "items": {k: {"title": k, "body": ["あ"], "label": f"名{k}"} for k in ("S1", "S2")}}}


def test_reordering_the_kit_leaves_no_old_numbers(monkeypatch, tmp_path):
    """順番を変えて作り直すと、前の番号の写しが残って同じショートが2つ並んでいた。"""
    from backend.program_package import shorts_kit as kit
    monkeypatch.setattr(kit, "duration", lambda p: 30.0)
    src, out = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    for k in ("S1", "S2"):
        (src / f"r_{k}.mp4").write_bytes(k.encode())
    kit.build(_kit_spec(["S1", "S2"]), src, out)
    (out / "メモ.mp4").write_bytes(b"x")   # 番号の無い物は触らない
    kit.build(_kit_spec(["S2", "S1"]), src, out)
    assert sorted(p.name for p in out.glob("*.mp4")) == ["01_S2_名S2.mp4", "02_S1_名S1.mp4", "メモ.mp4"]
    assert sorted(p.name for p in (out / kit.OLD_DIR).iterdir()) == ["01_S1_名S1.mp4", "02_S2_名S2.mp4"]


def test_the_kit_stops_on_a_short_made_from_an_old_choice(monkeypatch, tmp_path):
    from backend.program_package import shorts_kit as kit
    monkeypatch.setattr(kit, "duration", lambda p: 30.0)
    spec = _kit_spec(["S1", "S2"])
    for c in spec["clips"]:
        mp4 = tmp_path / f"r_{c['key']}.mp4"
        mp4.write_bytes(b"x")
        sh.note_path(mp4).write_text(json.dumps(sh._made_from(spec, c)), encoding="utf-8")
    kit.build(spec, tmp_path, tmp_path / "out")
    spec["clips"][1]["title"] = ["一", "新しい題"]
    with pytest.raises(SystemExit, match="--only S2"):
        kit.build(spec, tmp_path, tmp_path / "out")


def test_filter_path_windows():
    """Windows のパスは ffmpeg のフィルタの中で / と \\: に直す（2026-12-16 PC で止まった）。"""
    from backend.program_package.shorts import _filter_path
    assert _filter_path(r"C:\Temp\x\subs.ass") == "C\\:/Temp/x/subs.ass"
    assert _filter_path("/tmp/a/subs.ass") == "/tmp/a/subs.ass"


def test_parts_out_of_time_order_are_all_read(monkeypatch, tmp_path):
    """後の場面を先に見せる区間の並びでも、前の場面を読み飛ばさない（trim が負にならない）。"""
    import re

    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"ranges": [[0, 100]]}), encoding="utf-8")
    spec = {"recording": "r", "names": ["左", "右"], "lock": str(lock), "clips": []}
    clip = {"key": "S1", "title": ["一", "二"], "parts": [[50, 51], [5, 6]]}
    ran = []
    monkeypatch.setattr(sh, "card", lambda *a, **k: ImageOf())
    monkeypatch.setattr(sh, "level_gain", lambda *a: 0.0)
    monkeypatch.setattr(sh, "frame_rate", lambda raw: "30/1")
    monkeypatch.setattr(sh.subprocess, "run", lambda cmd, **k: ran.append(cmd))
    dst = sh.render(spec, clip, tmp_path / "raw.mp4", [{"start": 0, "end": 1, "text": "あ"}], tmp_path)
    assert sh.is_current(dst, spec, clip) and not sh.is_current(dst, spec, {**clip, "title": ["一", "三"]})
    cmd = ran[0]
    assert float(cmd[cmd.index("-ss") + 1]) == 4.0
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert re.findall(r"\]trim=([-\d.]+):([-\d.]+)", graph) == [("46.000", "47.000"), ("1.000", "2.000")]


class ImageOf:
    def save(self, path):
        Path(path).write_bytes(b"")


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg が無い")
@pytest.mark.parametrize("volume", ["18dB", "-10dB"])
@pytest.mark.parametrize("layout", ["frame", "vertical"])
def test_the_short_keeps_the_frame_rate_and_levels_the_sound(monkeypatch, tmp_path, fonts, volume, layout):
    """30 コマの素材が 25 コマに落ちず、音は約 -14 LUFS にそろって 0 dBFS を超えない。"""
    from backend.program_package import vertical_reframe as vr
    from backend.program_package.patch import fps_of
    raw = tmp_path / "raw.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=6",
                    "-f", "lavfi", "-i", f"sine=f=440:r=48000:d=6,volume={volume}", "-c:v", "libx264",
                    "-preset", "ultrafast", "-c:a", "pcm_f32le", str(raw)], check=True)
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"ranges": [[0, 6]]}), encoding="utf-8")
    spec = {"recording": "r", "names": "左 右", "lock": str(lock), "layout": layout, "clips": []}
    clip = {"key": "S1", "title": ["一", "二"], "parts": [[1, 5]]}
    monkeypatch.setattr(sh, "vertical_plan", lambda *a: {})
    monkeypatch.setattr(vr, "crop_filter", lambda plan: "crop=404:720:0:0,scale=1080:1920")
    dst = sh.render(spec, clip, raw, [{"start": 1, "end": 2, "text": "あ"}], tmp_path)

    assert fps_of(dst) == 30
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(dst), "-map", "0:v", "-f", "null", "-"],
                       capture_output=True, text=True, check=True)
    assert abs(int(r.stderr.rsplit("frame=", 1)[1].split()[0]) - 4 * 30) <= 2
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(dst), "-vn", "-af", "ebur128=peak=true:framelog=quiet",
                        "-f", "null", "-"], capture_output=True, text=True, check=True)
    assert abs(float(r.stderr.rsplit("I:", 1)[1].split()[0]) - -14.0) < 1.0
    assert float(r.stderr.rsplit("Peak:", 1)[1].split()[0]) <= -1.0
