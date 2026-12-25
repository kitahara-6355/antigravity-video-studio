"""概要欄のチャプターが YouTube の決まりに合っているかを確かめる（AI を呼ばない）。

YouTube がチャプターとして扱う条件: 最初が 0:00・3つ以上・どれも10秒以上・時刻が増えていく。
加えて、動画の長さを超えないこと。

使い方::

    python -m backend.program_package.chapters 投稿パッケージ.txt --duration 2558.37
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

LINE = re.compile(r"^\s*((?:\d+:)?\d{1,2}:\d{2})\s+(\S.*)$")


def seconds(stamp: str) -> int:
    n = 0
    for part in stamp.split(":"):
        n = n * 60 + int(part)
    return n


def parse(text: str) -> list[tuple[int, str]]:
    return [(seconds(m.group(1)), m.group(2).strip()) for m in map(LINE.match, text.splitlines()) if m]


def problems(chapters: list[tuple[int, str]], duration: float) -> list[str]:
    out = []
    if len(chapters) < 3:
        out.append(f"チャプターが {len(chapters)} 個（3つ以上が要る）")
    if chapters and chapters[0][0] != 0:
        out.append("最初が 0:00 ではない")
    ends = [t for t, _ in chapters[1:]] + [duration]
    for (t, title), end in zip(chapters, ends):
        if end <= t:
            out.append(f"{title}: 時刻が前より後ろになっていない")
        elif end - t < 10:
            out.append(f"{title}: {end - t:.0f} 秒しかない（10秒以上が要る）")
        if t >= duration:
            out.append(f"{title}: 動画の長さを超えている")
    return out


LEAD = re.compile(r"^(はい|じゃあ|では|それでは|さて|今日は|ここで)")
LEAD_BACK = 15.0   # 話の頭の言葉（はい・じゃあ・今日は など）を、目印の字幕から何秒さかのぼって探すか
ASK_BEFORE = 300.0  # 揮毫の頼みの何秒前までを「大切にしている言葉」の前置きと見るか


def stamp(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def _head(segs: list[dict], i: int) -> float:
    """目印の字幕 i から、話の頭（はい・じゃあ・今日は…で始まる字幕）までさかのぼる。無ければ目印そのもの。"""
    at = float(segs[i]["start"])
    for j in range(i - 1, -1, -1):
        st = float(segs[j]["start"])
        if at - st > LEAD_BACK:
            break
        if LEAD.match(str(segs[j].get("text", "")).replace("\n", "")):
            return st
    return at


THANKS = re.compile(r"ありがとうございました")
ACK = re.compile(r"^(分かりました|わかりました|なるほど)[、。！!　\s]*$")
OUTRO = re.compile(r"^(本日のゲストは|今日のゲストは|それでは最後に|最後に)")
END_BACK = 60.0  # 最後のお礼から何秒さかのぼって、締めの話の頭を探すか


def ending(segments: list[dict]) -> float | None:
    """締めの話の頭（エンディングの章）の秒。最後の「ありがとうございました」から 60 秒さかのぼり、
    相づちだけの字幕（分かりました）の所、無ければ「本日のゲストは」の所。見つからなければ None。

    第2回は 17:42（「分かりました」の後に美麗さんの締めの言葉）で人の章と同じ。第1回はクラウドの照らし（E1）で確かめる。"""
    segs = [s for s in segments if "start" in s]
    last = next((i for i in range(len(segs) - 1, -1, -1) if THANKS.search(str(segs[i].get("text", "")))), None)
    if last is None:
        return None
    at = float(segs[last]["start"])
    back = [j for j in range(last - 1, -1, -1) if at - float(segs[j]["start"]) <= END_BACK]
    for pat in (ACK, OUTRO):
        hit = next((j for j in back if pat.match(str(segs[j].get("text", "")).replace("\n", "").strip())), None)
        if hit is not None:
            return float(segs[hit]["start"])
    return None


def skeleton(segments: list[dict], word: str = "", word_kind: str = "") -> list[tuple[float, str]]:
    """番組の型で毎回ある章（オープニング・大切にしている言葉・座右の銘・揮毫）の秒を、字幕から出す。

    第1回・第2回の人の章と同じ所に立つ（第2回は 4 つとも秒が同じ）。話題の章は字幕を読んで人か Claude が足す
    （program-package）。エンディングは締めの話の頭（``ending``）。"""
    from backend.program_package import kigou
    out: list[tuple[float, str]] = [(0.0, "オープニング・ゲスト紹介")]
    segs = [s for s in segments if "start" in s]
    spans, _ = kigou.find_spans(segs)
    if not spans:
        return out
    ask, reveal_at = spans[0]["from"], float(spans[0]["body"][1])
    # 同じ言い回しが前にもあれば、見せる言葉にいちばん近い方（find_spans が選んだ頼み）
    ai = next((i for i in range(len(segs) - 1, -1, -1) if float(segs[i]["start"]) < reveal_at
               and str(segs[i].get("text", "")).replace("\n", "") == ask), None)
    if ai is None:
        return out
    ask_at = float(segs[ai]["start"])
    first = next((i for i, s in enumerate(segs) if ask_at - ASK_BEFORE <= float(s["start"]) < ask_at - 30
                  and kigou.REQUEST.search(str(s.get("text", "")))), None)
    if first is not None:
        out.append((_head(segs, first), f"大切にしている言葉「{word}」" if word else "大切にしている言葉を書いていただく"))
    if word_kind == "座右の銘" and word:
        mi = next((i for i, s in enumerate(segs) if ask_at - ASK_BEFORE <= float(s["start"]) < ask_at
                   and "座右の銘" in str(s.get("text", ""))), None)
        if mi is not None:
            out.append((_head(segs, mi), f"座右の銘は「{word}」"))
    k = ai
    if word:  # 頼みの直前に言葉を言っていれば、そこから（第2回「その先生の気持ちを込めた『一生懸命』という字を」）
        k = next((j for j in range(ai - 1, -1, -1) if ask_at - float(segs[j]["start"]) <= 10
                  and word in str(segs[j].get("text", ""))), ai)
    out.append((float(segs[k]["start"]), f"揮毫「{word}」" if word else "揮毫"))
    end = ending(segs)
    if end is not None and end > out[-1][0] + 10:
        out.append((end, "エンディング"))
    return sorted(set(out))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="チャプターが YouTube の決まりに合うか")
    p.add_argument("text")
    p.add_argument("--duration", type=float, required=True, help="動画の長さ（秒）")
    a = p.parse_args(argv)
    chapters = parse(Path(a.text).read_text(encoding="utf-8"))
    bad = problems(chapters, a.duration)
    for b in bad:
        print("NG", b)
    print(f"チャプター {len(chapters)} 個: {'合っています' if not bad else '直してください'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
