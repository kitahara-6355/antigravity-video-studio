"""人が直した部分の差し込み（D07・2026-11-28 第1回 v72 の手順を道具にした・AI なし・0円）。

美麗さんが PowerDirector などで一部（例: 冒頭の顔の補正）を直したときは、全編を置き換えない
（第1回は 720p に落ちた）。直した部分だけをもらい、投稿用の版の映像の同じ所に重ねる。音は投稿用の版のまま。

1. どこに当たるか: 音の相互相関で秒を出し（v72 は 33.448 秒・一致度 0.97）、前後 ±2 コマの画の差で
   コマに合わせる（v72 は 33.4333 = 1003 コマ目）
2. 重ねる: overlay で直した部分だけ差し替え、音はコピー
3. 確かめる: 長さが元と同じ・差し込んだ所の外は元と同じ・差し込んだ所は直した版と同じ

回の指定（episode.json）に ``"patches": [{"file": "直した部分.mp4", "note": "冒頭の顔の補正"}]`` と書けば、
仕上げ（finish / kai run）が最後に重ねる。``at`` を書かなければ音で測り、測った秒を控えに残す。

使い方（リポジトリ直下で）::

    python -m backend.program_package.patch locate 投稿用.mp4 直した部分.mp4
    python -m backend.program_package.patch apply 投稿用.mp4 直した部分.mp4 [--at 秒] --out 新しい版.mp4
"""
from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from backend.program_package import compare

MIN_CORR = 0.8      # これより低ければ、別の所の直しか、音まで直してある。人に返す
SEARCH = 600.0      # 投稿用の版の頭から何秒までを探すか（直すのは冒頭が多い。足りなければ --search）
SNAP = 2            # 音で出した秒の前後、何コマまで画の差で確かめるか
SMALL = (64, 36)    # 画の差を見る大きさ
SAME = 6.0          # 画の差（0〜255 の平均）がこれ以下なら「同じ」
SHAPE = 0.9         # 直した版と元の版の形の相関がこれ未満なら、場所が違う
OUTSIDE = 3.0       # 差し込んだ所の外で、元と比べる点の数（前・後ろ）


class PatchError(Exception):
    pass


def fps_of(path: str | Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    num, _, den = r.stdout.strip().partition("/")
    return float(num) / float(den or 1)


def gray(path: str | Path, at: float, size: tuple[int, int] = SMALL) -> np.ndarray | None:
    """at 秒の1コマを size の大きさの灰色で。読めなければ None。"""
    w, h = size
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, at):.4f}", "-i", str(path),
                        "-frames:v", "1", "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                       capture_output=True, check=True)
    if len(r.stdout) < w * h:
        return None
    return np.frombuffer(r.stdout[: w * h], dtype=np.uint8).astype(np.float32)


