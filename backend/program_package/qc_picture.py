"""画の点検: 顔の明るさ・大きさ・位置・ピント・色と、激しい点滅（AI の API なし・0円）。

2026-12-23 北原さん「失敗100選はとても面白い。これをチェック項目にするのは良いかもしれないね」。
Duet が調べた「対談番組で素人っぽく見える編集の失敗100件」のうち、画の中の物。飾りと顔の重なり・黒い縁は
``vision.check`` が、黒い画面・静止・片側だけの音は ``qc_rules.picture`` が見る。

線は、公開済みの第1回（本編 42 分・2 秒ごと）の実測に余裕を足して決めた。全編で約 30 秒。
"""
from __future__ import annotations

import multiprocessing
import os
from pathlib import Path

import numpy as np

EVERY = 2.0           # 何秒ごとに見るか
WIDTH = 960
WINDOW = 30.0         # この秒ごとの真ん中の値で判断する（1コマの見まちがいで騒がない）
ENOUGH = 5            # 窓の中に顔がこの数だけ無ければ判断しない
# それぞれの線と、第1回の実測（30 秒の窓の最小〜最大）
FACE_DARK = 0.8       # 顔の明るさ ÷ 背景の明るさ。0.88〜1.40
FACE_BURN = 0.01      # 顔の白く飛んだ所の割合。0
EYE_LEVEL = (0.22, 0.45)   # 目の高さ（画面の上から）。0.27〜0.38
FACE_SIZE = (0.11, 0.30)   # 顔の高さ ÷ 画面の高さ。0.15〜0.23
FACE_BLUR = 12.0      # 顔を 96x96 にそろえた細かさ。20〜96
SKIN_SHIFT = 12.0     # 同じ人の肌の色の、全体の真ん中からの差（ΔE）。最大 8.8
HALF_LIGHT = (0.55, 1.5)   # 顔の左半分 ÷ 右半分の明るさ。0.70〜1.19
LOOK_AWAY = 0.05      # 鼻が外側（相手と逆）へ寄る量 ÷ 顔の幅。第1回は2人とも相手の側を向いている（最大 0.002）
NO_FACE = 15.0        # 誰の顔も映らない秒数。第1回は 0 秒
FLASH_FPS = 15.0
FLASH_STEP = 25.0     # 1コマでこれ以上明るさ（0〜255）が跳ねたら1回と数える（WCAG の 10%）
FLASHES = 3           # 1秒にこの回数を超える点滅は、見る人の体に障る（WCAG）


def _look(job: tuple[Path, float, float]) -> list[dict]:
    import cv2

    from backend.program_package import vision
    path, start, seconds = job
    cv2.setNumThreads(1)
    eye, rows = vision.Eye(), []
    for t, bgr in vision.frames(path, 1 / EVERY, width=WIDTH, start=start, seconds=seconds):
        gray, lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        k, faces = bgr.shape[1] / vision.W, eye.faces(bgr)
        boxes = [[max(0, int(v * k)) for v in f["box"]] for f in faces]
        rest = np.ones(gray.shape, bool)
        for x0, y0, x1, y1 in boxes:
            rest[y0:y1, x0:x1] = False
        behind = max(1.0, float(gray[rest].mean()))
        row: dict = {"t": t, "faces": []}
        for f, (x0, y0, x1, y1) in zip(faces, boxes, strict=True):
            face = gray[y0:y1, x0:x1]
            if face.size < 100:
                continue
            same = cv2.resize(face, (96, 96), interpolation=cv2.INTER_AREA)
            light, a, b = lab[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0)
            half, marks, width = face.shape[1] // 2, f["marks"], f["box"][2] - f["box"][0]
            row["faces"].append({
                "half": float(face[:, :half].mean()) / max(1.0, float(face[:, half:].mean())),
                "turn": (marks[4] - (marks[0] + marks[2]) / 2) / width,   # 正なら画面の右を向く
                "right": (f["box"][0] + f["box"][2]) / 2 > vision.W / 2,
                "dark": float(face.mean()) / behind, "burn": float((face >= 250).mean()),
                "eye": (f["marks"][1] + f["marks"][3]) / 2 / vision.H, "size": (f["box"][3] - f["box"][1]) / vision.H,
                "sharp": float(cv2.Laplacian(same, cv2.CV_64F).var()),
                "skin": [float(light) * 100 / 255, float(a), float(b)]})
        rows.append(row)
    return rows


