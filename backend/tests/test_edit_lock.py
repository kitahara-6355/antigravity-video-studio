"""承認した編集の固定（2026-10-19）。

台帳だけでは、人が見ていない所の字が AI の揺れで変わる（raw4 のキャッシュ無しの作り直しで 13%）。
承認した書き出しの区間と字幕を素材に結び付けて残し、AI を呼ばずにそのまま作り直す。
"""
import json
import subprocess

import pytest

from subtitle_engine import edit_lock, review_sheet

APPROVED = {"segments": [{"start": 0.2, "end": 1.6, "text": "こんにちは\n書家の北原美麗です"},
                         {"start": 2.0, "end": 3.4, "text": "よろしくお願いします"}],
            "ranges": [[0.5, 2.5], [3.5, 5.5]], "cut_points": [2.0]}


@pytest.fixture
def material(tmp_path):
    path = tmp_path / "raw.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "6", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)], check=True, timeout=120)
    return path


def test_a_rebuild_from_the_lock_has_the_approved_captions_and_cut(tmp_path, material):
    lock = edit_lock.make(APPROVED, material, run="r61", label="61回目")
    out = tmp_path / "again.mp4"
    side = edit_lock.render(lock, material, out)
    assert review_sheet.compare(APPROVED, json.loads(side.read_text(encoding="utf-8"))) == []
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],
                               capture_output=True, text=True, check=True).stdout)
    assert abs(dur - 4.0) < 0.15


def test_another_material_is_refused(tmp_path, material):
    lock = edit_lock.make(APPROVED, material, run="r61", label="61回目")
    other = tmp_path / "other.mp4"
    raw = material.read_bytes()
    mid = len(raw) // 2  # 映像の中身を壊す（末尾の目次だけの違いは、同じ素材として通す）
    other.write_bytes(raw[:mid] + b"\x00" * 100 + raw[mid + 100:])
    with pytest.raises(edit_lock.LockError, match="素材が違います"):
        edit_lock.render(lock, other, tmp_path / "x.mp4")


def test_a_lock_whose_captions_were_changed_after_approval_is_refused(material):
    lock = edit_lock.make(APPROVED, material, run="r61", label="61回目")
    lock["segments"][0]["text"] = "こんにちは"
    with pytest.raises(edit_lock.LockError, match="変わっています"):
        edit_lock.check(lock, material)


def _lock_without_material():
    approved = {"segments": [{"start": 0.2, "end": 1.6, "text": "こんにちは\n書家の北原美麗です"},
                             {"start": 2.0, "end": 3.4, "text": "よろしくお願いします"}],
                "ranges": [[0.5, 2.5], [3.5, 5.5]]}
    return {"version": 1, "material": {"name": "raw.mp4", "key": "k"},
            "approved": {"run": "r61", "label": "61回目", "sha256": edit_lock._sidecar_sha(approved)}, **approved}


def test_amend_fixes_only_the_wrong_letters_and_keeps_the_record():
    lock = _lock_without_material()
    new = edit_lock.amend(lock, [{"at": 1.0, "from": "北原美麗", "to": "北原美麗（書家）"}],
                          by="北原", evidence="2026-11-12 チャット")
    assert new["segments"][0]["text"] == "こんにちは\n書家の北原美麗（書家）です"
    assert new["segments"][1] == lock["segments"][1]
    assert new["ranges"] == lock["ranges"]
    rec = new["amendments"][-1]
    assert rec["by"] == "北原" and rec["based_on"] == lock["approved"]["sha256"]
    # 直した固定は、それ自体として形が通る（render の check の最初の 2 段）
    assert edit_lock._sidecar_sha(edit_lock.sidecar_of(new)) == new["approved"]["sha256"]
    assert lock["segments"][0]["text"] == "こんにちは\n書家の北原美麗です"  # 元は変えない


def test_amend_across_a_line_break():
    new = edit_lock.amend(_lock_without_material(), [{"at": 0.5, "from": "は書家", "to": "は 書家"}],
                          by="北原", evidence="x")
    assert new["segments"][0]["text"].replace("\n", "") == "こんにちは 書家の北原美麗です"
    assert "\n" in new["segments"][0]["text"]


