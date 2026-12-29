"""だれが話しているか — 声の特徴で2人を分ける（AI の API なし・0円。声は外に出ない）。

1.2 秒の窓を 0.3 秒ずつずらして声の特徴（3D-Speaker CAM++・Apache 2.0・28MB）を取り、2つの山に分ける。名前や手本は
要らない。第1回・第2回のどちらも、2つの山の近さは 0.33〜0.36 で、はっきり分かれた（2026-12-29 実測。44分の回で約40秒）。

見せる前の点検（``kai run``）が、2人の声の大きさの差と、途中で声の質が変わる所を見るのに使う。

2人の発言が1枚に混ざった字幕を分けるのには使わない。声が替わった字幕の 37 枚中 25 枚ほどは、字幕に書いていない相手の
相づちが重なっただけで、分けると「友だちがそこに｜いたんですよ」のように1人の文が割れた（同日、第1回・第2回で実測）。

使い方（リポジトリ直下で）::

    python -m backend.program_package.voices setup                 # モデルを落とす（1回だけ）
    python -m backend.program_package.voices show 素材.mp4 --lock LOCK.json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

RATE = 16000
WINDOW, HOP = 1.2, 0.3
MODEL = "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/" + MODEL
QUIET = 22.0          # 大きい声（上から5%）より、これだけ小さい窓は声と数えない（dB）
ONE_VOICE = 0.65      # 2つの山がこれより近ければ、1人しか話していない（分けない）
SURE = 0.12           # 片方の人にこれだけ近ければ、その人の声
APART = 5.0           # 2人の声の大きさの差（dB。第1回 2.5・第2回 0.6）


class VoicesError(RuntimeError):
    """声を分けられない（モデルが無い・1人しか話していない・声が短い）。"""


@dataclass(frozen=True)
class Track:
    """窓の真ん中の秒 ``t``・どちらの人か ``side``（正と負。0 に近いほどあいまい）・大きさ ``level``（dB）。"""
    t: np.ndarray
    side: np.ndarray
    level: np.ndarray


def model_path() -> Path:
    from subtitle_engine.local_listeners import models_dir
    return models_dir() / MODEL


def setup() -> Path:
    path = model_path()
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        half = path.with_suffix(".part")
        subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(half), URL], check=True, timeout=600)
        half.replace(path)
    return path


def _embedder():
    if not model_path().is_file():
        raise VoicesError("声を分けるモデルが無い（python -m backend.program_package.voices setup）")
    try:
        import sherpa_onnx as so
    except ImportError as e:
        raise VoicesError(f"sherpa-onnx が無い（{e}）") from e
    ex = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=str(model_path()), num_threads=1))

    def embed(x: np.ndarray) -> np.ndarray:
        s = ex.create_stream()
        s.accept_waveform(RATE, x)
        s.input_finished()
        return np.array(ex.compute(s))
    return embed


def two(e: np.ndarray) -> np.ndarray:
    """特徴の並びを2つの山に分け、それぞれの真ん中を返す。"""
    unit = e / np.linalg.norm(e, axis=1, keepdims=True)
    side = (unit - unit.mean(0)) @ np.linalg.svd(unit - unit.mean(0), full_matrices=False)[2][0] > 0
    centre = np.zeros((2, e.shape[1]))
    for _ in range(30):
        if side.all() or not side.any():
            raise VoicesError("1人しか話していない")
        centre = np.stack([unit[~side].mean(0), unit[side].mean(0)])
        centre /= np.linalg.norm(centre, axis=1, keepdims=True)
        now = unit @ centre[1] > unit @ centre[0]
        if (now == side).all():
            break
        side = now
    return centre


def track(pcm: np.ndarray, *, embed=None) -> Track:
    """音（16kHz・モノラル・-1〜1）から、だれがいつ話しているか。"""
    n, hop = int(WINDOW * RATE), int(HOP * RATE)
    at = np.arange(0, len(pcm) - n, hop)
    if len(at) < 10:
        raise VoicesError("声が短い")
    level = np.array([20 * np.log10(np.sqrt(np.mean(np.square(pcm[i:i + n], dtype=np.float64))) + 1e-9) for i in at])
    loud = level > np.percentile(level, 95) - QUIET
    embed = embed or _embedder()
    with ThreadPoolExecutor(os.cpu_count() or 2) as pool:
        e = np.stack(list(pool.map(lambda i: embed(pcm[i:i + n]), at[loud])))
    centre = two(e)
    if float(centre[0] @ centre[1]) > ONE_VOICE:
        raise VoicesError("1人しか話していない")
    unit = e / np.linalg.norm(e, axis=1, keepdims=True)
    return Track(at[loud] / RATE + WINDOW / 2, unit @ centre[1] - unit @ centre[0], level[loud])


def sound(media: str | Path) -> np.ndarray:
    from subtitle_engine import aligner
    return np.asarray(aligner._read_pcm(str(media)), dtype=np.float32)


def of(media: str | Path) -> Track:
    """素材の声。控えがあれば測り直さない。"""
    from subtitle_engine.video_hash import material_cache
    path = material_cache(media, "_voices_", ".json")
    if path.is_file():
        return Track(*(np.array(x) for x in json.loads(path.read_text(encoding="utf-8"))))
    got = track(sound(media))
    path.write_text(json.dumps([np.round(x, 3).tolist() for x in (got.t, got.side, got.level)]), encoding="utf-8")
    return got


def uneven(voices: Track, ranges: list) -> float:
    """2人の声の大きさの差（dB）。残した区間だけを見る。"""
    kept = np.zeros(len(voices.t), bool) if ranges else np.ones(len(voices.t), bool)
    for a, b in ranges:
        kept |= (voices.t >= a) & (voices.t <= b)
    sides = [voices.level[kept & (voices.side * s > 2 * SURE)] for s in (1, -1)]
    return float(abs(np.median(sides[0]) - np.median(sides[1]))) if all(len(x) >= 20 for x in sides) else 0.0


BANDS = ((150, 600), (600, 2000), (2000, 4000), (4000, 7500))   # いちばん低い帯を基準に、上の3つの強さを見る
TONE_PART = 120.0     # 秒。この長さごとに見る
TONE_SHIFT = 10.0     # 同じ人の声の高い音の強さが、ふだんからこれだけ変わったら知らせる（dB。第1回は最大 7.2・第2回 4.1）


def tone_changes(voices: Track, pcm: np.ndarray, ranges: list) -> list[tuple[float, float]]:
    """声の質が、途中だけ変わる所（こもる・電話のようになる）。返り値は（素材の秒, 変わった量 dB）。"""
    n = int(WINDOW * RATE)
    freq, shape = np.fft.rfftfreq(n, 1 / RATE), np.hanning(n)
    kept = np.zeros(len(voices.t), bool) if ranges else np.ones(len(voices.t), bool)
    for a, b in ranges:
        kept |= (voices.t >= a) & (voices.t <= b)
    out = {}
    for s in (1, -1):
        t = voices.t[kept & (voices.side * s > 2 * SURE)]
        rows = []
        for x in t:
            k = max(0, int((x - WINDOW / 2) * RATE))
            part = pcm[k:k + n]
            power = np.abs(np.fft.rfft(part * shape[:len(part)], n)) ** 2
            band = [10 * np.log10(power[(freq >= lo) & (freq < hi)].sum() + 1e-9) for lo, hi in BANDS]
            rows.append([x - band[0] for x in band[1:]])
        if len(rows) < 25:
            continue
        level, usual = np.array(rows), np.median(rows, axis=0)
        for w in np.arange(0.0, t.max(), TONE_PART):
            here = (t >= w) & (t < w + TONE_PART)
            if here.sum() >= 25:
                off = float(np.abs(np.median(level[here], axis=0) - usual).max())
                if off > TONE_SHIFT:
                    out[float(w)] = max(off, out.get(float(w), 0.0))
    return sorted(out.items())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="だれが話しているかを声で分ける")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    s = sub.add_parser("show")
    s.add_argument("media", type=Path)
    s.add_argument("--lock", type=Path, required=True)
    a = p.parse_args(argv)
    if a.cmd == "setup":
        print(setup())
        return 0
    lock = json.loads(a.lock.read_text(encoding="utf-8"))
    got = of(a.media)
    print(f"2人の声の大きさの差 {uneven(got, lock.get('ranges') or []):.1f} dB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
