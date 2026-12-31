"""点検の試験台: 合格済みの回にわざと失敗を入れ、点検が見つけるかを測る（AI なし・0円）。

2026-12-23 北原さん「品質チェック項目をめちゃくちゃ増やすとか」。項目の数ではなく、**見つける率**と
**間違った警告の数**で点検を鍛える。2026-12-17 に北原さんが第2回で見つけた 10 件のような失敗を、
見せる前に機械が止められるかを、全編を書き出さずに確かめる。

しくみ:

1. 正常な回（固定 lock・本編の音・回の指定・投稿文）を読む
2. 失敗を1つだけ入れた写しを、場所を変えて ``--seeds`` 個ずつ作る（``DEFECTS``）
3. 点検（``CHECKS``）を流し、正常な回より警告が増えたら「見つけた」と数える
4. 正常な回に出る警告は「間違った警告」の候補として全部出す

失敗は**うっかり起きる類だけ**を入れる（わざとすり抜ける細工は作らない。CLAUDE.md の停止規則）。

    python -m backend.program_package.qc_bench --lock LOCK.json [--audio 本編.mp4] [--clip 確認用.mp4] \\
        [--spec 回の指定.json] [--post 投稿文.txt] [--opening 秒] [--old] \\
        [--seeds 5] [--json 結果.json]

``--old`` は、この試験台を作る前からあった点検だけで測る。固定は人名と字幕の全文を含むので、
リポジトリに置かない（テストは作り物の固定で行う）。

終了コード: 0 = 全部見つけた、1 = 見逃しあり。
"""
from __future__ import annotations

import argparse
import copy
import json
import multiprocessing
import os
import random
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from backend import edit_standards
from backend.program_package import chapters, kigou, qc_rules, sync, telops
from backend.program_package.compare import pcm
from backend.program_package.qc_rules import RATE, Material

CLIP_SECONDS = 40.0


# ---- 点検 ----

def _standards(m: Material) -> list[str]:
    results = edit_standards.check(m.lock, edit_standards.load())
    return [f"{r['id']} {h}" for r in results for h in r["hits"]]


def _sync(m: Material) -> list[str]:
    if m.audio is None:
        return []
    r = sync.measure(m.audio, m.segments, len(m.audio) / RATE)
    return [str(x) for x in r if x["measured"] and abs(x["offset"]) > sync.TOLERANCE]


def _telops(m: Material) -> list[str]:
    r = telops.decided(m.spec) if m.spec else {"ok": True}
    return [] if r["ok"] else [r["detail"]]


def _pops(m: Material) -> list[str]:
    from backend.program_package import vision
    return [x["why"] for x in vision.pop_timing(m.spec, m.segments)] if m.spec else []


def _chapters(m: Material) -> list[str]:
    return chapters.problems(chapters.parse(m.post), m.seconds + m.opening) if m.post else []


def _quality(m: Material) -> list[str]:
    from backend.revenue import program_quality
    if not m.clip:
        return []
    r = program_quality.measure("episode", m.clip, review=True)
    return [f"{x['label']}: {x['value']}" for x in r["checks"] if not x["ok"] and x["id"] != "duration"]


OLD: dict[str, Callable[[Material], list[str]]] = {
    "決まりの台帳": _standards, "字幕のずれ": _sync, "テロップ": _telops, "名前のポップ": _pops,
    "チャプター": _chapters, "品質ゲート": _quality,
}
FILM = {_quality, qc_rules.picture, qc_rules.faces, qc_rules.jumps, qc_rules.hiss}


# ---- 失敗 ----

@dataclass(frozen=True)
class Defect:
    id: str
    label: str
    make: Callable[[Material, random.Random], Material]
    needs: str = "lock"          # lock / audio / clip / spec / post
    tags: tuple[str, ...] = field(default=())
    limit: str = ""              # 機械では見分けられない理由（見つけた率の合格に数えない）


def _edit(m: Material, i: int, **changes) -> Material:
    lock = copy.deepcopy(m.lock)
    lock["segments"][i].update(changes)
    return replace(m, lock=lock)


def _pick(m: Material, rng: random.Random, ok: Callable[[dict], bool] = lambda s: True) -> int:
    """失敗を入れる字幕。冒頭と終わりは避け、画面に出る字幕から選ぶ。"""
    seen = {id(s) for s in edit_standards.shown(m.lock)}
    rows = [i for i, s in enumerate(m.segments) if id(s) in seen and 3 < i < len(m.segments) - 4 and ok(s)]
    if not rows:
        raise LookupError("入れる場所が無い")
    return rng.choice(rows)


def _one_line(s: dict) -> bool:
    return "\n" not in s["text"] and len(s["text"]) >= 6


def _text(change: Callable[[str, random.Random], str], ok=_one_line):
    def make(m: Material, rng: random.Random) -> Material:
        i = _pick(m, rng, ok)
        return _edit(m, i, text=change(m.segments[i]["text"], rng))
    return make


