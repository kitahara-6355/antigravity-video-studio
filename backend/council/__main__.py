"""``python -m backend.council rank candidates.json ...``（AI を呼ばない・0円）。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import core
from .members import default_members


def _read(path: str):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.council", description="候補を係の点で3つほどに絞る（決めるのは人）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rank", help="候補に点を付けて、残す物と外す物を出す")
    r.add_argument("candidates", help='候補の JSON（{"kind": "title", "context": {...}, "candidates": [...]}）')
    r.add_argument("--keep", type=int, default=core.DEFAULT_KEEP, help="残す数（既定 3）")
    r.add_argument("--trial-slots", type=int, default=core.DEFAULT_TRIAL_SLOTS,
                   help="全体の案から作った候補（trial）を入れる試し枠の数（既定 1。0 で入れない）")
    r.add_argument("--karte", help="好みカルテの JSON（無ければ好み係は中立）")
    r.add_argument("--metrics", help="過去の回の実績の JSON（配列。無ければ数字係は中立）")
    r.add_argument("--transcript", help="本編の字幕の文（タイトルのかぎかっこの言葉が本編にあるかを見る）")
    r.add_argument("--record", help="結果を足していく記録のフォルダ（リポジトリの外）")
    r.add_argument("--soul-root", help="記録の置き場の根（tenancy）。--customer と一緒に使うと <root>/council/<お客様> に足す")
    r.add_argument("--customer", help="記録を足すお客様（--soul-root と一緒に）")
    r.add_argument("--episode", default="", help="記録に書く回の名前")
    r.add_argument("--spec", help="選ぶ画面の問いの控え（choice_pack の spec）。残した候補を問いにして入れる")
    r.add_argument("--qid", help="--spec に入れる問いの id（例 thumb）")
    r.add_argument("--question", help="--spec に入れる問いの文（例 サムネはどれにしますか）")
    r.add_argument("--spec-out", help="問いを入れた spec の書き出し先（既定は --spec と同じ所に _council を付ける）")
    r.add_argument("--json", action="store_true", help="結果を JSON で出す")
    a = ap.parse_args(argv)
    try:
        if a.soul_root:
            if a.record or not a.customer:
                raise ValueError("--soul-root は --customer と一緒に使い、--record とは一緒に使えません")
            try:
                from soul import tenancy
            except ImportError:  # pragma: no cover
                from backend.soul import tenancy
            a.record = str(tenancy.Tenancy(Path(a.soul_root)).council_dir(a.customer))
        cands, context = core.load_candidates(_read(a.candidates))
        if a.transcript:
            context["transcript"] = Path(a.transcript).read_text(encoding="utf-8")
        members = default_members(karte=_read(a.karte) if a.karte else None,
                                  metrics=_read(a.metrics) if a.metrics else None)
        result = core.rank(cands, members, keep=a.keep, context=context, trial_slots=a.trial_slots)
        print(json.dumps(result, ensure_ascii=False, indent=1) if a.json else core.format_result(result))
        if a.record:
            got = core.record(a.record, result, episode=a.episode)
            print(f"記録: {got['path']}（{'足しました' if got['added'] else '同じ結果が既にあります'}）", file=sys.stderr)
        if a.spec:
            if not (a.qid and a.question):
                raise ValueError("--spec には --qid と --question も要ります")
            spec = core.merge_question(_read(a.spec), core.to_question(result, a.qid, a.question))
            out = Path(a.spec_out) if a.spec_out else Path(a.spec).with_name(Path(a.spec).stem + "_council.json")
            out.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"選ぶ画面の問い {a.qid} に {len(result['kept'])} つ入れました → {out}", file=sys.stderr)
    except (ValueError, OSError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
