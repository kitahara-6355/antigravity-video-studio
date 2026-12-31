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
_STAFF = re.compile(r"これでいい(かな|ですか|でしょうか)|こんな感じ(で|でいい|$)")
_OK_LINE = re.compile(r"(^|[\s　\n。?？!！])(オッケー|OK|ＯＫ)(です)?[!！。]?$", re.IGNORECASE)
STAFF_GAP, STAFF_MAX = 1.5, 20.0   # 段取りの確かめのやり取りを、前後の間（秒）で切り出す。これより長ければ候補にしない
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


def staff_talk(segments: list[dict], ranges: list | None = None) -> list[dict]:
    """本編の途中の段取りの確かめ（「こんな感じ。これでいいかな？」「オッケー」）をカットの候補にする。

    第2回では、揮毫の用意の 9.6 秒がこれだった。人が切った所のうち、機械が残したのはここだけ（2026-12-24）。
    話の中の「オッケーって言ったら」は、行の終わりの「オッケー」ではないので拾わない。
    前後の間は、無音を詰める前の素材の秒（``ranges``）で見る。"""
    from subtitle_engine import review_sheet
    at = [(review_sheet.source_time(float(s["start"]), ranges or []), review_sheet.source_time(float(s["end"]), ranges or []))
          for s in segments]
    out = []
    for i, s in enumerate(segments):
        if not _OK_LINE.search(s["text"].strip()):
            continue
        a = b = i
        while a > 0 and at[a][0] - at[a - 1][1] < STAFF_GAP:
            a -= 1
        while b + 1 < len(segments) and at[b + 1][0] - at[b][1] < STAFF_GAP:
            b += 1
        if at[b][1] - at[a][0] > STAFF_MAX:
            continue
        if any(_STAFF.search(x["text"].replace("\n", "")) for x in segments[a:i + 1]):
            out.append({"from_i": a, "to_i": b, "rec": "cut", "auto": True,
                        "why": "本編の途中の、段取りの確かめのやり取り（自動の候補）"})
    return out


def merge_cuts(reading_cuts: list[dict], auto: list[dict]) -> list[dict]:
    """Claude の候補を先に、重ならない自動の候補を後に足す。"""
    out = list(reading_cuts)
    for a in auto:
        if all(a["to_i"] < c["from_i"] or a["from_i"] > c["to_i"] for c in out):
            out.append(a)
    return out


def build(sidecar: dict, sheet: dict, reading: dict, answers: dict, tokens: list | None = None,
          people: list[tuple[str, str]] | None = None,
          titles: list[str] | None = None, words: list[str] | None = None) -> tuple[dict, dict, dict]:
    """(新しい字幕の sidecar, 新しい確認の控え, 何をしたかの集計) を返す。people は台本の（名前, 名字）、titles は肩書き、words は大切な言葉。"""
    from subtitle_engine import review_sheet, tidy

    segs = copy.deepcopy(sidecar["segments"])
    # 候補の無い印（音声認識とだけ比べた控え）もある
    flags = {f["i"]: {"options": [], **copy.deepcopy(f)} for f in sheet.get("flags") or []}
    items = {x["i"]: x for x in reading.get("items", [])}
    glossary = reading.get("glossary", [])
    log = {"fix_claude": [], "ok_claude": [], "fix_relisten": [], "ok_relisten": [], "asked": [], "para": [],
           "glossary": [], "punct": [], "split": []}
    cuts = merge_cuts(merge_cuts(reading.get("cuts", []), auto_cuts(segs)), staff_talk(segs, sidecar.get("ranges")))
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
    log["names"] = tidy.names(segs, people or [], titles)
    log["words"] = tidy.spelling(segs, words or [], medical=any(re.search("病院|医", t) for t in titles or []))
    log["even"] = tidy.even(segs)
    log["heads"] = tidy.heads(segs)
    log["paced"] = tidy.pace(segs)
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


CUT_PAD = 0.3
MID_PAD = 0.5


def remove_spans(ranges: list, spans: list[tuple[float, float]]) -> list[list[float]]:
    """出力の時間 ``spans`` を、素材の残す区間 ``ranges`` から抜く（出力の時間は区間を順につないだ秒）。"""
    out, t = [], 0.0
    for a, b in ranges:
        a, b = float(a), float(b)
        seg_out = [(t, t + b - a)]
        for x, y in sorted(spans):
            nxt = []
            for p, q in seg_out:
                if y <= p or x >= q:
                    nxt.append((p, q))
                    continue
                if x > p:
                    nxt.append((p, x))
                if y < q:
                    nxt.append((y, q))
            seg_out = nxt
        out += [[round(a + p - t, 3), round(a + q - t, 3)] for p, q in seg_out if q - p > 0.01]
        t += b - a
    return out