def _middle(t: str, extra: str) -> str:
    return t[: len(t) // 2] + extra + t[len(t) // 2:]


def _known_term(m: Material, rng: random.Random) -> tuple[int, str]:
    rows = [(i, t) for i, s in enumerate(m.segments) for t in edit_standards._terms()
            if len(t) >= 3 and any(t in line for line in s["text"].split("\n"))]
    if not rows:
        raise LookupError("辞書の言葉が字幕に無い")
    return rng.choice(rows)


def _broken_term(m: Material, rng: random.Random) -> Material:
    i, t = _known_term(m, rng)
    return _edit(m, i, text=m.segments[i]["text"].replace("\n", "").replace(t, t[:1] + "\n" + t[1:], 1))


def _wrong_name(m: Material, rng: random.Random) -> Material:
    """名前の1字違い（久木田 → 久喜田 のたぐい）。"""
    names = qc_rules.names_of(m.spec)
    rows = [(i, n) for i, s in enumerate(m.segments) for n in names if n in s["text"].replace("\n", "")]
    if not rows:
        raise LookupError("名前が字幕に無い")
    i, n = rng.choice(rows)
    k = rng.randrange(1, len(n))
    return _edit(m, i, text=m.segments[i]["text"].replace("\n", "").replace(n, n[:k] + "喜" + n[k + 1:], 1))


def _mixed_spelling(m: Material, rng: random.Random) -> Material:
    a, b = qc_rules.main_spelling(m.lock)
    i = _pick(m, rng, lambda s: a in s["text"])
    return _edit(m, i, text=m.segments[i]["text"].replace(a, b, 1))


def _timing(change: Callable[[dict, dict, random.Random], dict], ok=lambda s: True):
    def make(m: Material, rng: random.Random) -> Material:
        i = _pick(m, rng, ok)
        return _edit(m, i, **change(m.segments[i], m.segments[i + 1], rng))
    return make


def _all_times(fn: Callable[[float], float]):
    def make(m: Material, rng: random.Random) -> Material:
        lock = copy.deepcopy(m.lock)
        for s in lock["segments"]:
            s["start"], s["end"] = round(max(0.0, fn(s["start"])), 3), round(max(0.01, fn(s["end"])), 3)
        return replace(m, lock=lock)
    return make


def _late_from_middle(m: Material, rng: random.Random) -> Material:
    """途中から後ろだけ字幕が遅れる（素材の継ぎ目の時刻の付け間違い）。"""
    lock = copy.deepcopy(m.lock)
    at = m.seconds * rng.uniform(0.3, 0.7)
    for s in lock["segments"]:
        if s["start"] > at:
            s["start"], s["end"] = s["start"] + 0.8, s["end"] + 0.8
    return replace(m, lock=lock)


def _lost(count: int):
    def make(m: Material, rng: random.Random) -> Material:
        i = _pick(m, rng, lambda s: len(s["text"]) >= 8)
        lock = copy.deepcopy(m.lock)
        del lock["segments"][i:i + count]
        return replace(m, lock=lock)
    return make


def _insert(text: str, seconds: float = 1.0):
    """字幕を1枚足す（隣と重ならない所。無ければ今の1枚を置き換える）。"""
    def make(m: Material, rng: random.Random) -> Material:
        i = _pick(m, rng, lambda s: s["end"] - s["start"] >= 2 * seconds)
        lock = copy.deepcopy(m.lock)
        s = lock["segments"][i]
        lock["segments"].insert(i + 1, {"start": round(s["end"] - seconds, 3), "end": s["end"], "text": text})
        s["end"] = round(s["end"] - seconds - 0.05, 3)
        return replace(m, lock=lock)
    return make


def _twice(m: Material, rng: random.Random) -> Material:
    i = _pick(m, rng, lambda s: len(s["text"]) >= 8)
    return _edit(m, i + 1, text=m.segments[i]["text"])


def _swapped(m: Material, rng: random.Random) -> Material:
    i = _pick(m, rng)
    lock = copy.deepcopy(m.lock)
    lock["segments"][i], lock["segments"][i + 1] = lock["segments"][i + 1], lock["segments"][i]
    return replace(m, lock=lock)


def _writing(m: Material) -> tuple[float, float]:
    spans, _ = kigou.find_spans(m.segments)
    if not spans:
        raise LookupError("揮毫の場面が無い")
    a, b = max((s["body"] for s in spans), key=lambda x: x[1] - x[0])
    return a, b


def _cut_writing(m: Material, rng: random.Random) -> Material:
    a, b = _writing(m)
    at = kigou.body_to_raw(m.ranges, rng.uniform(a + 1, b - 1))
    lock = copy.deepcopy(m.lock)
    for i, (x, y) in enumerate(lock["ranges"]):
        if x < at < y - 6:
            lock["ranges"][i:i + 1] = [[x, at], [at + 5, y]]
            return replace(m, lock=lock)
    raise LookupError("切る場所が無い")


def _voice_in_writing(m: Material, rng: random.Random) -> Material:
    a, b = _writing(m)
    lock = copy.deepcopy(m.lock)
    at = round(rng.uniform(a, b - 1), 2)
    lock["segments"] = sorted([*lock["segments"], {"start": at, "end": at + 0.7, "text": "あっ"}],
                              key=lambda s: s["start"])
    return replace(m, lock=lock)


def _range(change: Callable[[list, int, random.Random], None]):
    def make(m: Material, rng: random.Random) -> Material:
        lock = copy.deepcopy(m.lock)
        i = rng.randrange(1, len(lock["ranges"]) - 1)
        change(lock["ranges"], i, rng)
        return replace(m, lock=lock)
    return make


def _stub(r: list, i: int, rng: random.Random) -> None:
    r.insert(i, [r[i][0] - 0.3, r[i][0] - 0.1])


def _repeat(r: list, i: int, rng: random.Random) -> None:
    r[i][0] = r[i - 1][1] - 3.0


def _sound(change: Callable[[np.ndarray, random.Random], np.ndarray]):
    def make(m: Material, rng: random.Random) -> Material:
        return replace(m, audio=change(m.audio.copy(), rng))
    return make


def _mute(seconds: float):
    def change(x: np.ndarray, rng: random.Random) -> np.ndarray:
        a = int(len(x) * rng.uniform(0.1, 0.8))
        x[a:a + int(seconds * RATE)] = 0
        return x
    return change


def _drop_level(db: float):
    def change(x: np.ndarray, rng: random.Random) -> np.ndarray:
        x[int(len(x) * rng.uniform(0.3, 0.6)):] *= 10 ** (db / 20)
        return x
    return change


def _hum(x: np.ndarray, rng: random.Random) -> np.ndarray:
    """電源の音（50Hz か 60Hz と、その倍）を小さく（およそ -46dB）混ぜる。"""
    f, t = rng.choice([50, 60]), np.arange(len(x)) / RATE
    return (x + 0.005 * np.sin(2 * np.pi * 2 * f * t) + 0.0025 * np.sin(2 * np.pi * f * t)).astype(x.dtype)


def _air(x: np.ndarray, rng: random.Random) -> np.ndarray:
    """空調の「サーッ」（ふだんの声より 17 dB ほど小さい、広がった雑音）。"""
    level = 0.14 * float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
    return (x + np.random.default_rng(rng.randrange(1 << 30)).normal(0, level, len(x))).astype(x.dtype)


def _click(m: Material, rng: random.Random) -> Material:
    """継ぎ目で波が飛ぶ（つなぎのぼかし忘れ）。"""
    x, k = m.audio.copy(), int(rng.choice(m.lock["cut_points"]) * RATE)
    x[k:k + 40] += np.linspace(0.15, 0, 40, dtype=x.dtype)
    return replace(m, audio=x)


def _dead_air(m: Material, rng: random.Random) -> Material:
    """字幕の間に、部屋の音だけの3秒を足す（素材の間を切り忘れた形。字幕・継ぎ目の時刻も後ろへずらす）。"""
    i = _pick(m, rng)
    at = (m.segments[i]["end"] + m.segments[i + 1]["start"]) / 2
    k, room = int(at * RATE), m.audio[: 20 * RATE]
    level = np.percentile(np.abs(room), 20)
    calm = np.random.default_rng(i).normal(0, max(level, 1e-4), 3 * RATE).astype(m.audio.dtype)

    def later(t: float) -> float:
        return round(t + 3.0, 3) if t > at else t
    lock = copy.deepcopy(m.lock)
    for rows in (lock["segments"], lock.get("estimated") or [], lock.get("gone") or []):
        for s in rows:
            s.update(start=later(s["start"]), end=later(s["end"]))
    lock["cut_points"] = [later(c) for c in lock["cut_points"]]
    return replace(m, lock=lock, audio=np.concatenate([m.audio[:k], calm, m.audio[k:]]))


def _tight(m: Material, rng: random.Random) -> Material:
    """継ぎ目の前後の間を全部詰める（字幕・継ぎ目の時刻も前へずらす）。"""
    gaps = [(a, b) for a, b in qc_rules.join_gaps(m) if b - a > 0.05]

    def sooner(t: float) -> float:
        return round(t - sum(min(b, max(a, t)) - a for a, b in gaps), 3)
    lock = copy.deepcopy(m.lock)
    for rows in (lock["segments"], lock.get("estimated") or [], lock.get("gone") or []):
        for s in rows:
            s.update(start=sooner(s["start"]), end=sooner(s["end"]))
    lock["cut_points"] = [sooner(c) for c in lock["cut_points"]]
    keep = np.ones(len(m.audio), bool)
    for a, b in gaps:
        keep[int(a * RATE):int(b * RATE)] = False
    return replace(m, lock=lock, audio=m.audio[keep])


def _thump(x: np.ndarray, rng: random.Random) -> np.ndarray:
    """マイクに息が当たる低い音を 8 か所に足す。"""
    n, loud = int(0.12 * RATE), 6 * np.percentile(np.abs(x), 90)
    puff = loud * np.sin(2 * np.pi * 45 * np.arange(n) / RATE) * np.hanning(n)
    for _ in range(8):
        k = rng.randrange(RATE, len(x) - RATE)
        x[k:k + n] += puff.astype(x.dtype)
    return x


def _loud_clip(x: np.ndarray, rng: random.Random) -> np.ndarray:
    peak = np.percentile(np.abs(x), 99.9)
    return np.clip(x * (4 / peak), -1, 1) * np.abs(x).max()


def _cut_word(m: Material, rng: random.Random) -> Material:
    """声の途中で切る（継ぎ目の手前 0.4 秒を落とす。字幕の時刻も詰める）。"""
    return _shorten(m, rng.choice(qc_rules.voiced_moments(m)), 0.4)


def _shorten(m: Material, at: float, seconds: float) -> Material:
    lock = copy.deepcopy(m.lock)
    a, n = int(at * RATE), int(seconds * RATE)
    for s in lock["segments"]:
        for k in ("start", "end"):
            s[k] = round(s[k] - min(seconds, max(0.0, s[k] - at)), 3)
    raw = kigou.body_to_raw(m.ranges, at)
    i = next(i for i, (x, y) in enumerate(lock["ranges"]) if x <= raw <= y)
    x, y = lock["ranges"][i]
    lock["ranges"][i:i + 1] = [[x, raw], [raw + seconds, y]]
    lock["cut_points"] = sorted([round(at, 3), *(c - seconds if c > at else c for c in lock.get("cut_points") or [])])
    return replace(m, lock=lock, audio=np.concatenate([m.audio[:a], m.audio[a + n:]]))


def _film(video: str = "null", audio: str = "anull"):
    def make(m: Material, rng: random.Random) -> Material:
        out = Path(tempfile.mkdtemp(prefix="qc_")) / "clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(m.clip), "-vf", video, "-af", audio,
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)],
                       check=True)
        return replace(m, clip=out)
    return make


