"""美麗さんが1人で話す冒頭の、顔まわりの直し（AI なし・0円・2026-12-26 北原さん「標準化してほしい」）。

2つに分ける。

- 光と影・肌（``light``）: 道具が毎回入れる。画素の位置は動かさない（顔の形は変えない）。強さは回の指定で選ぶ
- 顔の形（スリム補正など）: 人が PowerDirector で掛ける。道具は前と後だけをする
  （字幕の無い場面を切り出す → 戻った動画のコマをそろえて点検 → 字幕を焼く前の絵に入れる → 使った補正と、測った顔の幅を控える）

第1回は字幕の入った完成版を直したので、補正が途中で切れて顔が急に変わる所が残った。字幕を焼く前の絵を渡し、
戻った物は1コマずつ元と比べて、急に変わる所があれば本編に入れない。

回の指定（episode.json）::

    "face": {"light": "強め", "hand": true}     # light: なし・弱め・強め・とても強め。hand: 人の補正を待つ回

回のフォルダの ``顔の直し/``::

    元.mp4        人に渡す（字幕・名前・ロゴなし・1080p・30コマ）
    手順.md       人に渡す手順（前の回で使った補正の場所と、顔の幅の目安が入る）
    直した.mp4    人から戻った物をこの名前で置く（.mov でもよい）
    点検.json     戻った物の点検の結果
    仕上げた.mp4  本編に入れる絵（kai run が作る）

使い方（リポジトリ直下で。ふだんは kai run が全部する）::

    python -m backend.program_package.face cut 回のフォルダ
    python -m backend.program_package.face check 回のフォルダ
    python -m backend.program_package.face compare 元.mp4 直した.mp4      # 回のフォルダを使わずに2本を比べる
    python -m backend.program_package.face record 回のフォルダ --effect リシェイプ --by 美麗さん
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DIR = "顔の直し"
SOURCE, STEPS, CHECK, DONE, META = "元.mp4", "手順.md", "点検.json", "仕上げた.mp4", "記録.json"
RETURNED = ("直した.mp4", "直した.mov", "直した.m4v")
RECORDS = ROOT / "backend" / "config" / "face_fix_records.json"
FPS, SIZE = 30, (1920, 1080)
RULE = 1                 # 光の作り方を変えたら増やす（前に作った絵を使わない）
LEVELS = {
    "なし": None,
    "弱め": {"smooth": .35, "sharp": .4, "clar": .06, "light": 7, "shade": .13},
    "強め": {"smooth": .55, "sharp": .6, "clar": .10, "light": 12, "shade": .23},
    "とても強め": {"smooth": .75, "sharp": .7, "clar": .14, "light": 18, "shade": .30},
}
LONGEST = 90.0           # 冒頭の1人の場面は、これより長ければここまで（第1回 38 秒・第2回 19 秒）
SHORTEST = 3.0
SMALL = (960, 540)       # 点検で比べる大きさ
OFFSET = 5               # 戻った動画の頭が、何コマまでずれていてもそろえるか
PAD = 2                  # 端の足りないコマを、何コマまで隣のコマで埋めるか
JUMP = .012              # 1コマで顔の幅がこの割合より変われば「急に変わる」
OFF = (.2, 2.0)          # ふだんの効きの、この割合より弱い・強いコマは「補正が外れている」（横を向くと、なだらかに4割ほどまで下がる）
LEAST_NARROW = .01       # ふだんの効きがこれより小さければ、顔の形の補正は掛かっていないとみる
BENT = 14.0              # 顔から離れた所の明るさが、この段（0〜255）より変われば、背景がゆがんだか色が変わった


class FaceError(Exception):
    pass


# ---- 場面 ------------------------------------------------------------------------------------------------

def opening(lock: dict, faces) -> dict | None:
    """冒頭の1人の場面 {"from", "to", "fade"}（本編の秒）。1人の場面で始まらない回は None。

    faces(a, b, fps) は本編の a〜b 秒の（秒, 顔の数, 前のコマからの変わり方）を返す。絵の枠の直し（picture）が冒頭にあれば、
    その終わりと溶ける秒を使う。"""
    total = sum(float(b) - float(a) for a, b in lock["ranges"])
    rows = list(faces(0.0, min(LONGEST, total), 2.0))
    first = [n for t, n, _ in rows if t < SHORTEST]
    if not first or sorted(first)[len(first) // 2] != 1:
        return None
    # 1コマだけの見間違いで切らない。2回続けて1人でなくなった所を、場面の終わりの手前とみる
    end = next((t for (t, n, _), (_, m, _) in pairwise(rows) if n > 1 and m > 1), None)
    for p in lock.get("picture") or []:
        if float(p["from"]) <= 0.1 and (end is None or float(p["to"]) <= end + 1.0):
            return {"from": 0.0, "to": float(p["to"]), "fade": float(p.get("fade", 0))}
    if end is None:
        return {"from": 0.0, "to": round(rows[-1][0], 3), "fade": 0.0}
    # 替わり目: 一番大きく変わる所の前後で、変わり続ける間。1〜2コマなら切り替え、長ければ溶けて替わる
    fine = list(faces(max(0.0, end - 2.0), min(total, end + 2.0), float(FPS)))[1:]
    top = max(range(len(fine)), key=lambda i: fine[i][2])
    lo = hi = top
    while lo > 0 and fine[lo - 1][2] >= fine[top][2] * .5:
        lo -= 1
    while hi + 1 < len(fine) and fine[hi + 1][2] >= fine[top][2] * .5:
        hi += 1
    to = round(fine[lo][0] * FPS) / FPS
    fade = (hi - lo + 1) / FPS if hi - lo >= 2 else 0.0
    return {"from": 0.0, "to": round(to, 3), "fade": round(fade, 3)} if to >= SHORTEST else None


def _faces_in(lock: dict, raw: Path):
    from backend.program_package import vision
    eye = vision.Eye()

    def go(a: float, b: float, fps: float):
        prev, at = None, 0.0
        for x, y in lock["ranges"]:
            x, y = float(x), float(y)
            lo, hi = max(a, at), min(b, at + y - x)
            if hi > lo:
                for t, f in vision.frames(raw, fps, start=x + lo - at, seconds=hi - lo):
                    small = vision.small_gray(f)
                    yield at + t - x, len(eye.faces(f)), vision.motion_of(prev, small)
                    prev = small
            at += y - x
    return go


# ---- 動画の読み書き --------------------------------------------------------------------------------------

def read(path: Path, size: tuple[int, int] = SIZE) -> Iterator[np.ndarray]:
    """動画のコマを順に全部（rgb）。時刻は見ない（29.97 で戻った物も、コマの順で比べる）。"""
    w, h = size
    p = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough",
                          "-vf", f"scale={w}:{h}:flags=lanczos:in_color_matrix=bt709,format=rgb24", "-f", "rawvideo", "-"],
                         stdout=subprocess.PIPE)
    try:
        while len(b := p.stdout.read(w * h * 3)) == w * h * 3:
            yield np.frombuffer(b, np.uint8).reshape(h, w, 3)
    finally:
        p.stdout.close()
        p.terminate()
        p.wait()


def write(frames: Iterator[np.ndarray], out: Path, size: tuple[int, int] = SIZE) -> int:
    w, h = size
    tmp = out.with_name(out.stem + ".tmp.mp4")
    p = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                          "-r", str(FPS), "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                          "-c:v", "libx264", "-preset", "veryfast", "-crf", "10", "-colorspace", "bt709", "-color_primaries",
                          "bt709", "-color_trc", "bt709", "-color_range", "tv", str(tmp)], stdin=subprocess.PIPE)
    n = 0
    try:
        for f in frames:
            p.stdin.write(f.tobytes())
            n += 1
    finally:
        p.stdin.close()
        code = p.wait()
    if code:
        tmp.unlink(missing_ok=True)
        raise FaceError("顔の直しの動画を書けませんでした（ffmpeg）")
    tmp.replace(out)
    return n


def shape(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                        "stream=width,height,avg_frame_rate,nb_read_packets", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    s = json.loads(r.stdout)["streams"][0]
    num, _, den = s["avg_frame_rate"].partition("/")
    return {"size": [s["width"], s["height"]], "fps": round(float(num) / float(den or 1), 3), "frames": int(s["nb_read_packets"])}


# ---- 光と影・肌（画素の位置は動かさない） -----------------------------------------------------------------

def track(path: Path) -> np.ndarray | None:
    """1コマごとの、いちばん大きい顔の枠と目・鼻・口（1080p の画素）。見つからないコマは前後からならす。"""
    from backend.program_package import vision
    eye, rows = vision.Eye(), []
    k = SIZE[0] / vision.W
    for f in read(path, SMALL):
        got = eye.faces(f[..., ::-1].copy())
        one = max(got, key=lambda d: d["box"][2] - d["box"][0]) if got else None
        rows.append([v * k for v in (*one["box"], *one["marks"])] if one else [np.nan] * 14)
    a = np.array(rows, dtype=np.float32).reshape(-1, 14)
    seen = ~np.isnan(a[:, 0])
    if seen.mean() < .5 if len(a) else True:
        return None
    ix = np.arange(len(a))
    for c in range(14):
        a[:, c] = np.interp(ix, ix[seen], a[seen, c])
    return smooth(a)


def smooth(a: np.ndarray, sigma: float = 2.5) -> np.ndarray:
    """枠を時間の方向にならす。検出の揺れがそのまま出ると、光がちらつく。"""
    r = int(sigma * 4)
    k = np.exp(-np.arange(-r, r + 1) ** 2 / (2 * sigma ** 2))
    p = np.pad(a, ((r, r), (0, 0)), mode="edge")
    return np.stack([np.convolve(p[:, c], k / k.sum(), "valid") for c in range(a.shape[1])], axis=1)


def light(rgb: np.ndarray, at: np.ndarray, p: dict) -> np.ndarray:
    """顔の明るさ・肌の細かいむら・頬の外側とあごの下の影・目や口のくっきり感を整えた絵。at は track の1行。

    変えるのは明るさだけで、顔の外の画素は元のまま。"""
    import cv2

    def blur(x, s):   # 大きいぼかしは 1/4 の大きさで
        if s < 6:
            return cv2.GaussianBlur(x, (0, 0), s)
        y = cv2.resize(x, (x.shape[1] // 4, x.shape[0] // 4), interpolation=cv2.INTER_AREA)
        return cv2.resize(cv2.GaussianBlur(y, (0, 0), s / 4), (x.shape[1], x.shape[0]), interpolation=cv2.INTER_LINEAR)

    fh, fw = rgb.shape[:2]
    x, y, w, h = at[0], at[1], at[2] - at[0], at[3] - at[1]
    a_eye, b_eye, _, a_lip, b_lip = np.asarray(at[4:14], dtype=np.float32).reshape(5, 2)
    x0, x1 = int(max(0, x - w * .5)), int(min(fw, x + w * 1.5))
    y0, y1 = int(max(0, y - h * .35)), int(min(fh, y + h * 1.75))
    x1 -= (x1 - x0) % 4
    y1 -= (y1 - y0) % 4
    if x1 - x0 < 16 or y1 - y0 < 16:
        return rgb
    c = rgb[y0:y1, x0:x1]
    lab = cv2.cvtColor(c, cv2.COLOR_RGB2LAB).astype(np.float32)
    lum = lab[..., 0]
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    d = b_eye - a_eye
    tilt, apart = float(np.arctan2(d[1], d[0])), max(1.0, float(np.hypot(*d)))
    eyes, lips = (a_eye + b_eye) / 2, (a_lip + b_lip) / 2
    down = lips - eyes
    deep = max(1.0, float(np.hypot(*down)))
    mid = eyes + down * .55
    cos, sin = np.cos(tilt), np.sin(tilt)

    def oval(cx, cy, rx, ry, soft):
        u = ((xx - cx) * cos + (yy - cy) * sin) / rx
        v = (-(xx - cx) * sin + (yy - cy) * cos) / ry
        return np.clip((1 - np.sqrt(u * u + v * v)) / soft + .5, 0, 1)

    face = oval(*mid, w * .56, h * .60, .18)
    ycc = cv2.cvtColor(c, cv2.COLOR_RGB2YCrCb).astype(np.float32)
    skin = np.clip((ycc[..., 1] - 134) / 8, 0, 1) * np.clip((128 - ycc[..., 2]) / 8, 0, 1) * np.clip((lum - 95) / 35, 0, 1)
    skin = blur(cv2.morphologyEx(skin, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)), 7)
    marks = np.maximum.reduce([*(oval(e[0], e[1] - apart * .08, apart * .38, apart * .32, .5) for e in (a_eye, b_eye)),
                               .45 * oval(lips[0], lips[1] + apart * .03, apart * .55, apart * .30, .5)])
    on = face * skin
    out = lum + (cv2.bilateralFilter(lum, 9, 14, 5) - lum) * p["smooth"] * on * (1 - marks)
    out += (lum - blur(lum, 18)) * p["clar"] * face
    out += np.clip(lum - blur(lum, 1.6), -14, 14) * p["sharp"] * face * (.35 + .65 * marks)
    out += p["light"] * oval(*(eyes + down * .35), apart * .62, deep * 1.15, 1.1) * on * (1 - lum / 255 * .55)
    wide = oval(mid[0], mid[1] + h * .05, w * .68, h * .74, .3)
    low = np.clip(((xx - eyes[0]) * down[0] + (yy - eyes[1]) * down[1]) / deep / deep * 1.3, 0, 1)
    edge = (1 - oval(*(eyes + down * .42), w * .33, h * .47, .5)) * skin * low * (.4 + .6 * face) * wide
    out *= 1 - p["shade"] * blur(edge, 8)
    lab[..., 0] = np.clip(out, 0, 255)
    new = cv2.cvtColor(np.round(lab).astype(np.uint8), cv2.COLOR_LAB2RGB)
    k = np.maximum(face, wide)[..., None]
    done = rgb.copy()
    done[y0:y1, x0:x1] = np.round(c * (1 - k) + new * k).astype(np.uint8)
    return done


# ---- 戻った動画の点検 ------------------------------------------------------------------------------------

def _gray(path: Path) -> np.ndarray:
    w, h = SMALL
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough",
                        "-vf", f"scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True)
    n = len(r.stdout) // (w * h)
    return np.frombuffer(r.stdout[:n * w * h], np.uint8).reshape(n, h, w)


def align(a: np.ndarray, b: np.ndarray, block: int = 60) -> tuple[int, list[int]]:
    """b の何コマ目が a の頭か（全体で一番合うずれ）と、その後ろで合い方がずれていく所（コマの抜け・足し）。"""
    x, y = a[:, ::4, ::4].astype(np.int16), b[:, ::4, ::4].astype(np.int16)

    def cost(i: int, j: int, off: int) -> float:
        got = [float(np.abs(x[k] - y[k + off]).mean()) for k in range(i, j, 3) if 0 <= k + off < len(y)]
        return float(np.mean(got)) if len(got) * 3 >= (j - i) * .6 else float("inf")

    offs = range(-OFFSET, OFFSET + 1)
    best = min(offs, key=lambda o: (cost(0, min(len(x), 3 * block), o), abs(o)))
    slips = []
    for i in range(0, len(x) - block // 2, block):
        j = min(len(x), i + block)
        here, other = cost(i, j, best), min(cost(i, j, o) for o in offs)
        if here > other * 1.15 + .05:   # 止まっている所は、どのずれでも同じくらい合う
            slips.append(i)
    return best, slips


def narrowing(a: np.ndarray, b: np.ndarray, box: list[float], flow) -> tuple[float, float]:
    """元 a から直した b で、顔の幅が何割細くなったか（左右の頬の動きから）と、顔から離れた所の明るさの変わり方。

    背景は模様の無い壁が多く、動きは測れないので、絵の差で見る。"""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    f = flow(a, b)
    rows = slice(max(0, int(y0 + h * .45)), max(1, int(y0 + h * .85)))

    def side(lo: float, hi: float) -> float:
        part = f[rows, max(0, int(lo)):max(1, int(hi)), 0]
        return float(np.median(part)) if part.size else 0.0

    far = np.ones(a.shape, bool)
    far[max(0, int(y0 - h * .8)):, max(0, int(x0 - w)):int(x1 + w)] = False
    # 細かい粒（圧縮の荒れ）は 4 画素ずつならして消す
    h4, w4 = a.shape[0] // 4 * 4, a.shape[1] // 4 * 4
    diff = (b[:h4, :w4].astype(np.int16) - a[:h4, :w4]).reshape(h4 // 4, 4, w4 // 4, 4).mean((1, 3))
    move = np.abs(diff)[far[2:h4:4, 2:w4:4]]
    return (side(x0, x0 + w * .18) - side(x1 - w * .18, x1)) / w, float(np.percentile(move, 99)) if move.size else 0.0


def judge(narrow: list[float]) -> dict:
    """顔の幅の変わり方から、急に変わる所と、補正が外れている所（コマの番号の範囲）。"""
    v = np.array(narrow, dtype=float)
    calm = np.array([np.median(v[max(0, i - 1):i + 2]) for i in range(len(v))])
    usual = float(np.median(v))
    step = np.abs(calm[2:] - calm[:-2])
    jumps = [int(i) + 1 for i in np.flatnonzero(step > JUMP)]
    if abs(usual) < LEAST_NARROW:
        out = np.abs(calm - usual) > LEAST_NARROW
    else:
        out = (calm / usual < OFF[0]) | (calm / usual > OFF[1])
    off = np.flatnonzero(out).tolist()
    return {"usual": round(usual, 4), "jumps": _runs(jumps), "off": _runs(off)}


def _runs(ix: list[int], gap: int = 5) -> list[list[int]]:
    out: list[list[int]] = []
    for i in ix:
        if out and i - out[-1][1] <= gap:
            out[-1][1] = i
        else:
            out.append([i, i])
    return out


def inspect(source: Path, returned: Path, boxes: np.ndarray | None = None) -> dict:
    """人から戻った動画を元と1コマずつ比べる。返り値の problems が空なら本編に入れてよい。"""
    import cv2
    want, got = shape(source), shape(returned)
    out = {"source": want, "returned": got, "offset": 0, "problems": [], "notes": []}
    w, h = got["size"]
    if abs(w / h - want["size"][0] / want["size"][1]) > .01:
        out["problems"].append(f"画の形が違う（{w}x{h}）。横長 16:9 のまま書き出す")
        return out
    if h < want["size"][1]:
        out["problems"].append(f"大きさが {w}x{h} に落ちている。1080p で書き出し直す")
    a, b = _gray(source), _gray(returned)
    off, slips = align(a, b)
    out["offset"] = off
    lack = max(0, -off), max(0, len(a) + off - len(b))
    if max(lack) > PAD:
        out["problems"].append(f"長さが足りない（元 {len(a)} コマ・戻った物 {len(b)} コマ・頭のずれ {off}）")
        return out
    if slips:
        out["problems"].append(f"途中でコマがずれる（{'・'.join(f'{i / FPS:.1f}' for i in slips)} 秒から）。30 コマ/秒で書き出し直す")
        return out
    if boxes is None:
        boxes = track(source)
    if boxes is None:
        out["problems"].append("元の動画で顔が見つからず、比べられない")
        return out
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    k = SMALL[0] / SIZE[0]
    rows = [narrowing(a[i], b[min(max(0, i + off), len(b) - 1)], [v * k for v in boxes[i][:4]],
                      lambda x, y: dis.calc(x, y, None)) for i in range(len(a))]
    j = judge([r[0] for r in rows])
    out |= {"narrow": j["usual"], "jumps": j["jumps"], "off": j["off"]}

    def when(runs: list[list[int]]) -> str:
        return "・".join(f"{x / FPS:.2f}" + (f"〜{y / FPS:.2f}" if y > x else "") for x, y in runs) + " 秒"

    if j["jumps"]:
        out["problems"].append(f"顔の幅が急に変わる: {when(j['jumps'])}")
    if j["off"]:
        out["problems"].append(f"補正の効きがほかと違う: {when(j['off'])}")
    if abs(j["usual"]) < LEAST_NARROW:
        out["notes"].append("顔の幅はほとんど変わっていない")
    bent = _runs([i for i, r in enumerate(rows) if r[1] > BENT])
    if bent:
        out["notes"].append(f"顔から離れた所の絵も変わっている（背景のゆがみか色を見る）: {when(bent)}")
    return out


# ---- 回のフォルダ ----------------------------------------------------------------------------------------

def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _put(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def returned_in(folder: Path) -> Path | None:
    return next((folder / DIR / n for n in RETURNED if (folder / DIR / n).is_file()), None)


def last_record(path: Path = RECORDS) -> dict | None:
    """前の回で人が使った補正（名前か強さの分かる、いちばん新しい物）。"""
    rows = _json(path)["records"] if path.is_file() else []
    return next((r for r in reversed(rows) if r.get("effect")), None)


def steps(meta: dict, last: dict | None) -> str:
    """人に渡す手順。前の回で使った補正の場所と、測った顔の幅を目安に出す。"""
    s = meta["seconds"]
    where = f"「{last['effect']}」" if last else "顔を細くする補正"
    was = []
    if last and last.get("strength"):
        was.append(f"強さ {last['strength']}")
    if last and last.get("narrow"):
        was.append(f"顔の幅が約 {abs(last['narrow']):.0%} 細い")
    how = f"（目安: {last['episode']}は{'・'.join(was)}）" if was else ""
    return f"""# 冒頭の顔の補正（{s:.0f} 秒の動画1本）

