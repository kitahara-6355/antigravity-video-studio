"""歯止め: 全体を変える前に、一人ひとりの過去の選び方に当てて崩れないかを確かめる（憲法 第6条の5・2026-12-16）。

北原さん「好みを個別把握した各AIが、ならしてシステムアップデートする際に、個別性を持たせた人別のナラティブを
守りながら、全体進化をする、攻めと守りを両方達成する」（開発者ソウル。原文はリポジトリの外）。

- 守り: 人ごとの好みカルテと生の声は、全体の平均で上書きしない（``taste_karte``・``voice_ledger``）
- 攻め: 全体の案から作った候補を、評議会の試し枠で1つだけ見せる（``backend/council`` の ``trial``）
- 歯止め（この部品）: 全体の変え方（係の重み・全体の好みの初めの値など）を、変える前と後の2通りで、
  その人が実際に選んだ候補が「見せる3つ」に残るかを、過去の場面ごとに数え直す。
  1人でも残る割合が下がるなら「崩れる」と出す。採るかどうかは北原さんが決める（この部品は決めない）

試し枠の結果（見せた試しの候補が選ばれたか）も、人ごとに数える。

材料（どれもリポジトリの外の記録。0円・AI を呼ばない・外に出ない）:

- 評議会の記録 ``<root>/council/<お客様>/council_log.jsonl``（候補と点。2026-12-16 から候補の材料 meta も残る）
- 生の声の記録の「選んだ」の行（問いの id ``q`` と選んだ物 ``option``）
- 選ぶ画面の問いの控え（choice_pack の spec。選んだ物の key と評議会の候補の key の対応 ``council_key``）

場面（case）を手で書いた JSON からも読める::

    [{"id": "c1", "person": "美麗", "kind": "thumbnail", "chosen": "t2",
      "candidates": [{"key": "t1", "kind": "thumbnail", ...}, ...], "context": {}}]

変え方（config）の形::

    {"weights": {"reach": 1.5}, "karte": {...全体の好みの初めの値...}, "karte_by_person": {"美麗": {...}},
     "metrics": [...過去の回の実績...]}

``karte_by_person`` にある人はその人のカルテを使い、無い人だけ ``karte``（全体の初めの値）を使う（守り）。

使い方（リポジトリ直下で）::

    python -m backend.soul.guard backtest --cases cases.json --before before.json --after after.json [--keep 3] [--md out.md]
    python -m backend.soul.guard backtest --soul-root /mnt/project-files/soul --customer 美麗書院 \\
        --spec choices_spec.json [--spec ...] --before before.json --after after.json
    python -m backend.soul.guard trials --soul-root ... --customer ... --spec ...
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

try:  # python -m backend.soul.guard でも、PYTHONPATH=./backend でも読めるように
    from council import core
    from council.members import default_members
    from soul import voice_ledger as vl
except ImportError:  # pragma: no cover
    from backend.council import core
    from backend.council.members import default_members
    from backend.soul import voice_ledger as vl

MIN_CASES = 3  # これより少ない人は「記録が少ない」として、崩れるかの判断に使わない
DECIDE = "北原さん"


@dataclass
class Case:
    """過去の1場面: ある人が、評議会の候補から1つ選んだ。"""

    id: str
    person: str
    kind: str
    candidates: list[dict]
    chosen: str
    customer: str = vl.DEFAULT_CUSTOMER
    episode: str = ""
    context: dict = field(default_factory=dict)
    shown: list[str] = field(default_factory=list)  # そのとき見せた物（記録から作ったとき）
    trial: list[str] = field(default_factory=list)  # そのとき見せた試しの候補

    @classmethod
    def from_dict(cls, d: dict) -> Case:
        for k in ("id", "person", "chosen"):
            if not str(d.get(k) or "").strip():
                raise ValueError(f"場面に {k} がありません: {d.get('id')}")
        cands = list(d.get("candidates") or [])
        if not cands:
            raise ValueError(f"場面 {d['id']} に候補がありません")
        if d["chosen"] not in {str(c.get("key")) for c in cands}:
            raise ValueError(f"場面 {d['id']} の chosen {d['chosen']} が候補にありません")
        kind = str(d.get("kind") or cands[0].get("kind") or "")
        return cls(id=str(d["id"]), person=str(d["person"]), kind=kind, candidates=cands, chosen=str(d["chosen"]),
                   customer=str(d.get("customer") or vl.DEFAULT_CUSTOMER), episode=str(d.get("episode") or ""),
                   context=dict(d.get("context") or {}), shown=list(d.get("shown") or []),
                   trial=list(d.get("trial") or []))


def load_cases(data) -> list[Case]:
    rows = data.get("cases") if isinstance(data, dict) else data
    cases = [Case.from_dict(d) for d in rows or []]
    ids = [c.id for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("場面の id が重なっています")
    return cases


# ---- 記録から場面を作る ----

def _council_keys(specs: list[dict]) -> dict[tuple[str, str], str]:
    """(問いの id, 選ぶ画面の key) → 評議会の候補の key。"""
    out: dict[tuple[str, str], str] = {}
    for spec in specs:
        for q in spec.get("questions") or []:
            for o in q.get("options") or []:
                if o.get("council_key"):
                    out[(str(q.get("id")), str(o.get("key")))] = str(o["council_key"])
    return out


def cases_from_records(log_rows: list[dict], events: list, specs: list[dict]) -> list[Case]:
    """評議会の記録・選んだ声・問いの控えをつなぎ、場面にする。つながらない声は使わない（推し量らない）。

    同じ人が同じ問いで何度も選び直したときは、最後の選びだけを使う。
    """
    to_council = _council_keys(specs)
    last: dict[tuple, object] = {}
    for e in events:
        if getattr(e, "kind", "") != "pick" or not e.extra.get("q") or not e.extra.get("option"):
            continue
        last[(e.customer, e.by, e.episode, e.extra["q"])] = e
    out: list[Case] = []
    for (customer, person, episode, q), e in sorted(last.items(), key=lambda kv: kv[1].at):
        ckey = to_council.get((str(q), str(e.extra["option"])))
        if not ckey:
            continue
        for row in reversed(log_rows):  # 同じ回の、その候補を見せた最後の記録
            res = row.get("result") or {}
            if row.get("episode") != episode or ckey not in (res.get("kept") or []):
                continue
            cands = [{"key": r["key"], "kind": r.get("kind") or res.get("kind"), "label": r.get("label", ""),
                      "text": r.get("text", ""), "path": r.get("path", ""), "meta": r.get("meta") or {}}
                     for r in res.get("candidates") or []]
            out.append(Case(id=f"{row.get('id')}:{person}", person=person, kind=str(res.get("kind") or ""),
                            candidates=cands, chosen=ckey, customer=customer, episode=episode,
                            shown=list(res.get("kept") or []), trial=list(res.get("trial") or [])))
            break
    return out


def read_log(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


# ---- 変え方（config）から係を作る ----

def members_for(config, person: str) -> list:
    """変え方から、その人の場面で使う係を作る。``config`` は辞書か、``person -> 係のリスト`` の関数。"""
    if callable(config):
        return list(config(person))
    config = dict(config or {})
    by_person = config.get("karte_by_person") or {}
    karte = by_person.get(person, config.get("karte"))
    members = default_members(karte=karte, metrics=config.get("metrics"))
    for m in members:
        if m.name in (config.get("weights") or {}):
            m.weight = float(config["weights"][m.name])
    return members


def _kept(case: Case, config: dict | None, keep: int) -> list[str]:
    cands = [core.Candidate.from_dict(c, case.kind) for c in case.candidates]
    res = core.rank(cands, members_for(config, case.person), keep=keep, context=case.context, trial_slots=0)
    return res["kept"]


def backtest(cases: list[Case], before: dict | None, after: dict | None, *, keep: int = core.DEFAULT_KEEP,
             min_cases: int = MIN_CASES) -> dict:
    """変える前（before）と後（after）で、その人が選んだ候補が見せる物に残る割合を人ごとに比べる。

    試し枠は入れずに数える（点だけの並びを比べる）。全体の割合ではなく、人ごとに見る（守り）。
    """
    by_person: dict[tuple[str, str], list[Case]] = defaultdict(list)
    for c in cases:
        by_person[(c.customer, c.person)].append(c)
    people = []
    for (customer, person), cs in sorted(by_person.items()):
        lost, gained, b_hits, a_hits = [], [], 0, 0
        for c in cs:
            b = c.chosen in _kept(c, before, keep)
            a = c.chosen in _kept(c, after, keep)
            b_hits += b
            a_hits += a
            if b and not a:
                lost.append(c.id)
            if a and not b:
                gained.append(c.id)
        n = len(cs)
        if n < min_cases:
            verdict = f"記録が少ない（{n}件）"
        elif a_hits < b_hits:
            verdict = "崩れる"
        else:
            verdict = "崩れない"
        people.append({"customer": customer, "person": person, "n": n,
                       "before": round(b_hits / n, 3), "after": round(a_hits / n, 3),
                       "lost": lost, "gained": gained, "verdict": verdict})
    broken = [p for p in people if p["verdict"] == "崩れる"]
    return {
        "keep": keep, "min_cases": min_cases, "people": people,
        "ok": not broken,
        "summary": (f"{len(broken)} 人で、選んだ物が見せる候補から落ちる（採らないか、その人だけ前の形に残す）"
                    if broken else "どの人も、選んだ物が見せる候補から落ちない"),
        "decide": DECIDE,
    }


def trial_results(cases: list[Case]) -> dict:
    """試しの候補を見せた場面で、選ばれた割合を人ごとと全体の案（trial の id）ごとに数える。"""
    people: dict[tuple[str, str], dict] = defaultdict(lambda: {"shown": 0, "chosen": 0})
    proposals: dict[str, dict] = defaultdict(lambda: {"shown": 0, "chosen": 0})
    for c in cases:
        if not c.trial:
            continue
        pid = {str(x.get("key")): str((x.get("meta") or {}).get("trial") or x.get("trial") or "")
               for x in c.candidates}
        rows = people[(c.customer, c.person)]
        rows["shown"] += 1
        rows["chosen"] += c.chosen in c.trial
        for k in c.trial:
            p = proposals[pid.get(k) or "（案の id なし）"]
            p["shown"] += 1
            p["chosen"] += c.chosen == k
    def rate(d: dict) -> dict:
        return dict(d, rate=round(d["chosen"] / d["shown"], 3) if d["shown"] else None)

    return {"people": [dict(rate(v), customer=k[0], person=k[1]) for k, v in sorted(people.items())],
            "proposals": [dict(rate(v), id=k) for k, v in sorted(proposals.items())], "decide": DECIDE}


def to_markdown(rep: dict) -> str:
    lines = ["# 全体を変える前の確かめ（歯止め）", "", rep["summary"] + f"。採るかどうかは{rep['decide']}が決めます。", "",
             "| お客様 | 人 | 場面 | 変える前 | 変えた後 | 落ちる場面 | 判定 |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for p in rep["people"]:
        lines.append(f"| {p['customer']} | {p['person']} | {p['n']} | {p['before']:.0%} | {p['after']:.0%} | "
                     f"{len(p['lost'])} | {p['verdict']} |")
    lines += ["", f"見せる数は {rep['keep']} つ。場面が {rep['min_cases']} 件より少ない人は、判断に使っていません。"]
    return "\n".join(lines) + "\n"


def _cases_from_args(a) -> list[Case]:
    if a.cases:
        return load_cases(json.loads(Path(a.cases).read_text(encoding="utf-8")))
    if not (a.soul_root and a.customer):
        raise ValueError("--cases か、--soul-root と --customer を指定してください")
    try:
        from soul import tenancy
    except ImportError:  # pragma: no cover
        from backend.soul import tenancy
    t = tenancy.Tenancy(Path(a.soul_root))
    log = read_log(t.council_log(a.customer))
    events = vl.read_all(t.voice_root(), customer=a.customer)
    specs = [json.loads(Path(s).read_text(encoding="utf-8")) for s in a.spec or []]
    return cases_from_records(log, events, specs)


def _read_json(path: str | None):
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.soul.guard",
                                 description="全体を変える前に、一人ひとりの過去の選び方に当てて崩れないかを確かめる（決めるのは人）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, helptext in (("backtest", "変える前と後で、選んだ物が見せる候補に残るかを人ごとに比べる"),
                           ("trials", "試し枠で見せた候補が選ばれた割合を数える")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--cases", help="場面の JSON（無ければ --soul-root と --customer の記録から作る）")
        p.add_argument("--soul-root", help="記録の置き場の根（tenancy）")
        p.add_argument("--customer", help="お客様")
        p.add_argument("--spec", action="append", help="選ぶ画面の問いの控え（choice_pack の spec）。何度でも")
        p.add_argument("--json", action="store_true", help="結果を JSON で出す")
        if name == "backtest":
            p.add_argument("--before", help="変える前の形（config の JSON。無ければ今の既定）")
            p.add_argument("--after", required=True, help="変えた後の形（config の JSON）")
            p.add_argument("--keep", type=int, default=core.DEFAULT_KEEP, help="見せる数（既定 3）")
            p.add_argument("--md", help="表を Markdown で書く先")
    a = ap.parse_args(argv)
    try:
        cases = _cases_from_args(a)
        if a.cmd == "trials":
            print(json.dumps(trial_results(cases), ensure_ascii=False, indent=1))
            return 0
        rep = backtest(cases, _read_json(a.before), _read_json(a.after), keep=a.keep)
        print(json.dumps(rep, ensure_ascii=False, indent=1) if a.json else to_markdown(rep))
        if a.md:
            Path(a.md).write_text(to_markdown(rep), encoding="utf-8")
    except (ValueError, OSError, KeyError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
