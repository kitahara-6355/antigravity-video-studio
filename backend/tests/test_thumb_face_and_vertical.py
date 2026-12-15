"""サムネの表情選び（face_pick・face_runtime）とショートの縦切り（vertical_reframe）。

人物の映像はリポジトリに置かないので、合成した絵・合成した短い動画（ffmpeg で作る）と、
測った数字（地図）だけで確かめる。実写での確かめは PR の本文に残す。
"""
import json
import shutil
import subprocess
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest
from PIL import ImageFont

from backend.program_package import face_pick as fp
from backend.program_package import face_runtime as fr
from backend.program_package import shorts as sh
from backend.program_package import vertical_reframe as vr
from backend.program_package import vision as v
from backend.subtitle_engine import choice_pack as cp

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg が要る")


def face(x0, y0, x1, y1, score=0.9):
    ey, my, w = y0 + (y1 - y0) // 3, y0 + (y1 - y0) * 3 // 4, x1 - x0
    return {"box": [x0, y0, x1, y1], "score": score,
            "marks": [x0 + w // 4, ey, x1 - w // 4, ey, (x0 + x1) // 2, (ey + my) // 2, x0 + w // 3, my,
                      x1 - w // 3, my]}


def smiling(f, smile=0.0, sharp=100.0, eyes=(20.0, 20.0)):
    logit = [0.0] * 7
    logit[v.HAPPY] = smile
    return {**f, "expr": {"logit": logit, "sharp": sharp, "eyes": list(eyes), "low": bytes([100] * 168).hex()}}


def make_map(rows, fps=2.0, motion=0.01):
    return {"version": v.MAP_VERSION, "video": "t.mp4", "source_size": [1280, 720], "size": [v.W, v.H],
            "fps": fps, "duration": len(rows) / fps,
            "frames": [{"t": i / fps, "faces": f, "motion": motion} for i, f in enumerate(rows)]}


def plain_map(stats, fps=1.0):
    """stats はコマごとの {"left": [明るさ, 鮮明さ], "right": [...]}。"""
    return {"version": v.MAP_VERSION, "video": "t.mp4", "fps": fps, "duration": len(stats) / fps,
            "frames": [{"t": i / fps, "faces": [], "motion": 0.01, "plain": s} for i, s in enumerate(stats)]}


def synth_video(path: Path, seconds=6, size="1280x720", src="testsrc2", extra=()):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"{src}=size={size}:rate=25:duration={seconds}",
                    *extra, "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


# ---- face_runtime: numpy だけの下ごしらえ ----

def test_gray_uses_the_opencv_weights():
    bgr = np.array([[[255, 0, 0], [0, 255, 0], [0, 0, 255]]], np.uint8)
    assert fr.gray(bgr).tolist() == [[29, 150, 76]]


def test_laplacian_is_zero_on_flat_and_large_on_edges():
    flat = np.full((40, 40), 128, np.uint8)
    edge = flat.copy()
    edge[:, 20:] = 255
    assert fr.laplacian_var(flat) == 0.0 and fr.laplacian_var(edge) > 100


def test_similarity_recovers_a_known_rotation_scale_and_shift():
    src = np.array(v.ALIGN)
    ang, k, shift = 0.3, 1.7, np.array([40.0, -12.0])
    rot = k * np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
    dst = src @ rot.T + shift
    m = fr.similarity(src, dst)
    assert np.allclose(m[:, :2], rot, atol=1e-6) and np.allclose(m[:, 2], shift, atol=1e-6)


def test_warp_affine_identity_and_shift():
    img = (np.arange(30 * 40 * 3) % 251).astype(np.uint8).reshape(30, 40, 3)
    same = fr.warp_affine(img, np.array([[1.0, 0, 0], [0, 1.0, 0]]), (40, 30))
    assert np.array_equal(same, img)
    moved = fr.warp_affine(img, np.array([[1.0, 0, 5], [0, 1.0, 0]]), (40, 30))
    assert np.array_equal(moved[:, 5:], img[:, :35]) and not moved[:, :5].any()


def test_area_resize_takes_the_block_mean():
    g = np.zeros((96, 112), np.uint8)
    g[:8, :8] = 80
    out = fr.area_resize(g, (14, 12))
    assert out.shape == (12, 14) and out[0, 0] == 80 and out[1:, 1:].sum() == 0


def yunet_outputs(cell=(10, 20), stride=16, score=0.9, size=640):
    outs = {}
    for s in fr.STRIDES:
        n = (size // s) ** 2
        outs[f"cls_{s}"] = np.zeros((1, n, 1), np.float32)
        outs[f"obj_{s}"] = np.zeros((1, n, 1), np.float32)
        outs[f"bbox_{s}"] = np.zeros((1, n, 4), np.float32)
        outs[f"kps_{s}"] = np.zeros((1, n, 10), np.float32)
    r, c = cell
    idx = r * (size // stride) + c
    outs[f"cls_{stride}"][0, idx, 0] = score
    outs[f"obj_{stride}"][0, idx, 0] = score
    outs[f"bbox_{stride}"][0, idx] = [0.5, 0.5, np.log(4), np.log(5)]
    return outs, idx


def test_yunet_decoding_puts_the_box_on_its_grid_cell():
    outs, _ = yunet_outputs(cell=(10, 20), stride=16)
    det = fr.decode_yunet(outs)
    assert len(det) == 1
    x, y, w, h = det[0][:4]
    assert (x + w / 2, y + h / 2) == pytest.approx(((20 + 0.5) * 16, (10 + 0.5) * 16))
    assert (w, h) == pytest.approx((64, 80)) and det[0][-1] == pytest.approx(0.9)
    assert det[0][4:6] == pytest.approx((20 * 16, 10 * 16))  # 5点は (列 + k) × stride


def test_yunet_decoding_drops_weak_scores():
    outs, _ = yunet_outputs(score=0.5)  # √(0.5 × 0.5) = 0.5 < 0.6
    assert len(fr.decode_yunet(outs)) == 0


def test_nms_keeps_the_best_of_overlapping_boxes():
    boxes = np.array([[0, 0, 100, 100], [5, 5, 100, 100], [300, 300, 50, 50]], float)
    assert fr.nms(boxes, np.array([0.8, 0.9, 0.7])) == [1, 2]


def test_models_in_the_repository_match_the_ledger():
    assert set(fr.check_models().values()) == {"ok"}
    readme = (v.MODEL.parent / "README.md").read_text(encoding="utf-8")
    assert all(h in readme for h in fr.MODEL_SHA256.values())  # 台帳に SHA256 が書いてある


def test_a_replaced_model_file_is_not_used(tmp_path):
    fake = tmp_path / v.MODEL.name
    fake.write_bytes(b"not a model")
    assert fr.check_models({v.MODEL.name: fake, "x.onnx": tmp_path / "x.onnx"}) == \
        {v.MODEL.name: "mismatch", "x.onnx": "missing"}


def test_no_model_means_no_tools(monkeypatch):
    monkeypatch.setattr(fr, "check_models", lambda models=None: {v.MODEL.name: "missing"})
    assert fr.tools() == (None, None, "none")


def test_onnx_eye_finds_no_face_in_a_plain_wall():
    pytest.importorskip("onnxruntime")
    assert fr.OnnxEye().faces(np.full((540, 960, 3), (200, 180, 190), np.uint8)) == []


def test_onnx_expr_measures_seven_expressions_for_a_face():
    pytest.importorskip("onnxruntime")
    rng = np.random.default_rng(0)
    bgr = rng.integers(0, 255, (540, 960, 3), dtype=np.uint8)
    e = fr.OnnxExpr().measure(bgr, face(500, 200, 620, 360))
    assert len(e["logit"]) == 7 and len(e["eyes"]) == 2 and len(bytes.fromhex(e["low"])) == 168 and e["sharp"] > 0


# ---- face_pick: 簡易版・山のまとめ方・選ぶ画面との互換 ----

def test_plain_stats_reads_each_half():
    bgr = np.zeros((90, 160, 3), np.uint8)
    bgr[:, :80] = 200
    s = fp.plain_stats(bgr)
    assert s["left"][0] == 200 and s["right"][0] == 0


def test_without_faces_the_plain_version_picks_sharp_well_lit_frames_spread_out():
    stats = [{"left": [130, 10.0], "right": [130, 10.0]} for _ in range(120)]
    for t in (10, 11, 50, 90):
        stats[t] = {"left": [130, 500.0], "right": [30, 500.0]}
    m = plain_map(stats)
    left = fp.candidates(m, "left", n=3)
    assert sorted(c["t"] for c in left) in ([10.0, 50.0, 90.0], [11.0, 50.0, 90.0])  # 10 と 11 は近いので1つ
    assert all(b - a >= fp.PLAIN_APART for a, b in pairwise(sorted(c["t"] for c in left)))
    assert fp.method(m) == "plain"


def test_plain_version_drops_scene_cuts():
    stats = [{"left": [130, 10.0], "right": [130, 10.0]} for _ in range(60)]
    stats[30] = {"left": [130, 900.0], "right": [130, 900.0]}
    m = plain_map(stats)
    m["frames"][30]["motion"] = v.CUT_MOTION + 0.1
    assert 30.0 not in [c["t"] for c in fp.plain_candidates(m, "left")]


def smile_rows(smiles: dict, seconds=300, fps=2.0, left_box=(300, 200, 400, 340)):
    rows = []
    for i in range(int(seconds * fps)):
        t = i / fps
        s = smiles.get(t)
        lf = smiling(face(*left_box), s if s else (i % 7) * 0.1,
                     *((300.0, (60.0, 60.0)) if s else (100.0 + i % 13, (20.0 + i % 11, 20.0))))
        rows.append([lf, smiling(face(900, 200, 1000, 340), (i % 5) * 0.1)])
    return rows


def test_with_expressions_the_picks_come_from_the_smile_hills():
    m = make_map(smile_rows({50.0: 9.0, 50.5: 9.2, 51.0: 9.1, 150.0: 8.0, 250.0: 10.0}))
    got = fp.candidates(m, "left", n=12)
    ts = sorted(c["t"] for c in got)
    assert fp.method(m) == "smile"
    assert 150.0 in ts and 250.0 in ts
    assert len([t for t in ts if 49 <= t <= 52]) == 1             # 1つの山から3秒以内は1コマ


def test_a_face_cut_by_the_picture_edge_or_small_scores_lower():
    centre = fp.edge_size_factor([500, 200, 640, 360])
    edge = fp.edge_size_factor([0, 200, 140, 360])
    small = fp.edge_size_factor([500, 200, 530, 235])
    assert centre == 1.0 and edge < centre and small < centre


def test_edge_and_size_reorder_the_smile_picks():
    # 同じ強さの笑顔でも、画面の端で切れかけた顔は後ろに回る
    rows = smile_rows({100.0: 9.0, 200.0: 9.0})
    for i, r in enumerate(rows):
        if i / 2.0 == 200.0:
            r[0] = smiling(face(0, 200, 100, 340), 9.0, 300.0, (60.0, 60.0))
    got = fp.candidates(make_map(rows), "left")
    assert [c["t"] for c in got][:2] == [100.0, 200.0]


def test_questions_are_what_choice_pack_accepts(tmp_path):
    picks = {"left": [{"t": 12.0, "score": 1}, {"t": 75.5, "score": 0.9}], "right": [{"t": 3.0, "score": 1}]}
    paths = {"left": [tmp_path / "a.jpg", tmp_path / "b.jpg"], "right": [tmp_path / "c.jpg"]}
    qs = fp.questions(picks, paths, {"left": "美麗さん"})
    assert [q["id"] for q in qs] == ["thumb_left"]                 # 候補が1つの側は問いにしない
    q = qs[0]
    assert q["kind"] == "image" and "美麗さん" in q["title"]
    assert [o["key"] for o in q["options"]] == ["l1", "l2"] and q["options"][1]["label"] == "2（1分16秒）"
    cp.check({"questions": qs})


def test_merge_replaces_only_the_thumb_questions():
    base = {"title": "回", "questions": [{"id": "music", "kind": "audio"}, {"id": "thumb_left", "kind": "image"}]}
    new = fp.merge_into(base, [{"id": "thumb_left", "kind": "image", "title": "新"}])
    assert [q["id"] for q in new["questions"]] == ["music", "thumb_left"] and new["questions"][1]["title"] == "新"
    assert base["questions"][1].get("title") is None


def test_export_crops_stay_inside_the_picture():
    for c, side in (({"t": 1, "box": [0, 0, 80, 90]}, "left"), ({"t": 1, "box": [1200, 600, 1280, 720]}, "right"),
                    ({"t": 1}, "right")):
        x, y, w, h = fp.crop_for(c, side, (1920, 1080))
        assert x >= 0 and y >= 0 and x + w <= 1920 and y + h <= 1080 and w % 2 == 0 and h % 2 == 0


@needs_ffmpeg
def test_end_to_end_without_models_falls_back_and_feeds_choice_pack(tmp_path, monkeypatch):
    monkeypatch.setattr(fr, "tools", lambda expr=True: (None, None, "none"))
    video = synth_video(tmp_path / "in.mp4", seconds=50, size="640x360")
    r = fp.run(video, tmp_path / "out", n=2)
    assert r["method"] == "plain" and r["map"]["backend"] == "none"
    assert [q["id"] for q in r["spec"]["questions"]] == ["thumb_left", "thumb_right"]
    assert all(Path(o["path"]).exists() for q in r["spec"]["questions"] for o in q["options"])
    done = cp.make(r["spec"], tmp_path / "pack", run=lambda cmd: shutil.copy(cmd[cmd.index("-i") + 1], cmd[-1]))
    doc = json.loads(done.read_text(encoding="utf-8"))
    assert doc["questions"][0]["options"][0]["file"] == "choice_thumb_left_l1.jpg"


# ---- vertical_reframe: 窓・なめらかさ・話している人 ----

AREA = (24, 37, 1163, 683)


def test_window_is_nine_by_sixteen_inside_the_picture():
    cw, ch = vr.window_size(AREA)
    assert ch == 646 and cw == 362 and cw % 2 == 0
    assert abs(cw / ch - 9 / 16) < 0.01


def test_window_never_leaves_the_picture():
    cw, _ = vr.window_size(AREA)
    for c in (-500, 0, 30, 640, 1150, 5000):
        x = vr.clamp_left(c, cw, AREA)
        assert AREA[0] <= x and x + cw <= AREA[2]


def rows_of(xs, fps=4.0, y=(200, 340)):
    return [{"t": i / fps, "faces": [face(x - 50, y[0], x + 50, y[1]) for x in (pos if isinstance(pos, list) else
                                                                           ([] if pos is None else [pos]))]}
            for i, pos in enumerate(xs)]


def test_the_speaking_side_is_followed_when_two_faces_are_seen():
    rows = rows_of([[300, 900]] * 8)
    speak = [(0.0, 1.0, "left"), (1.0, 2.0, "right")]
    xs = [x for x, _ in vr.targets(rows, speak)]
    assert xs[:4] == [300] * 4 and xs[4:] == [900] * 4


def test_without_speaker_info_the_same_person_is_kept():
    rows = rows_of([300] + [[310, 900]] * 5)
    assert [x for x, _ in vr.targets(rows)] == [300, 310, 310, 310, 310, 310]


def test_missing_faces_hold_the_last_place_and_start_at_the_first_face():
    rows = rows_of([None, None, 900, None, None])
    picks = vr.targets(rows)
    cs = [c for c, _ in vr.smooth([r["t"] for r in rows], picks, 362, 640)]
    assert cs == pytest.approx([900] * 5)


def test_no_face_at_all_means_the_centre():
    rows = rows_of([None] * 6)
    cs = [c for c, _ in vr.smooth([r["t"] for r in rows], vr.targets(rows), 362, 640)]
    assert cs == pytest.approx([640] * 6)


def test_small_jitter_is_ignored():
    xs = [600 + (5 if i % 2 else -5) for i in range(40)]  # ±5px の揺れ（遊び 0.04×362≈14px より小さい）
    rows = rows_of(xs)
    cs = [c for c, _ in vr.smooth([r["t"] for r in rows], vr.targets(rows), 362, 640)]
    assert max(cs) - min(cs) < 1.0


def test_a_big_move_is_smooth_and_speed_limited():
    rows = rows_of([300] * 20 + [600] * 40)  # 同じ人が身を乗り出した（側は変わらない）
    times = [r["t"] for r in rows]
    cs = [c for c, _ in vr.smooth(times, vr.targets(rows), 362, 640)]
    step = max(abs(b - a) for a, b in pairwise(cs))
    assert step <= vr.MAX_SPEED * 362 / vr.TRACK_FPS + 1e-6
    assert cs[0] == pytest.approx(300, abs=1) and cs[-1] == pytest.approx(600, abs=1)


def test_a_change_of_speaker_is_a_cut_not_a_pan():
    rows = rows_of([[300, 900]] * 16)
    speak = [(0.0, 2.0, "left"), (2.0, 4.0, "right")]
    out = vr.smooth([r["t"] for r in rows], vr.targets(rows, speak), 362, 640)
    assert [cut for _, cut in out].count(True) == 1 and out[8][1]
    assert out[7][0] == pytest.approx(300) and out[8][0] == pytest.approx(900)


def test_keyframes_follow_the_windows_and_jump_at_a_cut():
    rows = rows_of([[300, 900]] * 16)
    speak = [(0.0, 2.0, "left"), (2.0, 4.0, "right")]
    p = vr.plan(Path("x.mp4"), [(0, 4)], AREA, speak, rows=rows, src=(1280, 720))
    keys = p["keys"]
    cw = p["crop_w"]
    assert vr.x_at(keys, 1.0) == pytest.approx(300 - cw / 2, abs=1)
    assert vr.x_at(keys, 3.0) == pytest.approx(900 - cw / 2, abs=1)
    assert vr.x_at(keys, 1.998) == pytest.approx(300 - cw / 2, abs=1)      # 切り替えの直前までは前の人
    assert all(AREA[0] <= x <= AREA[2] - cw for _, x in keys)


def test_crop_expression_has_one_term_per_segment():
    expr = vr.crop_x_expr([(0.0, 100.0), (1.0, 200.0), (2.0, 200.0)])
    assert expr.count("gte(t,") == 3 and "lt(t,0.0000)*100.0" in expr


def test_speaking_from_subtitles_lands_on_the_clip_timeline():
    segs = [{"start": 10.0, "end": 12.0, "speaker": "SPEAKER_01", "text": "a"},
            {"start": 30.0, "end": 31.0, "speaker": "left", "text": "b"},
            {"start": 40.0, "end": 41.0, "text": "c"}]
    got = vr.speaking_from_segments([(9.0, 13.0), (29.0, 32.0)], segs, {"SPEAKER_01": "right"})
    assert got == [(1.0, 3.0, "right"), (5.0, 6.0, "left")]


def test_speaking_from_channels_respects_the_mic_order():
    levels = [(0.0, -10.0, -30.0), (0.25, -20.0, -21.0), (0.5, -40.0, -10.0)]
    assert [s for _, _, s in vr.speaking_from_channels(levels, "lr")] == ["left", "right"]
    assert [s for _, _, s in vr.speaking_from_channels(levels, "rl")] == ["right", "left"]


@needs_ffmpeg
def test_channel_levels_hear_the_louder_side(tmp_path):
    wav = tmp_path / "a.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=2", "-f", "lavfi",
                    "-i", "sine=f=440:d=2", "-filter_complex", "[1]volume=0.05[q];[0][q]join=inputs=2:channel_layout=stereo",
                    str(wav)], check=True)
    lv = vr.channel_levels(wav, [(0.0, 2.0)])
    assert lv and all(l_db > r_db + 10 for _, l_db, r_db in lv)
    mono = tmp_path / "m.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=1", "-ac", "2", str(mono)],
                   check=True)
    assert vr.channel_levels(mono, [(0.0, 1.0)]) == []


