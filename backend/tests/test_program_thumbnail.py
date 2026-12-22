"""番組のサムネを収録のコマから組む道具（backend/program_package/thumbnail.py）。"""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from backend.program_package import thumbnail as th

SPEC = Path(__file__).resolve().parents[1] / "config" / "thumbnails" / "20250922_久木田ヒロノブ.json"
WALL = (176, 130, 150)


def test_the_wall_colour_is_keyed_out_and_people_are_kept():
    im = Image.new("RGB", (60, 40), WALL)
    im.paste((240, 240, 240), (20, 10, 40, 40))  # 白い上着
    im.paste((60, 45, 40), (22, 0, 38, 14))  # 髪
    m = np.asarray(th.wall_mask(im))
    assert m[2, 2] == 0  # 壁
    assert m[20, 30] == 255 and m[7, 30] == 255


def test_a_face_the_colour_of_the_wall_is_kept_whole():
    """顔の端（壁と同じ赤みの肌・メガネのレンズ）が壁として抜かれ、薄く溶けていた（2026-12-17 第2回 北原さん）。
    測った顔の周り（髪・メガネのつるまで）は壁の色でも残す。"""
    m = Image.new("L", (200, 200), 0)
    m.paste(255, (110, 60, 150, 140))  # 顔の右半分だけ人と見えている
    kept = np.asarray(th.keep_faces(m, [[80, 60, 140, 140]]))
    assert kept[100, 85] == 255  # 顔の左端
    assert kept[100, 74] == 255  # メガネのつる・耳のあたり（顔の外側）
    assert kept[45, 110] == 255  # 頭の上（髪）
    assert kept[100, 10] == 0 and kept[190, 110] == 0  # 離れた壁は抜いたまま
    assert np.asarray(th.keep_faces(m, [])).tolist() == np.asarray(m).tolist()


def test_the_head_is_found_from_the_top_of_the_mask():
    m = np.zeros((100, 80), dtype=bool)
    m[30:, 20:61] = True
    top, cx = th.head_of(m)
    assert top == 30 and cx == 40


def test_font_urls_are_read_from_the_css():
    css = "@font-face {\n  font-family: 'Noto Sans JP';\n  src: url(https://fonts.gstatic.com/s/x/v1/a.ttf) format('truetype');\n}"
    assert th.font_urls(css) == ["https://fonts.gstatic.com/s/x/v1/a.ttf"]


def test_fonts_are_fetched_only_when_missing(tmp_path, monkeypatch):
    """字の形が無ければ取ってくる。あれば取りに行かない（2026-12-16 PC の書き出しが止まった）。"""
    monkeypatch.setattr(th, "FONT_DIR", tmp_path)
    got = []

    def fake_fetch():
        got.append(1)
        for name in th.FONTS.values():
            (tmp_path / name).write_bytes(b"x")

    monkeypatch.setattr(th, "fetch_fonts", fake_fetch)
    assert sorted(th.missing_fonts()) == sorted(th.FONTS.values())
    assert th.ensure_fonts() is True and got == [1]
    assert th.missing_fonts() == [] and th.ensure_fonts() is False and got == [1]


def test_the_spec_names_only_candidates_it_has():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    for left, right in spec["chosen"]:
        assert left in spec["left"] and right in spec["right"]
    assert set(spec["text"]) == {"tag", "line1", "line2", "left_name", "right_name"}


def test_the_layout_fits_a_youtube_thumbnail(tmp_path):
    if not all((th.FONT_DIR / f).exists() for f in th.FONTS.values()):
        pytest.skip("フォントが無い（python -m backend.program_package.thumbnail --fetch-fonts）")
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    person = Image.new("RGB", (400, 460), WALL)
    person.paste((240, 240, 240), (100, 120, 300, 460))
    person.paste((60, 45, 40), (140, 40, 260, 140))
    board = Image.new("L", (300, 340), 255)
    im = th.compose(spec, person, person, board)
    assert im.size == (1280, 720)
    # 下のキャッチは左右に 10px 以上の余白を残して収まる
    assert th.catch_width(spec) <= 1280 - 20



