"""サムネに使える「いい表情」のコマを、左右の話者ごとに候補として出す（段取り5・AI の API は呼ばない・0円）。

決定0016（北原さん承認）の設計: 表情のモデル（OpenCV Zoo・Apache 2.0）で笑顔を測り、「笑顔の山」ごとに選ぶ。
選び方そのものは `vision.smile_candidates`（ブレ・目つぶり・手で隠れた顔・場面の切れ目を落とし、
山ごとに2コマまで・1分に3コマまで）。ここはその前後をつなぐ:

1. 動画を一定間隔で見る（`vision.scan`）。顔と表情の道具は `face_runtime.tools()` が選ぶ
   （cv2 → onnxruntime → なし）。どちらも無い・モデルが無いときは、左右半分ずつの明るさと
   鮮明さだけで選ぶ簡易版（`plain_scan` / `plain_candidates`）に落ちる
2. 左右それぞれ 12 コマまで候補を選ぶ。顔の大きさ・画面の端も点に入れる（`edge_size_factor`）
3. 候補のコマを jpg に書き出し、美麗さんの選ぶ画面（`choice_pack`）の問い（kind "image"）にする。
   **選ぶのは美麗さん。** ここは候補を出すまで

使い方（リポジトリ直下で）::

    python -m backend.program_package.face_pick 完成版.mp4 --out DIR [--map map.json] [-n 12] \\
        [--left 左の方 --right 右の方] [--spec-into choices_spec.json]

`DIR/thumb_choices.json` は `choice_pack make` がそのまま読める問いの控え（`--spec-into` を付けると、
既にある問いの控えの thumb_left・thumb_right を差し替えて書き込む）。`DIR/thumb_options.json` は
`thumbnail.py --options` が読める形（記号 → 時刻）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from backend.program_package import face_runtime as fr
from backend.program_package import vision as v

PLAIN_APART = 20.0     # 簡易版は 20 秒より近いコマを1つにする
BRIGHT_BEST = 130.0    # 簡易版で「ちょうどよい明るさ」とみなす値（0〜255）
EDGE_MARGIN = 0.04     # 顔の矩形が画面の端からこの割合より内側に無いと減点
SIDES = ("left", "right")
SIDE_NAMES = {"left": "左", "right": "右"}


# ---- 簡易版（顔も表情も測れないとき） ----

def plain_stats(bgr: np.ndarray) -> dict[str, list[float]]:
    """左半分・右半分それぞれの [明るさ, 鮮明さ]。"""
    g = fr.gray(bgr)
    _, w = g.shape
    out = {}
    for side, part in (("left", g[:, : w // 2]), ("right", g[:, w // 2:])):
        out[side] = [round(float(part.mean()), 1), round(fr.laplacian_var(part), 1)]
    return out


def plain_scan(video: Path, fps: float = 1.0, start: float = 0.0, seconds: float | None = None) -> dict:
    """顔を測らない地図（vision の地図と同じ形・faces は空・plain に左右の明るさと鮮明さ）。"""
    vw, vh, dur = v.probe(video)
    rows, prev = [], None
    for t, bgr in v.frames(video, fps, width=640, start=start, seconds=seconds):
        small = v.small_gray(bgr)
        rows.append({"t": round(t, 3), "faces": [], "motion": v.motion_of(prev, small), "plain": plain_stats(bgr)})
        prev = small
    return {"version": v.MAP_VERSION, "video": Path(video).name, "source_size": [vw, vh], "size": [v.W, v.H],
            "fps": fps, "duration": round(dur, 3), "frames": rows, "backend": "none"}


def plain_candidates(m: dict, side: str, n: int = 12, apart: float = PLAIN_APART) -> list[dict]:
    """明るさと鮮明さだけで選ぶ。場面の切れ目は落とし、apart 秒より近いものは1つにする。"""
    rows = [r for r in m["frames"] if "plain" in r and r["motion"] < v.CUT_MOTION]
    if not rows:
        return []
    bright = np.array([r["plain"][side][0] for r in rows])
    sharp = np.array([r["plain"][side][1] for r in rows])
    light = np.clip(1 - np.abs(bright - BRIGHT_BEST) / BRIGHT_BEST, 0, 1)
    score = 0.6 * v._rank(sharp) + 0.4 * light
    picked: list[dict] = []
    for i in np.argsort(-score, kind="stable"):
        t = float(rows[i]["t"])
        if all(abs(t - p["t"]) >= apart for p in picked):
            picked.append({"t": t, "score": round(float(score[i]), 4), "plain": True})
            if len(picked) == n:
                break
    return picked


# ---- 顔の大きさと画面の端 ----

def edge_size_factor(box: list[int], size: tuple[int, int] = (v.W, v.H)) -> float:
    """顔が小さい・画面の端で切れかけているほど小さくなる掛け目（0.5〜1）。"""
    x0, y0, x1, y1 = box
    w, h = size
    big = min(1.0, (y1 - y0) / (0.18 * h))                     # 顔の高さが画面の 18% あれば満点
    m = EDGE_MARGIN
    inside = min(x0 / w, y0 / h, 1 - x1 / w, 1 - y1 / h)        # 一番近い端までの割合
    edge = 1.0 if inside >= m else max(0.0, inside / m)
    return round(0.5 + 0.25 * big + 0.25 * edge, 4)


def _without_expr(m: dict) -> dict:
    return {**m, "frames": [{**r, "faces": [{k: x for k, x in f.items() if k != "expr"} for f in r["faces"]]}
                            for r in m["frames"]]}


def candidates(m: dict, side: str, n: int = 12) -> list[dict]:
    """地図に合わせて選ぶ: 表情あり → 笑顔の山、顔だけ → 顔の形、顔なし → 簡易版。

    笑顔の山が n に足りない人（あまり笑わない回）は、残りを顔の形で選んだコマで埋める（smile: False）。
    美麗さんの選ぶ画面に、いつも選べるだけの数を出すため。
    """
    if not any(r["faces"] for r in m["frames"]):
        return plain_candidates(m, side, n)
    got = v.thumb_candidates(m, side, n=n * 2)   # 端と大きさで並べ直すので多めに取る
    for c in got:
        c["score"] = round(c["score"] * edge_size_factor(c["box"]), 4)
    got = sorted(got, key=lambda c: (-c["score"], c["t"]))[:n]
    if method(m) == "smile" and len(got) < n:
        extra = v.thumb_candidates(_without_expr(m), side, n=n * 2)
        for c in sorted(extra, key=lambda c: (-c["score"] * edge_size_factor(c["box"]), c["t"])):
            if len(got) >= n:
                break
            if all(abs(c["t"] - g["t"]) >= PLAIN_APART for g in got):
                got.append({**c, "score": round(c["score"] * edge_size_factor(c["box"]), 4), "smile": False})
    return got


def method(m: dict) -> str:
    if any("expr" in f for r in m["frames"] for f in r["faces"]):
        return "smile"
    return "face" if any(r["faces"] for r in m["frames"]) else "plain"


# ---- 書き出しと、選ぶ画面の問い ----

def clock(t: float) -> str:
    mm, ss = divmod(round(t), 60)
    return f"{mm}分{ss:02d}秒"


def crop_for(c: dict, side: str, src: tuple[int, int]) -> tuple[int, int, int, int]:
    """書き出す範囲（元の動画の画素で 左・上・幅・高さ）。顔があれば顔を中心に、無ければその側の半分。"""
    vw, vh = src
    k = vw / v.W
    if "box" in c:
        x0, y0, x1, y1 = (round(t * k) for t in c["box"])
        fh = y1 - y0
        h = min(vh, max(fh * 4, vh // 2))                        # 顔の4倍の高さ（胸まで入る）
        w = min(vw, round(h * 4 / 5))                            # 縦長すぎない 4:5
        cx, cy = (x0 + x1) // 2, y0 + fh                         # 顔より少し下（あご）を中心に
        x = min(max(0, cx - w // 2), vw - w)
        y = min(max(0, cy - h // 2), vh - h)
        return x - x % 2, y - y % 2, w - w % 2, h - h % 2
    half = vw // 2
    return (0 if side == "left" else half), 0, half - half % 2, vh - vh % 2


def export(video: Path, picks: dict[str, list[dict]], out: Path, run=subprocess.run) -> dict[str, list[Path]]:
    """候補のコマを jpg にする（DIR/thumb_<left|right>_<番号>.jpg）。"""
    vw, vh, _ = v.probe(video)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, list[Path]] = {}
    for side in SIDES:
        paths[side] = []
        for i, c in enumerate(picks.get(side, []), start=1):
            x, y, w, h = crop_for(c, side, (vw, vh))
            dst = out / f"thumb_{side}_{i:02d}.jpg"
            run(["ffmpeg", "-v", "error", "-y", "-ss", f"{c['t']:.3f}", "-i", str(video), "-frames:v", "1",
                 "-vf", f"crop={w}:{h}:{x}:{y}", "-q:v", "2", str(dst)], check=True)
            paths[side].append(dst)
    return paths


def questions(picks: dict[str, list[dict]], paths: dict[str, list[Path]], names: dict[str, str] | None = None,
              how: str = "smile") -> list[dict]:
    """choice_pack の問い（左右それぞれ1つ・kind "image"）。候補が2つ未満の側は出さない。"""
    names = names or {}
    hint = {"smile": "笑顔のよいコマを機械が選びました。サムネに使いたいものを選んでください",
            "face": "顔がよく映るコマを機械が選びました（表情は測っていません）",
            "plain": "明るさとくっきりさだけで機械が選びました（顔は測っていません）"}[how]
    out = []
    for side in SIDES:
        cs, ps = picks.get(side, []), paths.get(side, [])
        if len(cs) < 2:
            continue
        who = names.get(side) or f"{SIDE_NAMES[side]}の方"
        out.append({"id": f"thumb_{side}", "kind": "image", "title": f"サムネに使う{who}の表情はどれにしますか",
                    "hint": hint,
                    "options": [{"key": f"{side[0]}{i}", "label": f"{i}（{clock(c['t'])}）", "path": str(p),
                                 "note": f"{c['t']:.1f}秒", "t": c["t"]}
                                for i, (c, p) in enumerate(zip(cs, ps, strict=True), start=1)]})
    return out


def merge_into(spec: dict, qs: list[dict]) -> dict:
    """問いの控えに、サムネの問いを足す（同じ id があれば差し替え、他の問いはそのまま）。"""
    new = dict(spec)
    ids = {q["id"] for q in qs}
    new["questions"] = [q for q in spec.get("questions", []) if q.get("id") not in ids] + qs
    return new


def run(video: Path, out: Path, m: dict | None = None, n: int = 12, names: dict[str, str] | None = None,
        fps: float = 2.0) -> dict:
    """地図を作り（無ければ）、左右の候補を選び、コマを書き出して問いの控えを返す。"""
    if m is None:
        eye, ex, backend = fr.tools(expr=True)
        if eye is None:
            m = plain_scan(video, fps=min(fps, 1.0))
        else:
            m = v.scan(video, fps, progress=True, expr=ex is not None, eye=eye, ex=ex)
            m["backend"] = backend
    picks = {side: candidates(m, side, n) for side in SIDES}
    how = method(m)
    paths = export(video, picks, out)
    spec = {"title": "サムネの表情", "intro": "左右の方それぞれ、サムネに使いたい表情を1つ選んでください",
            "questions": questions(picks, paths, names, how)}
    return {"map": m, "picks": picks, "method": how, "spec": spec,
            "options": v.thumb_spec(picks["left"], picks["right"])}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="サムネに使える表情のコマを左右ごとに候補として出す（選ぶのは人）")
    p.add_argument("video")
    p.add_argument("--out", required=True)
    p.add_argument("--map", help="vision scan --expr で作った地図（あれば測り直さない）")
    p.add_argument("-n", type=int, default=12)
    p.add_argument("--fps", type=float, default=2.0)
    p.add_argument("--left", help="左の方の呼び名（選ぶ画面の問いに出す）")
    p.add_argument("--right", help="右の方の呼び名")
    p.add_argument("--spec-into", help="この問いの控え（choice_pack の spec）に thumb_left・thumb_right を書き込む")
    a = p.parse_args(argv)
    out = Path(a.out)
    try:
        m = v.load(a.map) if a.map else None
        r = run(Path(a.video), out, m, a.n, {"left": a.left, "right": a.right}, a.fps)
    except v.VisionError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    if m is None:
        (out / "map.json").write_text(json.dumps(r["map"], ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "thumb_choices.json").write_text(json.dumps(r["spec"], ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "thumb_options.json").write_text(json.dumps(r["options"], ensure_ascii=False, indent=2), encoding="utf-8")
    if a.spec_into:
        sp = Path(a.spec_into)
        base = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {"questions": []}
        sp.write_text(json.dumps(merge_into(base, r["spec"]["questions"]), ensure_ascii=False, indent=1),
                      encoding="utf-8")
        print(f"問いの控えに書き込みました: {sp}")
    how = {"smile": "笑顔の山", "face": "顔の形（表情なし）", "plain": "簡易版（明るさと鮮明さ）"}[r["method"]]
    print(f"選び方: {how}・道具: {r['map'].get('backend', '-')}")
    for side in SIDES:
        print(f"{SIDE_NAMES[side]}: " + " ".join(f"{c['t']:.1f}({c['score']:.2f})" for c in r["picks"][side]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