def _jump(m: Material, rng: random.Random) -> Material:
    """継ぎ目の後だけ、左の人が横へ大きくずれる（座り直した所を切ってつないだ形。背景は動かない）。"""
    filmed = _film("split[a][b];[b]crop=iw*0.3:ih*0.6:iw*0.12:ih*0.15[s];[a][s]overlay=x=W*0.22:y=H*0.15:enable='gte(t,20)'")(m, rng)
    return replace(filmed, lock={**m.lock, "cut_points": [20.0]})


def _no_cut_notes(m: Material, rng: random.Random) -> Material:
    """継ぎ目の控えが無い固定（人の印を当てた後の形）で、声の途中を切る。"""
    bad = _cut_word(m, rng)
    return replace(bad, lock={k: v for k, v in bad.lock.items() if k != "cut_points"})


def _spec(change: Callable[[dict, Material, random.Random], None]):
    def make(m: Material, rng: random.Random) -> Material:
        spec = copy.deepcopy(m.spec)
        change(spec, m, rng)
        return replace(m, spec=spec)
    return make


def _thumb_text(line1: str, line2: str):
    def change(spec: dict, m: Material, rng: random.Random) -> None:
        spec["thumbnail"] = {"text": {"line1": line1, "line2": line2}}
    return _spec(change)