def test_amend_refuses_a_fix_that_does_not_hit():
    with pytest.raises(edit_lock.LockError):
        edit_lock.amend(_lock_without_material(), [{"at": 30.0, "from": "北原", "to": "x"}], by="北原", evidence="x")
    with pytest.raises(edit_lock.LockError):
        edit_lock.amend(_lock_without_material(), [{"at": 1.0, "from": "北原", "to": "x"}], by="", evidence="x")


def test_an_amended_lock_renders_the_fixed_caption(tmp_path, material):
    lock = edit_lock.make({k: v for k, v in _lock_without_material().items() if k in ("segments", "ranges")}, material, run="r61", label="61回目")
    new = edit_lock.amend(lock, [{"at": 2.5, "from": "よろしく", "to": "どうぞよろしく"}], by="北原", evidence="x")
    side = edit_lock.render(new, material, tmp_path / "fixed.mp4")
    assert json.loads(side.read_text(encoding="utf-8"))["segments"][1]["text"] == "どうぞよろしくお願いします"


def test_the_same_streams_in_another_container_are_the_same_material(tmp_path, material):
    """入れ物だけ違う（つなぎ直した）素材は通し、中身が違う素材は断る。前の形の固定には鍵を足せる。"""
    lock = edit_lock.make(APPROVED, material, run="r61", label="61回目")
    again, other = tmp_path / "again.mp4", tmp_path / "other.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(material), "-c", "copy",
                    "-metadata", "title=x", str(again)], check=True, timeout=60)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(material), "-c", "copy", "-t", "5",
                    str(other)], check=True, timeout=60)
    assert again.read_bytes() != material.read_bytes()
    edit_lock.check(lock, again)
    with pytest.raises(edit_lock.LockError, match="素材が違います"):
        edit_lock.check(lock, other)
    old = {**lock, "material": {k: v for k, v in lock["material"].items() if k != "streams"}}
    with pytest.raises(edit_lock.LockError, match="素材が違います"):
        edit_lock.rebind(old, again)
    edit_lock.check(edit_lock.rebind(old, material), again)


def test_retake_replaces_texts_and_times_and_keeps_the_record():
    lock = _lock_without_material()
    new = [{"start": 0.4, "end": 1.6, "text": "こんにちは\n書家の北原美麗です"},
           {"start": 1.6, "end": 1.9, "text": "はい どうも"}, {"start": 2.0, "end": 3.4, "text": "よろしくお願いします"}]
    out = edit_lock.retake(lock, new, by="Claude", evidence="声と照合")
    assert [s["text"] for s in out["segments"]] == [s["text"] for s in new] and out["ranges"] == lock["ranges"]
    assert out["approved"]["sha256"] == edit_lock._sidecar_sha(edit_lock.sidecar_of(out))
    rec = out["amendments"][-1]
    assert (rec["before"], rec["after"], rec["changed"]) == (2, 3, 2) and rec["based_on"] == lock["approved"]["sha256"]


@pytest.mark.parametrize("bad", [
    [{"start": 0, "end": 2, "text": "あ"}, {"start": 1.5, "end": 3, "text": "い"}],
    [{"start": 1, "end": 1, "text": "あ"}], [{"start": 1, "end": 9, "text": "あ"}], []])
def test_retake_refuses_overlaps_and_times_outside_the_cut(bad):
    with pytest.raises(edit_lock.LockError):
        edit_lock.retake(_lock_without_material(), bad, by="Claude", evidence="声と照合")


def test_the_picture_of_one_scene_fills_the_place_of_the_others(tmp_path, material):
    import numpy as np

    lock = edit_lock.make(APPROVED, material, run="r61", label="61回目")
    pic = [{"from": 0, "to": 1.0, "crop": [80, 45, 240, 135], "place": [40, 45, 200, 135]}]
    lock = edit_lock.retake(lock, [{"start": 3.0, "end": 3.5, "text": "よろしく"}], by="Claude", evidence="枠", picture=pic)
    out = tmp_path / "p.mp4"
    edit_lock.render(lock, material, out)

    def frame(t):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(out), "-frames:v", "1", "-f", "rawvideo",
                              "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.uint8).reshape(180, 320)
    assert frame(0.5)[:40].max() < 30 and frame(0.5)[50:130, 45:195].mean() > 40   # 枠の外は黒・中は絵
    assert frame(1.5)[60:160, 210:300].mean() > 40                                 # ほかの場面はそのまま


