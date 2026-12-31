"""見せる前の点検の追加分（試験台 ``qc_bench`` で見逃しが分かった所）。AI なし・0円。

線の数字は、公開済みの第1回 v72 の実測に余裕を足して決めた。変えるときは ``qc_bench`` を流し、
見つける率と、正常な回に出る警告の両方を見てから変える。

使い方（リポジトリ直下で）::

    python -m backend.program_package.qc_rules --lock LOCK.json [--audio 本編] [--clip 本編] \\
        [--spec 回の指定.json] [--post 投稿文.txt]

終了コード: 0 = 警告なし、1 = 警告あり。渡さなかった物の点検は「見ていない」と出す。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import pairwise
from pathlib import Path

import numpy as np

RATE = 8000


@dataclass(frozen=True)
class Material:
    """点検にかける1回分。lock 以外は、無ければその点検を飛ばす。"""
    lock: dict
    audio: np.ndarray | None = None       # 本編の音（8kHz・モノラル）
    clip: Path | None = None              # 本編の映像の一部
    spec: dict = field(default_factory=dict)
    post: str = ""
    opening: float = 0.0                  # 投稿文のチャプターが数えている OP の長さ（秒）

    @property
    def segments(self) -> list[dict]:
        return self.lock["segments"]

    @property
    def ranges(self) -> list[list[float]]:
        return self.lock["ranges"]

    @property
    def cuts(self) -> list[float]:
        from backend import edit_standards
        return edit_standards.cuts_of(self.lock)

    @property
    def seconds(self) -> float:
        return sum(b - a for a, b in self.ranges)


def _at(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _flat(text: str) -> str:
    return re.sub(r"[\s　、。？！?!「」]", "", text or "")


def _shown(m: Material) -> list[dict]:
    from backend import edit_standards
    return edit_standards.shown(m.lock)


# ---- 字幕の字 ----

BROKEN_CHARS = re.compile(r"[\ufffd□縺繧ｦ-ﾟ]")
LEFTOVER_MARKS = re.compile(r"[\[\]{}<>\\|_*#=~^]")
BAD_HEAD = re.compile(r"(?:^|\n)[ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮー々」』）、。](?!て)")   # 「って」で始まるのは話し言葉
FILLER = re.compile(r"(?:^|[　\n])(?:えーと|えっと|あのー|えー|んー)(?=[　\n]|$)")
CONNECTIVE = {"それから", "さて", "では", "それでは", "それじゃあ"}
STAGE = re.compile(r"ちょっと切ります|(?:カメラ|録画)(?:を)?(?:止め|回)|撮った？|撮れてる|もう一回撮|カットで(?:す|お願い)|本番(?:です|いき)")
GREETING = re.compile(r"ありがとう|よろしく|お願い|こんにちは")
SPELLINGS = [("僕", "ぼく"), ("私", "わたし")]
SPELLING_MAIN = 5     # 多い方がこの回数以上あるときだけ「混ざっている」と言う
UNSEEN = "見ていない"  # 点検が見られなかったときの、文の頭。合格と区別する


def text_marks(m: Material) -> list[str]:
    out = []
    for s in m.segments:
        t = s.get("text") or ""
        for rule, why in ((BROKEN_CHARS, "文字化け・半角カナ"), (LEFTOVER_MARKS, "記号が残っている"),
                          (BAD_HEAD, "小さい字や記号で行が始まる"), (FILLER, "言いよどみが残っている"),
                          (STAGE, "収録の段取りの声")):
            if rule.search(t):
                out.append(f"{_at(s['start'])} {why} {t!r}")
        if _flat(t) in CONNECTIVE:
            out.append(f"{_at(s['start'])} つなぎ言葉だけの字幕 {t!r}")
        if not t.strip():
            out.append(f"{_at(s['start'])} 空の字幕")
    return out


def same_twice(m: Material) -> list[str]:
    """同じ長い字幕が続く。あいさつは本当に2回言うことがあるので除く。"""
    return [f"{_at(b['start'])} 同じ字幕が続く {b['text']!r}" for a, b in pairwise(_shown(m))
            if a["text"] == b["text"] and len(_flat(a["text"])) >= 8 and not GREETING.search(a["text"])]


def main_spelling(lock: dict) -> tuple[str, str]:
    """この回でいちばんよく出る言葉の、多い書き方と少ない書き方。"""
    text = "".join(s["text"] for s in lock["segments"])
    a, b = max(SPELLINGS, key=lambda p: text.count(p[0]) + text.count(p[1]))
    return (a, b) if text.count(a) >= text.count(b) else (b, a)


def mixed_spelling(m: Material) -> list[str]:
    out = []
    text = "".join(s["text"] for s in m.segments)
    for a, b in SPELLINGS:
        many, few = (a, b) if text.count(a) >= text.count(b) else (b, a)
        if text.count(many) >= SPELLING_MAIN:
            out += [f"{_at(s['start'])} 「{many}」が多い回に「{few}」 {s['text']!r}" for s in m.segments if few in s["text"]]
    return out


def uneven_spelling(m: Material) -> list[str]:
    """同じ言葉の、漢字と仮名・数字の書き方が混ざる所（``tidy.EVEN``。見せる前に道具がそろえるので、人が直した後の残り）。"""
    from backend.subtitle_engine import tidy
    return [f"{_at(s['start'])} 「{many}」が多い回に「{few}」 {s['text']!r}"
            for s, few, many in tidy.uneven(m.segments)]


def names_of(spec: dict) -> list[str]:
    """ゲストと聞き手の名前。"""
    return list(dict.fromkeys(p["name"] for p in spec.get("name_pops", []) if p.get("name")))


def _near_misses(text: str, name: str) -> list[str]:
    """name と1字だけ違う並び。"""
    n = len(name)
    return [w for i in range(len(text) - n + 1) if (w := text[i:i + n]) != name
            and sum(x != y for x, y in zip(w, name, strict=True)) == 1]


def wrong_names(m: Material) -> list[str]:
    """ゲスト・聞き手の名前の1字違い（字幕・飾り・投稿文）。"""
    title = m.spec.get("title") or {}
    names = list(dict.fromkeys([n for n in [title.get("guest"), *names_of(m.spec)] if n and len(n) >= 4]))
    texts = [(_at(s["start"]), _flat(s["text"])) for s in m.segments]
    texts += [("名前のポップ", _flat(p["name"])) for p in m.spec.get("name_pops", []) if p.get("name")]
    texts += [("投稿文", _flat(line)) for line in m.post.splitlines()]
    return [f"{where} 「{name}」の1字違い「{w}」" for where, t in texts for name in names for w in _near_misses(t, name)]


# ---- 字幕の時刻 ----

FAST_CHARS = 18.0     # 1秒に読む字。第1回の最大は 15.8
FAST_MIN = 8          # これより短い字幕は速さを問わない
LONG_SHOWN = 10.0     # 第1回の最長は 8.5 秒


def caption_times(m: Material) -> list[str]:
    out = []
    for s in _shown(m):
        seconds, chars = s["end"] - s["start"], len(_flat(s["text"]))
        if chars >= FAST_MIN and seconds > 0 and chars / seconds > FAST_CHARS:
            out.append(f"{_at(s['start'])} 読めない速さ（1秒に {chars / seconds:.0f} 字） {s['text']!r}")
        if seconds > LONG_SHOWN:
            out.append(f"{_at(s['start'])} {seconds:.0f} 秒出たまま {s['text']!r}")
    for a, b in pairwise(m.segments):
        if b["start"] < a["start"]:
            out.append(f"{_at(b['start'])} 字幕の順番が逆 {b['text']!r}")
        elif a["end"] > b["start"] + 0.02:
            out.append(f"{_at(b['start'])} 前の字幕と {a['end'] - b['start']:.1f} 秒重なる {b['text']!r}")
    return out


STEP = 0.02
ONSET_WINDOWS = 6     # 全編をこの数に分けて測る
ONSET_LAG = 3.0
ONSET_OK = 0.3        # これより大きいずれは警告（第1回は全部 0.0 秒）
ONSET_CLEAR = 2.0     # 山の高さが、ふだんの高さのこの倍に届かなければ「測れない」


def _db(x: np.ndarray) -> np.ndarray:
    """20 ミリ秒ごとの音の大きさ（dB）。"""
    n = int(RATE * STEP)
    rows = x[: len(x) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt(np.mean(rows.astype(np.float64) ** 2, axis=1)) + 1e-9)


def onset_lags(m: Material) -> list[tuple[float, float | None]]:
    """字幕の出だしと、声の立ち上がりのずれ（秒）。正なら声が後＝字幕が早い。測れない窓は None。

    ``sync`` は声の有無と字幕の有無の重なりで測るため、話しっぱなしの対談（第1回は 89% が字幕あり）では
    3か所とも測れなかった。出だしどうしなら、話しっぱなしでも山がはっきり出る。
    """
    e = _db(m.audio)
    rise = np.maximum(0, np.convolve(e, np.r_[np.ones(5), -np.ones(5)] / 5, "same"))
    lags = np.arange(-ONSET_LAG, ONSET_LAG + STEP / 2, STEP)
    starts = np.array([s["start"] for s in m.segments])
    out: list[tuple[float, float | None]] = []
    edges = np.linspace(0, m.seconds, ONSET_WINDOWS + 1)
    for a, b in pairwise(edges):
        q = starts[(starts >= max(a, ONSET_LAG)) & (starts < min(b, m.seconds - ONSET_LAG - 1))]
        if len(q) < 10:
            out.append((float(a), None))
            continue
        k = np.clip(((q[:, None] + lags) / STEP).astype(int), 0, len(rise) - 1)
        height = rise[k].mean(axis=0)
        clear = height.max() >= ONSET_CLEAR * np.median(height)
        out.append((float(a), float(lags[height.argmax()]) if clear else None))
    return out


def caption_sync(m: Material) -> list[str]:
    if m.audio is None:
        return []
    lags = onset_lags(m)
    out = [f"{_at(a)} から、字幕が声より {abs(g):.1f} 秒{'早い' if g > 0 else '遅い'}" for a, g in lags
           if g is not None and abs(g) > ONSET_OK]
    lost = sum(g is None for _, g in lags)
    return out + ([f"字幕と声のずれを測れない所が {lost} か所"] if lost > len(lags) // 2 else [])


LOST_MATCH = 0.25     # 聞き取った文のうち、字幕に残っている割合がこれ未満なら「抜けた」
LOST_NEAR = 4.0
LOST_WIDE = 12.0


def lost_captions(m: Material) -> list[str]:
    """最初に聞き取った文（estimated）が、字幕にも、外した控え（gone）にも無い。

    編集でカットを変えた回は estimated の時刻が本編と合わないので見ない（長さで分かる）。
    """
    heard = m.lock.get("estimated") or []
    if not heard or abs(heard[-1]["end"] - m.segments[-1]["end"]) > 5:
        return [f"{UNSEEN}（最初の聞き取りの控えが無いか、カットの後の時刻と合わない。字幕の無い声の点検が代わりに見る）"]
    kept = [*m.segments, *(m.lock.get("gone") or [])]
    out = []
    for h in heard:
        text = _flat(h["text"])
        if len(text) < 5:
            continue
        near, wide = ("".join(_flat(s.get("text")) for s in kept if s["end"] > h["start"] - far and s["start"] < h["end"] + far)
                      for far in (LOST_NEAR, LOST_WIDE))
        if text in wide:   # 最初の聞き取りの時刻は数秒ずれることがある。同じ文がそのまま出ていれば抜けていない
            continue
        blocks = SequenceMatcher(None, text, near, autojunk=False).get_matching_blocks()
        if sum(b.size for b in blocks if b.size >= 2) / len(text) < LOST_MATCH:
            out.append(f"{_at(h['start'])} 聞き取った文が字幕に無い {h['text']!r}")
    return out


SPEECH_BELOW = 12.0   # 字幕が出ている所の大きさから、これだけ小さい所までを声とみる（dB）
SILENT_CAPTION = 3.5  # 字幕の無い所の声がこの秒を超えたら警告（第1回は揮毫の場面を除き最大 3.2 秒）


def voice_without_caption(m: Material) -> list[tuple[float, float, float]]:
    """声があるのに字幕が無い所（本編の秒の始まり・終わり・声の秒）。"""
    from backend.program_package import kigou
    if m.audio is None:
        return []
    e = _db(m.audio)
    on = np.zeros(len(e), bool)
    for s in m.segments:
        on[int(max(0, s["start"]) / STEP):int(max(0, s["end"]) / STEP) + 1] = True
    if not on.any() or on.all():
        return []
    voice = e > np.median(e[on]) - SPEECH_BELOW
    writing = [s["body"] for s in kigou.find_spans(m.segments, grace=0)[0]]
    edges = np.flatnonzero(np.diff(np.r_[0, (~on).astype(int), 0]))
    out = []
    for a, b in zip(edges[::2], edges[1::2], strict=True):
        seconds = float(voice[a:b].sum() * STEP)
        if seconds > SILENT_CAPTION and not any(x < b * STEP and a * STEP < y for x, y in writing):
            out.append((float(a * STEP), float(b * STEP), seconds))
    return out


def speech_without_caption(m: Material) -> list[str]:
    return [f"{_at(a)} 声が {seconds:.1f} 秒あるのに字幕が無い" for a, _, seconds in voice_without_caption(m)]


# ---- カットと音 ----

SHORTEST_RANGE = 1.0
CUT_IN_VOICE = -30.0  # 継ぎ目の両側ともこれより大きければ、声の途中で切っている（dB）


def cut_list(m: Material) -> list[str]:
    out = []
    for i, (a, b) in enumerate(m.ranges):
        if b - a < SHORTEST_RANGE:
            out.append(f"素材 {_at(a)} の {b - a:.2f} 秒だけの映像が残っている")
        if i and a < m.ranges[i - 1][1] - 0.05:
            out.append(f"素材 {_at(a)} から同じ場面が2回出る（{m.ranges[i - 1][1] - a:.1f} 秒）")
    return out


def cut_in_voice(m: Material) -> list[str]:
    if m.audio is None:
        return []
    e, n = _db(m.audio), 4
    out = []
    for c in m.cuts:
        k = int(c / STEP)
        if n <= k < len(e) - n and min(e[k - n:k].mean(), e[k:k + n].mean()) > CUT_IN_VOICE:
            out.append(f"{_at(c)} 声の途中で切れている")
    return out


DEAD_SECONDS = 0.3
DEAD_BELOW = 15.0     # 部屋の静けさ（下から1%）より、さらにこれだけ小さい所は音が消えている
LEVEL_WINDOW = 180.0
LEVEL_JUMP = 6.0      # 前後3分の声の大きさの差（第1回は最大 3.4 dB）
FLAT_SHARE = 0.001    # いちばん大きい音に張り付いた標本の割合（第1回は 0.00001）


def sound(m: Material) -> list[str]:
    if m.audio is None:
        return []
    out = []
    e = _db(m.audio)
    floor = np.percentile(e[e > -100], 1) if (e > -100).any() else -100
    edges = np.flatnonzero(np.diff(np.r_[0, (e < floor - DEAD_BELOW).astype(int), 0]))
    out += [f"{_at(a * STEP)} 音が {(b - a) * STEP:.1f} 秒消えている" for a, b in zip(edges[::2], edges[1::2], strict=True)
            if (b - a) * STEP >= DEAD_SECONDS]
    rows = [(s["start"], np.median(e[k0:k1])) for s in m.segments
            if (k0 := int(max(0, s["start"]) / STEP)) < (k1 := min(len(e), int(max(0, s["end"]) / STEP) + 1))]
    at, level = np.array([r[0] for r in rows]), np.array([r[1] for r in rows])
    worst = max(((abs(np.median(level[(at >= t - LEVEL_WINDOW) & (at < t)])
                      - np.median(level[(at >= t) & (at < t + LEVEL_WINDOW)])), t)
                 for t in np.arange(LEVEL_WINDOW, m.seconds - LEVEL_WINDOW, 30)
                 if ((at >= t - LEVEL_WINDOW) & (at < t)).any() and ((at >= t) & (at < t + LEVEL_WINDOW)).any()),
                default=(0.0, 0.0))
    if worst[0] > LEVEL_JUMP:
        out.append(f"{_at(worst[1])} の前後で声の大きさが {worst[0]:.0f} dB 違う")
    x = np.abs(m.audio)
    if x.max() > 0 and np.mean(x >= 0.98 * x.max()) > FLAT_SHARE:
        out.append("音が割れている（大きい音の頭がつぶれている）")
    return out


HUM_NOTES = (50, 60, 100, 120, 150, 180, 200, 240)   # 電源の音（Hz）とその倍
HUM_ABOVE = 9.0       # 周りの高さよりこれだけ大きければ「ブーン」（dB。第1回は最大 2.2）
CLICK_NEAR = 0.02     # 継ぎ目からこの秒の内の「プツッ」を見る
CLICK_ABOVE = 6.0     # 周りの波の荒さの何倍か（第1回は字幕の間で最大 3.2・継ぎ目で最大 2.0）
LONG_SILENCE = 2.0    # 揮毫のほかで、声の無い間がこの秒を超えたら確かめる（第1回は最大 1.3 秒）


def hum(m: Material) -> list[str]:
    """静かな1秒ずつ（下から1割）を重ねて、電源の音だけが突き出ていないかを見る。"""
    if m.audio is None or len(m.audio) < 20 * RATE:
        return []
    rows = m.audio[: len(m.audio) // RATE * RATE].reshape(-1, RATE).astype(np.float64)
    level = np.sqrt((rows ** 2).mean(axis=1))
    calm = rows[level <= np.percentile(level, 10)]
    wave = np.median(np.abs(np.fft.rfft(calm * np.hanning(RATE), axis=1)), axis=0) + 1e-12
    out = []
    for f in HUM_NOTES:
        near = np.median(np.r_[wave[f - 12:f - 3], wave[f + 4:f + 13]])
        above = 20 * np.log10(wave[f - 1:f + 2].max() / near)
        if above > HUM_ABOVE:
            out.append(f"電源の「ブーン」という音が入っている（{f} Hz・周りより {above:.0f} dB 大きい）")
    return out


NOISE_UNDER = 20.0    # 声と、声の止まった所の差（dB）。第1回 26・第2回 24。空調ほどの雑音（-36dB）を足すと 17〜18


def noise(m: Material) -> list[str]:
    """空調の「サーッ」。1分ごとに、声とその分でいちばん静かな所の差を取り、真ん中で見る。"""
    if m.audio is None or len(m.audio) < 20 * RATE:
        return []
    e = _db(m.audio)
    voice, part = np.percentile(e, 60), int(60 / STEP)
    rows = [(np.percentile(w, 60), np.percentile(w, 2)) for k in range(0, len(e), part) if len(w := e[k:k + part]) >= part // 3]
    under = float(np.median([v - low for v, low in rows if v > voice - 8]))   # 揮毫のように、ほとんど話さない分は数えない
    return [f"空調などの「サーッ」という音が大きい（声との差 {under:.0f} dB。{NOISE_UNDER:.0f} 以上が目安）"] if under < NOISE_UNDER else []


def clicks(m: Material) -> list[str]:
    """継ぎ目の「プツッ」。波の荒さが、継ぎ目でだけ跳ね上がる。"""
    if m.audio is None:
        return []
    out, near, wide = [], int(CLICK_NEAR * RATE), int(0.1 * RATE)
    for c in m.cuts:
        k = int(c * RATE)
        if k < wide or k + wide > len(m.audio):
            continue
        rough = np.abs(np.diff(m.audio[k - wide:k + wide].astype(np.float64), 2))
        usual = np.percentile(np.r_[rough[: wide - 2 * near], rough[wide + 2 * near:]], 99) + 1e-6
        if rough[wide - near:wide + near].max() > CLICK_ABOVE * usual:
            out.append(f"{_at(c)} 継ぎ目で「プツッ」と鳴る")
    return out


def long_silence(m: Material) -> list[str]:
    from backend.program_package import kigou
    if m.audio is None:
        return []
    e = _db(m.audio)
    writing = [s["body"] for s in kigou.find_spans(m.segments, grace=0)[0]]
    edges = np.flatnonzero(np.diff(np.r_[0, (e < np.median(e) - 15).astype(int), 0]))
    return [f"{_at(a * STEP)} 誰も話さない間が {(b - a) * STEP:.1f} 秒ある" for a, b in zip(edges[::2], edges[1::2], strict=True)
            if (b - a) * STEP > LONG_SILENCE and not any(x < b * STEP and a * STEP < y for x, y in writing)]


TIGHT_GAP = 0.1       # 継ぎ目の前後の間がこの秒より短ければ「詰めた」と数える
TIGHT_SHARE = 0.3     # 詰めた継ぎ目の割合（第1回は 39 か所のうち 6）
TIGHT_MIN = 5


def join_gaps(m: Material) -> list[tuple[float, float]]:
    """継ぎ目ごとの、声の無い間の始まりと終わり（秒）。"""
    e = _db(m.audio)
    voice = np.r_[True, e > np.median(e) - SPEECH_BELOW, True]
    out = []
    for c in m.cuts:
        a = b = min(max(1, int(c / STEP) + 1), len(voice) - 1)
        while not voice[a - 1]:
            a -= 1
        while not voice[b]:
            b += 1
        out.append(((a - 1) * STEP, (b - 1) * STEP))
    return out


def tight_joins(m: Material) -> list[str]:
    if m.audio is None:
        return []
    gaps = join_gaps(m)
    tight = [a for a, b in gaps if b - a < TIGHT_GAP]
    if len(tight) < TIGHT_MIN or len(tight) / len(gaps) <= TIGHT_SHARE:
        return []
    return [f"間を詰めすぎている（継ぎ目 {len(gaps)} か所のうち {len(tight)} か所で息つぎの間が無い。最初は {_at(tight[0])}）"]


THUMP_BAND = (20, 80)  # マイクに息が当たる「ボフッ」の高さ（Hz）
THUMP_RATE = 400
THUMP_STEP = 0.05
THUMP_ABOVE = 12.0    # ふだんの声の大きさより、これだけ大きい低い音（dB）
THUMP_COUNT = 3       # 第1回は 1 回


def thumps(m: Material) -> list[str]:
    if m.audio is None or len(m.audio) < 20 * RATE:
        return []
    k = RATE // THUMP_RATE    # 低い音だけなので、間引いてから測る（全編でもメモリを食わない）
    x = m.audio[: len(m.audio) // k * k].reshape(-1, k).mean(axis=1)
    wave, freq = np.fft.rfft(x), np.fft.rfftfreq(len(x), 1 / THUMP_RATE)
    wave[(freq < THUMP_BAND[0]) | (freq > THUMP_BAND[1])] = 0
    n = int(THUMP_STEP * THUMP_RATE)
    low = np.fft.irfft(wave, len(x))[: len(x) // n * n].reshape(-1, n)
    level = 20 * np.log10(np.sqrt((low ** 2).mean(axis=1)) + 1e-9)
    hit = np.flatnonzero(level > np.median(_db(m.audio)) + THUMP_ABOVE) * THUMP_STEP
    at = [t for i, t in enumerate(hit) if not i or t - hit[i - 1] > 0.5]
    return [f"マイクに息が当たる「ボフッ」が {len(at)} 回（{'・'.join(_at(t) for t in at[:5])}）"] if len(at) >= THUMP_COUNT else []


HISS_RATE = 24000     # サ行の高さは 8kHz の音では測れないので、映像から取り直す
HISS_BAND = (5000, 10000)
VOICE_BAND = (200, 4000)
HISS_ABOVE = 4.0      # サ行の強い所（上から2%）が、ふだんの声より大きい（dB。第1回は -2.0、第2回は -2.8）


def hiss(m: Material) -> list[str]:
    """サ行が耳に刺さらないか。高い音の強い所を、ふだんの声の大きさと比べる。"""
    if m.clip is None:
        return []
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(m.clip), "-vn", "-ac", "1", "-ar", str(HISS_RATE), "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    n = int(HISS_RATE * STEP)
    x = np.frombuffer(raw, np.int16)
    rows, freq, window = x[: len(x) // n * n].reshape(-1, n), np.fft.rfftfreq(n, 1 / HISS_RATE), np.hanning(n)
    if len(rows) < 10 / STEP:
        return []
    levels = []
    for i in range(0, len(rows), 5000):    # 全編でもメモリを食わないように分けて測る
        power = np.abs(np.fft.rfft(rows[i:i + 5000] / 32768 * window, axis=1)) ** 2
        levels.append([power[:, (freq >= a) & (freq < b)].sum(axis=1) for a, b in (HISS_BAND, VOICE_BAND)])
    high, voice = (10 * np.log10(np.concatenate(part) + 1e-9) for part in zip(*levels, strict=True))
    above = np.percentile(high, 98) - np.median(voice[voice > np.median(voice) - SPEECH_BELOW])
    return [f"サ行が刺さる（高い音の強い所が、ふだんの声より {above:.0f} dB 大きい）"] if above > HISS_ABOVE else []


def voiced_moments(m: Material) -> list[float]:
    """声が続いている所の真ん中（秒）。試験台が、声の途中で切る失敗を作るのに使う。"""
    e = _db(m.audio)
    loud = (e > np.percentile(e, 50) - 1).astype(float)
    n = int(1.0 / STEP)
    full = np.convolve(loud, np.ones(n), "same") >= n - 1
    return [float(i * STEP) for i in np.flatnonzero(full) if 60 < i * STEP < m.seconds - 60]


# ---- 映像 ----

BLACK_SECONDS = 0.3   # 第1回の本編に黒いコマは無い
FREEZE_SECONDS = 3.0  # 第1回は動きの少ない所で最長 1.7 秒
SIDE_GAP = 12.0       # 左右の音の差（dB）


def picture(m: Material) -> list[str]:
    if m.clip is None:
        return []
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(m.clip), "-vf",
                        f"blackdetect=d={BLACK_SECONDS}:pix_th=0.10,freezedetect=n=-60dB:d={FREEZE_SECONDS}",
                        "-af", "aformat=channel_layouts=stereo,astats=measure_overall=none:measure_perchannel=RMS_level",
                        "-f", "null", "-"], capture_output=True, text=True, check=True)
    out = [f"{_at(float(a))} {float(d):.1f} 秒黒い"
           for a, d in re.findall(r"black_start:([\d.]+).*?black_duration:([\d.]+)", r.stderr)]
    out += [f"{_at(float(a))} から映像が止まっている" for a in re.findall(r"freeze_start: ([\d.]+)", r.stderr)]
    sides = [float("-inf") if v == "-inf" else float(v) for v in re.findall(r"RMS level dB: (\S+)", r.stderr)]
    if len(sides) == 2 and abs(sides[0] - sides[1]) > SIDE_GAP:
        out.append("音が左右の片側に寄っている")
    return out


def jumps(m: Material) -> list[str]:
    """継ぎ目で顔が跳ぶ所（``qc_picture.jumps``）。"""
    from backend.program_package import qc_picture
    return qc_picture.jumps(m.clip, m.cuts) if m.clip else []


def faces(m: Material) -> list[str]:
    """顔の明るさ・大きさ・位置・ピント・色と、激しい点滅（``qc_picture``）。"""
    from backend.program_package import qc_picture
    return qc_picture.check(m.clip) if m.clip else []


# ---- 飾りと投稿文 ----

TELOP_NEAR = 30.0     # テロップの言葉は、この秒の内で話しているはず
PLACEHOLDER = re.compile(r"\{\w*\}|TODO|TBD|〇〇|○○|××|【仮】|（ここに|未定|XXX")


def overlays(m: Material) -> list[str]:
    """名前のポップとテロップの時刻。画面のどこに置くか（顔・黒い縁）は ``vision.check`` が見る。"""
    rows = [(float(p["at"]), float(p.get("seconds", 7.0)), p["name"]) for p in m.spec.get("name_pops", [])
            if p.get("at") is not None]
    rows += [(float(t["at"]), float(t.get("seconds", 5.0)), t["head"]) for t in m.spec.get("telops", [])]
    rows.sort()
    out = [f"{_at(b[0])} 「{a[2]}」と「{b[2]}」が同時に出る" for a, b in pairwise(rows) if a[0] + a[1] > b[0]]
    out += [f"「{name}」が本編の終わりより後" for at, sec, name in rows if at + sec > m.seconds]
    for t in m.spec.get("telops", []):
        said = _flat("".join(s["text"] for s in m.segments if abs(s["start"] - float(t["at"])) < TELOP_NEAR))
        words = [w for w in re.findall(r"[一-龥々]+|[ァ-ヴー]+|[A-Za-z]+", t["head"]) if len(w) >= 2 or len(t["head"]) <= 3]
        if words and not any(w in said for w in words):
            out.append(f"{_at(float(t['at']))} テロップ「{t['head']}」の言葉を前後で話していない")
    return out


TELOP_SPEED = 7.0     # 補足テロップの1秒の字（Netflix の日本語の上限。第1回は最大 6.2）
TELOP_SHORT = 2.0     # 短い言葉でも、これより早く消さない（秒。第1回は 5 秒）
TELOP_HEAD = 20       # 見出しの字（第1回は最長 15）
TELOP_SHARE = 0.3     # 飾りが出ている時間の割合（第1回は 2%）


def telop_reading(m: Material) -> list[str]:
    """補足テロップが、読み切れる長さと時間か。"""
    out, shown = [], 0.0
    for t in m.spec.get("telops", []):
        seconds, chars = float(t.get("seconds", 5.0)), len(_flat(t["head"])) + len(_flat(t.get("body", "")))
        shown += seconds
        if seconds < TELOP_SHORT or chars / seconds > TELOP_SPEED:
            out.append(f"{_at(float(t['at']))} テロップ「{t['head']}」を読み切れない（{seconds:.1f} 秒に {chars} 字）")
        if len(_flat(t["head"])) > TELOP_HEAD:
            out.append(f"{_at(float(t['at']))} テロップの見出しが長い（{len(_flat(t['head']))} 字）")
    if m.seconds and shown / m.seconds > TELOP_SHARE:
        out.append(f"補足テロップが出すぎている（全体の {shown / m.seconds:.0%}）")
    return out


SAME_PICTURE = 600.0  # 補足テロップも章の替わり目も無いまま続く秒（第1回は最長 463 秒）
OPENING_LONG = 45.0   # 本編が始まるまでの秒（第1回は 34 秒）。離脱の数字を見て詰める


def flow(m: Material) -> list[str]:
    """本題までの長さと、画に変化の無い時間。画角が1つの収録なので、変化は補足テロップで付ける。"""
    out = []
    opening = m.spec.get("opening") or {}
    seconds = sum(b - a for a, b in opening.get("cuts", [])) + float(opening.get("title_seconds", 0))
    if seconds > OPENING_LONG:
        out.append(f"オープニングが {seconds:.0f} 秒ある（本題が遠い）")
    if m.spec.get("telops"):
        at = [0.0, *sorted(float(t["at"]) for t in m.spec["telops"]), m.seconds]
        out += [f"{_at(a)} から {(b - a) / 60:.0f} 分、補足テロップが無く画が変わらない" for a, b in pairwise(at)
                if b - a > SAME_PICTURE]
    return out


OPENING_STILL = 12.0  # オープニングの1場面の長さ（第1回は最長 7.9 秒、第2回は 6.7 秒）
OPENING_WORDS = 0.5   # 最初の場面で字幕が出ている割合（第1回は 0.92。後の場面は揮毫など字の無い画もある）
OPENING_LEVEL = 6.0   # 最初の場面と本編の声の大きさの差（dB。第1回は 2.1）


def opening_scenes(m: Material) -> list[str]:
    """オープニングに選んだ場面が、動くか・字があるか・本編と同じ大きさの声か。"""
    cuts = [(float(a), float(b)) for a, b in (m.spec.get("opening") or {}).get("cuts") or [] if b > a]
    if not cuts:
        return []
    out = [f"オープニングの {_at(a)} の場面が {b - a:.0f} 秒続く（冒頭の画が動かない）" for a, b in cuts if b - a > OPENING_STILL]
    a, b = cuts[0]
    if sum(max(0.0, min(b, s["end"]) - max(a, s["start"])) for s in _shown(m)) / (b - a) < OPENING_WORDS:
        out.append(f"オープニングの最初の場面（{_at(a)}）に字幕がほとんど無い")
    if m.audio is not None:
        e = _db(m.audio)
        floor = np.median(e) - SPEECH_BELOW
        first = e[int(a / STEP):int(b / STEP)]
        if (first > floor).any():
            gap = np.median(first[first > floor]) - np.median(e[e > floor])
            if abs(gap) > OPENING_LEVEL:
                out.append(f"オープニングの最初の場面（{_at(a)}）の声が、本編より {abs(gap):.0f} dB {'大きい' if gap > 0 else '小さい'}")
        else:
            out.append(f"オープニングの最初の場面（{_at(a)}）に声が無い")
    return out


THUMB_CATCH = 20      # サムネの大きい文字の字数（第1回は 14）


def _words(text: str) -> list[str]:
    """意味のある言葉（漢字2字以上・カタカナ3字以上・英字）。"""
    return re.findall(r"[一-龥々]{2,}|[ァ-ヴー]{3,}|[A-Za-z]{3,}", text)


def _thumb(m: Material) -> dict:
    """サムネの指定（回の指定の thumbnail。ファイル名なら読む）。無ければ、kai の回の字（thumb_text）。"""
    spec = m.spec.get("thumbnail") or {}
    if not isinstance(spec, dict):
        path = Path(spec)
        spec = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return spec if spec.get("text") else {**spec, "text": m.spec.get("thumb_text") or {}}


def thumbnail_words(m: Material) -> list[str]:
    """サムネの言葉が、多すぎないか・本編で話しているか・オープニングで触れているか。"""
    text = _thumb(m).get("text") or {}
    catch = "".join(text.get(k, "") for k in ("line1", "line2"))
    if not catch:
        return []
    out = []
    if len(_flat(catch)) > THUMB_CATCH:
        out.append(f"サムネの大きい文字が多い（{len(_flat(catch))} 字）")
    said = _flat("".join(s["text"] for s in m.segments))
    words = _words(catch)
    if words and not any(w in said for w in words):
        out.append(f"サムネの言葉「{'・'.join(words)}」を本編で話していない")
        return out
    cuts = (m.spec.get("opening") or {}).get("cuts")
    if words and cuts:
        early = _flat("".join(s["text"] for s in m.segments if any(s["start"] < b and a < s["end"] for a, b in cuts)))
        if not any(w in early for w in words):
            out.append(f"サムネの言葉「{'・'.join(words)}」がオープニングに出てこない")
    return out


KANJI_NUMBERS = str.maketrans("〇一二三四五六七八九", "0123456789")
COUNTERS = "年|歳|才|回|本|人|万|億|円|分|時間|日|か月|ヶ月|カ月|割|倍|%|％|点|冊|枚"


def _numbers(text: str) -> set[str]:
    """数と単位（「30年」「三〇年」→ 30年）。十や百を使う書き方は読まない。"""
    plain = text.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    plain = re.sub(rf"[〇一二三四五六七八九]+(?={COUNTERS})", lambda w: w[0].translate(KANJI_NUMBERS), plain)
    return {a + b for a, b in re.findall(rf"(\d+)({COUNTERS})", plain)}


def thumbnail_unsaid(m: Material) -> list[str]:
    """サムネの言葉や数のうち、本編で話していない物。大げさ・取り違えの見込みとして知らせる。"""
    text = _thumb(m).get("text") or {}
    catch = "　".join(text.get(k, "") for k in ("line1", "line2"))
    said = _flat("".join(s["text"] for s in m.segments))
    words = [w for w in dict.fromkeys(_words(catch)) if w not in said]
    numbers = sorted(_numbers(_flat(catch)) - _numbers(said))
    return [f"サムネの「{'・'.join([*words, *numbers])}」を、本編では話していない（意味が合っているかを見る）"] if words or numbers else []


TITLE_LONG = 50       # 空白を除いた字。似た対談100本で、よく見られた回ほど短い（第1回・第2回は 43）
TITLE_SHOWN = 40      # 一覧で切れずに見える字


def video_title(m: Material) -> list[str]:
    """動画の題名が長い・一覧で見える所にゲストの名前が無い。"""
    lines = [line.strip() for line in m.post.splitlines()]
    if "■ タイトル" not in lines[:-1]:
        return []
    title = "".join(lines[lines.index("■ タイトル") + 1].split())
    out = [f"題名が長い（{len(title)} 字）"] if len(title) > TITLE_LONG else []
    guest = "".join(((m.spec.get("title") or {}).get("guest") or "").split())
    if guest and guest not in title[:TITLE_SHOWN]:
        out.append(f"題名の最初の {TITLE_SHOWN} 字に、ゲストの名前が無い")
    return out


SAME_WORDS = 0.7      # サムネの字のうち、題名にそのまま続けて出てくる割合


def thumbnail_says_the_title(m: Material) -> list[str]:
    """サムネの大きい文字が、題名と同じ文。並んで出るので、別の事を書くほうが伝わる量が増える。"""
    text, lines = _thumb(m).get("text") or {}, [line.strip() for line in m.post.splitlines()]
    catch = [_flat(text.get(k, "")) for k in ("line1", "line2")]
    if not any(catch) or "■ タイトル" not in lines[:-1]:
        return []
    title = _flat(lines[lines.index("■ タイトル") + 1])
    same = sum(len(c) for c in catch if len(c) >= 2 and c in title)
    shown = "／".join(c for c in catch if c)
    if same >= SAME_WORDS * sum(map(len, catch)):
        return [f"サムネの文字が題名と同じ（{shown}）"]
    words = set(_words("　".join(catch)))
    if len(words) >= 2 and all(w in title for w in words):   # 語順や助詞だけを変えた、同じ中身
        return [f"サムネの言葉が全部、題名にもある（{shown}）。言いかえただけなら、別の事を書く"]
    return []


def left_blank(m: Material) -> list[str]:
    out = [f"投稿文に仮の文が残っている {line.strip()!r}" for line in m.post.splitlines() if PLACEHOLDER.search(line)]
    if m.spec and not (m.spec.get("ending") or {}).get("publish_date"):
        out.append("公開日が決まっていない")
    return out


CHECKS: dict[str, Callable[[Material], list[str]]] = {
    "字幕の字": text_marks, "同じ字幕": same_twice, "書き方の混ざり": mixed_spelling, "書き方のそろい": uneven_spelling, "名前の誤字": wrong_names,
    "字幕の時刻": caption_times, "声とのずれ": caption_sync, "字幕の抜け": lost_captions,
    "字幕の無い声": speech_without_caption, "残した区間": cut_list, "声の途中のカット": cut_in_voice,
    "音": sound, "電源の音": hum, "空調の音": noise, "継ぎ目の音": clicks, "長い間": long_silence, "継ぎ目の間": tight_joins, "マイクの息": thumps,
    "映像": picture, "顔の映り": faces, "顔の跳び": jumps, "サ行": hiss, "テロップの読みやすさ": telop_reading, "飾りの時刻": overlays,
    "話の運び": flow, "冒頭の場面": opening_scenes, "サムネの言葉": thumbnail_words, "サムネの中身": thumbnail_unsaid, "題名": video_title, "サムネと題名": thumbnail_says_the_title, "決め忘れ": left_blank,
}
NEEDS = {"声とのずれ": "audio", "字幕の無い声": "audio", "声の途中のカット": "audio", "音": "audio", "電源の音": "audio", "空調の音": "audio", "継ぎ目の音": "audio",
         "長い間": "audio", "継ぎ目の間": "audio", "マイクの息": "audio", "映像": "clip", "顔の映り": "clip", "顔の跳び": "clip", "サ行": "clip", "テロップの読みやすさ": "spec",
         "名前の誤字": "spec", "飾りの時刻": "spec", "話の運び": "spec", "冒頭の場面": "spec", "サムネの言葉": "spec", "サムネの中身": "spec", "題名": "spec", "サムネと題名": "spec", "決め忘れ": "spec"}


def main(argv: list[str] | None = None) -> int:
    from backend.program_package.compare import pcm
    from backend.program_package.vision import VisionError
    p = argparse.ArgumentParser(description="見せる前の点検（字幕・時刻・カット・音・映像・飾り・投稿文）")
    p.add_argument("--lock", type=Path, required=True)
    for name in ("audio", "clip", "spec", "post"):
        p.add_argument(f"--{name}", type=Path)
    a = p.parse_args(argv)
    m = Material(lock=json.loads(a.lock.read_text(encoding="utf-8")), audio=pcm(a.audio) if a.audio else None,
                 clip=a.clip, spec=json.loads(a.spec.read_text(encoding="utf-8")) if a.spec else {},
                 post=a.post.read_text(encoding="utf-8") if a.post else "")
    count = 0
    for name, check in CHECKS.items():
        if NEEDS.get(name) and getattr(a, NEEDS[name]) is None:
            print(f"－ {name}: 見ていない（--{NEEDS[name]} が無い）")
            continue
        try:
            found = check(m)
        except VisionError as e:
            print(f"－ {name}: 見ていない（{e}）")
            continue
        if found and all(f.startswith(UNSEEN) for f in found):
            print(f"－ {name}: {found[0]}")
            continue
        count += len(found)
        print(f"{'❌' if found else '✅'} {name}" + "".join(f"\n     {f}" for f in found))
    return 1 if count else 0


if __name__ == "__main__":
    sys.exit(main())