1. `{SOURCE}` を PowerDirector で開く（字幕は入っていません。後から道具が入れます）
2. {where}を掛ける。強さは見て決める。やりすぎると変形する{how}
3. **頭の1コマ目から最後まで、同じ強さで** 掛ける（途中で切れると、顔が急に変わって見える）
4. 切ったり、速さや音を変えたりしない
5. 1080p・30 コマ/秒で書き出す
6. Drive の `00_受付` に置き、入れたことを知らせる（顔の幅は道具が測って、次の回の目安にします）

確かめること: 長さが {s:.1f} 秒のまま。顔が急に変わる所は、戻った後に道具が1コマずつ見ます。
"""


def cut(folder: Path, spec: dict, lock: dict, raw: Path, *, faces=None, clean=None) -> dict | None:
    """冒頭の1人の場面を字幕なしで切り出し、手順と一緒に置く。場面が前と同じなら作り直さない。無い回は None。"""
    sys.path.insert(0, str(ROOT / "backend"))
    from subtitle_engine import edit_lock
    from subtitle_engine.video_hash import content_digest
    d = folder / DIR
    made = _json(d / META) if (d / META).is_file() else {}
    key = [content_digest(raw), lock["ranges"], lock.get("picture")]
    if made.get("key") == key and (made.get("scene") is None or (d / SOURCE).is_file()):
        return made if made["scene"] else None
    scene = opening(lock, faces or _faces_in(lock, raw))
    d.mkdir(exist_ok=True)
    if scene is None:
        _put(d / META, {"key": key, "scene": None})
        return None
    (clean or edit_lock.clean)(lock, raw, scene["from"], scene["to"], d / SOURCE, SIZE)
    n = shape(d / SOURCE)["frames"]
    meta = {"key": key, "scene": scene, "frames": n, "seconds": round(n / FPS, 3)}
    _put(d / META, meta)
    (d / STEPS).write_text(steps(meta, last_record()), encoding="utf-8")
    return meta


def check(folder: Path) -> dict | None:
    """戻った動画の点検。同じ物を前に見ていれば、その結果を返す。まだ戻っていなければ None。"""
    got = returned_in(folder)
    if got is None:
        return None
    d = folder / DIR
    key = [_stat(d / SOURCE), _stat(got)]
    if (d / CHECK).is_file() and (was := _json(d / CHECK)).get("key") == key:
        return was
    out = {"key": key, "file": got.name, **inspect(d / SOURCE, got)}
    _put(d / CHECK, out)
    return out


def _stat(p: Path) -> list:
    s = p.stat()
    return [p.name, s.st_size, s.st_mtime_ns]


def prepare(folder: Path, spec: dict, lock: dict, raw: Path, **tools) -> tuple[dict | None, list[str]]:
    """本編に入れる絵を用意する。返り値は（固定に渡す face の指定・入れる物が無ければ None, 知らせ）。

    戻った動画が点検を通らなければ ``FaceError``（顔が急に変わる物を、黙って本編に入れない）。"""
    want = spec.get("face") or {}
    level = str(want.get("light") or "なし")
    if level not in LEVELS:
        raise FaceError(f"face.light は {'・'.join(LEVELS)} のどれか（{level}）")
    if not want.get("hand") and LEVELS[level] is None:
        return None, []
    meta = cut(folder, spec, lock, raw, **tools)
    if meta is None:
        return None, ["顔の直し: 1人で話す場面で始まらないので、何もしない"]
    d, notes = folder / DIR, []
    seen = check(folder)
    if seen and seen["problems"]:
        raise FaceError(f"戻った動画（{DIR}/{seen['file']}）は入れられない: " + " / ".join(seen["problems"]))
    if seen:
        notes += [f"人の補正を入れた（顔の幅 {-seen['narrow']:+.1%}・急に変わる所なし）", *seen["notes"]]
    elif want.get("hand"):
        notes.append(f"人の補正はまだ（{DIR}/{SOURCE} と {STEPS} を渡し、戻った物を {DIR}/{RETURNED[0]} に置いて、もう一度）")
    if not seen and LEVELS[level] is None:
        return None, [f"顔の直し: {n}" for n in notes]
    key = [RULE, level, meta["key"], seen and seen["key"]]
    done, side = d / DONE, d / (DONE + ".json")
    if not (done.is_file() and side.is_file() and _json(side)["key"] == key):
        level = _finish(d, meta, folder / DIR / seen["file"] if seen else None, seen["offset"] if seen else 0, level, notes)
        _put(side, {"key": key, "light": level})
    if (level := _json(side)["light"]) != "なし":
        notes.append(f"光と影・肌を整えた（{level}）")
    from subtitle_engine.video_hash import content_digest
    return {**meta["scene"], "file": str(done), "key": content_digest(done)}, [f"顔の直し: {n}" for n in notes]


def _finish(d: Path, meta: dict, hand: Path | None, off: int, level: str, notes: list[str]) -> str:
    """戻った動画（無ければ元）のコマを元の数にそろえ、光を整えて書く。返り値は実際に掛けた強さ。"""
    n, base = meta["frames"], hand or d / SOURCE
    at = track(base) if LEVELS[level] else None
    if LEVELS[level] and at is None:
        notes.append("顔が見つからないコマが多く、光は整えていない")
        level = "なし"

    def rows() -> Iterator[np.ndarray]:
        made, f = 0, None
        for i, f in enumerate(read(base)):
            if i < off:
                continue
            g = light(f, at[i], LEVELS[level]) if at is not None else f
            for _ in range(1 + (max(0, -off) if i == 0 else 0)):   # 頭の足りないコマは最初のコマで埋める
                if made < n:
                    yield g
                    made += 1
            if made >= n:
                return
        while f is not None and made < n:
            yield g
            made += 1

    if write(rows(), d / DONE) != n:
        raise FaceError("顔の直しのコマの数が元と違います")
    return level


def record(folder: Path, effect: str, by: str, strength: str = "", app: str = "PowerDirector", path: Path = RECORDS) -> dict:
    """使った補正の場所と、測った顔の幅を控える（次の回の手順の目安）。強さの数字は分かるときだけ。同じ回は書き直す。"""
    spec = _json(folder / "episode.json")
    seen = check(folder) or {}
    row = {"episode": (spec.get("title") or {}).get("episode") or spec.get("recording", ""), "app": app, "effect": effect,
           "strength": strength, "by": by, "narrow": seen.get("narrow"), "light": (spec.get("face") or {}).get("light", "なし")}
    data = _json(path) if path.is_file() else {"records": []}
    data["records"] = [r for r in data["records"] if r["episode"] != row["episode"]] + [row]
    _put(path, data)
    return row


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="冒頭の顔まわりの直し（切り出し・点検・控え）")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, text in (("cut", "字幕の無い場面と手順を作る"), ("check", "戻った動画を点検する"), ("record", "使った補正と、測った顔の幅を控える")):
        s = sub.add_parser(name, help=text)
        s.add_argument("folder", type=Path)
        if name == "record":
            s.add_argument("--effect", required=True)
            s.add_argument("--strength", default="", help="分かるときだけ")
            s.add_argument("--by", required=True)
            s.add_argument("--app", default="PowerDirector")
    c = sub.add_parser("compare", help="渡した動画と戻った動画を比べる（回のフォルダは要らない）")
    c.add_argument("source", type=Path)
    c.add_argument("returned", type=Path)
    a = p.parse_args(argv)
    if a.cmd == "record":
        print("控えました: " + json.dumps(record(a.folder, a.effect, a.by, a.strength, a.app), ensure_ascii=False))
        return 0
    if a.cmd == "cut":
        meta = cut(a.folder, _json(a.folder / "episode.json"), _json(a.folder / "lock.json"), a.folder / "raw.mp4")
        if meta is None:
            print("1人で話す場面で始まらないので、切り出す所がありません")
            return 1
        print(f"切り出しました: {a.folder / DIR / SOURCE}（{meta['frames']} コマ・{meta['seconds']} 秒）")
        print((a.folder / DIR / STEPS).read_text(encoding="utf-8"))
        return 0
    got = inspect(a.source, a.returned) if a.cmd == "compare" else check(a.folder)
    if got is None:
        print(f"戻った動画がありません（{a.folder / DIR / RETURNED[0]} に置く）")
        return 1
    for x in got["problems"]:
        print(f"不合格: {x}")
    for x in got["notes"]:
        print(f"知らせ: {x}")
    if not got["problems"]:
        print(f"合格（顔の幅 {-got['narrow']:+.1%}・頭のずれ {got['offset']} コマ）")
    return 1 if got["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