def look(clip: Path, workers: int | None = None) -> list[dict]:
    """2 秒ごとのコマの、顔の測定。長い動画は分けて同時に見る。"""
    from backend.program_package import vision
    seconds = vision.probe(clip)[2]
    n = min(workers or os.cpu_count() or 1, max(1, int(seconds // 120)))
    if n == 1:
        return _look((clip, 0.0, seconds))
    part = np.ceil(seconds / n / EVERY) * EVERY
    with multiprocessing.get_context("spawn").Pool(n) as pool:
        return [r for rows in pool.map(_look, [(clip, i * part, part) for i in range(n)]) for r in rows]


def _windows(rows: list[dict], right: bool) -> list[tuple[float, dict[str, np.ndarray]]]:
    """同じ側の人の、30 秒の窓ごとの真ん中の値。"""
    seen = [(r["t"], f) for r in rows for f in r["faces"] if f["right"] == right]
    out = []
    for a in np.arange(0, (rows[-1]["t"] if rows else 0) + EVERY, WINDOW / 2):
        inside = [f for t, f in seen if a <= t < a + WINDOW]
        if len(inside) >= ENOUGH:
            out.append((float(a), {k: np.median([f[k] for f in inside], axis=0)
                                   for k in ("dark", "burn", "eye", "size", "sharp", "skin", "half", "turn")}))
    return out


def _runs(times: list[float], step: float) -> list[tuple[float, float]]:
    """続いている時刻をまとめる。"""
    out: list[list[float]] = []
    for t in times:
        if out and t - out[-1][1] <= step + 1e-6:
            out[-1][1] = t
        else:
            out.append([t, t])
    return [(a, b) for a, b in out]


def judge(rows: list[dict]) -> list[str]:
    """測った値から警告を作る。続いている間は1件にまとめる。"""
    from backend.program_package.qc_rules import _at
    out = []
    for right in (False, True):
        who, windows = "右の人" if right else "左の人", _windows(rows, right)
        if not windows:
            continue
        usual = np.median([w["skin"] for _, w in windows], axis=0)
        rules = {
            "顔が背景より暗い（逆光）": lambda w: w["dark"] < FACE_DARK,
            "顔が白く飛んでいる": lambda w: w["burn"] > FACE_BURN,
            "頭の上が詰まっている": lambda w: w["eye"] < EYE_LEVEL[0],
            "頭の上が空きすぎている": lambda w: w["eye"] > EYE_LEVEL[1],
            "顔が小さすぎる": lambda w: w["size"] < FACE_SIZE[0],
            "顔に寄りすぎている": lambda w: w["size"] > FACE_SIZE[1],
            "顔のピントが甘い": lambda w: w["sharp"] < FACE_BLUR,
            "顔の片側だけ暗い": lambda w: not HALF_LIGHT[0] <= w["half"] <= HALF_LIGHT[1],
            "相手と逆の外側を向いている": lambda w, right=right: (w["turn"] if right else -w["turn"]) > LOOK_AWAY,
            "肌の色や明るさがほかの場面と違う": lambda w, usual=usual: np.linalg.norm(w["skin"] - usual) > SKIN_SHIFT,
        }
        for why, bad in rules.items():
            out += [f"{_at(a)}〜{_at(b + WINDOW)} {who}: {why}"
                    for a, b in _runs([t for t, w in windows if bad(w)], WINDOW / 2)]
    empty = _runs([r["t"] for r in rows if not r["faces"]], EVERY)
    return out + [f"{_at(a)} から {b - a + EVERY:.0f} 秒、誰の顔も映らない" for a, b in empty if b - a + EVERY > NO_FACE]


def flashes(clip: Path) -> list[str]:
    """1秒に3回を超える激しい点滅。画面全体の明るさの上がり下がりで数える。"""
    from backend.program_package import vision
    from backend.program_package.qc_rules import _at
    light = np.array([f.mean() for _, f in vision.frames(clip, FLASH_FPS, width=64)])
    jump = np.diff(light)
    up, down = (np.convolve(x, np.ones(int(FLASH_FPS)), "valid") for x in (jump > FLASH_STEP, jump < -FLASH_STEP))
    n = min(len(up), len(down))
    times = [i / FLASH_FPS for i in np.flatnonzero(np.minimum(up[:n], down[:n]) > FLASHES)]
    return [f"{_at(a)} 激しく点滅する（1秒に {FLASHES} 回を超える）" for a, _ in _runs(times, 1.0)]


JUMP = 0.6            # 継ぎ目の前後で顔が動いた量 ÷ 顔の高さ。第1回・第2回の 57 か所は、場面が替わる 2 か所を除き最大 0.45
JUMP_SIDE = 0.12      # 継ぎ目の前後のこの秒だけ見る
SCENE = 30.0          # 画の全体がこれだけ変わる継ぎ目（0〜255）は、場面の替わり目なので数えない（替わり目 66・67、ほか 14 まで）


def _around(job: tuple[Path, float]) -> tuple[float, bool] | None:
    """継ぎ目の（顔の動いた量, 場面の替わり目か）。どちらの人も前後で見つからなければ None。"""
    from backend.program_package import vision
    clip, cut = job
    eye, sides, pictures = vision.Eye(), [], []
    for start in (cut - JUMP_SIDE, cut + 0.02):
        found: dict[bool, list] = {}
        got = list(vision.frames(clip, 30.0, width=WIDTH, start=max(0.0, start), seconds=JUMP_SIDE - 0.02))
        if not got:
            return None
        for _, bgr in got:
            for f in eye.faces(bgr):
                x0, y0, x1, y1 = f["box"]
                found.setdefault((x0 + x1) / 2 > vision.W / 2, []).append(((x0 + x1) / 2, (y0 + y1) / 2, y1 - y0))
        sides.append({k: np.median(v, axis=0) for k, v in found.items()})
        pictures.append(vision.small_gray(got[-1 if len(sides) == 1 else 0][1]).astype(float))
    before, after = sides
    moved = [float(np.hypot(*(after[k] - before[k])[:2]) / ((before[k][2] + after[k][2]) / 2)) for k in before.keys() & after.keys()]
    return (max(moved), float(np.abs(pictures[0] - pictures[1]).mean()) > SCENE) if moved else None


def jumps(clip: Path, cuts: list[float]) -> list[str]:
    """同じ画角でつないで、顔が跳んで見える継ぎ目。"""
    from concurrent.futures import ThreadPoolExecutor

    from backend.program_package import vision
    from backend.program_package.qc_rules import _at
    seconds = vision.probe(clip)[2]
    cuts = [c for c in cuts if JUMP_SIDE < c < seconds - JUMP_SIDE]
    with ThreadPoolExecutor(os.cpu_count() or 2) as pool:
        rows = list(pool.map(_around, [(clip, c) for c in cuts]))
    return [f"{_at(c)} の継ぎ目で顔が跳ぶ（顔の高さの {r[0]:.1f} 倍動く。前後にずらすか、絵を差し込む）"
            for c, r in zip(cuts, rows, strict=True) if r and r[0] > JUMP and not r[1]]


def check(clip: Path) -> list[str]:
    return judge(look(clip)) + flashes(clip)