def _thumb_is_title(spec: dict, m: Material, rng: random.Random) -> None:
    title = m.post.split("■ タイトル\n", 1)[1].split("\n", 1)[0]
    spec["thumbnail"] = {"text": {"line1": title[:6], "line2": title[6:12]}}


def _said_late(m: Material) -> str:
    """本編では話すが、オープニングには出てこない言葉。"""
    def words(rows: list[dict]) -> set[str]:
        return {w for s in rows for w in qc_rules._words(s["text"])}
    cuts = m.spec["opening"]["cuts"]
    early = "".join(s["text"] for s in m.segments if any(s["start"] < b and a < s["end"] for a, b in cuts))
    rows = sorted(w for w in words(m.segments) if w not in early)
    if not rows:
        raise LookupError("オープニングに無い言葉が無い")
    return rows[0]


def _early_word(m: Material) -> str:
    """オープニングで話している言葉（数だけが違うサムネを作るのに使う）。"""
    cuts = m.spec["opening"]["cuts"]
    rows = [w for s in m.segments if any(s["start"] < b and a < s["end"] for a, b in cuts) for w in qc_rules._words(s["text"])]
    if not rows:
        raise LookupError("オープニングに言葉が無い")
    return rows[0]


def _first_scene(spec: dict) -> tuple[float, float]:
    a, b = spec["opening"]["cuts"][0]
    return float(a), float(b)


