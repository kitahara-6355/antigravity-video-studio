"""月1回の分析と、成長の見える化（段取り9）。

全員の生の声（``voice_ledger`` の台帳）と回ごとの実績をまとめて、月1回の報告を作る。

- 人ごと: 何が上手くなったか・何に時間がかかっているか（旧版の憲法 §27.4 Soul Passport の
  「成長の軌跡の見える化」の考え）。人どうしの数は混ぜない
- 全体: 回ごとの日数・版の数・要確認の数・人の作業時間（完成の物差し「スマホで合計15分以内」と比べる）
- 変えたほうがよさそうな所: 決まり（edit_standards）・候補の出し方・画面について、根拠の記録 id つきで出す。
  変えるかどうかは北原さんが決める

数は台帳と回の実績にある物だけを使う。無い項目は空欄（None）のまま出し、推測で埋めない。
「1件を決める間」は画面の操作の時刻の差（同じ回で20分を超える間は休みとして数えない）で、作業時間そのものではない。

出す物（同じ月の報告が既にあれば上書きせず、名前に番号を足す）:

- ``monthly_<月>.json``（機械が読む）・``monthly_<月>.md``（北原さんが読む）
- ``growth_<月>.html``（明るい1枚。背景は白と淡い色。iPhone で読める字の大きさ）

使い方（リポジトリ直下で。台帳と出し先はリポジトリの外）::

    python -m backend.soul.monthly report <台帳フォルダ> --month 2026-12 --out <フォルダ> [--episodes 回の実績.json]

回の実績の形（無い項目は書かないか null。推測で書かない）::

    [{"episode": "上野さんの回", "customer": "美麗書院", "date": "2026-12-20", "days": 9, "versions": 3,
      "to_check": 41, "work_minutes": {"美麗": 12, "北原": 25}}]

費用は0円（AI を呼ばない）。
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from statistics import median

try:  # python -m backend.soul.monthly でも、PYTHONPATH=./backend でも読めるように
    from soul import voice_ledger as vl
except ImportError:  # pragma: no cover
    from backend.soul import voice_ledger as vl

JST = timezone(timedelta(hours=9))
TARGET_MINUTES = 15  # 完成の物差し: 対談1本を、人の作業はスマホで合計15分以内
BREAK_SECONDS = 20 * 60  # これより長い間は休みとみなし、決める間に数えない
# 「変えたほうがよさそうな所」を出す線（目安。北原さんが変えてよい）
THRESHOLDS = {
    "same_fix": 2,  # 同じ直しがこの回数以上
    "keep_cut_rate": 0.5,  # カットの候補を「残す」にした割合
    "keep_cut_min": 4,
    "undo_rate": 0.15,  # 取り消しの割合
    "undo_min_events": 10,
    "slow_seconds": 60,  # 1件を決める間（中央値）
    "slow_min": 3,
    "to_check": 30,  # 1本の要確認の数
    "same_about": 2,  # 同じ話題のひとこと
    "improve": 0.10,  # 前と比べてこれ以上よくなったら「上手くなった」
}
DECISION_KINDS = ("fix", "keep", "cut", "keep_cut", "pick", "scene")


def _parse(at: str) -> datetime | None:
    """時刻を読む。時差の無い時刻は日本時間とみなす（読めなければ None で、間の計算に入れない）。"""
    try:
        t = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=JST)


def _month_of(at: str) -> str:
    return str(at)[:7]


def _rate(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def gaps(events: list) -> list[tuple[object, float]]:
    """1人の声の、1つ前の声からの間（秒）。違う回の間と、休み（20分超）は数えない。"""
    out = []
    evs = sorted((e for e in events if _parse(e.at)), key=lambda e: _parse(e.at))
    for prev, e in pairwise(evs):
        if prev.episode != e.episode:
            continue
        sec = (_parse(e.at) - _parse(prev.at)).total_seconds()
        if 0 <= sec <= BREAK_SECONDS:
            out.append((e, sec))
    return out


def _stats(events: list) -> dict:
    """声の集まり（1人分）の数。無い物は None。"""
    kinds = Counter(e.kind for e in events)
    decided = sum(kinds[k] for k in DECISION_KINDS)
    g = gaps(events)
    by_kind: dict[str, list[float]] = defaultdict(list)
    for e, sec in g:
        by_kind[e.kind].append(sec)
    return {
        "count": len(events),
        "decisions": decided,
        "kinds": {vl.KINDS[k]: kinds[k] for k in vl.KINDS if kinds[k]},
        "fix_rate": _rate(kinds["fix"], kinds["fix"] + kinds["keep"]),
        "keep_cut_rate": _rate(kinds["keep_cut"], kinds["cut"] + kinds["keep_cut"]),
        "undo_rate": _rate(kinds["undo"], len(events)),
        "decide_seconds": round(median(s for _, s in g), 1) if g else None,
        "decide_seconds_by_kind": {vl.KINDS[k]: {"median": round(median(v), 1), "n": len(v)}
                                   for k, v in sorted(by_kind.items())},
    }


def load_episodes(path: str | Path | None) -> list[dict]:
    if not path:
        return []
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("episodes") or []
    out = []
    for d in data:
        if not str(d.get("episode") or "").strip():
            raise ValueError(f"回の実績に episode がありません: {d}")
        out.append(d)
    return out


def _num(v):
    """数として読める物だけ。空・文字は None（推測で埋めない）。"""
    if isinstance(v, bool) or v in (None, ""):
        return None
    return v if isinstance(v, (int, float)) else None


def _episode_row(ep: dict) -> dict:
    wm = ep.get("work_minutes")
    per = {str(k): _num(v) for k, v in wm.items()} if isinstance(wm, dict) else {}
    if isinstance(wm, dict):
        total = round(sum(per.values()), 1) if per and all(v is not None for v in per.values()) else None
    else:
        total = _num(wm)
    return {"episode": ep["episode"], "customer": ep.get("customer") or vl.DEFAULT_CUSTOMER,
            "date": ep.get("date") or None, "days": _num(ep.get("days")), "versions": _num(ep.get("versions")),
            "to_check": _num(ep.get("to_check")), "work_minutes": per or None, "work_minutes_total": total,
            "within_target": (total <= TARGET_MINUTES) if total is not None else None}


def _person_minutes(rows: list[dict], customer: str, person: str) -> list[dict]:
    out = []
    for r in rows:
        if r["customer"] != customer or not r["work_minutes"] or person not in r["work_minutes"]:
            continue
        out.append({"episode": r["episode"], "minutes": r["work_minutes"][person]})
    return out


def _compare(before: dict, now: dict, label_before: str) -> tuple[list[str], list[dict]]:
    """前と今を比べて、よくなった所の文と、比べた数の控え。"""
    better, rows = [], []
    for key, name, unit in (("decide_seconds", "1件を決める間", "秒"), ("undo_rate", "取り消しの割合", "")):
        b, n = before.get(key), now.get(key)
        rows.append({"what": name, "before": b, "now": n})
        if b is None or n is None or b <= 0:
            continue
        if (b - n) / b >= THRESHOLDS["improve"]:
            shown = [f"{v:.0%}" if not unit else f"{v:.0f}{unit}" for v in (b, n)]
            better.append(f"{name}が {shown[0]} → {shown[1]} に（{label_before}と比べて）")
    return better, rows


def _person(customer: str, person: str, all_events: list, month: str, ep_rows: list[dict]) -> dict:
    mine = [e for e in all_events if e.customer == customer and e.by == person]
    now = [e for e in mine if _month_of(e.at) == month]
    before = [e for e in mine if _month_of(e.at) < month]
    st = _stats(now)
    episodes = sorted({e.episode for e in now if e.episode}, key=lambda ep: min(e.at for e in now if e.episode == ep))
    path = [{"episode": ep, **{k: v for k, v in _stats([e for e in now if e.episode == ep]).items()
                               if k in ("count", "decisions", "decide_seconds", "undo_rate")}} for ep in episodes]
    if before:
        better, compared = _compare(_stats(before), st, "前の月まで")
    elif len(path) >= 2:
        better, compared = _compare(path[0], path[-1], f"{path[0]['episode']}")
    else:
        better, compared = [], []
    minutes = _person_minutes(ep_rows, customer, person)
    known = [m for m in minutes if m["minutes"] is not None]
    if len(known) >= 2 and known[0]["minutes"] > 0 and \
            (known[0]["minutes"] - known[-1]["minutes"]) / known[0]["minutes"] >= THRESHOLDS["improve"]:
        better.append(f"1本の作業時間が {known[0]['minutes']}分 → {known[-1]['minutes']}分 に"
                      f"（{known[0]['episode']}と{known[-1]['episode']}）")
    slow = sorted(((k, v) for k, v in st["decide_seconds_by_kind"].items() if v["n"] >= THRESHOLDS["slow_min"]),
                  key=lambda kv: -kv[1]["median"])
    slower = [f"「{k}」は1件に {v['median']:.0f}秒（中央値・{v['n']}件）" for k, v in slow[:2]]
    return {
        "customer": customer, "person": person, "month": month, **st,
        "episodes": episodes, "path": path,
        "better": better or (["比べる前の記録がまだありません"] if not compared else ["目立ってよくなった所はまだありません"]),
        "compared": compared,
        "slower": slower or ["時間がかかっている所は、まだ記録が少なくて分かりません"],
        "work_minutes": minutes,
        "comments": [{"id": e.id, "episode": e.episode, "about": e.about, "text": e.note}
                     for e in now if e.kind == "comment"],
    }


def _proposals(month_events: list, people: list[dict], ep_rows: list[dict]) -> list[dict]:
    out: list[dict] = []

    def add(target: str, suggest: str, why: str, evidence: list[str]) -> None:
        out.append({"id": f"P{len(out) + 1}", "target": target, "suggest": suggest, "why": why,
                    "evidence": evidence, "decide": "北原さん"})

    fixes: dict[tuple[str, str], list] = defaultdict(list)
    for e in month_events:
        if e.kind == "fix" and e.text and e.fix:
            fixes[(e.text, e.fix)].append(e)
    for (src, dst), evs in sorted(fixes.items(), key=lambda kv: -len(kv[1])):
        if len(evs) >= THRESHOLDS["same_fix"]:
            eps = sorted({e.episode for e in evs if e.episode})
            add("辞書・決まり（edit_standards S24）", f"「{src}」→「{dst}」の直しを辞書か校正台帳に入れるか決める",
                f"同じ直しが {len(evs)} 回（回: {', '.join(eps) or '不明'}）", [e.id for e in evs])
    for p in people:
        who = f"{p['person']}さん"
        kinds = Counter(e.kind for e in month_events if e.by == p["person"] and e.customer == p["customer"])
        cut_n = kinds["cut"] + kinds["keep_cut"]
        if cut_n >= THRESHOLDS["keep_cut_min"] and (p["keep_cut_rate"] or 0) >= THRESHOLDS["keep_cut_rate"]:
            ids = [e.id for e in month_events if e.by == p["person"] and e.kind == "keep_cut"]
            add("候補の出し方（カットの候補・S32 など）", "カットの候補を出す線を控えめにするか決める",
                f"{who}はカットの候補 {cut_n} 件のうち {kinds['keep_cut']} 件を「残す」にした（{p['keep_cut_rate']:.0%}）", ids)
        if p["count"] >= THRESHOLDS["undo_min_events"] and (p["undo_rate"] or 0) >= THRESHOLDS["undo_rate"]:
            ids = [e.id for e in month_events if e.by == p["person"] and e.kind == "undo"]
            add("画面", "押し間違いが起きにくいように画面を見直すか決める",
                f"{who}の声 {p['count']} 件のうち取り消しが {p['undo_rate']:.0%}", ids)
        for label, v in p["decide_seconds_by_kind"].items():
            if v["n"] >= THRESHOLDS["slow_min"] and v["median"] >= THRESHOLDS["slow_seconds"]:
                kind = vl.LABEL_TO_KIND.get(label, "")
                ids = [e.id for e, _ in gaps([x for x in month_events if x.by == p["person"]
                                              and x.customer == p["customer"]]) if e.kind == kind]
                target, suggest = (("候補の出し方（評議会）", "見せる候補の数を減らすか、並べ方を変えるか決める")
                                   if kind == "pick" else ("候補の出し方", f"「{label}」の候補の出し方を見直すか決める"))
                add(target, suggest, f"{who}は「{label}」1件に {v['median']:.0f}秒かかっている（中央値・{v['n']}件）", ids)
        about = Counter(c["about"] or "（話題なし）" for c in p["comments"])
        for topic, n in about.items():
            if n >= THRESHOLDS["same_about"]:
                ids = [c["id"] for c in p["comments"] if (c["about"] or "（話題なし）") == topic]
                add("決まり・候補の出し方", f"「{topic}」についてのひとことを読んで、決まりに足すか決める",
                    f"{who}のひとことが「{topic}」に {n} 件", ids)
    for r in ep_rows:
        if r["within_target"] is False:
            add("全体（完成の物差し）", f"{r['episode']}で時間がかかった所を見直す",
                f"人の作業が合計 {r['work_minutes_total']}分（物差しは {TARGET_MINUTES}分以内）", [f"回:{r['episode']}"])
        if r["to_check"] is not None and r["to_check"] > THRESHOLDS["to_check"]:
            add("決まり（edit_standards S30）", "機械が疑う所の線を見直して、要確認を減らすか決める",
                f"{r['episode']}の要確認が {r['to_check']} 件（目安 {THRESHOLDS['to_check']} 件）", [f"回:{r['episode']}"])
    return out


def build(root: str | Path, month: str, episodes: list[dict] | None = None, customer: str | None = None) -> dict:
    """月の報告（JSON にできる辞書）。"""
    if len(month) != 7 or month[4] != "-":
        raise ValueError(f"月は 2026-12 の形で書いてください: {month}")
    all_events = vl.read_all(root, customer)
    month_events = [e for e in all_events if _month_of(e.at) == month]
    month_eps = {e.episode for e in month_events}
    ep_rows = [_episode_row(ep) for ep in episodes or []
               if (customer is None or (ep.get("customer") or vl.DEFAULT_CUSTOMER) == customer)
               and (str(ep.get("date") or "").startswith(month) or (not ep.get("date") and ep["episode"] in month_eps))]
    ep_rows.sort(key=lambda r: (r["date"] is None, r["date"] or ""))  # 古い回から（作業時間の比べ方の向き）
    pairs = sorted({(e.customer, e.by) for e in month_events})
    people = [_person(c, p, all_events, month, ep_rows) for c, p in pairs]
    totals = _stats(month_events)
    known = [r["work_minutes_total"] for r in ep_rows if r["work_minutes_total"] is not None]
    return {
        "kind": "avs.monthly_soul", "version": 1, "month": month,
        "made_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "people": people,
        "overall": {
            "voices": totals["count"], "decisions": totals["decisions"], "kinds": totals["kinds"],
            "people": len(people), "episodes": ep_rows,
            "episodes_within_target": sum(1 for r in ep_rows if r["within_target"]) if known else None,
            "episodes_with_minutes": len(known),
            "target_minutes": TARGET_MINUTES,
        },
        "proposals": _proposals(month_events, people, ep_rows),
        "thresholds": THRESHOLDS,
        "notes": ["無い数は空欄（null）のまま。推測で埋めていない",
                  "「1件を決める間」は画面の操作の時刻の差（20分を超える間は休みとして数えない）で、作業時間そのものではない",
                  "変えるかどうかは北原さんが決める"],
    }


# ---- 書き出し ----

def _v(v, unit: str = "") -> str:
    if v is None:
        return "—"
    if isinstance(v, float) and unit == "%":
        return f"{v:.0%}"
    return f"{v}{unit}"


def to_markdown(rep: dict) -> str:
    o = rep["overall"]
    lines = [f"# 月1回の分析 {rep['month']}", "",
             f"声 {o['voices']} 件・決めた {o['decisions']} 件・人 {o['people']} 人", "", "## 回ごと", "",
             "| 回 | 日付 | 日数 | 版 | 要確認 | 人の作業（分） | 15分以内 |", "|---|---|---|---|---|---|---|"]
    for r in o["episodes"]:
        ok = "—" if r["within_target"] is None else ("はい" if r["within_target"] else "いいえ")
        lines.append(f"| {r['episode']} | {_v(r['date'])} | {_v(r['days'])} | {_v(r['versions'])} | "
                     f"{_v(r['to_check'])} | {_v(r['work_minutes_total'])} | {ok} |")
    if not o["episodes"]:
        lines.append("| （回の実績の記録なし） | — | — | — | — | — | — |")
    for p in rep["people"]:
        lines += ["", f"## {p['person']}さん（{p['customer']}）", "",
                  f"- 声 {p['count']} 件・回 {', '.join(p['episodes']) or 'なし'}",
                  (f"- 字幕を直した割合 {_v(p['fix_rate'], '%')}・取り消しの割合 {_v(p['undo_rate'], '%')}・"
                   f"1件を決める間 {_v(p['decide_seconds'], '秒')}（中央値）"), "", "上手くなったこと:"]
        lines += [f"- {s}" for s in p["better"]]
        lines += ["", "時間がかかっていること:"] + [f"- {s}" for s in p["slower"]]
    lines += ["", "## 変えたほうがよさそうな所（決めるのは北原さん）", ""]
    if not rep["proposals"]:
        lines.append("- 今月は見つかりませんでした")
    for pr in rep["proposals"]:
        ev = ", ".join(pr["evidence"][:5]) + (f" ほか{len(pr['evidence']) - 5}件" if len(pr["evidence"]) > 5 else "")
        lines += [f"- **{pr['id']} {pr['target']}**: {pr['suggest']}", f"  - 根拠: {pr['why']}", f"  - 記録: {ev}"]
    lines += ["", "## 注意", ""] + [f"- {n}" for n in rep["notes"]]
    return "\n".join(lines) + "\n"


_CSS = """
body{margin:0;background:#fff;color:#2b2430;font-family:-apple-system,"Hiragino Sans","BIZ UDPGothic",sans-serif;
font-size:17px;line-height:1.7}
main{max-width:640px;margin:0 auto;padding:20px 16px 48px}
h1{font-size:24px;margin:0 0 4px}
.sub{color:#6b5f70;font-size:15px;margin:0 0 20px}
.card{background:#f8f2f6;border:1px solid #ecdde7;border-radius:16px;padding:16px 18px;margin:0 0 18px}
.card h2{font-size:20px;margin:0 0 8px}
.card h3{font-size:16px;margin:14px 0 4px;color:#7a4f6d}
ul{margin:0;padding-left:1.2em}
.nums{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0}
.num{background:#fff;border-radius:12px;padding:6px 10px;font-size:15px}
.num b{font-size:19px;display:block}
.bar{display:flex;align-items:center;gap:8px;font-size:15px;margin:4px 0}
.bar span.l{flex:0 0 40%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bar span.t{flex:1;background:#fff;border-radius:8px;height:14px;position:relative}
.bar span.t i{position:absolute;left:0;top:0;bottom:0;background:#d9b8cf;border-radius:8px}
.note{color:#6b5f70;font-size:14px}
"""


def to_html(rep: dict) -> str:
    """成長の1枚。白と淡い色だけ（濃い背景は使わない）。スマホの幅で読める大きさ。"""
    esc = html.escape
    parts = [f"<h1>{esc(rep['month'])} のあゆみ</h1>",
             f"<p class='sub'>声 {rep['overall']['voices']} 件・{rep['overall']['people']} 人</p>"]
    for p in rep["people"]:
        top = max([s["count"] for s in p["path"]] or [1]) or 1
        bars = "".join(
            f"<div class='bar'><span class='l'>{esc(s['episode'])}</span><span class='t'>"
            f"<i style='width:{round(100 * s['count'] / top)}%'></i></span><span>{s['count']}件</span></div>"
            for s in p["path"])
        nums = "".join(f"<div class='num'>{esc(k)}<b>{esc(v)}</b></div>" for k, v in (
            ("声", f"{p['count']}件"), ("回", f"{len(p['episodes'])}本"),
            ("1件を決める間", _v(p["decide_seconds"], "秒")), ("取り消し", _v(p["undo_rate"], "%"))))
        parts.append(
            f"<section class='card'><h2>{esc(p['person'])}さん</h2><div class='nums'>{nums}</div>"
            f"<h3>上手くなったこと</h3><ul>{''.join(f'<li>{esc(s)}</li>' for s in p['better'])}</ul>"
            f"<h3>時間がかかっていること</h3><ul>{''.join(f'<li>{esc(s)}</li>' for s in p['slower'])}</ul>"
            + (f"<h3>回ごとの声</h3>{bars}" if bars else "") + "</section>")
    if not rep["people"]:
        parts.append("<section class='card'><p>この月の声はまだありません</p></section>")
    parts.append("<p class='note'>" + "<br>".join(esc(n) for n in rep["notes"]) + "</p>")
    return ("<!DOCTYPE html><html lang='ja'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{esc(rep['month'])} のあゆみ</title><style>{_CSS}</style></head>"
            f"<body><main>{''.join(parts)}</main></body></html>\n")


def _free(path: Path) -> Path:
    """同じ名前があれば上書きせず、番号を足す。"""
    if not path.exists():
        return path
    n = 2
    while (p := path.with_name(f"{path.stem}_{n}{path.suffix}")).exists():
        n += 1
    return p


def write(rep: dict, out: str | Path) -> dict:
    out = Path(out)
    vl._check_root(out)
    out.mkdir(parents=True, exist_ok=True)
    m = rep["month"]
    files = {}
    for name, body in ((f"monthly_{m}.json", json.dumps(rep, ensure_ascii=False, indent=1)),
                       (f"monthly_{m}.md", to_markdown(rep)), (f"growth_{m}.html", to_html(rep))):
        p = _free(out / name)
        p.write_text(body, encoding="utf-8")
        files[name.split("_")[0] + p.suffix] = str(p)
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.soul.monthly", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report", help="月の報告（JSON・Markdown・成長の1枚）を出す")
    r.add_argument("root", help="生の声の台帳のフォルダ（voice_ledger の --root と同じ）")
    r.add_argument("--month", required=True, help="2026-12 の形")
    r.add_argument("--out", required=True, help="出し先のフォルダ（リポジトリの外）")
    r.add_argument("--episodes", help="回の実績の JSON（日数・版の数・要確認の数・作業時間）")
    r.add_argument("--customer", help="お客様で絞る（既定は全部）")
    a = ap.parse_args(argv)
    try:
        rep = build(a.root, a.month, load_episodes(a.episodes), a.customer)
        files = write(rep, a.out)
    except (ValueError, OSError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    print(f"{a.month} の報告: 人 {len(rep['people'])} 人・声 {rep['overall']['voices']} 件・"
          f"変えたほうがよさそうな所 {len(rep['proposals'])} つ")
    for p in files.values():
        print(f"  {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