def _person(x0: int, x1: int) -> Image.Image:
    """壁の前に人（髪と上着）。x0〜x1 が頭の幅。"""
    im = Image.new("RGB", (400, 460), WALL)
    im.paste((240, 240, 240), (max(0, x0 - 40), 140, min(400, x1 + 40), 460))
    im.paste((60, 45, 40), (x0, 40, x1, 150))
    return im


def test_a_face_inside_the_crop_is_whole():
    assert th.face_cut(_person(140, 260)) == []
    th.require_whole(_person(140, 260), "右の人")


def test_a_face_cut_at_the_crop_edge_stops_the_thumbnail():
    """2026-12-17 第2回: 上野さんの右顔とメガネが枠の左端で切れたまま3枚とも出した。"""
    assert th.face_cut(_person(0, 120)) == ["左"]
    assert th.face_cut(_person(300, 400)) == ["右"]
    with pytest.raises(ValueError, match="左の端"):
        th.require_whole(_person(0, 120), "右の人")
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="右の人"):
        th.compose(spec, _person(140, 260), _person(0, 120), Image.new("L", (300, 340), 255))


def test_a_measured_face_at_the_edge_counts_as_cut_even_if_the_wall_colour_ate_it(monkeypatch):
    """顔の端が壁の色で抜けても、顔の検出の四角が枠の端に着いていれば切れとみなす。"""
    monkeypatch.setattr(th, "faces_in", lambda im: [[0, 50, 110, 150]])
    assert th.face_cut(_person(140, 260)) == ["左"]
    monkeypatch.setattr(th, "faces_in", lambda im: [[150, 50, 250, 150]])
    assert th.face_cut(_person(140, 260)) == []

# ---- ED（終了画面の下絵）: 第1回で置けた枠に文字がかからないこと ----

from backend.program_package import endscreen as es  # noqa: E402


def _ed_fonts(monkeypatch):
    if not (th.FONT_DIR / th.FONTS["mincho"]).exists():
        monkeypatch.setattr(es.th, "font", lambda key, size: ImageFont.load_default(size))


def test_endscreen_text_stays_off_the_youtube_elements(monkeypatch):
    _ed_fonts(monkeypatch)
    spec = {"gift": {"title": "今回の言葉", "lines": ["先生が書いた", "「縁」"], "how": ["感想は", "コメント欄へ"]}}
    im, boxes = es.render(spec)
    assert im.size == (1920, 1080)
    assert es.check(boxes) == []


def test_endscreen_check_finds_text_on_an_element():
    L, T, R, B = es.LAYOUT["video_b"]
    assert es.check([("はみ出し", (L - 100, T + 10, L + 50, T + 60), 60)])
    assert es.check([("小さい", (100, 300, 200, 340), 30)])


def test_endscreen_without_second_video_leaves_that_area_free():
    L, T, R, B = es.LAYOUT["video_b"]
    assert es.check([("右下の文字", (L, T, R, T + 60), 60)], second=False) == []


def test_the_board_keeps_the_strokes_when_a_finger_holds_the_paper():
    """第2回 v2・v3 は指を避けて切り出しを内へ詰め、「一」「生」の右端が切れていた（2026-12-23）。
    指は erase で紙の色にし、字は端まで残す。pad_bottom は下端 10% の消しに字が掛からないように紙を足す。"""
    im = Image.new("RGB", (200, 200), (90, 40, 70))
    d = ImageDraw.Draw(im)
    d.rectangle([20, 20, 179, 179], fill=(224, 226, 232))
    d.rectangle([100, 60, 172, 70], fill=(50, 55, 60))     # 右の端まである字
    d.rectangle([165, 120, 199, 199], fill=(205, 160, 145))  # 指
    s = {"at": 0, "crop": [22, 22, 178, 178], "erase": [[164, 118, 178, 178]], "pad_bottom": 0.12}
    got = th.board_cut(im, s)

    assert got.size == (156, 156 + round(156 * 0.12))
    assert got.getpixel((149, 43)) == (50, 55, 60)            # 字は切れない
    assert got.getpixel((150, 140)) == (224, 226, 232)        # 指は紙の色
    assert got.getpixel((70, got.height - 1)) == (224, 226, 232)
    assert th.board_cut(im, {"at": 0, "crop": [22, 22, 178, 178]}).size == (156, 156)
