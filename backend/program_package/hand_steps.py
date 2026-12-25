"""手元の場面から、手順の区切りと名前を付ける（AI の API は呼ばない・0円）。

- 区切り: 紙の上で「もう紙の色に戻らなくなった時刻」を画素ごとに測ると、線が書かれた時刻が分かる。
  線の書かれない間（筆が次の線へ動いている間）が、画と画の境目になる
- 名前: 題の字（「米の書き方」の米）の筆順を KanjiVG（CC BY-SA 3.0・https://kanjivg.tagaini.net/）で引き、
  点・横・縦・はらいの並びから「点をふたつ」「横と縦」「左右にはらう」のように付ける。
  字の形のデータそのものは配らない・動画にも入れない。引けない・合わないときは「書きはじめ・まんなか・しあげ」
- 同じ字を別の角度からも撮っているときは、角度ごとに分け、画の数と境目がよく合う1つだけに付ける

時刻は下書きに入るので、違うときは下書きで直せる。
"""
from __future__ import annotations

import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FPS = 10
SIZE = (320, 180)
CUT = 22.0            # コマ全体の明るさの差（平均）がこれを超えたら、撮る角度が変わった
QUIET = 3             # 線の書かれないコマがこれだけ続けば境目（画の数が分からないとき）
FIT = 0.6             # 筆順の長さの割合とこれだけ合えば、名前を付けてよい
BURST = 0.05          # 1コマで画面のこれだけが暗くなったら、線ではなく場面の変わり目
INK_LEAST = 150       # 書かれた画素がこれより少ない場面は、字を書いていないとみなす
URL = "https://raw.githubusercontent.com/KanjiVG/kanjivg/master/kanji/{:05x}.svg"
CACHE = Path.home() / ".cache" / "avs" / "kanjivg"
_HAN = r"[一-龥々]"
_TITLE = (re.compile(rf"「({_HAN})」"), re.compile(rf"(?<!{_HAN})({_HAN})(?:を書|の書き方|という字|の字)"))


@dataclass
class Take:
    """1つの角度で撮った、字を書く場面。times は境目（素材の秒。画の数＋1 個）。"""
    start: float
    end: float
    times: list[float]
    score: float


# ─── 線が書かれた時刻 ──────────────────────────────────────

def ink_times(rgb: np.ndarray) -> np.ndarray:
    """コマごとの、新しく書かれた画素の数。rgb は (コマ, 縦, 横, 3)。"""
    n = len(rgb)
    last = np.full(rgb.shape[1:3], -1)
    for i, x in enumerate(rgb):                      # 長い場面でもメモリを使いすぎないよう、1コマずつ見る
        paper = (x.mean(axis=2) > 120) & (np.ptp(x, axis=2) < 40)      # 肌は色が付いているので紙と分かる
        last[paper] = i
    ink = np.median(rgb[-5:].mean(axis=3) < 70, axis=0) > 0.5
    # 終わりの5コマで初めて暗くなった所は、線ではなく筆や影
    seen = last[ink & (last >= 0) & (last < n - 5)]
    return np.bincount(seen, minlength=n)


def _smooth(hist: np.ndarray) -> np.ndarray:
    """ごく少ない画素は、縁のにじみとみなして 0 にする。"""
    least = max(2.0, hist.sum() * 0.0012)
    return np.where(hist < least, 0, hist)