def _opening_wordless(m: Material, rng: random.Random) -> Material:
    """最初の場面の字幕を入れ忘れる。"""
    a, b = _first_scene(m.spec)
    return replace(m, lock={**m.lock, "segments": [s for s in m.segments if s["end"] <= a or s["start"] >= b]})


def _opening_quiet(m: Material, rng: random.Random) -> Material:
    """最初の場面だけ声が小さい（-10dB）。"""
    a, b = _first_scene(m.spec)
    x = m.audio.copy()
    x[int(a * RATE):int(b * RATE)] *= 10 ** (-10 / 20)
    return replace(m, audio=x)


def _guest_pop(spec: dict) -> dict:
    return next(p for p in spec["name_pops"] if p["name"] == spec["title"]["guest"])


def _together(spec: dict, m: Material, rng: random.Random) -> None:
    spec["telops"][0]["at"] = _guest_pop(spec)["at"] + 1.0


def _typo(name: str) -> str:
    return name[:1] + "喜" + name[2:]


def _post(change: Callable[[str, Material], str]):
    def make(m: Material, rng: random.Random) -> Material:
        post = change(m.post, m)
        if post == m.post:
            raise LookupError("投稿文に入れる場所が無い")
        return replace(m, post=post)
    return make


def _swap_chapters(post: str, m: Material) -> str:
    lines = post.splitlines()
    rows = [i for i, x in enumerate(lines) if chapters.LINE.match(x)]
    a, b = rows[3], rows[4]
    lines[a], lines[b] = lines[b], lines[a]
    return "\n".join(lines)


def _cross_cut(m: Material, rng: random.Random) -> Material:
    s = m.segments[_pick(m, rng, lambda s: s["end"] - s["start"] > 1.5)]
    return replace(m, lock={**m.lock, "cut_points": sorted([*m.lock["cut_points"], (s["start"] + s["end"]) / 2])})


