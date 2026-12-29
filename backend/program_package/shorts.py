"""完成した対談から、縦長（1080x1920）の Shorts を切り出す（AI を呼ばない・0円）。

- 区間は完成版の時刻で指定し、編集の固定（lock）をたどって raw から取り直す（字幕の焼き込みが無い絵）
- 字幕は承認済みの字幕（.subtitles.json）をそのまま使い、大きく焼き込む
- 画面: 上にキャッチ2行（赤と金の明朝）、真ん中に対談の絵、下に字幕と出演者名。背景は美麗書院の薄紫
- Shorts の画面は下と右に操作ボタンが重なるので、字幕は下から 1/3 より上に置く

使い方（リポジトリ直下で）::

    python -m backend.program_package.shorts SPEC.json --raw RAW.mp4 --subs SUBS.json --out DIR [--only S1 S3]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from backend.program_package import thumbnail as th

W, H = 1080, 1920
VIDEO_Y = 640  # 対談の絵の上端
VIDEO_H = 612  # 幅いっぱいのときの絵の高さ
GOLD_FRAME = (196, 156, 72)
LILAC = {"light": [214, 178, 196], "deep": [92, 52, 78]}  # 美麗書院の薄紫（収録の壁の色）
TARGET_LUFS = -14.0  # YouTube の大きさ。1本ごとに一律に上げ下げしてそろえる
PEAK = 10 ** (-1.5 / 20)  # 音割れ止めの上限（AAC で少しはみ出すので、本編の remix と同じ -1.5 dBFS）
LEAD, TAIL = 0.25, 0.35  # 字幕の出だしの少し前から、終わりの少し後まで


def seconds(stamp: str) -> float:
    n = 0.0
    for part in stamp.split(":"):
        n = n * 60 + float(part)
    return n


def snap(part, segments: list[dict]) -> tuple[float, float]:
    """区間の指定を秒にする。"m:ss" は字幕の出だしとみなし、終わりは最後の字幕の終わりまでにする。"""
    a, b = part
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return float(a), float(b)
    sa, sb = seconds(a), seconds(b)
    first = min((s for s in segments if s["start"] >= sa - 0.6), key=lambda s: s["start"])
    last = max((s for s in segments if s["start"] < sb + 1.0), key=lambda s: s["start"])
    return max(0.0, first["start"] - LEAD), last["end"] + TAIL


def raw_pieces(a: float, b: float, ranges: list) -> list[tuple[float, float]]:
    """完成版の a〜b 秒を、残す区間をつないだ raw のどこから取るかに直す。"""
    out, t = [], 0.0
    for ra, rb in ranges:
        n = rb - ra
        lo, hi = max(a, t), min(b, t + n)
        if lo < hi:
            out.append((ra + lo - t, ra + hi - t))
        t += n
    return out


def clip_cues(parts: list[tuple[float, float]], segments: list[dict]) -> list[tuple[float, float, str]]:
    """区間に入る字幕を、切り出した Shorts の時刻に置き直す。"""
    out, offset = [], 0.0
    for a, b in parts:
        for s in segments:
            lo, hi = max(a, s["start"]), min(b, s["end"])
            if hi - lo > 0.2:
                out.append((offset + lo - a, offset + hi - a, s["text"]))
        offset += b - a
    return out


def ass_time(t: float) -> str:
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _filter_path(path) -> str:
    """ffmpeg のフィルタの中で使えるパスにする。Windows の C:\\… は / と \\: に直さないと読めない。"""
    return str(path).replace("\\", "/").replace(":", "\\:")


def ass(cues) -> str:
    head = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV\n"
        "Style: S,Noto Sans JP Black,66,&H00FFFFFF,&H00301430,&H80000000,0,1,7,2,8,60,60,1290\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Text\n")
    lines = [f"Dialogue: 0,{ass_time(a)},{ass_time(b)},S,{t.replace(chr(10), r'\N')}" for a, b, t in cues]
    return head + "\n".join(lines) + "\n"


def panel(frame: dict | None) -> tuple[int, int, int, int]:
    """対談の絵を置く所（左・上・幅・高さ）。inset は左右の余白で、額縁で四方を囲むときに使う。"""
    inset = (frame or {}).get("inset", 0)
    w = W - 2 * inset
    h = round(VIDEO_H * w / W / 2) * 2
    return inset, VIDEO_Y + (VIDEO_H - h) // 2, w, h


def card(title: list[str], names: str, theme: dict, frame: dict | None = None) -> Image.Image:
    """動かない部分（背景・キャッチ・名前・絵の枠）を1枚に描く。

    frame: {"inset": 左右の余白, "width": 金の枠の太さ, "shadow": 影の有無}。
    無いときは幅いっぱいの絵の上下に細い金の線。
    """
    import numpy as np
    from PIL import ImageFilter
    y = np.linspace(0, 1, H)[:, None]
    x = np.linspace(-1, 1, W)[None, :]
    glow = np.clip(1 - (x ** 2 * 0.6 + (y - 0.3) ** 2 * 1.6), 0, 1) ** 1.2
    light, deep = np.array(theme["light"]), np.array(theme["deep"])
    a = deep + (light - deep) * glow[..., None]
    im = Image.fromarray(np.clip(a, 0, 255).astype("uint8"))
    d = ImageDraw.Draw(im)
    for i in range(-4, 5):
        x0 = W / 2 + i * 160
        d.line([(x0 - 500, H), (x0 + 500, 0)], fill=(206, 170, 104), width=1)
    # 長い行は、左右に 60px ずつ余白が残る大きさまで縮める（2行とも同じ大きさ）
    longest = max(d.textlength(t, font=th.font("mincho", 100)) for t in title)
    f = th.font("mincho", min(100, int(100 * (W - 120) / longest)))
    th.gradient_text(im, (W / 2, 330), title[0], f, th.RED, anchor="ms", stroke=9)
    th.gradient_text(im, (W / 2, 470), title[1], f, th.GOLD, anchor="ms", stroke=9)
    frame = frame or {}
    bw = frame.get("width", 6)
    x, y, w, h = panel(frame)
    box = [x - bw if x else 0, y - bw, x + w + bw if x else W, y + h + bw]
    if frame.get("shadow"):
        m = Image.new("L", im.size, 0)
        ImageDraw.Draw(m).rectangle([box[0] + 2, box[1] + 8, box[2] - 2, box[3] + 16], fill=170)
        im = Image.composite(Image.new("RGB", im.size, (30, 8, 26)), im, m.filter(ImageFilter.GaussianBlur(28)))
        d = ImageDraw.Draw(im)
    d.rectangle(box, fill=GOLD_FRAME)
    if bw >= 10:  # 太い枠は上と左を明るく、下と右を暗くして額縁に見せる
        x0, y0, x1, y1 = box
        d.rectangle([x0, y0, x1, y0 + 3], fill=(240, 214, 150))
        d.rectangle([x0, y1 - 3, x1, y1], fill=(120, 88, 34))
        if x:
            d.rectangle([x0, y0, x0 + 3, y1], fill=(240, 214, 150))
            d.rectangle([x1 - 3, y0, x1, y1], fill=(120, 88, 34))
    nf = th.font("mincho", 44)
    d.text((W / 2, 560), names, font=nf, fill="white", anchor="ms", stroke_width=5, stroke_fill=(40, 16, 36))
    return im


def title_layer(title: list[str], names: str) -> Image.Image:
    """縦切り（layout "vertical"）のときに絵の上へ重ねる、透明な板（上を少し暗くしてキャッチと名前を置く）。"""
    import numpy as np
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    y = np.arange(H, dtype=float)[:, None]
    shade = np.clip(1 - y / 680, 0, 1) ** 1.5 * 170          # 上ほど暗く（文字を読みやすく）
    a = np.zeros((H, W, 4), np.uint8)
    a[..., :3] = (30, 8, 26)
    a[..., 3] = np.broadcast_to(shade, (H, W)).astype(np.uint8)
    im = Image.alpha_composite(im, Image.fromarray(a, "RGBA"))
    d = ImageDraw.Draw(im)
    longest = max(d.textlength(t, font=th.font("mincho", 100)) for t in title)
    f = th.font("mincho", min(100, int(100 * (W - 120) / longest)))
    th.gradient_text(im, (W / 2, 330), title[0], f, th.RED, anchor="ms", stroke=9)
    th.gradient_text(im, (W / 2, 470), title[1], f, th.GOLD, anchor="ms", stroke=9)
    d = ImageDraw.Draw(im)
    d.text((W / 2, 560), names, font=th.font("mincho", 44), fill="white", anchor="ms", stroke_width=5,
           stroke_fill=(40, 16, 36))
    return im


def layout_of(spec: dict, clip: dict) -> str:
    """"frame"（金の額縁の中に横長の絵・既定）か "vertical"（話している人を追って縦に切る）。"""
    lay = clip.get("layout") or spec.get("layout") or "frame"
    if lay not in ("frame", "vertical"):
        raise ValueError(f"layout は frame か vertical です: {lay!r}")
    return lay


def vertical_plan(spec: dict, raw: Path, parts, pieces, segments: list[dict]) -> dict:
    """縦切りの計画。話している人は字幕の話者（speaker_side）と、指定があれば左右の音（channels）で見る。"""
    from backend.program_package import vertical_reframe as vr
    vw, vh, _ = vr.v.probe(raw)
    k = vw / vr.v.W
    area = tuple(round(c * k) for c in th.FRAME)  # 黒い縁を除いた絵の所だけを使う
    speaking = vr.speaking_from_segments(parts, segments, spec.get("speaker_side"))
    if spec.get("channels") in ("lr", "rl"):
        speaking += vr.speaking_from_channels(vr.channel_levels(raw, pieces), spec["channels"])
    return vr.plan(raw, pieces, area, speaking, src=(vw, vh))


def frame_rate(raw: Path) -> str:
    """素材のコマ数（"30000/1001" の形）。読めないか、ありえない値なら 30。"""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
                        "-of", "csv=p=0", str(raw)], capture_output=True, text=True, check=False)
    m = re.match(r"(\d+)/(\d+)", r.stdout.strip())
    if not m or not int(m.group(2)) or not 10 <= int(m.group(1)) / int(m.group(2)) <= 120:
        return "30"
    return m.group(0)


def level_gain(raw: Path, pieces: list[tuple[float, float]], start: float) -> float:
    """使う区間の声を TARGET_LUFS にそろえる上げ下げ（dB）。ほとんど無音か、測れないときは 0。"""
    graph = "".join(f"[0:a]atrim={a:.3f}:{b:.3f},asetpts=PTS-STARTPTS[a{i}];" for i, (a, b) in enumerate(pieces))
    graph += "".join(f"[a{i}]" for i in range(len(pieces))) + f"concat=n={len(pieces)}:v=0:a=1,ebur128=framelog=quiet[m]"
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-ss", f"{start:.3f}", "-i", str(raw), "-vn",
                        "-filter_complex", _shift(graph, start), "-map", "[m]", "-f", "null", "-"],
                       capture_output=True, text=True, check=False)
    vals = re.findall(r"I:\s+(-?[0-9.]+) LUFS", r.stderr)
    if not vals or float(vals[-1]) < -50:
        return 0.0
    return max(-20.0, min(20.0, TARGET_LUFS - float(vals[-1])))


def _made_from(spec: dict, clip: dict) -> dict:
    """動画の中身を決める指定（場面の区間・タイトル・見た目）。"""
    return {"title": list(clip["title"]), "parts": [[x if isinstance(x, str) else round(float(x), 3) for x in p] for p in clip["parts"]],
            "layout": layout_of(spec, clip)}


def note_path(mp4: Path) -> Path:
    return mp4.with_suffix(".made.json")


def is_current(mp4: Path, spec: dict, clip: dict) -> bool | None:
    """この mp4 は、いまの指定から書き出した物か。書き出しの控えが無ければ None（この控えを残す前の動画）。"""
    try:
        return json.loads(note_path(mp4).read_text(encoding="utf-8")) == _made_from(spec, clip)
    except FileNotFoundError:
        return None
    except ValueError:
        return False


def render(spec: dict, clip: dict, raw: Path, segments: list[dict], out: Path) -> Path:
    ranges = [(float(a), float(b)) for a, b in json.loads(Path(spec["lock"]).read_text(encoding="utf-8"))["ranges"]]
    parts = [snap(p, segments) for p in clip["parts"]]
    pieces = [rp for a, b in parts for rp in raw_pieces(a, b, ranges)]
    # 背景は薄紫のまま。壁と同化しないよう、枠（frame）で絵を分ける（2026-10-23 北原さん）
    theme = spec.get("background", LILAC)
    frame = spec.get("frame")
    px, py, pw, ph = panel(frame)
    vertical = layout_of(spec, clip) == "vertical"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        if vertical:  # 話している人を追って縦に切り、キャッチと名前は透明な板で上に重ねる
            title_layer(clip["title"], spec["names"]).save(tmp / "card.png")
        else:
            card(clip["title"], spec["names"], theme, frame).save(tmp / "card.png")
        (tmp / "subs.ass").write_text(ass(clip_cues(parts, segments)), encoding="utf-8")
        fx, fy, fx2, fy2 = th.FRAME
        trims = "".join(
            f"[0:v]trim={a:.3f}:{b:.3f},setpts=PTS-STARTPTS[v{i}];[0:a]atrim={a:.3f}:{b:.3f},asetpts=PTS-STARTPTS[a{i}];"
            for i, (a, b) in enumerate(pieces))
        joined = "".join(f"[v{i}][a{i}]" for i in range(len(pieces)))
        if vertical:
            from backend.program_package import vertical_reframe as vr
            picture = (f"[cv]{vr.crop_filter(vertical_plan(spec, raw, parts, pieces, segments))}[sv];"
                       f"[sv][1:v]overlay=0:0:shortest=1[bg];")
        else:
            picture = (f"[cv]crop={fx2 - fx}:{fy2 - fy}:{fx}:{fy},scale={pw}:{ph}[sv];"
                       f"[1:v][sv]overlay={px}:{py}:shortest=1[bg];")
        start = max(0.0, min(a for a, _ in pieces) - 1)  # 区間が時刻の順に並んでいるとは限らない
        gain = level_gain(raw, pieces, start)
        rate = frame_rate(raw)
        graph = (f"{trims}{joined}concat=n={len(pieces)}:v=1:a=1[cv][ca];{picture}"
                 f"[bg]ass='{_filter_path(tmp / 'subs.ass')}':fontsdir='{_filter_path(th.FONT_DIR)}'[out];"
                 # 4 倍に上げてから上限を掛け、標本の間の山も抑える（remix と同じ）
                 f"[ca]volume={gain:.2f}dB,aresample=192000,"
                 f"alimiter=limit={PEAK:.4f}:level=0:attack=5:release=80,aresample=48000[la]")
        dst = out / f"{spec['recording']}_{clip['key']}.mp4"
        note_path(dst).unlink(missing_ok=True)   # 途中で止まった動画を、できた物と数えない
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-i", str(raw),
                        # 板のコマ数を言わないと既定の 25 になり、絵も 25 コマに落ちる
                        "-loop", "1", "-framerate", rate, "-i", str(tmp / "card.png"),
                        "-filter_complex", _shift(graph, start),
                        "-map", "[out]", "-map", "[la]", "-shortest", "-r", rate, "-c:v", "libx264", "-crf", "20",
                        "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                        "-movflags", "+faststart", str(dst)], check=True)
    note_path(dst).write_text(json.dumps(_made_from(spec, clip), ensure_ascii=False) + "\n", encoding="utf-8")
    return dst


def _shift(graph: str, start: float) -> str:
    """入力を start 秒から読むので、trim の時刻をその分ずらす。"""
    return re.sub(r"(a?trim=)([\d.]+):([\d.]+)",
                  lambda m: f"{m.group(1)}{float(m.group(2)) - start:.3f}:{float(m.group(3)) - start:.3f}", graph)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="完成した対談から縦長の Shorts を切り出す")
    p.add_argument("spec")
    p.add_argument("--raw", required=True)
    p.add_argument("--subs", required=True, help="承認済みの字幕（.subtitles.json）")
    p.add_argument("--out", default=".")
    p.add_argument("--only", nargs="*")
    a = p.parse_args(argv)
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    segments = json.loads(Path(a.subs).read_text(encoding="utf-8"))["segments"]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for clip in spec["clips"]:
        if a.only and clip["key"] not in a.only:
            continue
        print(render(spec, clip, Path(a.raw), segments, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
