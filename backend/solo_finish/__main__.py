"""python -m backend.solo_finish plan|apply|render|status <回のフォルダ> [...]"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from backend.solo_finish import apply as ap
from backend.solo_finish import folder as fd
from backend.solo_finish import plan as pl
from backend.solo_finish import render as rd
from backend.solo_finish import status as st


def _voice(args, ep: dict) -> str | None:
    v = args.voice or ep.get("voice_root")
    return str(fd.resolve(Path(args.folder), v)) if v else None


def main(argv: list[str] | None = None) -> int:
    ap_ = argparse.ArgumentParser(prog="python -m backend.solo_finish", description="美麗さんが1人でショートを仕上げる流れ")
    sub = ap_.add_subparsers(dest="cmd", required=True)
    for name, text in (("plan", "選ぶ画面の問いを作る"), ("apply", "答えから仕上げの指示書を作る"),
                       ("render", "書き出しの命令と投稿の表の下書きを作る"), ("status", "次に何をすればよいか")):
        s = sub.add_parser(name, help=text)
        s.add_argument("folder", help="回のフォルダ（リポジトリの外）")
        if name != "render":
            s.add_argument("--voice", help="生の声の記録の置き場（無ければ solo_episode.json の voice_root）")
    p = sub.choices["plan"]
    p.add_argument("--karte", help="好みカルテ（taste_karte build の出力）。無ければ声の記録から作る")
    p.add_argument("--metrics", help="過去の回の実績（評議会の数字係に渡す JSON の配列）")
    p.add_argument("--keep", type=int, default=pl.KEEP)
    sub.choices["apply"].add_argument(
        "--provisional", action="store_true",
        help="まだ選んでいない問いを仮の答え（いちばん上の案）で埋める。美麗さんの答えが届いた問いは答えの方を使う")
    r = sub.choices["render"]
    r.add_argument("--run", action="store_true", help="書き出しを実行する（重い。木曜8時のあとに人が決めて付ける）")
    r.add_argument("--main-at", help="本編の公開日時（例 2026-12-27T20:00）。あれば投稿の表の下書きを作る")
    r.add_argument("--deadline", help="プレゼントの締切の日（例 2027-01-10）")
    r.add_argument("--layout", action="append", default=[], metavar="S3=frame",
                   help="1本の見た目を変えてから作る（frame＝額縁 / vertical＝縦）。何度でも付けられる")
    r.add_argument("--only", nargs="+", metavar="S3", help="書き出す本を絞る（見た目を変えた1本だけ出し直すとき）")
    sub.choices["status"].add_argument("--json", action="store_true")
    a = ap_.parse_args(argv)
    folder = Path(a.folder)
    try:
        ep = fd.episode(folder)
        if a.cmd == "plan":
            karte, events = pl.load_karte(a.karte, _voice(a, ep), ep)
            metrics = fd.read_json(Path(a.metrics)) if a.metrics else None
            res = pl.build(folder, karte=karte, events=events, metrics=metrics, keep=a.keep)
            n = sum(len(s["questions"]) for s in res["shorts"])
            print(f"ショート {len(res['shorts'])} 本・問い {n} つ → {fd.out_dir(folder) / fd.SPEC}")
            print(f"好みカルテ: {'使った' if res['karte'] else 'まだ無い（元の順）'}")
            for x in res["skipped"]:
                print(f"  外した: {x['short']}（{x['why']}）")
        elif a.cmd == "apply":
            voice = _voice(a, ep)
            if not voice and not a.provisional:
                raise fd.SoloError("生の声の記録の置き場（--voice か solo_episode.json の voice_root）がありません")
            doc = ap.build(folder, ap.read_events(voice, ep) if voice else [], provisional=a.provisional)
            ready = [it["key"] for it in doc["shorts"] if it["ready"]]
            print(f"指示書 → {fd.out_dir(folder) / fd.INSTRUCTIONS}（仕上げられる {len(ready)} 本: {' '.join(ready) or 'なし'}）")
            for it in doc["shorts"]:
                if it.get("provisional"):
                    print(f"  仮の答え: {it['key']} の {'・'.join(it['provisional'])}（美麗さんが選んだら apply し直す）")
            for m in doc["missing"]:
                print(f"  まだ: {m['title']}")
            for it in doc["shorts"]:
                for pr in it["problems"]:
                    print(f"  {it['key']}: {pr}")
        elif a.cmd == "render":
            main_at = datetime.fromisoformat(a.main_at) if a.main_at else None
            if main_at:
                main_at = main_at.replace(tzinfo=fd.JST) if main_at.tzinfo is None else main_at.astimezone(fd.JST)
            deadline = date.fromisoformat(a.deadline) if a.deadline else None
            layouts = {}
            for x in a.layout:
                key, sep, lay = x.partition("=")
                if not sep:
                    raise fd.SoloError(f"--layout は S3=frame の形です: {x}")
                layouts[key.strip()] = lay.strip()
            for k in rd.set_layouts(folder, layouts):
                print(f"見た目を変えました: {k} → {layouts[k]}")
            res = rd.build(folder, run=a.run, main_at=main_at, deadline=deadline, only=a.only)
            print(f"指定ファイル → {res['spec']}")
            print("命令（" + ("実行しました" if res["ran"] else "まだ実行していません。木曜8時のあとに") + "）:")
            for c in res["commands"]:
                print(f"  {c}")
            for h in res["held"]:
                print(f"  出さない: {h['short']}（{h['why']}）")
            if res["table"]:
                print(res["table"])
        else:
            voice = _voice(a, ep)
            res = st.status(folder, ap.read_events(voice, ep) if voice else [])
            print(json.dumps(res, ensure_ascii=False, indent=1) if a.json else "\n".join(res["lines"]))
    except ValueError as e:  # SoloError も、評議会・日程の止める理由も
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
