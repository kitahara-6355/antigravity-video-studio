"""今回の OP（名場面3つ）の候補を、字幕から出す（D14・AI なし・0円）。

第1回（v72）の OP は「つかみ → 書いている所 → 書いた字を見せる所」の3つ（各 4〜8 秒）。第2回 v1 は人が字幕から
選び、書いている所が抜けた（12-11 と v1 で選び方も違った）。ここでは第1回の型の3つの枠ごとに候補を出し、
既定は各枠の1番目。人が変えたいときだけ候補から選ぶ（2026-12-17 北原さん「候補を作って選ぶ」）。

- つかみ: ゲストの話のうち、聞き手が「すごい」などとだけ返した所（第1回: 剣閃が「鬼滅の刃」で使われている）、
  聞き手の「アドバイス」「大事」「座右の銘」などの問いへの答え（第2回: 偉そうな医者にならんこと）。
  冒頭の名乗り・揮毫の場面・終わりの挨拶は除く
- 書いている所: 揮毫の場面のうち、見せる言葉の前の一番長い無言の終わり 5 秒（第1回 1828.5〜1833.4）。
  書きながら話した回は、見せる言葉の直前 5 秒
- 見せる所: 「見せて」の頼みの次の字幕から 5 秒まで（第1回「『縁』の字ができました」・第2回「じゃーん」）。
  頼みが無ければ見せる言葉の字幕

秒は本編の秒（固定の字幕の秒）。使い方（リポジトリ直下で）::

    python -m backend.program_package.highlights 固定.lock.json [--n 5]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from backend.program_package import kigou

REACTION = re.compile(r"^(すごい|凄い|すご|すごっ|すごーい|素晴らしい|さすが|えー|へー|へえ|ほー|ほお|びっくり|かっこいい|格好いい)"
                      r"(です|ですね|ですねえ|ね|ねえ|な|なあ|！|!|。|、|\s|　)*$")
ASK = re.compile(r"アドバイス|座右の銘|大事|大切|一番|忘れられない|きっかけ|秘訣|伝えたい|メッセージ")
ANSWER_WORD = re.compile(r"大事|大切|こと(じゃな|やな|です|だ|が)|一生懸命|一番")
BACKCHANNEL = re.compile(r"^(はい|うん|ええ|ああ|あー|なるほど|そうですか|そうですね|そう|へえ|ほう|ふーん)+"
                         r"[、。！？!?　\s]*$")
QUESTION = re.compile(r"(？|\?|とか|ですか|ますか|か)[　\s]*$")  # 問いの字幕は答えにしない
NUMBER = re.compile(r"[0-9０-９]|[一二三四五六七八九十百千]+(万|億|年|人|枚|冊|本)|万|億")
SHOW = re.compile(r"見せて(いただ|もら|くだ|下さ)")
PAD = 0.25          # 字幕の前後に足す秒（第1回の切り方）
MAX_CUT = 8.0       # 1つの名場面の長さの上限
WRITE_CUT = 4.9     # 書いている所の長さ（第1回）
SHOW_CUT = 5.5      # 見せる所の長さの上限
QUIET = 4.0         # これ以上だれも話さなければ「無言」
INTRO = 60.0        # 冒頭の名乗りの間はつかみにしない
OUTRO = 120.0       # 終わりの挨拶の間もつかみにしない


def _text(s: dict) -> str:
    return str(s.get("text", "")).replace("\\n", "\n").strip()


def _plain(s: dict) -> str:
    return re.sub(r"[\s　\n]", "", _text(s))


def _cut(a: float, b: float) -> list[float]:
    return [round(max(0.0, a), 2), round(b, 2)]


def _backchannel(s: dict) -> bool:
    return bool(BACKCHANNEL.match(_plain(s)))


def _weight(text: str) -> tuple[int, list[str]]:
    """言葉の重み: 固有の名前（「」）・数・言い切り。"""
    rank, why = 0, []
    if "「" in text:
        rank += 2
        why.append("固有の名前")
    if NUMBER.search(text):
        rank += 1
        why.append("数")
    if ANSWER_WORD.search(text):
        rank += 1
        why.append("言い切り")
    return rank, why


def _grow(segments: list[dict], i: int, a: float, keep) -> float:
    """i 番の字幕の後ろへ、keep を満たす字幕（相づちは越える）を MAX_CUT 秒まで足した終わりの秒。"""
    b = float(segments[i]["end"])
    for r in segments[i + 1: i + 5]:
        if float(r["end"]) - a + 2 * PAD > MAX_CUT:
            break
        if _backchannel(r):
            continue
        if not keep(r):
            break
        b = float(r["end"])
    return b


def hooks(segments: list[dict], spans: list[dict], n: int = 5) -> list[dict]:
    """つかみの候補。{cut, why, text, rank}（rank が高い順）。"""
    if not segments:
        return []
    end = float(segments[-1]["end"])
    busy = [(sp["body"][0] - 30, sp["body"][1] + 40) for sp in spans]  # 揮毫と見せる所はほかの枠

    def free(t: float) -> bool:
        return INTRO <= t <= end - OUTRO and not any(x <= t <= y for x, y in busy)

    out = []
    for j, r in enumerate(segments):
        # 1) 聞き手が「すごい」などとだけ返した所: その前の話（相づちは越える）から、返しの後の言い直しまで
        if REACTION.match(_plain(r)):
            k = j - 1
            while k >= 0 and _backchannel(segments[k]):
                k -= 1
            if k < 0 or not free(float(segments[k]["start"])):
                continue
            if len(_plain(segments[k])) < 10 and k > 0 and not _backchannel(segments[k - 1]):
                k -= 1  # 短い言い切りは、一つ前の字幕から
            a = float(segments[k]["start"])
            b = _grow(segments, j, a, lambda x: "？" not in _text(x) and "?" not in _text(x))
            text = " ".join(_text(x) for x in segments[k:j + 3] if float(x["end"]) <= b + 0.01)
            w, why = _weight(text)
            out.append({"cut": _cut(a - PAD, b + PAD), "rank": 3 + w + (len(_plain(segments[k])) >= 12),
                        "why": "・".join([f"聞き手が「{_text(r)}」と返した", *why]), "text": _text(segments[k])})
        # 2) 聞き手の問い（アドバイス・大事・座右の銘など）への答え
        elif j and free(float(r["start"])) and not QUESTION.search(_text(r)) and not _backchannel(r):
            k = j - 1
            while k >= 0 and _backchannel(segments[k]):
                k -= 1
            if k < 0 or not ASK.search(_text(segments[k])):
                continue
            a = float(r["start"])
            b = _grow(segments, j, a, lambda x: bool(ANSWER_WORD.search(_text(x))))
            w, why = _weight(" ".join(_text(x) for x in segments[j:j + 4] if float(x["end"]) <= b + 0.01))
            out.append({"cut": _cut(a - PAD, b + PAD), "rank": 2 + w,
                        "why": "・".join(["聞き手の問いへの答え", *why]), "text": _text(r)})
    out.sort(key=lambda c: (-c["rank"], c["cut"][0]))
    picked: list[dict] = []
    for c in out:  # 近すぎる候補は1つに
        if all(abs(c["cut"][0] - p["cut"][0]) > 20 for p in picked):
            picked.append(c)
    return picked[:n]


def writing(segments: list[dict], spans: list[dict]) -> list[dict]:
    """書いている所の候補（場面ごとに1つ）。"""
    out = []
    for sp in spans:
        a0, b0 = sp["body"]
        inside = [s for s in segments if a0 <= float(s["start"]) < b0]
        gaps = []
        prev_end = a0
        for s in inside:
            if float(s["start"]) - prev_end >= QUIET:
                gaps.append((prev_end, float(s["start"])))
            prev_end = max(prev_end, float(s["end"]))
        if b0 - prev_end >= QUIET:
            gaps.append((prev_end, b0))
        if gaps:
            g = max(gaps, key=lambda x: x[1] - x[0])
            # 書き終わりの後、話し始めの直前まで（第1回は話し始めの 0.6 秒前で切った）
            end = g[1] - 0.6
            out.append({"cut": _cut(max(g[0], end - WRITE_CUT), end), "why": f"揮毫の中の無言 {g[1] - g[0]:.0f} 秒の終わり",
                        "text": ""})
        else:
            end = b0 - 0.5
            out.append({"cut": _cut(max(a0, end - WRITE_CUT), end), "why": "書きながら話した回: 見せる言葉の直前",
                        "text": ""})
    return out


def showing(segments: list[dict], spans: list[dict]) -> list[dict]:
    """見せる所の候補（場面ごとに1つ）。"""
    out = []
    for sp in spans:
        b0 = sp["body"][1]
        after = [s for s in segments if float(s["start"]) >= b0 - 0.1 and float(s["start"]) <= b0 + 30]
        ask = next((i for i, s in enumerate(after) if SHOW.search(_text(s))), None)
        if ask is not None and ask + 1 < len(after):
            first = after[ask + 1]
            why = "「見せて」の次"
        else:
            first = next((s for s in segments if float(s["start"]) >= b0 - 0.1), None)
            if first is None:
                continue
            why = "見せる言葉"
        a = float(first["start"])
        b = float(first["end"])
        for s in segments:  # 続く字幕も、合わせて SHOW_CUT 秒まで
            if float(s["start"]) > b + 0.5:
                if float(s["start"]) <= b + 0.6 and float(s["end"]) - a + 2 * PAD <= SHOW_CUT:
                    b = float(s["end"])
                continue
            if float(s["start"]) > a and float(s["end"]) - a + 2 * PAD <= SHOW_CUT:
                b = max(b, float(s["end"]))
        out.append({"cut": _cut(a - PAD, b + PAD), "why": why, "text": _text(first)})
    return out


def propose(lock: dict, n: int = 5) -> dict:
    """3つの枠の候補と、既定（各枠の1番目）の cuts。"""
    segs = sorted(lock.get("segments") or [], key=lambda s: float(s["start"]))
    spans, _ = kigou.find_spans(segs)
    slots = {"つかみ": hooks(segs, spans, n), "書いている所": writing(segs, spans), "見せる所": showing(segs, spans)}
    cuts = [c[0]["cut"] for c in slots.values() if c]
    missing = [k for k, c in slots.items() if not c]
    return {"slots": slots, "cuts": cuts, "missing": missing,
            "note": "名場面: 第1回の型（つかみ→書いている所→見せる所）の各枠の1番目。変えるときは opening_candidates から選ぶ"
                    + (f"。候補が無い枠: {'・'.join(missing)}（人が決める）" if missing else "")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="OP の名場面の候補を字幕から出す")
    ap.add_argument("lock")
    ap.add_argument("--n", type=int, default=5)
    a = ap.parse_args(argv)
    r = propose(json.loads(Path(a.lock).read_text(encoding="utf-8")), a.n)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if not r["missing"] else 2


if __name__ == "__main__":
    sys.exit(main())
