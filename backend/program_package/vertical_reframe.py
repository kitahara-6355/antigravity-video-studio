"""ショートの場面を縦（9:16）に切り出すとき、話している人の顔が画面から外れないように追いかけて切る（段取り6）。

AI の API は呼ばない・0円。顔は `face_runtime.tools()` が選ぶ道具（cv2 → onnxruntime）で測り、
道具もモデルも無いときは画面の中央で切る。

1. 区間を一定間隔（既定 4 コマ/秒）で見て顔を探す（`track`）
2. コマごとに追う相手を決める（`targets`）。話している人が分かれば（字幕の話者・左右の音の大きさ）
   その人、分からなければ直前に追っていた人（いなければ一番大きい顔）。顔が取れないコマは直前の位置、
   最初から取れなければ中央
3. 追う相手が替わったところは切り替え（パンせずに飛ぶ）、同じ相手の間は小さな揺れを無視して
   なめらかにする（`smooth`：遊び → 前後からの平均 → 速さの上限）
4. 中心から 9:16 の窓を決め、はみ出さないように端で止める（`windows`）。点を間引いて
   ffmpeg の crop の式（時刻 t の折れ線）にする（`crop_filter`）

使い方（リポジトリ直下で）::

    # 確かめ用: 区間を縦に切って書き出す（飾りなし）
    python -m backend.program_package.vertical_reframe RAW.mp4 --start 125.0 --seconds 40 --out v.mp4 [--channels lr]

Shorts の流れ（`shorts.py`）では、指定ファイルの `"layout": "vertical"`（全体）か、clip ごとの
`"layout": "vertical"` で使う。既定はこれまでどおり金の額縁の中に横長の絵を置く。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from itertools import pairwise
from pathlib import Path

import numpy as np

from backend.program_package import face_runtime as fr
from backend.program_package import vision as v

OUT_W, OUT_H = 1080, 1920
TRACK_FPS = 4.0
DEAD_ZONE = 0.04      # 窓の幅のこの割合より小さい動きは追わない（揺れを止める）
SMOOTH_S = 0.6        # 前後からの平均の時定数（秒）
MAX_SPEED = 0.6       # 窓が1秒に動ける上限（窓の幅に対する割合）
SIMPLIFY_PX = 3.0     # 点を間引くとき、この画素より小さいずれは無視する
CHANNEL_DB = 4.0      # 左右の音の大きさがこの dB より違えば、大きい側が話しているとみなす
CUT_EPS = 0.001


# ---- 窓の大きさ ----

def window_size(area: tuple[int, int, int, int]) -> tuple[int, int]:
    """絵のある所（左・上・右・下）の高さいっぱいを使う 9:16 の窓（幅・高さ。偶数）。"""
    x0, y0, x1, y1 = area
    h = (y1 - y0) // 2 * 2
    w = min(x1 - x0, round(h * 9 / 16)) // 2 * 2
    return w, h


def clamp_left(center: float, cw: int, area: tuple[int, int, int, int]) -> float:
    """中心 center の窓の左端。絵のある所からはみ出さないように止める。"""
    x0, _, x1, _ = area
    return float(min(max(x0, center - cw / 2), x1 - cw))


# ---- 顔を追う ----

def track(video: Path, pieces: list[tuple[float, float]], fps: float = TRACK_FPS, eye=None) -> list[dict]:
    """区間（元の動画の秒）を順につないだ時刻の上で、コマごとの顔（1280x720 の座標）。"""
    rows, offset = [], 0.0
    for a, b in pieces:
        if eye is not None:
            for t, bgr in v.frames(video, fps, width=v.SCAN_WIDTH, start=a, seconds=b - a):
                rows.append({"t": round(offset + t - a, 3), "faces": eye.faces(bgr)})
        else:
            n = max(1, int((b - a) * fps))
            rows += [{"t": round(offset + i / fps, 3), "faces": []} for i in range(n)]
        offset += b - a
    return rows


def side_of(box: list[int]) -> str:
    return "left" if (box[0] + box[2]) / 2 < v.W / 2 else "right"


def speaking_from_segments(parts: list[tuple[float, float]], segments: list[dict],
                           speaker_side: dict[str, str] | None = None) -> list[tuple[float, float, str]]:
    """字幕の話者（segment の speaker）から、つないだ時刻の上で誰が話しているか (始, 終, left|right)。

    speaker が "left"・"right" ならそのまま、それ以外は speaker_side（例 {"SPEAKER_00": "left"}）で読む。
    """
    speaker_side = speaker_side or {}
    out, offset = [], 0.0
    for a, b in parts:
        for s in segments:
            who = s.get("speaker")
            side = who if who in ("left", "right") else speaker_side.get(str(who)) if who is not None else None
            lo, hi = max(a, s["start"]), min(b, s["end"])
            if side and hi - lo > 0.2:
                out.append((offset + lo - a, offset + hi - a, side))
        offset += b - a
    return out


def channel_levels(video: Path, pieces: list[tuple[float, float]], step: float = 0.25,
                   rate: int = 8000) -> list[tuple[float, float, float]]:
    """つないだ時刻の上で step 秒ごとの (時刻, 左の dB, 右の dB)。音が1チャンネルなら空。"""
    out, offset = [], 0.0
    for a, b in pieces:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(video),
                              "-vn", "-ac", "2", "-ar", str(rate), "-f", "s16le", "-"],
                             capture_output=True, check=True).stdout
        pcm = np.frombuffer(raw, np.int16).reshape(-1, 2).astype(np.float64)
        if len(pcm) and np.allclose(pcm[:, 0], pcm[:, 1]):
            return []  # 左右が同じ（モノラル）＝音では分けられない
        k = int(step * rate)
        for i in range(0, len(pcm) - k + 1, k):
            rms = np.sqrt((pcm[i:i + k] ** 2).mean(0)) + 1e-6
            out.append((offset + i / rate, *(20 * np.log10(rms)).tolist()))
        offset += b - a
    return out


def speaking_from_channels(levels: list[tuple[float, float, float]], order: str = "lr",
                           step: float = 0.25, db: float = CHANNEL_DB) -> list[tuple[float, float, str]]:
    """左右の音の大きさから (始, 終, left|right)。order "lr" は左のマイク＝左の人、"rl" は逆。"""
    out = []
    for t, l_db, r_db in levels:
        if abs(l_db - r_db) < db:
            continue
        louder = "left" if l_db > r_db else "right"
        if order == "rl":
            louder = "right" if louder == "left" else "left"
        out.append((t, t + step, louder))
    return out


def who_speaks(t: float, speaking: list[tuple[float, float, str]]) -> str | None:
    for a, b, side in speaking:
        if a <= t < b:
            return side
    return None


def targets(rows: list[dict], speaking: list[tuple[float, float, str]] | None = None) -> list[tuple[float | None, str | None]]:
    """コマごとに追う顔の中心 x（1280 の座標）と、その人の側。顔が無ければ (None, 直前の側)。"""
    out: list[tuple[float | None, str | None]] = []
    prev_x, prev_side = None, None
    for r in rows:
        faces = [f for f in r["faces"] if f["score"] >= v.MIN_SCORE]
        want = who_speaks(r["t"], speaking or [])
        pick = None
        if faces:
            mine = [f for f in faces if side_of(f["box"]) == want] if want else []
            if mine:
                pick = max(mine, key=lambda f: f["box"][3] - f["box"][1])
            elif len(faces) == 1:
                pick = faces[0]
            elif prev_x is not None:   # 二人いて誰が話しているか分からない: 追っていた人を続ける
                pick = min(faces, key=lambda f: abs((f["box"][0] + f["box"][2]) / 2 - prev_x))
            else:
                pick = max(faces, key=lambda f: f["box"][3] - f["box"][1])
        if pick is None:
            out.append((None, prev_side))
            continue
        prev_x = (pick["box"][0] + pick["box"][2]) / 2
        prev_side = side_of(pick["box"])
        out.append((prev_x, prev_side))
    return out


# ---- なめらかにする ----

def _ema(xs: np.ndarray, alpha: float) -> np.ndarray:
    out = xs.copy()
    for i in range(1, len(xs)):
        out[i] = out[i - 1] + alpha * (xs[i] - out[i - 1])
    return out


def smooth(times: list[float], picks: list[tuple[float | None, str | None]], cw: int,
           default: float, fps: float = TRACK_FPS) -> list[tuple[float, bool]]:
    """(中心 x, ここで切り替えか)。顔の無いコマは直前の位置、最初から無ければ default（中央）。

    追う人（側）が替わる所で区切り、区切りの中だけをなめらかにする（切り替えはパンしない）。
    """
    if not picks:
        return []
    xs: list[float] = []
    sides: list[str | None] = []
    last = next((x for x, _ in picks if x is not None), default)  # 最初の顔より前は、その顔の位置
    first_known = any(x is not None for x, _ in picks)
    if not first_known:
        last = default
    for x, side in picks:
        if x is not None:
            last = x
        xs.append(last)
        sides.append(side)
    out: list[tuple[float, bool]] = []
    start = 0
    seg_side = sides[0]
    alpha = 1 - np.exp(-1 / (fps * SMOOTH_S))
    dead, vmax = DEAD_ZONE * cw, MAX_SPEED * cw / fps
    for i in range(1, len(xs) + 1):
        if i < len(xs) and (seg_side is None or sides[i] is None or sides[i] == seg_side):
            seg_side = seg_side or sides[i]
            continue
        seg = np.array(xs[start:i], float)
        held = seg.copy()                     # 遊び: 小さな動きは前の位置のまま
        for j in range(1, len(held)):
            held[j] = held[j - 1] if abs(seg[j] - held[j - 1]) < dead else seg[j]
        sm = (_ema(held, alpha) + _ema(held[::-1], alpha)[::-1]) / 2   # 前からと後ろからの平均（遅れない）
        for j in range(1, len(sm)):           # 速さの上限
            sm[j] = sm[j - 1] + float(np.clip(sm[j] - sm[j - 1], -vmax, vmax))
        out += [(float(x), j == 0 and start > 0) for j, x in enumerate(sm)]
        start = i
        seg_side = sides[i] if i < len(xs) else None
    return out


def windows(times: list[float], centers: list[tuple[float, bool]], area: tuple[int, int, int, int],
            cw: int, scale: float = 1.0) -> list[tuple[float, float, bool]]:
    """(時刻, 窓の左端 x（元の動画の画素）, 切り替えか)。centers は 1280 の座標、scale で元の画素に直す。"""
    return [(t, clamp_left(c * scale, cw, area), cut) for t, (c, cut) in zip(times, centers, strict=True)]


def simplify(points: list[tuple[float, float]], tol: float = SIMPLIFY_PX) -> list[tuple[float, float]]:
    """折れ線の点を間引く（Ramer-Douglas-Peucker）。tol 画素より小さいずれは無視する。"""
    if len(points) <= 2:
        return list(points)
    (t0, x0), (t1, x1) = points[0], points[-1]
    worst, k = -1.0, 0
    for i in range(1, len(points) - 1):
        t, x = points[i]
        lin = x0 + (x1 - x0) * (t - t0) / (t1 - t0) if t1 > t0 else x0
        if abs(x - lin) > worst:
            worst, k = abs(x - lin), i
    if worst <= tol:
        return [points[0], points[-1]]
    return simplify(points[:k + 1], tol)[:-1] + simplify(points[k:], tol)


def keyframes(wins: list[tuple[float, float, bool]], tol: float = SIMPLIFY_PX) -> list[tuple[float, float]]:
    """切り替えの所では折れ線を分け、直前の点を CUT_EPS 秒前に置いて飛ぶようにする。"""
    if not wins:
        return []
    out: list[tuple[float, float]] = []
    seg: list[tuple[float, float]] = []
    for t, x, cut in wins:
        if cut and seg:
            out += simplify(seg, tol)
            out.append((round(t - CUT_EPS, 4), out[-1][1]))
            seg = []
        seg.append((t, x))
    out += simplify(seg, tol)
    return [(round(t, 4), round(x, 1)) for t, x in out]


def crop_x_expr(keys: list[tuple[float, float]]) -> str:
    """時刻 t の折れ線を ffmpeg の式にする（区間ごとの和。入れ子にしないので長くても読める）。"""
    if not keys:
        return "0"
    if len(keys) == 1:
        return f"{keys[0][1]:.1f}"
    terms = [f"lt(t,{keys[0][0]:.4f})*{keys[0][1]:.1f}"]
    for (ta, xa), (tb, xb) in pairwise(keys):
        if tb <= ta:
            continue
        terms.append(f"gte(t,{ta:.4f})*lt(t,{tb:.4f})*({xa:.1f}+{xb - xa:.1f}*(t-{ta:.4f})/{tb - ta:.4f})")
    terms.append(f"gte(t,{keys[-1][0]:.4f})*{keys[-1][1]:.1f}")
    return "+".join(terms)


def x_at(keys: list[tuple[float, float]], t: float) -> float:
    """crop_x_expr と同じ値を Python で出す（確かめ用）。"""
    if t < keys[0][0]:
        return keys[0][1]
    for (ta, xa), (tb, xb) in pairwise(keys):
        if ta <= t < tb:
            return xa + (xb - xa) * (t - ta) / (tb - ta)
    return keys[-1][1]


# ---- 計画と書き出し ----

def default_area(src: tuple[int, int]) -> tuple[int, int, int, int]:
    return 0, 0, src[0], src[1]


def plan(video: Path, pieces: list[tuple[float, float]], area: tuple[int, int, int, int] | None = None,
         speaking: list[tuple[float, float, str]] | None = None, fps: float = TRACK_FPS, eye=None,
         rows: list[dict] | None = None, src: tuple[int, int] | None = None) -> dict:
    """縦切りの計画: 窓の大きさと、時刻ごとの窓の左端（折れ線）。rows を渡せば動画を読まない。"""
    if src is None:
        vw, vh, _ = v.probe(video)
        src = (vw, vh)
    area = area or default_area(src)
    cw, ch = window_size(area)
    backend = "given"
    if rows is None:
        if eye is None:
            eye, _, backend = fr.tools(expr=False)
        rows = track(video, pieces, fps, eye)
    times = [r["t"] for r in rows]
    picks = targets(rows, speaking)
    scale = src[0] / v.W
    centers = smooth(times, picks, round(cw / scale), (area[0] + area[2]) / 2 / scale, fps)
    keys = keyframes(windows(times, centers, area, cw, scale))
    found = sum(1 for x, _ in picks if x is not None) / max(1, len(picks))
    return {"src": list(src), "area": list(area), "crop_w": cw, "crop_h": ch, "y": area[1], "keys": keys,
            "found": round(found, 3), "backend": backend}


def crop_filter(p: dict) -> str:
    """plan を ffmpeg のフィルタにする（窓で切って 1080x1920 にする）。"""
    return (f"crop={p['crop_w']}:{p['crop_h']}:x='{crop_x_expr(p['keys'])}':y={p['y']},"
            f"scale={OUT_W}:{OUT_H}:flags=lanczos,setsar=1")


def render(video: Path, start: float, seconds: float, out: Path, channels: str | None = None,
           area: tuple[int, int, int, int] | None = None) -> dict:
    """確かめ用: 区間を縦に切って書き出す（字幕もキャッチも無し）。"""
    pieces = [(start, start + seconds)]
    speaking = speaking_from_channels(channel_levels(video, pieces), channels) if channels else None
    p = plan(video, pieces, area, speaking)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", str(video),
                    "-vf", crop_filter(p), "-c:v", "libx264", "-crf", "20", "-preset", "medium",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)],
                   check=True)
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="話している人の顔を追って、区間を縦（9:16）に切る")
    ap.add_argument("video")
    ap.add_argument("--start", type=float, required=True)
    ap.add_argument("--seconds", type=float, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--channels", choices=("lr", "rl"),
                    help="左右のマイクで話している人を見分ける（lr: 左のマイク＝左の人）")
    ap.add_argument("--plan", help="計画（窓の折れ線）を書き出す先（JSON）")
    a = ap.parse_args(argv)
    p = render(Path(a.video), a.start, a.seconds, Path(a.out), a.channels)
    if a.plan:
        Path(a.plan).write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{a.out}: 窓 {p['crop_w']}x{p['crop_h']}・顔が取れたコマ {p['found']:.0%}・"
          f"折れ線の点 {len(p['keys'])}・道具 {p['backend']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