DEFECTS = [
    Defect("punctuation", "句読点が残る", _text(lambda t, r: t + "。")),
    Defect("too_wide", "1行が長すぎる", _text(lambda t, r: (t * 5)[:26])),
    Defect("three_lines", "3行になる", _text(lambda t, r: "\n".join([t[:2], t[2:4], t[4:]]))),
    Defect("filler", "言いよどみが残る", _text(lambda t, r: r.choice(["えーと　", "えっと　", "あのー　"]) + t)),
    Defect("connective", "つなぎ言葉だけの字幕", _insert("それでは")),
    Defect("stage_voice", "段取りの声が残る", _insert("ちょっと切ります")),
    Defect("mojibake", "文字化け", _text(lambda t, r: _middle(t, r.choice(["\ufffd", "□", "縺"])))),
    Defect("tag_left", "記号や書式が残る", _text(lambda t, r: r.choice([r"{\an8}" + t, f"<i>{t}</i>", f"[{t}]"]))),
    Defect("half_kana", "半角カナ", _text(lambda t, r: _middle(t, "ｶﾞ"))),
    Defect("bad_break", "小さい字や記号で行が始まる",
           _text(lambda t, r: t[:3] + r.choice(["っ", "ょ", "ー"]) + t[3:6] + "\n" + r.choice(["っ", "ょ", "ー"]) + t[6:])),
    Defect("double_word", "同じ言葉が二重になる", _text(lambda t, r: t[:4] + t[:4] + t[4:]),
           limit="本当に2回言うことがある（第1回にも3か所）。声と照らす校閲で見る"),
    Defect("same_twice", "同じ字幕が2枚続く", _twice),
    Defect("broken_term", "名前・用語が改行で割れる", _broken_term),
    Defect("wrong_name", "ゲストや聞き手の名前の1字違い", _wrong_name, "spec"),
    Defect("mixed_spelling", "書き方が混ざる（僕/ぼく）", _mixed_spelling),
    Defect("blank", "空の字幕", _text(lambda t, r: "　")),
    Defect("flash", "一瞬で消える", _timing(lambda s, n, r: {"end": round(s["start"] + 0.2, 3)})),
    Defect("too_fast", "読めない速さ",
           _timing(lambda s, n, r: {"end": round(s["start"] + 0.6, 3)}, lambda s: len(s["text"]) >= 16)),
    Defect("too_long", "出っぱなし", _timing(lambda s, n, r: {"end": round(s["start"] + 14, 3)}, _one_line)),
    Defect("overlap", "次の字幕と重なる", _timing(lambda s, n, r: {"end": round(n["start"] + 0.5, 3)})),
    Defect("backwards", "終わりが始まりより前", _timing(lambda s, n, r: {"end": round(s["start"] - 0.5, 3)})),
    Defect("swapped", "順番が入れ替わる", _swapped),
    Defect("shift_early", "全部が1秒早い", _all_times(lambda t: t - 1.0), "audio"),
    Defect("shift_late", "全部が0.5秒遅い", _all_times(lambda t: t + 0.5), "audio"),
    Defect("drift", "だんだんずれる（0.1%）", _all_times(lambda t: t * 1.001), "audio"),
    Defect("late_half", "途中から0.8秒遅い", _late_from_middle, "audio"),
    Defect("lost_one", "字幕が1枚抜ける", _lost(1), "audio"),
    Defect("lost_run", "字幕が続けて5枚抜ける", _lost(5), "audio"),
    Defect("cut_writing", "揮毫の途中を切る", _cut_writing, tags=("12/17",)),
    Defect("voice_in_writing", "揮毫の途中の「あっ」", _voice_in_writing, tags=("12/17",)),
    Defect("cross_cut", "字幕がカットをまたぐ", _cross_cut),
    Defect("stub", "1秒未満の映像が残る", _range(_stub)),
    Defect("repeat", "同じ場面が2回出る", _range(_repeat)),
    Defect("cut_word", "言葉の途中で切る", _cut_word, "audio"),
    Defect("cut_word_no_notes", "言葉の途中で切る（継ぎ目の控えが無い固定）", _no_cut_notes, "audio"),
    Defect("mute_1", "音が1秒消える", _sound(_mute(1.0)), "audio"),
    Defect("mute_4", "音が4秒消える", _sound(_mute(4.0)), "audio"),
    Defect("half_quiet", "途中から音が小さい（-10dB）", _sound(_drop_level(-10)), "audio"),
    Defect("distorted", "音が割れる", _sound(_loud_clip), "audio"),
    Defect("hum", "電源の音が混ざる", _sound(_hum), "audio"),
    Defect("air", "空調の音が大きい", _sound(_air), "audio"),
    Defect("click", "継ぎ目でプツッと鳴る", _click, "audio"),
    Defect("dead_air", "誰も話さない3秒が残る", _dead_air, "audio"),
    Defect("tight", "継ぎ目の間を全部詰める", _tight, "audio"),
    Defect("thump", "マイクに息が当たる「ボフッ」", _sound(_thump), "audio"),
    Defect("quiet", "全体の音が小さい", _film(audio="volume=-16dB"), "clip"),
    Defect("hiss", "サ行が耳に刺さる", _film(audio="highshelf=f=5000:g=12"), "clip"),
    Defect("black_1", "1秒黒くなる", _film("drawbox=c=black:t=fill:enable='between(t,20,21)'"), "clip"),
    Defect("black_4", "4秒黒くなる", _film("drawbox=c=black:t=fill:enable='between(t,20,24)'"), "clip"),
    Defect("freeze", "映像が5秒止まる", _film("loop=loop=150:size=1:start=600,setpts=N/FRAME_RATE/TB,trim=duration=40"), "clip"),
    Defect("one_side", "音が片側だけ", _film(audio="aformat=channel_layouts=stereo,pan=stereo|c0=c0|c1=0*c0"), "clip"),
    Defect("backlit", "逆光で顔が暗い", _film("drawbox=x=iw*0.12:y=ih*0.15:w=iw*0.76:h=ih*0.42:color=black@0.6:t=fill"), "clip"),
    Defect("burnt", "明るすぎて顔が白く飛ぶ", _film("eq=brightness=0.3:contrast=1.6"), "clip"),
    Defect("blurred", "ピントが甘い", _film("gblur=sigma=5"), "clip"),
    Defect("too_close", "顔に寄りすぎる", _film("crop=iw*0.5:ih*0.5:iw*0.05:ih*0.12,scale=640:360"), "clip"),
    Defect("no_headroom", "頭の上が詰まる", _film("crop=iw:ih*0.78:0:ih*0.22,pad=iw:360:0:0"), "clip"),
    Defect("color_jump", "途中で色が変わる", _film("colortemperature=temperature=4000:enable='gt(t,20)'"), "clip"),
    Defect("half_dark", "顔の片側だけ暗い", _film("drawbox=x=iw*0.255:y=ih*0.25:w=iw*0.08:h=ih*0.25:color=black@0.65:t=fill"), "clip"),
    Defect("look_away", "2人が外を向いている",
           _film("split[a][b];[a]crop=iw/2:ih:0:0,hflip[l];[b]crop=iw/2:ih:iw/2:0,hflip[r];[l][r]hstack"), "clip"),
    Defect("jump", "継ぎ目で顔が跳ぶ", _jump, "clip"),
    Defect("nobody", "誰も映らない20秒", _film("drawbox=c=gray:t=fill:enable='between(t,10,30)'"), "clip"),
    Defect("flashing", "画面が激しく点滅する",
           _film("drawbox=c=white:t=fill:enable='between(t,20,23)*lt(mod(t,0.2),0.1)'"), "clip"),
    Defect("telop_flash", "テロップがすぐ消える", _spec(lambda s, m, r: r.choice(s["telops"]).update(seconds=0.4)), "spec"),
    Defect("telop_long", "テロップの見出しが長すぎる",
           _spec(lambda s, m, r: s["telops"][0].update(head=s["telops"][0]["head"] * 3, seconds=30)), "spec"),
    Defect("telops_none", "テロップを決め忘れる", _spec(lambda s, m, r: s.pop("telops")), "spec", ("12/17",)),
    Defect("pop_early", "名前を呼ぶ前にポップが出る",
           _spec(lambda s, m, r: _guest_pop(s).update(at=3.0)), "spec", ("12/17",)),
    Defect("pop_typo", "ポップの名前の誤字",
           _spec(lambda s, m, r: _guest_pop(s).update(name=_typo(_guest_pop(s)["name"]))), "spec"),
    Defect("overlay_same_time", "名前とテロップが同時に出る", _spec(_together), "spec", ("12/17",)),
    Defect("overlay_after_end", "飾りが本編の終わりより後",
           _spec(lambda s, m, r: s["telops"][-1].update(at=m.seconds + 5)), "spec"),
    Defect("telop_not_said", "話していない所にテロップ",
           _spec(lambda s, m, r: s["telops"][0].update(at=s["telops"][0]["at"] + 300)), "spec"),
    Defect("opening_long", "オープニングが長い", _spec(lambda s, m, r: s["opening"]["cuts"].append([100.0, 140.0])), "spec"),
    Defect("opening_still", "冒頭の画が動かない",
           _spec(lambda s, m, r: s["opening"].update(cuts=[[_first_scene(s)[0], _first_scene(s)[0] + 20.0]])), "spec"),
    Defect("opening_wordless", "冒頭に字幕が無い", _opening_wordless, "spec"),
    Defect("opening_quiet", "冒頭だけ声が小さい（-10dB）", _opening_quiet, "audio"),
    Defect("telops_few", "画に変化が無いまま続く", _spec(lambda s, m, r: s.update(telops=s["telops"][:2])), "spec"),
    Defect("thumb_many", "サムネの文字が多すぎる", _thumb_text("日本を代表するデザイン書道の先生が", "筆文字の本当の魅力を語ります"), "spec"),
    Defect("thumb_other", "サムネの言葉が本編に無い", _thumb_text("宇宙飛行士の", "サッカー教室"), "spec"),
    Defect("thumb_number", "サムネの数が本編に無い", _spec(lambda s, m, r: s.update(
        thumbnail={"text": {"line1": _early_word(m), "line2": "987年"}})), "spec"),
    Defect("thumb_same", "サムネの文字が題名と同じ文", _spec(_thumb_is_title), "post"),
    Defect("thumb_late", "サムネの言葉が冒頭に出ない",
           _spec(lambda s, m, r: s.update(thumbnail={"text": {"line1": _said_late(m), "line2": ""}})), "spec"),
    Defect("date_none", "公開日を入れ忘れる", _spec(lambda s, m, r: s["ending"].update(publish_date=None)), "spec"),
    Defect("chapter_order", "チャプターの順番違い", _post(_swap_chapters), "post"),
    Defect("chapter_zero", "チャプターが0:00から始まらない", _post(lambda t, m: t.replace("\n0:00 ", "\n0:03 ", 1)), "post"),
    Defect("chapter_past", "チャプターが動画より長い",
           _post(lambda t, m: t.replace("\n\n▼ゲスト", "\n59:59 おまけ\n\n▼ゲスト", 1)), "post"),
    Defect("post_blank", "投稿文に仮の文が残る",
           _post(lambda t, m: t.replace("▼チャプター", "締切 {deadline}\n▼チャプター", 1)), "post"),
    Defect("title_long", "題名が長すぎる",
           _post(lambda t, m: t.replace("■ タイトル\n", "■ タイトル\n" + "とても長い前置きの" * 5, 1)), "post"),
    Defect("title_no_guest", "題名にゲストの名前が無い",
           _post(lambda t, m: t.replace(m.spec["title"]["guest"], "ゲスト", 1)), "post"),
    Defect("post_typo", "投稿文の名前の誤字",
           _post(lambda t, m: t.replace(m.spec["title"]["guest"], _typo(m.spec["title"]["guest"]), 1)), "post"),
]


