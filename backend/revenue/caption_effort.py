"""人が直した字幕の数 — AI の案と承認した字幕の違いを回ごとに数える（R2.5-C3・AI なし・0円）。

「AI が編集に効いているか」を、回ごとの直しの数で見る。前の回より減っていれば、AI の案が良くなっている。

    python -m backend.revenue.caption_effort measure 案.json 承認.json
    python -m backend.revenue.caption_effort record 案.json 承認.json --episode 1 --day 2025-09-22 --note "..."
    python -m backend.revenue.caption_effort --gate      # 一番新しい回が前の回より減っていれば 0

- 案も承認した字幕も ``segments`` と ``ranges`` を持つ JSON（書き出しの隣の字幕・固定）。時刻は素材の秒に直して比べる
- 数えるのは言葉の違いだけ。空白・改行・句読点と、画面に出さない相づちだけの字幕は数えない
- 切った場面の字幕は「直し」に入れない（カットは別の判断）。承認した版で残した場面だけを比べる
- ``--ear`` に音の聞き取りを渡すと、直した字幕を「聞き取りに近いのは人の版か・案か」で分ける。公開した字幕にも聞き違いや
  言い回しの好みがあり、違いの数がそのまま案の誤りではない（2026-12-29 実測: 仕上げの読み手の案は 100枚あたり
  54・43 枚が違ったが、人の版のほうが聞き取りに近いのは 13・19 枚。機械だけの案の 22・35 枚からは減っている）
- 記録（backend/config/caption_records.json）には数だけを書く。字幕の文と人の名前は書かない（公開リポジトリ）
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from subtitle_engine import review_flags, review_sheet  # noqa: E402

RECORDS = ROOT / "backend" / "config" / "caption_records.json"
STAGES = {"shown": "effort", "machine": "effort_machine", "read": "effort_read"}
SLACK = 0.5   # 残した区間の端のずれ（秒）。区間を少し詰めただけの字幕を「切った」と数えない


def rows(side: dict) -> list[dict]:
    """画面に出す字幕（素材の秒 ``src``・比べる字 ``text``・画面のままの字 ``shown``）。"""
    from subtitle_engine.text_formatter import _omit_words, is_standalone_omittable
    alone = _omit_words("omit_standalone_words")
    out = []
    for s in side.get("segments") or []:
        text = str(s.get("text", "")).strip()
        word = review_flags._IGNORE.sub("", text)
        if not word or (alone and is_standalone_omittable(text, alone)):
            continue
        mid = (float(s["start"]) + float(s["end"])) / 2
        out.append({"src": review_sheet.source_time(mid, side.get("ranges") or []), "text": word, "shown": text})
    return out


CLOSER = 0.02   # 聞き取りとの近さ（0〜1）の差がこれより小さければ、どちらとも言えない


def _near(text: str, heard: str) -> float:
    return difflib.SequenceMatcher(None, text, heard, autojunk=False).ratio()


def _by_ear(draft: str, lines: list[str], touched: set[int], ears: list[str]) -> dict:
    """直した字幕ごとに、聞き取り ``ears`` に近いのが人の版か（案の誤り）、案か。"""
    from subtitle_engine import final_reader
    plan = final_reader.spread(lines, draft)
    heard = [final_reader.spread(lines, review_flags._IGNORE.sub("", e)) for e in ears]
    out = {"approved": 0, "draft": 0, "either": 0, "unheard": 0}
    for k in touched:
        said = [h[k] for h in heard if len(h[k]) >= max(3, len(lines[k]) * 0.6)]
        if not said:
            out["unheard"] += 1
            continue
        gap = sum(_near(lines[k], x) - _near(plan[k], x) for x in said) / len(said)
        out["approved" if gap > CLOSER else "draft" if gap < -CLOSER else "either"] += 1
    return out


def measure(draft: dict, approved: dict, ears: list[str] | None = None) -> dict:
    """AI の案 ``draft`` と、人が承認した ``approved`` の違いの数。

    ``ears`` は素材を通しで聞き取った文（案を作るのに使わなかった物がよい）。渡すと ``by_ear`` に、直した字幕の内訳が付く。"""
    kept = [(float(a) - SLACK, float(b) + SLACK) for a, b in approved.get("ranges") or []]
    ours = rows(approved)
    plan = rows(draft)
    seen = [r for r in plan if not kept or any(a <= r["src"] <= b for a, b in kept)]
    a_text, b_text = "".join(r["text"] for r in seen), "".join(r["text"] for r in ours)
    owner = [i for i, r in enumerate(ours) for _ in r["text"]]
    touched, chars = set(), 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a_text, b_text, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        chars += max(i2 - i1, j2 - j1)
        # 消しただけの所は、そのすぐ後ろの字の字幕（終わりなら最後の字幕）を直したと数える
        touched |= {owner[j] for j in (range(j1, j2) if j2 > j1 else [min(j1, len(owner) - 1)] if owner else [])}
    n = len(ours)
    more = {"by_ear": _by_ear(a_text, [r["text"] for r in ours], touched, ears)} if ears else {}
    return {**more, "captions": n, "changed": len(touched), "chars": chars, "text_length": len(b_text),
            "per_100": round(100 * len(touched) / n, 1) if n else None, "cut_captions": len(plan) - len(seen)}


def load(path: Path = RECORDS) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"episodes": []}


def save(day: str, episode: int, kind: str, facts: dict, path: Path = RECORDS) -> dict:
    """回ごとの記録に ``kind`` の数を足す（同じ回は書き換える）。"""
    book = load(path)
    row = next((e for e in book["episodes"] if e["episode"] == episode), None)
    if row is None:
        row = {"episode": episode, "recorded_on": day}
        book["episodes"] = sorted([*book["episodes"], row], key=lambda e: e["episode"])
    row[kind] = facts
    path.write_text(json.dumps(book, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return row


def gate(book: dict) -> tuple[bool, str]:
    done = [e for e in book["episodes"] if (e.get("effort") or {}).get("per_100") is not None]
    if len(done) < 2:
        return False, f"比べる回が足りません（記録のある回 {len(done)}）"
    old, new = done[-2], done[-1]
    a, b = old["effort"]["per_100"], new["effort"]["per_100"]
    return b < a, f"直した字幕 100枚あたり: 第{old['episode']}回 {a} 枚 → 第{new['episode']}回 {b} 枚"


def show(m: dict) -> str:
    return (f"字幕 {m['captions']} 枚のうち直した物 {m['changed']} 枚（100枚あたり {m['per_100']}）・"
            f"字の違い {m['chars']} 字 / {m['text_length']} 字・切った場面の字幕 {m['cut_captions']} 枚"
            + (f"\n  聞き取りに近いのは: 人の版 {e['approved']} 枚（案の誤り）・案 {e['draft']} 枚・どちらとも言えない {e['either']} 枚・"
               f"聞き取れていない {e['unheard']} 枚" if (e := m.get("by_ear")) else ""))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="人が直した字幕の数を回ごとに数える")
    p.add_argument("--gate", action="store_true", help="一番新しい回が前の回より減っていれば 0")
    sub = p.add_subparsers(dest="cmd")
    for name in ("measure", "record"):
        c = sub.add_parser(name)
        c.add_argument("draft", type=Path, help="AI の案（人に見せる前の字幕）")
        c.add_argument("approved", type=Path, help="人が承認した字幕（固定）")
        c.add_argument("--ear", type=Path, action="append", default=[], help="素材を通しで聞き取った文（テキスト。何本でも）")
        if name == "record":
            c.add_argument("--episode", type=int, required=True)
            c.add_argument("--day", required=True, help="収録日 YYYY-MM-DD")
            c.add_argument("--stage", choices=STAGES, default="shown",
                           help="shown=人に最初に見せた案（門で使う）・machine=通し読みの前の機械だけの案・read=仕上げの読み手が直した案")
            c.add_argument("--note", default="", help="案がどの段の物か（人の名前と字幕の文は書かない）")
    a = p.parse_args(argv)
    if a.gate:
        ok, why = gate(load())
        print(("✅ " if ok else "❌ ") + why)
        return 0 if ok else 1
    if not a.cmd:
        p.print_help()
        return 2
    m = measure(*(json.loads(f.read_text(encoding="utf-8")) for f in (a.draft, a.approved)),
                [f.read_text(encoding="utf-8") for f in a.ear])
    print(show(m))
    if a.cmd == "record":
        save(a.day, a.episode, STAGES[a.stage], {**m, **({"note": a.note} if a.note else {})})
        print(f"記録しました: {RECORDS.relative_to(ROOT)}（第{a.episode}回）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