def _start(a: int, b: int) -> int:
    """次の画の始まり。間の終わりの少し手前（筆が動き出す所）。"""
    return max((a + b) // 2, b - 3)


def borders(hist: np.ndarray, lengths: list[float] | None = None) -> tuple[list[int], float]:
    """画の境目のコマ（始まりと終わりを含む）と、当てはまりのよさ（0〜1）。

    lengths（画ごとの長さ）が分かれば、書かれた量の割合が筆順の長さの割合に近く、
    書かれない間も長い分け方を選ぶ。筆や手で隠れて間が見えにくい所も、量の割合で決まる。
    """
    h = _smooth(hist)
    on = np.flatnonzero(h)
    if len(on) == 0:
        return [], 0.0
    gaps = [(int(a + 1), int(b)) for a, b in zip(on, on[1:]) if b - a > 1]
    first, last = int(on[0]), int(on[-1]) + 1
    if not lengths:
        return [first, *(_start(a, b) for a, b in gaps if b - a >= QUIET), last], 0.5
    n = len(lengths)
    # 続けて書いて間が空かない所は、書かれる量がいったん減る谷も境目の候補にする
    low = [(i, i) for i in range(first + 1, last - 1) if 0 < h[i] <= h[i - 1] and h[i] < h[i + 1]]
    gaps = sorted(gaps + low)
    if len(gaps) < n - 1:
        return [], 0.0
    total, ink = sum(lengths), np.concatenate([[0], np.cumsum(h)]) / h.sum()
    ends = [(first, first), *gaps, (last, last)]
    best = {(0, 0): (0.0, [0])}                      # (何画まで, どの間で終わったか) → (ずれ, 選んだ間)
    for k, length in enumerate(lengths, 1):
        for j in range(k, len(ends)):
            if (j == len(ends) - 1) != (k == n):     # 最後の画だけが最後まで使う
                continue
            found = []
            for i in range(k - 1, j):
                if (k - 1, i) in best:
                    cost, path = best[k - 1, i]
                    off = abs(float(ink[ends[j][0]] - ink[ends[i][1]]) - length / total)
                    quiet = 0.0 if k == n else 0.012 * min(ends[j][1] - ends[j][0], 8)
                    found.append((cost + off - quiet, [*path, j]))
            if found:
                best[k, j] = min(found, key=lambda f: f[0])
    path = best[n, len(ends) - 1][1]
    marks = [first, *(_start(*ends[i]) for i in path[1:-1]), last]
    off = sum(abs(float(ink[ends[j][0]] - ink[ends[i][1]]) - length / total)
              for i, j, length in zip(path, path[1:], lengths))
    return marks, max(0.0, 1.0 - off)


def cuts_of(rgb: np.ndarray) -> list[int]:
    small = rgb[:, ::6, ::6].mean(axis=3)
    jump = np.abs(np.diff(small, axis=0)).mean(axis=(1, 2))
    return [int(i) + 1 for i in np.flatnonzero(jump > CUT)]


def takes(rgb: np.ndarray, start: float, lengths: list[float] | None = None) -> list[Take]:
    edges, out = [0, *cuts_of(rgb), len(rgb)], []
    parts = list(zip(edges, edges[1:]))
    while parts:
        a, b = parts.pop(0)
        if b - a < FPS * 2:
            continue
        hist = ink_times(rgb[a:b])
        if hist.max() > BURST * rgb.shape[1] * rgb.shape[2]:       # 溶けるように次の場面へ変わった所で分ける
            m = a + int(hist.argmax())
            parts[:0] = [(a, m - 4), (m + 6, b)]
            continue
        if hist.sum() < INK_LEAST:
            continue
        marks, score = borders(hist, lengths)
        out.append(Take(round(start + a / FPS, 2), round(start + b / FPS, 2),
                        [round(start + (a + m) / FPS, 2) for m in marks], score))
    return out


# ─── 画の名前 ─────────────────────────────────────────────

def char_of(title: str) -> str | None:
    for rule in _TITLE:
        m = rule.search(title)
        if m:
            return m.group(1)
    return None


def strokes_of(char: str, cache: Path = CACHE) -> list[tuple[str, float]] | None:
    """画の（種類, 長さ）の並び。種類は点・横・縦・左・右・他。引けなければ None。"""
    path = cache / f"{ord(char):05x}.svg"
    if not path.exists():
        try:
            with urllib.request.urlopen(URL.format(ord(char)), timeout=20) as r:
                body = r.read()
        except (urllib.error.URLError, OSError):
            return None
        cache.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    return parse_strokes(path.read_text(encoding="utf-8"))


_KIND = {"㇔": "点", "㇐": "横", "㇀": "横", "㇑": "縦", "㇚": "縦", "㇒": "左", "㇏": "右"}
PLAIN = ["書きはじめ", "まんなか", "しあげ"]      # 筆順が分からないときの名前
SHORT = 24.0          # これより短い左はらいは、見た目が点（109 の枠の中の長さ）


def parse_strokes(svg: str) -> list[tuple[str, float]]:
    out = []
    for kind, path in re.findall(r'<path id="[^"]*"[^>]*?kvg:type="([^"]*)"[^>]*? d="([^"]*)"', svg):
        name, length = _KIND.get(kind[:1], "他"), _length(path)
        if name == "左" and length < SHORT:
            name = "点"
        out.append((name, length))
    return out


def _length(path: str) -> float:
    """画の長さ（曲がりの節をつないだ長さ）。C・c・S・s だけを読む（KanjiVG の画はこの4つ）。"""
    x = y = total = 0.0
    began = False
    for cmd, body in re.findall(r"([MmCcSs])([^MmCcSs]*)", path):
        nums = [float(v) for v in re.findall(r"-?\d*\.?\d+", body)]
        step = {"m": 2, "c": 6, "s": 4}[cmd.lower()]
        for i in range(0, len(nums) - step + 1, step):
            dx, dy = nums[i + step - 2], nums[i + step - 1]
            nx, ny = (x + dx, y + dy) if cmd.islower() else (dx, dy)
            total += ((nx - x) ** 2 + (ny - y) ** 2) ** 0.5 if began else 0.0
            x, y, began = nx, ny, True
    return total


_FAMILY = {"点": "点", "横": "線", "縦": "線", "左": "はらい", "右": "はらい", "他": "他"}
_COUNT = {1: "ひとつ", 2: "ふたつ", 3: "みっつ", 4: "よっつ"}


def groups(kinds: list[str], most: int = 3) -> list[tuple[int, int]]:
    """続いた画を most 個までの手順にまとめる。同じ仲間（点どうし・線どうし・はらいどうし）を離さない。"""
    n = len(kinds)
    want = min(most, n)
    best: dict[tuple[int, int], tuple[float, list[tuple[int, int]]]] = {(0, 0): (0.0, [])}
    for i in range(1, n + 1):
        for k in range(1, want + 1):
            found = []
            for j in range(i):
                if (j, k - 1) in best:
                    cost, parts = best[j, k - 1]
                    mix = len({_FAMILY[x] for x in kinds[j:i]}) - 1
                    found.append((cost + 10 * mix + (i - j) ** 2 / n, [*parts, (j, i)]))
            if found:
                best[i, k] = min(found, key=lambda f: f[0])
    return min((best[n, k] for k in range(1, want + 1) if (n, k) in best), key=lambda f: f[0])[1]


def name_of(kinds: list[str], first: int) -> str:
    """手順の名前。first は字の中で何画目から始まるか（1 から）。"""
    kindset, n = set(kinds), len(kinds)
    if kindset == {"点"}:
        return f"点を{_COUNT.get(n, f'{n}つ')}"
    if kindset <= {"横", "縦"}:
        if len(kindset) == 2:
            return "横と縦" if kinds[0] == "横" else "縦と横"
        return f"{kinds[0]}を{n}本" if n > 1 else f"{kinds[0]}をまっすぐ"
    if kindset == {"左", "右"}:
        return "左右にはらう"
    if kindset == {"左"}:
        return "左へはらう"
    if kindset == {"右"}:
        return "右へはらう"
    return f"{first}画目" if n == 1 else f"{first}〜{first + n - 1}画目"


# ─── 下書きへ ─────────────────────────────────────────────

def label(rgb: np.ndarray, start: float, title: str = "", names: list[str] | None = None,
          strokes: list[tuple[str, float]] | None = None) -> list[dict]:
    """手元の場面を角度ごとに分け、いちばんはっきり測れた1つに手順を付ける。"""
    if strokes is None:
        char = char_of(title)
        strokes = strokes_of(char) if char else None
    kinds = [k for k, _ in strokes or []]
    found = takes(rgb, start, [n for _, n in strokes or []] or None)
    out = [{"kind": "hand", "start": t.start, "end": t.end} for t in found]
    if not found:
        return out
    at = max(range(len(found)), key=lambda i: (found[i].score, -i))
    marks = found[at].times
    if kinds and found[at].score >= FIT:
        parts = groups(kinds, len(names) if names else 3)
        labels = names if names and len(names) == len(parts) else [name_of(kinds[a:b], a + 1) for a, b in parts]
        steps = [{"at": marks[a], "text": t} for (a, _), t in zip(parts, labels)]
    else:                                             # 筆順が分からない・合わないとき。画の番号は書かない
        plain = takes(rgb, start)[at].times or [found[at].start, found[at].end]
        if names and len(names) > len(plain) - 1:     # 測れた間より名前が多いときは、等分で付ける
            each = (plain[-1] - plain[0]) / len(names)
            plain = [round(plain[0] + each * k, 2) for k in range(len(names) + 1)]
        size = min(len(names) if names else len(PLAIN), max(1, len(plain) - 1))
        labels = names if names and len(names) == size else [PLAIN[0], *PLAIN[1:][1 - size:]][:size]
        steps = [{"at": plain[(len(plain) - 1) * k // size], "text": t} for k, t in enumerate(labels)]
    out[at]["steps"] = steps
    return out


def read(material: str | Path, start: float, end: float) -> np.ndarray:
    import subprocess
    from backend.program_package import vision
    vw, vh, _ = vision.probe(Path(material))
    w, h = SIZE if vw >= vh else SIZE[::-1]
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
                        "-i", str(material), "-vf", f"fps={FPS},scale={w}:{h}:flags=area", "-f", "rawvideo",
                        "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(-1, h, w, 3)