# ---- 測る ----

def _has(m: Material, need: str) -> bool:
    return {"lock": True, "audio": m.audio is not None, "clip": m.clip is not None,
            "spec": bool(m.spec), "post": bool(m.post and m.spec)}[need]


def hits(m: Material, checks: dict[str, Callable[[Material], list[str]]]) -> dict[str, list[str]]:
    return {name: fn(m) for name, fn in checks.items()}


def _try(m: Material, checks: dict[str, Callable[[Material], list[str]]], base: dict[str, list[str]],
         d: Defect, seeds: int) -> dict:
    row = {"id": d.id, "label": d.label, "tags": list(d.tags), "limit": d.limit, "tried": 0, "found": 0,
           "by": [], "missed": []}
    if not _has(m, d.needs):
        return {**row, "skipped": f"{d.needs} が無い"}
    for seed in range(1 if d.needs in ("clip", "post", "spec") and d.id != "wrong_name" else seeds):
        try:
            bad = d.make(m, random.Random(f"{d.id}-{seed}"))
        except LookupError as e:
            row["skipped"] = str(e)
            break
        # 映像の点検は時間がかかるので、映像を変えた失敗でだけ流す（ほかの失敗では結果が変わらない）
        found = [n for n, fn in checks.items()
                 if not (bad.clip == m.clip and fn in FILM) and len(fn(bad)) > len(base[n])]
        row["tried"] += 1
        row["found"] += bool(found)
        row["by"] = sorted({*row["by"], *found})
        if not found:
            row["missed"].append(seed)
    return row


