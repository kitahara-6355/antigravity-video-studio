"""場面によって黒い縁の幅が違う素材を、ほかの場面と同じ見え方にそろえる指定を作る（AI なし・0円）。

第2回のオープニング（19 秒）は、上下にも黒い縁のある小さい絵で録れていた。人が切る所と置く所を測って固定に書いた
（2026-12-17）。ここでは素材の絵の所を測り、縁の広い場面を見つけて、同じ指定（``edit_lock.picture_filter``）を作る。

- いちばん長く出る絵の所を「ふだんの枠」とする
- それより縦が 8% 以上小さい絵が 3 秒以上続く場面を、縦横の比を変えずに、まん中で切ってふだんの枠に置く
- 次の場面へ溶けて替わるときは、溶け始めと溶ける秒を1コマずつ測る
- 揮毫の手元のように、ふだんより大きく映る場面は触らない
"""
from __future__ import annotations

from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import numpy as np

SMALL = 0.92         # ふだんの枠の縦の、この割合より小さければ「縁が広い」
MIN_SEC = 3.0
SCAN_FPS = 2.0
EDGE_FPS = 30.0
EDGE_SEC = 2.5       # 場面の替わり目を、前後この秒だけ1コマずつ見る
SAME = 6             # 絵の端がこの画素まで動いても同じ枠と見る
GROW = 1.6           # これより大きく引き伸ばすと粗くなるので、直さずに知らせる


def _boxes(video: Path, start: float, seconds: float, fps: float) -> list[tuple[float, list[int] | None]]:
    from backend.program_package import vision
    return [(t, vision.picture_box(f)) for t, f in vision.frames(video, fps, start=start, seconds=seconds)]


def _usual(boxes: list[list[int]]) -> list[int]:
    """いちばん長く出る絵の所（端を 8 画素ずつにまとめて数える）。"""
    keys: dict[tuple[int, ...], list[list[int]]] = {}
    for b in boxes:
        keys.setdefault(tuple(round(v / 8) for v in b), []).append(b)
    most = max(keys.values(), key=len)
    return [int(v) for v in np.median(np.array(most), axis=0)]


def _near(a: list[int] | None, b: list[int]) -> bool:
    return a is not None and all(abs(x - y) <= SAME for x, y in zip(a, b, strict=True))


def crop_for(box: list[int], usual: list[int]) -> list[int]:
    """box の中で、usual と縦横の比が同じ、いちばん大きい所（まん中）。端の暗い画素を避けて 2 画素内側。"""
    x0, y0, x1, y1 = box[0] + 2, box[1] + 2, box[2] - 2, box[3] - 2
    ratio = (usual[2] - usual[0]) / (usual[3] - usual[1])
    w, h = x1 - x0, y1 - y0
    if w / h > ratio:
        w = round(h * ratio)
    else:
        h = round(w / ratio)
    w, h = w // 2 * 2, h // 2 * 2
    left, top = x0 + (x1 - x0 - w) // 2, y0 + (y1 - y0 - h) // 2
    return [left, top, left + w, top + h]


def find(material: Path, ranges: list, *, boxes: Callable = _boxes) -> tuple[list[dict], list[str]]:
    """``(固定に書く picture, 直せなかった所)``。時刻は本編の秒。"""
    rows: list[tuple[float, float, list[int]]] = []   # 本編の秒・素材の秒・絵の所
    at = 0.0
    for a, b in ranges:
        rows += [(at + t - a, t, box) for t, box in boxes(material, a, b - a, SCAN_FPS) if box]
        at += b - a
    if not rows:
        return [], []
    usual = _usual([r[2] for r in rows])
    tall = usual[3] - usual[1]
    small = [r[2][3] - r[2][1] < SMALL * tall and r[2][2] - r[2][0] <= usual[2] - usual[0] + 80 for r in rows]
    edges = [0, *[i for i, (x, y) in enumerate(pairwise(small), start=1) if x != y], len(rows)]
    out, left = [], []
    for i, j in pairwise(edges):
        if not small[i] or (rows[j - 1][0] - rows[i][0]) < MIN_SEC:
            continue
        run = np.array([r[2] for r in rows[i:j]], dtype=float)
        # 字幕や手元の暗さで縁の読みが揺れるので、辺ごとに多数の側を取る
        box = [int(np.median(run[:, 0])), int(np.median(run[:, 1])), int(np.median(run[:, 2])), int(np.max(run[:, 3]))]
        crop = crop_for(box, usual)
        start, _ = _border(material, ranges, rows, i, usual, boxes, first=True)
        end, fade = _border(material, ranges, rows, j, usual, boxes, first=False)
        if tall / (crop[3] - crop[1]) > GROW:
            left.append(f"{start:.1f}〜{end:.1f} 秒: 黒い縁が広い（引き伸ばすと粗くなるので、そのまま）")
            continue
        out.append({"from": round(start, 3), "to": round(end, 3), **({"fade": round(fade, 3)} if fade else {}),
                    "crop": crop, "place": usual})
    return out, left


def _border(material: Path, ranges: list, rows: list, k: int, usual: list[int], boxes: Callable,
            *, first: bool) -> tuple[float, float]:
    """rows の k 番目の手前にある場面の替わり目（本編の秒）と、溶ける秒。素材の端やカットの所なら、その秒。"""
    total = sum(b - a for a, b in ranges)
    if k == 0:
        return 0.0, 0.0
    if k >= len(rows):
        return total, 0.0
    (b0, r0, _), (b1, r1, _) = rows[k - 1], rows[k]
    if abs((b1 - b0) - (r1 - r0)) > 0.02:   # 間にカットがある: 替わり目はカットの所
        at = 0.0
        for a, b in ranges:
            if at + b - a >= b0 - 1e-6 and a <= r0 <= b:
                return at + b - a, 0.0
            at += b - a
    fine = boxes(material, max(0.0, r0 - 0.5), EDGE_SEC, EDGE_FPS)
    shift = b0 - r0
    if first:   # ふだんの枠 → 縁の広い場面。広くなり切った所から直す
        return next((t for t, x in fine if t >= r0 and not _near(x, usual) and x and x[3] - x[1] < SMALL * (usual[3] - usual[1])),
                    r1) + shift, 0.0
    leave = next((t for t, x in fine if x and x[3] - x[1] >= SMALL * (usual[3] - usual[1])), r1)
    settle = next((t for t, x in fine if t >= leave and _near(x, usual)), leave)
    fade = settle - leave
    if fade <= 1.5 / EDGE_FPS:
        return leave + shift, 0.0
    # 溶け始めと溶け終わりの薄い所は縁に見えないので広げる（第2回で人が測った 18.93 秒・1.03 秒とほぼ同じになる）
    return leave - 4 / EDGE_FPS + shift, fade + 9 / EDGE_FPS