def diff(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None:
        return 255.0
    return float(np.abs(a - b).mean())


def likeness(a: np.ndarray | None, b: np.ndarray | None) -> float:
    """形が同じか（明るさ・色の補正では変わらない相関 -1〜1）。直した版と元の版のコマ合わせに使う。"""
    if a is None or b is None:
        return -1.0
    a, b = a - a.mean(), b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den > 0 else 0.0


def picks(length: float) -> list[float]:
    """直した部分の中で画を比べる秒（頭と終わりのつなぎは避ける）。"""
    if length <= 1.0:
        return [length / 2]
    return [0.5, length / 2, max(0.5, length - 0.5)]


def locate(final: str | Path, clip: str | Path, search: float = SEARCH) -> dict:
    """直した部分が投稿用の版の何秒からか。{at, corr, frame, frame_diff, note}。"""
    length = compare.probe(clip)["duration"]
    total = compare.probe(final)["duration"]
    c = compare.pcm(clip)
    corr, off = compare.match(c, compare.pcm(final, 0.0, min(total, search + length)))
    if corr < MIN_CORR:
        raise PatchError(f"音で場所が決まりません（一致度 {corr:.2f}、{MIN_CORR} 未満）。"
                         "別の所の直しか、音まで直してある。直した秒を人に聞いて --at で渡す")
    fps = fps_of(final)
    base = round(off * fps)
    marks = picks(length)
    shots = [gray(clip, t) for t in marks]
    best = None  # 形が一番合うコマ。同じなら音で出したコマに近い方
    for k in sorted(range(max(0, base - SNAP), base + SNAP + 1), key=lambda k: abs(k - base)):
        v = float(np.mean([likeness(s, gray(final, k / fps + t)) for s, t in zip(shots, marks)]))
        if best is None or v > best[1] + 1e-6:
            best = (k, v)
    k, v = best
    return {"at": round(k / fps, 4), "corr": round(corr, 3), "frame": k, "frame_likeness": round(v, 3),
            "audio_at": round(off, 3), "length": round(length, 3),
            "note": f"音で {off:.3f} 秒（一致度 {corr:.2f}）、画の差で {k} コマ目に合わせた"}


def graph(patches: list[dict]) -> tuple[str, str]:
    """overlay の式。patches は {at, length} を持つ（入力 1.. が直した部分）。"""
    g, last = [], "[0:v]"
    for i, p in enumerate(patches, start=1):
        a, b = float(p["at"]), float(p["at"]) + float(p["length"])
        g.append(f"[{i}:v]setpts=PTS-STARTPTS+{a:.4f}/TB[c{i}]")
        g.append(f"{last}[c{i}]overlay=eof_action=pass:enable='between(t,{a:.4f},{b:.4f})'[v{i}]")
        last = f"[v{i}]"
    return ";".join(g), last


def _times(path: str | Path, entries: str = "") -> list[float]:
    """映像の包みの表示の秒（小さい順）。entries に "K" を渡すと、単独で始められるコマだけ。"""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    rows = [x.split(",") for x in r.stdout.split()]
    return sorted(float(x[0]) for x in rows if entries in x[1])


def _codec(path: str | Path) -> str:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_data_hash", "sha256", "-show_entries",
                        "stream=codec_name,pix_fmt,time_base,extradata_hash", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def splice(final: str | Path, patches: list[dict], out: Path) -> bool:
    """直した所の前後の区切りの間だけを作り直し、ほかはそのまま写してつなぐ。できなければ False（全編を作り直す）。

    第1回は 38 秒を重ねるのに 44 分を全部作り直し、約18分かかっていた。作り直した所の形（圧縮の設定）が元と違う、
    コマの数や秒が元と1つでも合わない、のどちらかなら使わない。"""
    keys, times = _times(final, "K"), _times(final)
    if not keys or not patches:
        return False
    end = times[-1] + 1.0
    spans: list[list[float]] = []   # 作り直す区切りの間。近い物はまとめる
    for p in patches:
        a, b = float(p["at"]), float(p["at"]) + float(p["length"])
        lo = max((k for k in keys if k <= a + 1e-3), default=keys[0])
        hi = min((k for k in keys if k >= b + 1e-3), default=end)
        if spans and lo <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], hi)
        else:
            spans.append([lo, hi])
    half = 0.5 / fps_of(final)
    with tempfile.TemporaryDirectory(dir=out.parent) as d:
        tmp = Path(d)
        cuts = sorted({t for s in spans for t in s if keys[0] < t < end})
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(final), "-map", "0:v:0", "-c", "copy"]
        if cuts:
            cmd += ["-f", "segment", "-reset_timestamps", "1", "-segment_times", ",".join(f"{t - half:.4f}" for t in cuts)]
        subprocess.run([*cmd, str(tmp / "s%03d.mp4" if cuts else tmp / "s000.mp4")], check=True, capture_output=True)
        edges = [keys[0], *cuts]
        parts = sorted(tmp.glob("s*.mp4"))
        if len(parts) != len(edges):
            return False
        for start, part in zip(edges, parts, strict=True):
            if not any(lo <= start < hi for lo, hi in spans):
                continue
            here = [{**p, "at": float(p["at"]) - start} for p in patches
                    if any(lo <= start < hi and lo <= float(p["at"]) < hi for lo, hi in spans)]
            new = tmp / f"n{part.name}"
            expr, last = graph(here)
            cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(part)]
            for p in here:
                cmd += ["-i", str(p["file"])]
            subprocess.run([*cmd, "-filter_complex", expr, "-map", last, "-an", "-c:v", "libx264", "-preset", "medium",
                            "-crf", "20", "-pix_fmt", "yuv420p", "-video_track_timescale", "15360", str(new)],
                           check=True, capture_output=True)
            if _codec(new) != _codec(part):
                return False
            new.replace(part)
        (tmp / "list.txt").write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(tmp / "list.txt"),
                        "-i", str(final), "-map", "0:v", "-map", "1:a?", "-c", "copy", "-movflags", "+faststart", str(out)],
                       check=True, capture_output=True)
    got = _times(out)
    return len(got) == len(times) and max(abs(x - y) for x, y in zip(got, times, strict=True)) < half


