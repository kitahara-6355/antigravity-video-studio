"""口と声が合っているか — 仕上げた版の映像と音を、別々に素材と照らす（AI なし・0円）。

素材は1台で撮った動画なので、口と声は合っている。編集の途中で映像か音のどちらかだけがずれると口と声がずれるので、
仕上げた版の何か所かで「映像は素材の何秒か」「音は素材の何秒か」を別々に測り、その差を見る。口の形は読まない。

同じ所で、映像の細かさが素材よりどれだけ落ちたかも見る（縮めた素材から作った・圧縮しすぎた）。

映像は動きのある所で決まり、じっとしている所では測れない。測れない所はそう数え、1か所も測れなければ合格にしない。

使い方（リポジトリ直下で）::

    python -m backend.program_package.avsync 素材.mp4 LOCK.json 仕上げ.mp4 --body 34.09
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from backend.program_package.compare import match, pcm

FPS = 60              # 1コマ（1/30 秒）より細かく測る
SIZE = (192, 108)
CLIP = 3.0            # 1か所で見る秒
REACH = 0.5           # 探すずれの幅（±秒）
POINTS = 12
LATE = 0.05           # 映像と音のずれがこれを超えたら知らせる（秒。第1回・第2回は 0.022 まで。人が気づき始めるのは音が先のとき約 0.045 秒）
CLEAR = 1.03          # いちばん合うずれが、離れたずれよりこれだけ良くないと、映像の位置は決まらない
SOUND = 0.5           # 音の一致度がこれ未満なら測れない（曲が大きい・別の音）


def points(ranges: list, n: int = POINTS) -> list[tuple[float, float]]:
    """見る所（本編の秒, 素材の秒）。残した区間のうち十分長い物の中から、頭から終わりまで均等に選ぶ。"""
    out, t = [], 0.0
    for a, b in ranges:
        for k in range(int((b - a - 2 * REACH) // (CLIP + 1))):
            at = REACH + k * (CLIP + 1)
            out.append((t + at, a + at))
        t += b - a
    if len(out) <= n:
        return out
    return [out[round(i)] for i in np.linspace(0, len(out) - 1, n)]


def _gray(video: str | Path, start: float, seconds: float) -> np.ndarray:
    """コマの並び（字幕の来ない上 6 割だけ・明るさの平均を引く）。"""
    w, h = SIZE
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, start):.4f}", "-i", str(video), "-t", f"{seconds:.4f}", "-an",
                          "-vf", f"fps={FPS},scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(raw, np.uint8)
    x = x[:len(x) // (w * h) * w * h].reshape(-1, h, w)[:, :int(h * 0.6)].astype(np.float32)
    return x - x.mean(axis=(1, 2), keepdims=True)


def picture_lag(clip: np.ndarray, ref: np.ndarray) -> float | None:
    """clip が ref の何秒目から始まるか。じっとしていて決まらなければ None。"""
    n = len(ref) - len(clip) + 1
    if n < 3 or not len(clip):
        return None
    miss = np.array([np.mean(np.abs(ref[k:k + len(clip)] - clip)) for k in range(n)])
    k = int(miss.argmin())
    far = np.abs(np.arange(n) - k) > FPS * 0.1
    if not far.any() or miss[far].min() < CLEAR * miss[k] + 1e-6 or k in (0, n - 1):
        return None
    same = np.flatnonzero(miss <= miss[k] * 1.001)   # 30 コマの映像を 60 で読むので、同じ点が2つ並ぶ
    return float(same.mean()) / FPS


FINE = 0.7            # 素材に対する映像の細かさ。完成版は 0.84〜0.92、360p の確認用は 0.50


def fineness(raw: Path, video: Path, body: float, at: float, src: float) -> float:
    """映像の細かさが素材の何倍か（720p にそろえ、字幕の来ない所の細い線の強さで見る）。"""
    import cv2

    def lines(path: Path, t: float) -> float:
        out = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.4f}", "-i", str(path), "-frames:v", "1",
                              "-vf", "scale=1280:720:flags=area,format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        x = np.frombuffer(out, np.uint8).reshape(720, 1280)[60:420, 120:1160].astype(np.float32)
        return float(np.std(x - cv2.GaussianBlur(x, (0, 0), 1.5)))
    return lines(video, body + at) / max(lines(raw, src), 1e-6)


BAR = 16              # 素材に無い黒い縁の幅（1280x720 で）
SHAPE = 0.01          # 縦横比の違い


def _box(path: Path, t: float) -> list[int] | None:
    """そのコマの、絵のある所（1280x720 で。黒い縁の内側）。"""
    from backend.program_package import vision
    got = next(iter(vision.frames(path, 30.0, width=640, start=max(0.0, t), seconds=0.1)), None)
    return vision.picture_box(got[1]) if got else None


def shape(path: str | Path) -> float:
    """見える縦横比（回す印と、画素の縦横比も数える）。"""
    from backend.program_package import vision
    w, h, _ = vision.probe(Path(path))
    sar = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=sample_aspect_ratio",
                          "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True, check=True).stdout.strip()
    a, _, b = sar.partition(":")
    return w / h * (int(a) / int(b) if a.isdigit() and b.isdigit() and int(a) and int(b) else 1.0)


def framing(raw: str | Path, ranges: list, video: str | Path, body: float = 0.0) -> list[str]:
    """素材に無い黒い縁が付いていないか、縦横に伸び縮みしていないか。素材にある縁（第1回・第2回とも）は数えない。"""
    out, a, b = [], shape(raw), shape(video)
    if abs(a / b - 1) > SHAPE:
        out.append(f"縦横比が素材と違う（素材 {a:.2f}・仕上げ {b:.2f}。伸びているか、端が切れている）")
    pairs = [(x, y) for at, src in points(ranges) if (x := _box(Path(raw), src + 1)) and (y := _box(Path(video), body + at + 1))]
    if pairs:
        more = np.median([[y[0] - x[0], y[1] - x[1], x[2] - y[2], x[3] - y[3]] for x, y in pairs], axis=0)
        sides = [name for name, wide in zip(("左", "上", "右", "下"), more, strict=True) if wide > BAR]
        if sides:
            out.append(f"素材に無い黒い縁が付いている（{'・'.join(sides)}）")
    return out


def _one(raw: Path, video: Path, body: float, at: float, src: float) -> dict:
    ref_at = src - REACH
    pic = picture_lag(_gray(video, body + at, CLIP), _gray(raw, ref_at, CLIP + 2 * REACH))
    corr, off = match(pcm(video, body + at, CLIP), pcm(raw, ref_at, CLIP + 2 * REACH))
    ok = pic is not None and corr >= SOUND
    return {"at": round(at, 1), "corr": round(float(corr), 2), "lag": round(pic - off, 3) if ok else None,
            "fine": round(fineness(raw, video, body, at, src), 2)}


def measure(raw: str | Path, ranges: list, video: str | Path, body: float = 0.0, n: int = POINTS) -> list[dict]:
    """見る所ごとの {at: 本編の秒, lag: 映像 − 音（秒。正なら声が遅れている）, corr, fine: 映像の細かさ}。測れない所は lag が None。"""
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(lambda p: _one(Path(raw), Path(video), body, *p), points(ranges, n)))


def problems(rows: list[dict]) -> list[str]:
    seen = [r for r in rows if r["lag"] is not None]
    if not seen:
        return ["口と声のずれを測れる所が無い（人が頭・真ん中・終わりを見て確かめる）"]
    return [f"{int(r['at'] // 60)}:{int(r['at'] % 60):02d} 口と声が {abs(r['lag']):.2f} 秒ずれている（{'声が遅い' if r['lag'] > 0 else '声が早い'}）"
            for r in seen if abs(r["lag"]) > LATE]


def soft(rows: list[dict]) -> list[str]:
    fine = float(np.median([r["fine"] for r in rows])) if rows else 1.0
    return [f"映像が素材よりぼやけている（細かさが素材の {fine:.0%}。{FINE:.0%} 以上が目安）"] if fine < FINE else []


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="仕上げた版の口と声のずれを、素材と照らして測る")
    p.add_argument("raw", type=Path)
    p.add_argument("lock", type=Path)
    p.add_argument("video", type=Path)
    p.add_argument("--body", type=float, default=0.0, help="本編が始まる秒")
    a = p.parse_args(argv)
    rows = measure(a.raw, json.loads(a.lock.read_text(encoding="utf-8"))["ranges"], a.video, a.body)
    for r in rows:
        print(r)
    bad = problems(rows) + soft(rows) + framing(a.raw, json.loads(a.lock.read_text(encoding="utf-8"))["ranges"], a.video, a.body)
    print("\n".join(bad) or "口と声は合っていて、映像の細かさも素材に近い")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
