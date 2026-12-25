"""揮毫の門: 字を書く場面（揮毫）の途中にカットや短い声の字幕が入っていないかを、固定（lock）から確かめる（AI なし・0円）。

S20（2026-10-14 北原さん「字を書く場面は全部残す」）を、無言の長さだけでなく言葉からも守る。
第1回の久木田さんは黙って書いたので「10 秒以上だれも話さない所」で場面と分かった。第2回の上野先生は
書きながら話したので場面と分からず、揮毫の途中に 5 秒のカットが入り、「あっ」の字幕も出た（2026-12-16 北原さん）。

見つけ方（字幕の言葉から）:
- 始まり: 見せる言葉の直前の、書いてもらう頼み（「書いていただきたい」「書いてもらえ」「揮毫をお願い」）の字幕の終わり + 準備の余裕 ``grace`` 秒
  （筆を取る・紙を置く所は詰めてよい。第2回で北原さんが通した v2 は、頼みの 9 秒後からつながっている）
- 終わり: その後の最初の見せる言葉（「書きました」「書けました」「できました」「じゃーん」）の字幕の始まり

確かめること:
- 揮毫の区間の中で素材が切られている（ranges のすき間がある）→ NG
- 揮毫の区間の中の、言葉にならない短い声（「あっ」「うん」など）の字幕 → NG
- 頼みはあるのに見せる言葉が見つからない → 要確認（黙って通さない）

使い方（リポジトリ直下で）::

    python -m backend.program_package.kigou check 固定.lock.json [--span 本編の秒 本編の秒] [--json]

終了コード: 0 = 問題なし、1 = NG あり、2 = 要確認あり（NG なし）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from itertools import pairwise
from pathlib import Path

REQUEST = re.compile(r"書いて(いただき|いただけ|いただく|もらい|もらお|もらえ|ください|下さい)|揮毫を(お願い|して)")
# 「今書いていただいたんですけど」（書いた後）は頼みではない
REVEAL = re.compile(r"書きました|書けました|できました|出来ました|じゃーん|ジャーン|完成です")
INTERJECTION = re.compile(r"^(あっ|あ|うん|ああ|えっ|お|おお|おっ|よし|はい|ん|んー|えー|うーん)[、。！？!?　\s]*$")
GRACE_SEC = 10.0      # 頼みの後、準備として詰めてよい秒
MAX_SCENE_SEC = 900.0  # 頼みからこの秒までに見せる言葉が無ければ要確認
MIN_GAP_SEC = 0.05     # これより短い ranges のすき間はカットと見なさない（書き出しの丸め）


def body_to_raw(ranges: list[list[float]], t: float) -> float:
    """本編（固定で残した区間をつないだもの）の秒を、素材の秒に直す。"""
    acc = 0.0
    for a, b in ranges:
        if t <= acc + (b - a):
            return a + (t - acc)
        acc += b - a
    a, b = ranges[-1]
    return b


def raw_to_body(ranges: list[list[float]], x: float) -> float | None:
    acc = 0.0
    for a, b in ranges:
        if a <= x <= b:
            return acc + (x - a)
        acc += b - a
    return None


def cuts(ranges: list[list[float]]) -> list[tuple[float, float, float]]:
    """素材の中で切った所: (切った素材の始まり, 終わり, 本編での位置)。"""
    out, acc = [], 0.0
    for (a, b), (c, _d) in pairwise(ranges):
        acc += b - a
        if c - b > MIN_GAP_SEC:
            out.append((b, c, acc))
    return out


def find_spans(segments: list[dict], grace: float = GRACE_SEC) -> tuple[list[dict], list[dict]]:
    """字幕（本編の秒）から揮毫の区間を探す。返り値は (区間, 要確認)。

    見せる言葉の直前の頼み（いちばん近いもの）から数える。前の方で「今日は書いていただくんですが」と
    先に話しただけの所を始まりにしない（第2回は 10 分前にあった）。
    """
    spans, unsure = [], []
    asked = None
    for s in segments:
        text = str(s.get("text", "")).replace("\n", "")
        if asked is not None and float(s["start"]) - float(asked["end"]) > MAX_SCENE_SEC:
            unsure.append({"at": float(asked["end"]),
                           "why": f"揮毫の頼み「{asked['text']}」の後に、見せる言葉が見つからない"})
            asked = None
        if REVEAL.search(text) and asked is not None:
            spans.append({"body": [round(float(asked["end"]) + grace, 3), float(s["start"])],
                          "from": str(asked["text"]).replace("\n", ""), "to": text})
            asked = None
        elif REQUEST.search(text):
            asked = s
    if asked is not None:
        unsure.append({"at": float(asked["end"]),
                       "why": f"揮毫の頼み「{str(asked['text']).replace(chr(10), '')}」の後に、見せる言葉が見つからない"})
    if spans:  # 揮毫の場面が見つかっていれば、その前の「書いてください」は昔話（第1回の広告の撮影の話）
        unsure = [u for u in unsure if u["at"] > spans[-1]["body"][1]]
    return spans, unsure


def check(lock: dict, spans: list[dict] | None = None, grace: float = GRACE_SEC) -> dict:
    ranges = [[float(a), float(b)] for a, b in lock["ranges"]]
    segments = lock.get("segments") or []
    unsure: list[dict] = []
    if spans is None:
        spans, unsure = find_spans(segments, grace)
    ng = []
    for sp in spans:
        a, b = sp["body"]
        if b <= a:
            continue
        for ra, rb, at in cuts(ranges):
            if a < at < b:
                ng.append({"kind": "cut", "at": round(at, 2), "raw": [round(ra, 2), round(rb, 2)],
                           "why": f"揮毫の途中で素材を {rb - ra:.1f} 秒切っている（本編 {at:.1f} 秒）"})
        for s in segments:
            st, en = float(s["start"]), float(s["end"])
            text = str(s.get("text", "")).replace("\n", "").strip()
            if a <= st and en <= b + 0.01 and INTERJECTION.match(text):
                ng.append({"kind": "voice", "at": round(st, 2), "text": text,
                           "why": f"揮毫の途中の短い声「{text}」を字幕にしている（本編 {st:.1f} 秒）"})
    return {"spans": spans, "ng": ng, "unsure": unsure}


TIMED = ("segments", "gone", "estimated")   # 本編の秒を持つ並び（字幕・外した字幕の控え・最初の聞き取り）


def mend(side: dict) -> tuple[dict, list[str]]:
    """揮毫の途中のカットを戻し（後ろの字幕の時刻をその分ずらす）、短い声の字幕を消す。直した所の説明も返す。

    第2回は人が見つけて手で戻した（2026-12-17）。決まりどおりに直せる所なので、人に聞かずに直す。"""
    side = {**side, "ranges": [[float(a), float(b)] for a, b in side.get("ranges") or []],
            **{k: [dict(s) for s in side.get(k) or []] for k in TIMED if k == "segments" or k in side}}
    said: list[str] = []
    if not side["ranges"]:
        return side, said
    while cut := next((x for x in check(side)["ng"] if x["kind"] == "cut"), None):
        at, (gone_from, gone_to) = cut["at"], cut["raw"]
        k = next(i for i, (_, b) in enumerate(side["ranges"]) if abs(b - gone_from) < 0.02)
        size = side["ranges"][k + 1][0] - side["ranges"][k][1]
        side["ranges"][k:k + 2] = [[side["ranges"][k][0], side["ranges"][k + 1][1]]]
        for s in (x for name in TIMED for x in side.get(name) or []):
            for key in ("start", "end"):
                if key in s and float(s[key]) > at + 0.01 or (key == "start" and float(s[key]) >= at - 0.01):
                    s[key] = round(float(s[key]) + size, 3)
        side.pop("cut_points", None)
        said.append(f"揮毫の途中のカット {size:.1f} 秒を戻した（素材 {gone_from:.1f}〜{gone_to:.1f} 秒）")
    voices = {(x["at"], x["text"]) for x in check(side)["ng"] if x["kind"] == "voice"}
    if voices:
        side["segments"] = [s for s in side["segments"] if (round(float(s["start"]), 2), str(s.get("text", ""))
                                                            .replace("\n", "").strip()) not in voices]
        said.append(f"揮毫の途中の短い声の字幕を {len(voices)} 枚消した")
    return side, said


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="揮毫の途中のカット・短い声の字幕を止める")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("lock")
    c.add_argument("--span", nargs=2, type=float, action="append", help="揮毫の区間（本編の秒）を手で渡す")
    c.add_argument("--grace", type=float, default=GRACE_SEC)
    c.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    lock = json.loads(Path(a.lock).read_text(encoding="utf-8"))
    spans = [{"body": list(s), "from": "指定", "to": "指定"} for s in a.span] if a.span else None
    r = check(lock, spans, a.grace)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        for sp in r["spans"]:
            print(f"揮毫の区間: 本編 {sp['body'][0]:.1f}〜{sp['body'][1]:.1f} 秒（「{sp['from']}」→「{sp['to']}」）")
        for x in r["ng"]:
            print("NG:", x["why"])
        for x in r["unsure"]:
            print("要確認:", x["why"])
        if not r["ng"] and not r["unsure"]:
            print("揮毫の門: 問題なし")
    return 1 if r["ng"] else (2 if r["unsure"] else 0)


if __name__ == "__main__":
    sys.exit(main())