def test_a_scene_that_melts_into_the_next_is_melted_again_with_the_new_frame(tmp_path, material):
    import numpy as np

    out = tmp_path / "m.mp4"
    pic = [{"from": 0, "to": 1.0, "fade": 1.0, "crop": [80, 45, 240, 135], "place": [40, 45, 200, 135]}]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(material), "-vf", edit_lock.picture_filter(pic), "-an",
                    str(out)], check=True)

    def corner(t):  # 直した場面では黒、次の場面では白の所
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(out), "-frames:v", "1", "-f", "rawvideo",
                              "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.uint8).reshape(180, 320)[5:30, 300:318].mean()
    assert corner(0.5) < 20 and 80 < corner(1.5) < 180 and corner(2.5) > 230


def test_a_picture_that_would_stretch_the_faces_is_refused():
    with pytest.raises(edit_lock.LockError, match="縦横"):
        edit_lock.picture_filter([{"from": 0, "to": 1, "crop": [0, 0, 100, 100], "place": [0, 0, 120, 100]}])


def test_two_line_captions_get_room_between_the_lines(monkeypatch):
    import subtitle_font

    assert subtitle_font.spaced_lines("あ\nい") == 'あ\n<font size="4">\u00a0</font>\nい'
    monkeypatch.setenv("AVS_SUBTITLE_FONT", "Yu Gothic UI")
    assert subtitle_font.spaced_lines("あ\nい") == "あ\nい"


def test_retake_drops_only_the_flashes_from_the_cut():
    lock = _lock_without_material()
    lock["ranges"] = [[0.5, 2.5], [3.0, 3.3], [3.5, 5.5]]
    new = [{"start": 0.4, "end": 1.6, "text": "こんにちは"}]
    out = edit_lock.retake(lock, new, by="Claude", evidence="一瞬の映像", ranges=[[0.5, 2.8], [3.5, 5.5]])
    assert out["ranges"] == [[0.5, 2.8], [3.5, 5.5]] and out["amendments"][-1]["ranges_before"] == lock["ranges"]
    for bad in ([[0.5, 2.5]], [[0.5, 1.5], [3.5, 5.5]], [[0.5, 3.1], [3.0, 5.5]]):
        with pytest.raises(edit_lock.LockError, match="区間"):
            edit_lock.retake(lock, new, by="Claude", evidence="x", ranges=bad)


# --- 直した所だけを焼き直す（render_parts・2026-12-24） -------------------------------------------


@pytest.fixture
def long_material(tmp_path):
    path = tmp_path / "long.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "50", "-c:v", "libx264", "-preset",
                    "ultrafast", "-g", "60", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True, timeout=120)
    return path


LONG = {"segments": [{"start": 1.0, "end": 3.0, "text": "はじめの字幕"}, {"start": 18.0, "end": 21.0, "text": "またぐ字幕"},
                     {"start": 30.0, "end": 33.0, "text": "あとの字幕"}],
        "ranges": [[0.5, 24.5], [26.0, 46.0]], "cut_points": [24.0]}


def _pictures(path, every=15):
    import numpy as np
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vf", f"select='not(mod(n,{every}))',scale=160:90",
                        "-fps_mode", "passthrough", "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, 90, 160).astype(int)


def test_the_plan_cuts_at_source_times_so_a_trim_near_the_head_leaves_the_rest_alone():
    import render_parts as rp
    a = rp.plan([[0.5, 24.5], [26.0, 46.0]])
    assert [(p.src, p.n) for p in a] == [(15, 585), (600, 135), (780, 420), (1200, 180)]
    assert [p.at for p in a] == [0, 585, 720, 1140]
    b = rp.plan([[2.5, 24.5], [26.0, 46.0]])  # 頭を 2 秒詰める
    assert [(p.src, p.n) for p in b][1:] == [(p.src, p.n) for p in a][1:]
    assert len(rp.plan([[0.5, 24.5]], keep=[(19.0, 20.0)])) == 1  # 溶け替わりの途中では切らない