@needs_ffmpeg
def test_rendered_crop_follows_the_plan(tmp_path):
    # 横に明るさが増える絵（x の位置が明るさで分かる）を縦に切り、出てきた絵の左端の明るさから窓の位置を読む
    src = tmp_path / "ramp.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=1280x720:r=25:d=4",
                    "-vf", "geq=lum='X*255/W':cb=128:cr=128", "-pix_fmt", "yuv420p", "-crf", "1", str(src)], check=True)
    rows = rows_of([300] * 8 + [900] * 8)
    p = vr.plan(src, [(0, 4)], (0, 0, 1280, 720), [(0, 2, "left"), (2, 4, "right")], rows=rows, src=(1280, 720))
    out = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf", vr.crop_filter(p), "-pix_fmt", "yuv420p",
                    str(out)], check=True)
    w, h, _ = v.probe(out)
    assert (w, h) == (vr.OUT_W, vr.OUT_H)
    for t in (1.0, 3.0):
        luma = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(out), "-frames:v", "1",
                               "-vf", "extractplanes=y", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        y = np.frombuffer(luma, np.uint8).reshape(vr.OUT_H, vr.OUT_W)
        left_edge = y[:, 20:40].mean() * 1280 / 255 - 30 * p["crop_w"] / vr.OUT_W   # 20〜40 列目の真ん中を引く
        assert left_edge == pytest.approx(vr.x_at(p["keys"], t), abs=25)


