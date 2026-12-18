"""字幕のずれの門: 焼いた字幕が声と合っているかを、頭・真ん中・終わりの3か所で音から測る（P3・2026-12-18）。

素材の入れ物の時刻の付き方が違う（mkv と mp4 を copy でつなぐと 23分が35時間になった・2026-12-07）、
別の版の固定（lock）で焼いた、などで字幕が声から離れると、人が見るまで誰も気づかない。
ここでは本編の音の「声がある所」と、固定の字幕の「出ている所」を 20 ミリ秒ごとの 0/1 にして、
ずらしながら重なりを数え、いちばん重なるずらし（秒）を3か所で測る。

- ずれが ``TOLERANCE`` 秒を超える所があれば NG（字幕が声より早い・遅い）
- 声と字幕の重なりがはっきりしない所（静かな場面・字幕が少ない）は「測れない」として数えない
  （3か所とも測れないときは NG にしない。照らしは E7 で第1回の公開版に当てて確かめる）

AI は呼ばない・0円。

    python -m backend.program_package.sync 本編.mp4 lock.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

RATE = 8000
STEP = 0.02           # 20 ミリ秒ごと
WINDOW = 90.0         # 1か所で見る長さ（秒）
LAG = 3.0             # 探すずらしの幅（±秒）
TOLERANCE = 0.4       # これより大きいずれは NG（秒）
CLEAR = 0.15          # いちばん良いずらしの重なりが、ずらさないときよりこれだけ良くないと「ずれ」と言わない
MIN_SPEECH = 0.15     # 窓の中で字幕が出ている割合がこれ未満なら測れない
MIN_MATCH = 0.3       # いちばん良い重なり（相関）がこれ未満なら測れない


def voiced(x: np.ndarray, rate: int = RATE) -> np.ndarray:
    """20 ミリ秒ごとの声の有無（0/1）。静かな所の大きさ（下から2割）より 12 dB 大きければ声とみる。"""
    n = int(rate * STEP)
    frames = len(x) // n
    if frames == 0:
        return np.zeros(0)
    e = np.sqrt(np.mean(x[: frames * n].astype(np.float64).reshape(frames, n) ** 2, axis=1)) + 1e-9
    db = 20 * np.log10(e)
    floor = np.percentile(db, 20)
    return (db > floor + 12).astype(np.float64)


def shown(segments: list[dict], t0: float, length: int) -> np.ndarray:
    """t0 から length コマ（20 ミリ秒）の、字幕が出ている所（0/1）。"""
    mask = np.zeros(length)
    for s in segments:
        a = round((float(s["start"]) - t0) / STEP)
        b = round((float(s["end"]) - t0) / STEP)
        a, b = max(a, 0), min(b, length)
        if a < b and str(s.get("text", "")).strip():
            mask[a:b] = 1.0
    return mask


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    d = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / d) if d > 0 else 0.0


def offset(voice: np.ndarray, subs: np.ndarray) -> dict:
    """字幕を何秒ずらすと声といちばん重なるか。正なら字幕が声より遅い（字幕を早めると合う）。"""
    k = int(LAG / STEP)
    if len(voice) != len(subs) or len(voice) <= 2 * k or subs.mean() < MIN_SPEECH:
        return {"measured": False, "why": "字幕が少ない"}
    core = slice(k, len(voice) - k)
    zero = _corr(voice[core], subs[core])
    best, lag = zero, 0
    for d in range(-k, k + 1):
        c = _corr(voice[core], subs[k + d: len(subs) - k + d])
        if c > best:
            best, lag = c, d
    if best < MIN_MATCH:
        return {"measured": False, "why": f"声と字幕の重なりがはっきりしない（{best:.2f}）"}
    late = lag * STEP
    if abs(late) > TOLERANCE and best - zero < CLEAR:
        late = 0.0  # ずらしてもほとんど良くならない（間が規則的な場面など）
    return {"measured": True, "late": round(late, 2), "match": round(best, 2), "at_zero": round(zero, 2)}


def measure(audio: np.ndarray, segments: list[dict], duration: float) -> list[dict]:
    """頭・真ん中・終わりの3か所。頭は OP の後（60 秒から）、終わりは最後の WINDOW 秒の前。"""
    rows = []
    places = (("頭", min(60.0, max(0.0, duration - WINDOW))), ("真ん中", max(0.0, duration / 2 - WINDOW / 2)),
              ("終わり", max(0.0, duration - WINDOW - 30.0)))
    for name, t0 in places:
        a = int(t0 * RATE)
        x = audio[a: a + int(WINDOW * RATE)]
        v = voiced(x)
        r = offset(v, shown(segments, t0, len(v)))
        rows.append({"where": name, "from": round(t0, 1), **r})
    return rows


def check(source: str | Path, lock: dict) -> dict:
    from backend.program_package import compare
    audio = compare.pcm(source, rate=RATE)
    rows = measure(audio, lock.get("segments") or [], len(audio) / RATE)
    bad = [r for r in rows if r["measured"] and abs(r["late"]) > TOLERANCE]
    return {"rows": rows, "ok": not bad,
            "detail": [f"{r['where']}（{r['from']:.0f} 秒から）で字幕が声より {abs(r['late']):.2f} 秒"
                       f"{'遅い' if r['late'] > 0 else '早い'}" for r in bad]}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="焼いた字幕が声と合っているかを3か所で測る")
    p.add_argument("video")
    p.add_argument("lock", type=Path)
    a = p.parse_args(argv)
    r = check(a.video, json.loads(a.lock.read_text(encoding="utf-8")))
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
