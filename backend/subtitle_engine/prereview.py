"""人に見せる前の仕上げ — 字幕の確認を始める前に、機械と Claude で直せる所を直しておく。

2026-12-08 北原さん「なるべく手作業を減らしたい。第1回で決めたルールの再適用で、もっと
クオリティを上げた状態でチェックを開始したい」。第2回の最初の確認用は、決まり（edit_standards）
の点検で S01 が 1 枚・S10 が 16 枚残り、機械の要確認が 110 か所あった。

書き出しの字幕（``*.subtitles.json``）に、次を順に当てて、新しい字幕と確認の控えを作る:

1. Claude の通し読み（``reading``）: ``fix`` は直して入れる、``ok`` は要確認を外す、``ask`` は聞き直しの
   答えで決める、``para`` は意訳案を候補に足す（入れない）。台本の名前・肩書は ``glossary`` で全体に当てる
2. 聞き直し（``relisten`` の答え）: 確かな答え（``conf`` が ``SURE`` 以上で、候補のどれかを選んだ）は
   入れる（Claude が答えを見て怪しいと判じた所は ``noauto`` で人に回す）。字幕のままが確か（pick 0）なら要確認を外す。それ以外は候補を並べて人に聞く
3. 決まり S01（句読点・…を出さない）と S10（7 秒を超えて出る 2 行の字幕を、2 行目の頭を話した所で
   2 枚に分ける。時刻は音声認識の字の時刻、無ければ字数で配る）
4. カットの候補（``reading.cuts`` と ``auto_cuts`` の見つけた分）を控えに ``cuts`` として載せる
   （入れない。人が「切る・残す」を選ぶ）。決まり S32: 撮り直す前のオープニングと「オッケーです」の後の
   撮影外のやり取りは、機械が自動で候補に出す
5. 決まり S33: 意訳案は候補に足すだけで、字幕には入れない（入れるかどうかは人が決める）

AI は呼ばない（聞き直しは ``relisten`` が先に済ませておく）。
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path

SURE = 0.85
MAX_SHOW_SEC = 7.0
MIN_PART_SEC = 1.2
_PUNCT = re.compile(r"[、。]|\.\.\.+|…+")


def _lines(text: str) -> str:
    return text.replace("｜", "\n")


def strip_punct(text: str) -> str:
    out = _PUNCT.sub("　", text)
    out = re.sub("　{2,}", "　", out)
    return "\n".join(line.strip("　 ") for line in out.split("\n"))


def apply_glossary(text: str, glossary: list[dict]) -> str:
    for g in glossary:
        if g.get("only_with") and g["only_with"] not in text:
            continue
        for w in g.get("wrong", []):
            text = text.replace(w, g["term"])
    return text


def _norm(ch: str) -> str:
    try:
        from subtitle_engine.aligner import norm_char
        return norm_char(ch)
    except Exception:  # noqa: BLE001
        return ch


def split_time(seg: dict, tokens: list | None) -> float:
    """2 行目の頭を話した時刻（出力の秒）。音声認識の字から探し、無ければ字数で配る。"""
    a, b = float(seg["start"]), float(seg["end"])
    first, second = seg["text"].split("\n", 1)
    head = [_norm(c) for c in second.replace("　", "")[:2]]
    if tokens:
        window = [(c, t) for c, t in tokens if a <= t <= b]
        for k in range(len(window) - 1):
            if [_norm(window[k][0]), _norm(window[k + 1][0])] == head and window[k][1] - a >= MIN_PART_SEC:
                return float(window[k][1])
    n1 = len(first.replace("　", ""))
    n2 = len(second.replace("　", ""))
    return a + (b - a) * n1 / max(n1 + n2, 1)


def split_long(segments: list[dict], tokens: list | None) -> tuple[list[dict], dict[int, list[int]]]:
    """S10。返り値は (字幕, 元の番号 → 新しい番号の列)。"""
    out, where = [], {}
    for k, s in enumerate(segments):
        dur = float(s["end"]) - float(s["start"])
        if dur > MAX_SHOW_SEC and "\n" in s["text"]:
            t = split_time(s, tokens)
            t = min(max(t, float(s["start"]) + MIN_PART_SEC), float(s["end"]) - MIN_PART_SEC)
            first, second = s["text"].split("\n", 1)
            where[k] = [len(out), len(out) + 1]
            out.append(dict(s, text=first, end=round(t, 3)))
            out.append(dict(s, text=second, start=round(t, 3)))
        else:
            where[k] = [len(out)]
            out.append(dict(s))
    return out, where


_OPENING = re.compile(r"始まりました|始まります")
_GREETING = re.compile(r"こんにちは|こんばんは")
_COUNT = re.compile(r"^[\s　]*([0-9０-９一二三四五]\s*　?){2,}[\s　]*$|よーい|スタート")
_OK_END = re.compile(r"^(はい[\s　]*)?(オッケー|OK|ＯＫ|カット)(です)?[!！]?$", re.IGNORECASE)
OPENING_SPAN = 0.3   # 頭から全体の 3 割の中でオープニングを探す
ENDING_SPAN = 0.3    # 終わりから全体の 3 割の中で「オッケーです」を探す


def auto_cuts(segments: list[dict]) -> list[dict]:
    """S32。撮り直す前のオープニングと、「オッケーです」の後のやり取りをカットの候補にする（入れない）。"""
    if not segments:
        return []
    t0, t1 = float(segments[0]["start"]), float(segments[-1]["end"])
    total = max(t1 - t0, 1e-6)
    flat = [s["text"].replace("\n", "") for s in segments]
    out = []
    starts = [i for i, t in enumerate(flat)
              if _OPENING.search(t) and float(segments[i]["start"]) - t0 <= total * OPENING_SPAN]
    if len(starts) >= 2:
        last = starts[-1]
        k = last
        while k - 1 >= 0 and float(segments[last]["start"]) - float(segments[k - 1]["start"]) <= 6 \
                and _GREETING.search(flat[k - 1]) and k - 1 > starts[-2]:
            k -= 1
        if k > 0:
            out.append({"from_i": 0, "to_i": k - 1, "rec": "cut", "auto": True,
                        "why": f"撮り直す前のオープニング（{len(starts) - 1}回分）"
                               + ("とカウント" if any(_COUNT.search(flat[j]) for j in range(k)) else "")
                               + f"。本番のオープニングは「{flat[k][:16]}」から（自動の候補）"})
    for i, t in enumerate(flat):
        if float(segments[i]["start"]) - t0 >= total * (1 - ENDING_SPAN) and _OK_END.match(t.replace("　", "").strip()):
            if i < len(segments) - 1:
                out.append({"from_i": i, "to_i": len(segments) - 1, "rec": "cut", "auto": True,
                            "why": "「オッケーです」の後の撮影外のやり取り。おまけとして残す手もあります（自動の候補）"})
            break
    return out


def merge_cuts(reading_cuts: list[dict], auto: list[dict]) -> list[dict]:
    """Claude の候補を先に、重ならない自動の候補を後に足す。"""
    out = list(reading_cuts)
    for a in auto:
        if all(a["to_i"] < c["from_i"] or a["from_i"] > c["to_i"] for c in out):
            out.append(a)
    return out


def build(sidecar: dict, sheet: dict, reading: dict, answers: dict, tokens: list | None = None) -> tuple[dict, dict, dict]:
    """(新しい字幕の sidecar, 新しい確認の控え, 何をしたかの集計) を返す。"""
    from subtitle_engine import review_sheet

    segs = copy.deepcopy(sidecar["segments"])
    flags = {f["i"]: copy.deepcopy(f) for f in sheet.get("flags") or []}
    items = {x["i"]: x for x in reading.get("items", [])}
    glossary = reading.get("glossary", [])
    log = {"fix_claude": [], "ok_claude": [], "fix_relisten": [], "ok_relisten": [], "asked": [], "para": [],
           "glossary": [], "punct": [], "split": []}
    cuts = merge_cuts(reading.get("cuts", []), auto_cuts(segs))
    cut_rec = set()
    for c in cuts:
        if c.get("rec") == "cut":
            cut_rec |= set(range(c["from_i"], c["to_i"] + 1))

    new_flags: dict[int, dict] = {}
    for i, s in enumerate(segs):
        x = items.get(i)
        f = flags.get(i)
        opts = list((f or {}).get("options", []))
        if x and x["act"] == "fix":
            s["text"] = _lines(x["text"])
            log["fix_claude"].append(i)
            f = None
        elif x and x["act"] == "ok":
            log["ok_claude"].append(i)
            f = None
        elif x and x["act"] == "ask":
            ans = answers.get(str(i)) or {}
            asked_opts = ans.get("options") or []
            pick, conf = ans.get("pick", -1), float(ans.get("conf") or 0)
            sure = "error" not in ans and conf >= SURE and not x.get("noauto")
            if sure and pick == 0:
                log["ok_relisten"].append(i)
                f = None
            elif sure and 1 <= pick <= len(asked_opts):
                s["text"] = _lines(asked_opts[pick - 1])
                log["fix_relisten"].append(i)
                f = None
            else:
                log["asked"].append(i)
                heard = ans.get("heard", "")
                why = (f"聞き直し（{ans.get('model', '')}・確からしさ {conf:.1f}）: 「{heard}」"
                       if "error" not in ans else "聞き直しに失敗")
                if x.get("note"):
                    why += f"／メモ: {x['note']}"
                f = {"i": i, "score": 5, "why": why, "by": ["聞き直し"], "tier": 1, "options": opts}
                if heard and heard.replace("　", "") != s["text"].replace("\n", "").replace("　", ""):
                    f["options"].append({"t": heard, "by": ["聞き直し"]})
                if ans.get("para"):
                    f["options"].append({"t": _lines(ans["para"]), "by": ["意訳案（聞き直し）"]})
        if x and x.get("para"):
            f = f or {"i": i, "score": 3, "why": "意訳案があります（そのままでもよい）", "by": ["意訳案"], "tier": 1, "options": []}
            f["options"].append({"t": _lines(x["para"]), "by": ["意訳案（Claude）"]})
            log["para"].append(i)
        before = s["text"]
        s["text"] = apply_glossary(s["text"], glossary)
        if s["text"] != before:
            log["glossary"].append(i)
        before = s["text"]
        s["text"] = strip_punct(s["text"])
        if s["text"] != before:
            log["punct"].append(i)
        if f is not None and i not in cut_rec:
            for o in f["options"]:
                o["t"] = strip_punct(apply_glossary(o["t"], glossary))
            new_flags[i] = f

    segs, where = split_long(segs, tokens)
    log["split"] = [k for k, v in where.items() if len(v) > 1]
    out_sidecar = dict(sidecar, segments=segs)
    out_sheet = review_sheet.export(out_sidecar, sheet.get("run", ""), sheet.get("label", ""), sheet.get("video", ""))
    out_sheet["flags"] = []
    for i, f in sorted(new_flags.items()):
        f = dict(f, i=where[i][0])
        out_sheet["flags"].append(f)
    caps = out_sheet["captions"]
    out_sheet["cuts"] = []
    for n, c in enumerate(cuts):
        a, b = caps[where[c["from_i"]][0]], caps[where[c["to_i"]][-1]]
        out_sheet["cuts"].append({"id": f"cut{n + 1}", "s": a["s"], "e": b["e"], "first": a["i"], "last": b["i"],
                                  "rec": c.get("rec", "ask"), "why": c["why"],
                                  **({"auto": True} if c.get("auto") else {})})
    stats = {k: len(v) for k, v in log.items()}
    stats["flags_before"] = len(flags)
    stats["flags_after"] = len(out_sheet["flags"])
    return out_sidecar, out_sheet, {"stats": stats, "log": log}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="確認を始める前に、直せる所を直した字幕と確認の控えを作る")
    ap.add_argument("--sidecar", required=True)
    ap.add_argument("--sheet", required=True)
    ap.add_argument("--reading", required=True)
    ap.add_argument("--answers", default="")
    ap.add_argument("--asr", default="", help="音声認識のキャッシュ（_align_rz_）。S10 の分け目に使う")
    ap.add_argument("--out-sidecar", required=True)
    ap.add_argument("--out-sheet", required=True)
    ap.add_argument("--out-log", required=True)
    ap.add_argument("--overlay", action="store_true",
                    help="確認用の動画に字幕を焼かない（画面が字幕を重ねる）。直した字と焼いた字が食い違わない")
    a = ap.parse_args(argv)
    sidecar = json.loads(Path(a.sidecar).read_text(encoding="utf-8"))
    sheet = json.loads(Path(a.sheet).read_text(encoding="utf-8"))
    reading = json.loads(Path(a.reading).read_text(encoding="utf-8"))
    answers = json.loads(Path(a.answers).read_text(encoding="utf-8")) if a.answers and Path(a.answers).is_file() else {}
    tokens = None
    if a.asr:
        from subtitle_engine import aligner
        tokens = aligner.to_output(aligner.cached_tokens(a.asr), sidecar.get("ranges") or [])
    sc, sh, log = build(sidecar, sheet, reading, answers, tokens)
    if a.overlay:
        sh["overlay"] = True
    Path(a.out_sidecar).write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
    Path(a.out_sheet).write_text(json.dumps(sh, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    Path(a.out_log).write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(log["stats"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