# ---- shorts へのつなぎ口 ----

@pytest.fixture
def fonts(monkeypatch):
    if not all((sh.th.FONT_DIR / f).exists() for f in sh.th.FONTS.values()):
        monkeypatch.setattr(sh.th, "font", lambda key, size: ImageFont.load_default(size))


def test_layout_defaults_to_the_gold_frame():
    assert sh.layout_of({}, {}) == "frame"
    assert sh.layout_of({"layout": "vertical"}, {}) == "vertical"
    assert sh.layout_of({"layout": "vertical"}, {"layout": "frame"}) == "frame"
    with pytest.raises(ValueError):
        sh.layout_of({}, {"layout": "wide"})


def test_title_layer_is_clear_below_the_titles(fonts):
    im = sh.title_layer(["一行め", "二行め"], "名前")
    a = np.asarray(im)[..., 3]
    assert im.size == (sh.W, sh.H) and a[200:500].max() > 200 and a[900:].max() == 0


@needs_ffmpeg
def test_shorts_render_with_the_vertical_layout(tmp_path, fonts, monkeypatch):
    monkeypatch.setattr(fr, "tools", lambda expr=True: (None, None, "none"))  # 顔なし → 中央で切る
    raw = synth_video(tmp_path / "raw.mp4", seconds=8, extra=("-f", "lavfi", "-i", "sine=f=300:d=8", "-shortest"))
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"ranges": [[0, 8]]}), encoding="utf-8")
    spec = {"recording": "test", "lock": str(lock), "names": "A × B", "layout": "vertical"}
    clip = {"key": "S1", "title": ["一", "二"], "parts": [[1.0, 4.0]]}
    out = sh.render(spec, clip, raw, [{"start": 1.5, "end": 3.0, "text": "字幕"}], tmp_path)
    w, h, dur = v.probe(out)
    assert (w, h) == (1080, 1920) and dur == pytest.approx(3.0, abs=0.3)
