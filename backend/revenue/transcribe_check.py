"""2つ目の聞き取りと食い違う字幕の数 — 文字起こしの確かめの記録（R2.5-C4・AI なし・0円）。

文字起こしは Gemini の音声入力が主。手元の音声認識（ReazonSpeech）を2つ目の聞き取りとして並べ、食い違う字幕に
印を付ける（subtitle_engine.review_flags）。その数を回ごとに残す。

    python -m backend.revenue.transcribe_check measure 字幕.json --asr _align_rz_*.json --gemini _gemini_*.meta.json
    python -m backend.revenue.transcribe_check record  （同じ引数） --episode 1 --day 2025-09-22
    python -m backend.revenue.transcribe_check --gate   # 一番新しい回に記録がそろっていれば 0

``--gate`` が見る物: Gemini で起こした記録（モデルの名前）・2つ目の聞き取りの名前・印の数。それと、Gemini が
使えないときに2つ目の聞き取りで起こす道（agents.workers.transcribe_worker）が、実際に字幕の元を作れること。
記録には数だけを書く。字幕の文と人の名前は書かない（公開リポジトリ）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backend.revenue import caption_effort as ce  # backend を読み込みの起点に足す

from subtitle_engine import aligner, review_flags, review_sheet  # isort: skip

KIND = "transcription"


def captions_of(side: dict) -> list[dict]:
    """印を付ける形（番号・素材の秒・字）にした字幕。"""
    ranges = side.get("ranges") or []
    return [{"i": i, "t": str(s.get("text", "")), "a": review_sheet.source_time(float(s["start"]), ranges),
             "b": review_sheet.source_time(float(s["end"]), ranges)} for i, s in enumerate(side.get("segments") or [])]


def measure(side: dict, tokens: list, meta: dict, recognizer: str) -> dict:
    caps = captions_of(side)
    flags = review_flags.flag_captions(caps, tokens)
    models = sorted({m for m in meta.get("models_used") or [] if str(m).startswith("gemini")})
    return {"captions": len(caps), "flagged": len(flags),
            "per_100": round(100 * len(flags) / len(caps), 1) if caps else None,
            "engine": "gemini" if models else "", "models": models, "second_listener": recognizer}


def fallback_works() -> bool:
    """2つ目の聞き取りの字の並びから、文字起こしの区間が作れるか（決まった例で確かめる・モデルは要らない）。"""
    said = [("こ", 1.0), ("ん", 1.1), ("に", 1.2), ("ち", 1.3), ("は", 1.4), ("書", 3.0), ("家", 3.1), ("で", 3.2), ("す", 3.3)]
    return [s["text"] for s in aligner.segments_from_tokens(said)] == ["こんにちは", "書家です"]


def gate(book: dict) -> tuple[bool, list[str]]:
    lines, last = [], (book["episodes"] or [None])[-1]
    row = (last or {}).get(KIND) or {}
    name = f"第{last['episode']}回" if last else "記録"
    checks = [(row.get("engine") == "gemini" and bool(row.get("models")),
               f"{name}: Gemini の音声入力で起こした記録（{'・'.join(row.get('models') or []) or '無し'}）"),
              (bool(row.get("second_listener")) and row.get("flagged") is not None,
               f"{name}: 2つ目の聞き取り（{row.get('second_listener') or '無し'}）と食い違う印 "
               f"{row.get('flagged', '記録なし')} / {row.get('captions', '-')} 枚"),
              (fallback_works(), "Gemini が使えないとき、2つ目の聞き取りから起こせる")]
    for ok, text in checks:
        lines.append(("✅ " if ok else "❌ ") + text)
    return all(ok for ok, _ in checks), lines


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="2つ目の聞き取りと食い違う字幕の数を回ごとに残す")
    p.add_argument("--gate", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    for name in ("measure", "record"):
        c = sub.add_parser(name)
        c.add_argument("captions", type=Path, help="Gemini で起こした字幕（書き出しの隣の JSON）")
        c.add_argument("--asr", type=Path, required=True, help="手元の音声認識の控え（_align_rz_*.json）")
        c.add_argument("--gemini", type=Path, help="使ったモデルの記録（_gemini_*.meta.json か、書き出しの run.json）")
        if name == "record":
            c.add_argument("--episode", type=int, required=True)
            c.add_argument("--day", required=True, help="収録日 YYYY-MM-DD")
    a = p.parse_args(argv)
    if a.gate:
        ok, lines = gate(ce.load())
        print("\n".join(lines))
        return 0 if ok else 1
    if not a.cmd:
        p.print_help()
        return 2
    asr = json.loads(a.asr.read_text(encoding="utf-8"))
    meta = json.loads(a.gemini.read_text(encoding="utf-8")) if a.gemini else {}
    m = measure(json.loads(a.captions.read_text(encoding="utf-8")), aligner.cached_tokens(a.asr), meta,
                str(asr.get("model") or ""))
    print(f"字幕 {m['captions']} 枚のうち、2つ目の聞き取り（{m['second_listener']}）と食い違う物 {m['flagged']} 枚"
          f"（100枚あたり {m['per_100']}）・主の聞き取り {m['engine'] or '記録なし'} {'・'.join(m['models'])}")
    if a.cmd == "record":
        ce.save(a.day, a.episode, KIND, m)
        print(f"記録しました: {ce.RECORDS.relative_to(ce.ROOT)}（第{a.episode}回）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