def apply(final: str | Path, patches: list[dict], out: str | Path) -> Path:
    """直した部分を重ねて書き出す（1080p のまま・音はコピー）。つなぎで作れるときは、直した所だけを作り直す。"""
    out = Path(out)
    if splice(final, patches, out):
        return out
    expr, last = graph(patches)
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(final)]
    for p in patches:
        cmd += ["-i", str(p["file"])]
    cmd += ["-filter_complex", expr, "-map", last, "-map", "0:a?", "-c:v", "libx264", "-preset", "fast",
            "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    return out


def verify(final: str | Path, made: str | Path, patches: list[dict]) -> list[str]:
    """確かめ。問題の一覧（空なら OK）。"""
    bad = []
    a, b = compare.probe(final), compare.probe(made)
    if abs(a["duration"] - b["duration"]) > 0.1:
        bad.append(f"長さが変わった（元 {a['duration']:.2f} 秒 → {b['duration']:.2f} 秒）")
    if (a["width"], a["height"]) != (b["width"], b["height"]):
        bad.append(f"大きさが変わった（{a['width']}x{a['height']} → {b['width']}x{b['height']}）")
    for p in patches:
        s, e = float(p["at"]), float(p["at"]) + float(p["length"])
        for t in (s - OUTSIDE, e + OUTSIDE):
            if 0 <= t < a["duration"] and diff(gray(final, t), gray(made, t)) > SAME:
                bad.append(f"差し込んだ所の外（{t:.1f} 秒）が元と違う")
        shape = float(np.mean([likeness(gray(p["file"], t), gray(final, s + t)) for t in picks(float(p["length"]))]))
        if shape < SHAPE:
            bad.append(f"{Path(p['file']).name} の形が元の版の {s:.2f} 秒と合わない（{shape:.2f}・場所が違う？）")
        for t in picks(float(p["length"])):
            if diff(gray(p["file"], t), gray(made, s + t)) > SAME:
                bad.append(f"{s + t:.1f} 秒が直した版と違う（{Path(p['file']).name}）")
    return bad


def run(final: str | Path, patches: list[dict], out: str | Path, search: float = SEARCH) -> dict:
    """場所を決め（at が無ければ測る）、重ね、確かめる。返り値は控え。"""
    placed = []
    for p in patches:
        f = Path(p["file"])
        if not f.is_file():
            raise PatchError(f"直した部分のファイルがありません: {f}")
        length = compare.probe(f)["duration"]
        if p.get("at") is not None:
            placed.append({**p, "length": round(length, 3), "measured": False})
        else:
            placed.append({**p, **locate(final, f, search), "measured": True})
    placed.sort(key=lambda q: float(q["at"]))
    for x, y in itertools.pairwise(placed):
        if float(x["at"]) + float(x["length"]) > float(y["at"]):
            raise PatchError(f"直した部分が重なっています（{Path(x['file']).name} と {Path(y['file']).name}）")
    made = apply(final, placed, out)
    return {"file": str(made), "patches": [{k: q[k] for k in q if k != "file"} | {"file": Path(q["file"]).name}
                                           for q in placed], "problems": verify(final, made, placed)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="人が直した部分を投稿用の版に重ねる")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lo = sub.add_parser("locate")
    lo.add_argument("final")
    lo.add_argument("clip")
    lo.add_argument("--search", type=float, default=SEARCH)
    pa = sub.add_parser("apply")
    pa.add_argument("final")
    pa.add_argument("clip", nargs="+")
    pa.add_argument("--at", type=float, action="append", help="直した部分ごとの秒（測らないとき）")
    pa.add_argument("--out", required=True)
    pa.add_argument("--search", type=float, default=SEARCH)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "locate":
            print(json.dumps(locate(a.final, a.clip, a.search), ensure_ascii=False, indent=1))
            return 0
        ats = a.at or []
        patches = [{"file": c, "at": ats[i] if i < len(ats) else None} for i, c in enumerate(a.clip)]
        r = run(a.final, patches, a.out, a.search)
    except PatchError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 2 if r["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