def run(m: Material, checks: dict[str, Callable[[Material], list[str]]], seeds: int = 5,
        defects: list[Defect] | None = None, workers: int = 1) -> dict:
    """失敗ごとの見つけた率と、正常な回に出る警告。"""
    base = hits(m, checks)
    todo = DEFECTS if defects is None else defects
    if workers > 1:  # 失敗どうしは独立なので分けて流す（fork で材料を写さずに渡す）
        global _JOB
        _JOB = (m, checks, base, todo, seeds)
        with multiprocessing.get_context("fork").Pool(workers) as pool:
            rows = pool.map(_job, range(len(todo)), chunksize=1)
    else:
        rows = [_try(m, checks, base, d, seeds) for d in todo]
    tried = [r for r in rows if r["tried"] and not r["limit"]]
    return {"rows": rows, "clean": {k: v for k, v in base.items() if v},
            "kinds": len(tried), "kinds_found": sum(r["found"] == r["tried"] for r in tried),
            "tried": sum(r["tried"] for r in tried), "found": sum(r["found"] for r in tried)}


_JOB: tuple = ()


def _job(i: int) -> dict:
    m, checks, base, todo, seeds = _JOB
    return _try(m, checks, base, todo[i], seeds)


def report(r: dict) -> list[str]:
    out = []
    for x in r["rows"]:
        if not x["tried"]:
            out.append(f"－ {x['label']}（試せない: {x['skipped']}）")
            continue
        if x["limit"]:
            out.append(f"限界 {x['label']} {x['found']}/{x['tried']}（{x['limit']}）")
            continue
        mark = "✅" if x["found"] == x["tried"] else ("△" if x["found"] else "❌")
        out.append(f"{mark} {x['label']} {x['found']}/{x['tried']}" + (f"（{'・'.join(x['by'])}）" if x["by"] else ""))
    out.append(f"見つけた失敗 {r['kinds_found']}/{r['kinds']} 種類（{r['found']}/{r['tried']} 回）")
    warnings = [f"{k}: {h}" for k, v in r["clean"].items() for h in v]
    out.append(f"正常な回に出た警告 {len(warnings)} 件")
    return out + [f"  {w}" for w in warnings[:30]]


def load(lock: Path, audio: Path | None = None, clip: Path | None = None, spec: Path | None = None,
         post: Path | None = None, opening: float = 0.0) -> Material:
    short = None
    if clip:  # 映像の失敗は短い区間で試す
        short = Path(tempfile.mkdtemp(prefix="qc_")) / "clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "120", "-t", str(CLIP_SECONDS), "-i", str(clip),
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(short)],
                       check=True)
    return Material(lock=json.loads(lock.read_text(encoding="utf-8")), audio=pcm(audio) if audio else None, clip=short,
                    spec=json.loads(spec.read_text(encoding="utf-8")) if spec else {},
                    post=post.read_text(encoding="utf-8") if post else "", opening=opening)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="わざと失敗を入れて、点検が見つけるかを測る")
    p.add_argument("--lock", type=Path, required=True)
    for name in ("audio", "clip", "spec", "post", "json"):
        p.add_argument(f"--{name}", type=Path)
    p.add_argument("--old", action="store_true", help="試験台を作る前からあった点検だけで測る")
    p.add_argument("--opening", type=float, default=0.0, help="投稿文のチャプターが OP 込みのとき、その長さ（秒）")
    p.add_argument("--seeds", type=int, default=5)
    a = p.parse_args(argv)
    r = run(load(a.lock, a.audio, a.clip, a.spec, a.post, a.opening), OLD if a.old else {**OLD, **qc_rules.CHECKS}, a.seeds,
            workers=os.cpu_count() or 1)
    print("\n".join(report(r)))
    if a.json:
        a.json.write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0 if r["kinds_found"] == r["kinds"] else 1


if __name__ == "__main__":
    sys.exit(main())