def apply_marks(sidecar: dict, marks: list[dict]) -> tuple[dict, dict]:
    """人の朱入れの印を当てる。``fix`` は字幕を置き換え、``cut`` は字幕 ``cap``〜``cutTo`` を区間ごと抜く。

    切る所は、前の字幕の終わり（から 0.3 秒）〜次の字幕の出だし（の 0.3 秒前）まで。途中のカットは字幕の前後
    0.5 秒までに留める（字の無い間＝揮毫などを食わない）。後ろの字幕の時刻は詰める。
    返り値は (新しい sidecar, 記録)。
    """
    segs = [dict(s) for s in sidecar["segments"]]
    total = sum(float(b) - float(a) for a, b in sidecar.get("ranges") or [])
    log = {"fixed": [], "ok": [], "cuts": []}
    for m in marks:
        if m.get("fix") and not m.get("cut"):
            text = re.sub(r"(?<=[0-9])[ 　]+(?=[年月日歳回])", "", m["fix"].strip())
            segs[m["cap"]]["text"] = re.sub(r"[ 　]+", "　", text)
            log["fixed"].append(m["cap"])
        elif m.get("state") == "ok":
            log["ok"].append(m["cap"])
    spans = []
    drop = set()
    for m in sorted((m for m in marks if m.get("cut")), key=lambda m: m["cap"]):
        i, j = m["cap"], m.get("cutTo", m["cap"])
        s0, e1 = float(segs[i]["start"]), float(segs[j]["end"])
        head, tail = i == 0, j >= len(segs) - 1
        a = 0.0 if head else min(s0, float(segs[i - 1]["end"]) + CUT_PAD)
        b = total if tail else max(e1, float(segs[j + 1]["start"]) - CUT_PAD)
        if not head and not tail:  # 途中のカットは字の無い間（揮毫など）を食わない
            a, b = max(a, s0 - MID_PAD), min(b, e1 + MID_PAD)
        spans.append((a, b))
        drop |= set(range(i, j + 1))
        log["cuts"].append({"from": i, "to": j, "s": round(a, 3), "e": round(b, 3), "sec": round(b - a, 2)})
    out_segs = []
    for k, s in enumerate(segs):
        if k in drop:
            continue
        shift = sum(b - a for a, b in spans if b <= float(s["start"]) + 1e-6)
        out_segs.append(dict(s, start=round(float(s["start"]) - shift, 3), end=round(float(s["end"]) - shift, 3)))
    from subtitle_engine import tidy
    ranges = remove_spans(sidecar.get("ranges") or [], spans)
    if spans:  # 切った後に残った、字幕の無い一瞬の映像（第2回は最後に 0.15 秒残った）
        ranges, log["slivers"] = tidy.slivers(ranges, out_segs)
    out = dict(sidecar, segments=out_segs, ranges=ranges)
    if sidecar.get("gone"):   # 外した字幕の控えも同じだけ詰める（ずれると、前後の字幕でくり返している言葉を欠落と数える）
        kept = [g for g in sidecar["gone"] if not any(a <= float(g.get("start", 0)) < b for a, b in spans)]
        out["gone"] = [dict(g, **{k: round(float(g[k]) - sum(b - a for a, b in spans if b <= float(g[k]) + 1e-6), 3)
                                  for k in ("start", "end") if k in g}) for g in kept]
    out.pop("cut_points", None)
    try:
        import edit_standards
    except ImportError:
        from backend import edit_standards
    log["across"] = tidy.across(out["segments"], edit_standards.cuts_of(out)) if out["ranges"] else []
    log["seconds_before"] = round(total, 2)
    log["seconds_after"] = round(sum(b - a for a, b in out["ranges"]), 2)
    return out, log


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
    ap.add_argument("--karte", default="",
                    help="見る人の好みカルテ（backend.soul.taste_karte build の出力）。候補の並びと既定の答えを付ける")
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
    if a.karte:  # 決めるのは人。カルテは要確認の候補の並びと既定の答え（default）を変えるだけ
        try:
            from soul import taste_karte
        except ImportError:  # pragma: no cover
            from backend.soul import taste_karte
        sh = taste_karte.apply_to_sheet(json.loads(Path(a.karte).read_text(encoding="utf-8")), sh)
    Path(a.out_sidecar).write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
    Path(a.out_sheet).write_text(json.dumps(sh, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    Path(a.out_log).write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(log["stats"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