def test_the_parts_make_the_same_picture_as_the_whole_and_only_the_fixed_one_is_made_again(tmp_path, long_material):
    import numpy as np
    import render_parts as rp
    lock = edit_lock.make(LONG, long_material, run="r1", label="1回目")
    out, whole = tmp_path / "body.mp4", tmp_path / "whole.mp4"
    edit_lock.render(lock, long_material, out)
    edit_lock.render(lock, long_material, whole, parts=False)
    assert len(rp.frame_times(out)) == len(rp.frame_times(whole)) == 44 * 30  # 時刻の切り捨てでコマを落とさない
    every = _pictures(out, 1)
    assert min(np.abs(x - y).sum() for x, y in zip(every, every[1:], strict=False)) > 0  # 止まるコマが無い
    a, b = _pictures(out), _pictures(whole)
    assert len(a) == len(b) and max(np.abs(x - y).mean() for x, y in zip(a, b, strict=True)) < 4
    before = {f.name: f.stat().st_mtime_ns for f in (tmp_path / "body.parts").glob("*.mp4")}
    assert len(rp.parts_of(out)) == len(before) == 4
    new = edit_lock.amend(lock, [{"at": 31.0, "from": "あと", "to": "うしろ"}], by="北原", evidence="試験")
    edit_lock.render(new, long_material, out)
    after = {f.name: f.stat().st_mtime_ns for f in (tmp_path / "body.parts").glob("*.mp4")}
    assert len(set(after) - set(before)) == 1 and all(after[k] == v for k, v in before.items())  # 1つだけ新しい
    c = _pictures(out)
    moved = [i / 2 for i, (x, y) in enumerate(zip(a, c, strict=True)) if np.abs(x - y).max() > 60]
    assert moved and min(moved) >= 29.5 and max(moved) <= 33.5


def test_a_video_changed_after_the_note_is_not_taken_as_parts(tmp_path, long_material):
    import render_parts as rp
    out = tmp_path / "body.mp4"
    edit_lock.render(edit_lock.make(LONG, long_material, run="r1", label="1回目"), long_material, out)
    out.write_bytes(out.read_bytes() + b"x")
    assert rp.parts_of(out) == []


def test_a_fixed_face_clip_goes_under_the_captions_and_melts_into_the_next_scene(tmp_path, long_material):
    """顔まわりを直した絵は字幕より下に入り、溶け替わりは直した絵の最後のコマから始まる。関係ない小分けは作り直さない。"""
    import numpy as np
    lock = edit_lock.make(LONG, long_material, run="r1", label="1回目")
    plain, faced = tmp_path / "plain.mp4", tmp_path / "body.mp4"
    edit_lock.render(lock, long_material, plain)
    edit_lock.render(lock, long_material, faced)
    before = {f.name for f in (tmp_path / "body.parts").glob("*.mp4")}
    clip = tmp_path / "直した.mp4"   # 2〜20 秒を灰色の絵に替える（小分けの切れ目 19.5 秒をまたぐ）
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=gray:size=640x360:rate=30",
                    "-frames:v", "540", "-pix_fmt", "yuv420p", str(clip)], check=True)
    put = {"from": 2.0, "to": 20.0, "fade": 1.0, "file": str(clip), "key": "k1"}
    edit_lock.render({**lock, "face": put}, long_material, faced)
    after = {f.name for f in (tmp_path / "body.parts").glob("*.mp4")}
    assert len(after - before) == 2 and len(before - after) == 0  # 掛かる2つだけ新しい（前の物は次の版まで残る）
    a, b = _pictures(plain, 1), _pictures(faced, 1)
    assert len(a) == len(b)
    top = [float(x[:60].std()) for x in b]          # 灰色の所は模様が無い
    assert max(top[60:600]) < 2 < min(top[:60]) and top[599] < top[615] < top[629]
    assert np.abs(a[640:] - b[640:]).mean() < 1 and np.abs(a[:59] - b[:59]).mean() < 1
    assert b[75][70:].std() > 5                     # 字幕は直した絵の上に出る


def test_the_clip_for_a_person_has_no_captions_and_the_same_frames(tmp_path, long_material):
    import numpy as np
    import render_parts as rp
    lock = edit_lock.make(LONG, long_material, run="r1", label="1回目")
    out = edit_lock.clean(lock, long_material, 23.0, 26.0, tmp_path / "元.mp4", (640, 360))   # カットをまたぐ
    assert len(rp.frame_times(out)) == 90
    body = tmp_path / "body.mp4"
    edit_lock.render({**lock}, long_material, body)
    a, b = _pictures(out, 1), _pictures(body, 1)[690:780]
    assert np.abs(a - b).mean() < 4                 # 23〜26 秒は字幕の無い所
