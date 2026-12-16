"""生の声の記録。編集した人が画面で選んだことと、ひとことの感想を、人ごと・お客様ごとに消さずに足していく。

2026-12-16 北原さん（段1の案のコメント）:
「ソウルベースの利用者の生の声を蓄積する仕組みは、2本目の動画編集にしたい」→ 上野さんの回から入れる。
音楽やスクショの要件も、ここに貯まった声から足していく。

なぜ別の記録にするか:
- 画面の印（シート「朱入れの印」）は字幕ごとに1行で、直すと上書き、取り消すと行ごと消える。
  いまの答えを持つには良いが、「どう迷って、どう決めたか」は残らない
- 1回学習させたら記録が消えた反省（D-44）から、声は消さずに足すだけにする。
  取り消しも「取り消した」という1件として足す

形:
- 1件の声 = 1行の JSON（`Event`）。``id`` が同じ声は2回足さない（同じシートを何度読み込んでもよい）
- 置き場は ``<root>/<お客様>/<人>.jsonl``。形B（お客様の Workspace に入れる）を見すえ、最初から分けて持つ
- 置き場はリポジトリの外（共有フォルダか Drive）。このリポジトリは公開なので、声そのものは入れない

声の出どころ:
- ウェブアプリのシート「生の声」タブ（Code.js が1操作1行で足す。``rows_to_events``）
- 前からあるシート「朱入れの印」（第1回・上野さんの回の分を後から入れる。``marks_to_events``）
- 選ぶ画面（サムネ・曲・直したい場面）も同じ「生の声」タブに足す（種類「選んだ」「直したい場面」）

使い方（リポジトリ直下で）::

    python -m backend.soul.voice_ledger add rows.json --root /mnt/project-files/soul/voice
    python -m backend.soul.voice_ledger add-marks marks.json --root DIR --by 北原 --episode 上野さんの回 --day 2026-12-16
    python -m backend.soul.voice_ledger summary --root DIR [--customer 美麗書院] [--person 美麗] [--json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_CUSTOMER = "美麗書院"
REPO = Path(__file__).resolve().parents[2]

# 声の種類（画面での操作から決める）。表示はシートの「種類」の列と同じ言葉
KINDS = {
    "fix": "直した",
    "keep": "このまま",
    "cut": "切る",
    "keep_cut": "残す",
    "undo": "取り消し",
    "mark": "印だけ",
    "comment": "ひとこと",
    # 選ぶ画面（pick.html・2026-12-16〜）: サムネ・曲などの問いに答えた／直したい場面を足した
    "pick": "選んだ",
    "scene": "直したい場面",
}
LABEL_TO_KIND = {v: k for k, v in KINDS.items()}
# シート「生の声」の列（Code.js の VOICE_HEAD と同じ順）
VOICE_HEAD = ["記録id", "日時", "人", "お客様", "回", "種類", "字幕", "元の字", "選んだ字", "ひとこと", "json"]
_KEEP_CUT_NOTE = "カット候補を残す"
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


@dataclass
class Event:
    """1件の声。``kind`` は KINDS の鍵。字幕に結び付かない声（ひとこと）は ``cap`` が None。"""

    id: str
    at: str
    by: str
    kind: str
    customer: str = DEFAULT_CUSTOMER
    episode: str = ""
    cap: int | None = None
    text: str = ""
    fix: str = ""
    note: str = ""
    about: str = ""
    extra: dict = field(default_factory=dict)

    def check(self) -> None:
        if not self.id:
            raise ValueError("声に id がありません")
        if not self.by:
            raise ValueError(f"声 {self.id} に人の名前がありません")
        if self.kind not in KINDS:
            raise ValueError(f"声 {self.id} の種類が分かりません: {self.kind}")

    def to_json(self) -> str:
        d = asdict(self)
        if not d["extra"]:
            del d["extra"]
        return json.dumps(d, ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_dict(cls, d: dict) -> Event:
        names = {f for f in cls.__dataclass_fields__}
        known = {k: v for k, v in d.items() if k in names}
        ev = cls(**known)
        ev.extra = dict(d.get("extra") or {})
        return ev


def classify(op: str, mark: dict | None) -> str:
    """画面の操作（set / update / delete）と、その後の印から、声の種類を決める。

    画面（caption_review.html）の印の形: ``{cap, t, text, fix, note, state(open/ok/fixed), cut, cutTo}``
    """
    if op == "delete":
        return "undo"
    m = mark or {}
    if m.get("cut"):
        return "cut"
    if str(m.get("note") or "").startswith(_KEEP_CUT_NOTE):
        return "keep_cut"
    if m.get("state") == "ok":
        return "keep"
    if m.get("state") == "fixed" and str(m.get("fix") or "").strip():
        return "fix"
    return "mark"


def _event_from_payload(p: dict, *, fallback_id: str = "", fallback_at: str = "", fallback_by: str = "",
                        fallback_customer: str = "", fallback_episode: str = "") -> Event:
    """Code.js が json の列に書く形から声を作る。

    印の操作: ``{type: "mark", id, at, by, customer, episode, op, mark: {...}}``
    ひとこと: ``{type: "comment", id, at, by, customer, episode, text, about}``
    選んだ: ``{type: "pick", ..., q, qTitle, option, optionLabel, note}``。文字の案・スライダーの問いは
    ``answer``（``{pick}`` か ``{free}``、``{value}``）も付く（``pick_answer`` で読む）
    直したい場面: ``{type: "scene", ..., op, sceneId, scene: {t, cap, text, note}}``（op が delete なら取り消し）
    """
    kind_type = p.get("type") or ("comment" if "comment" in p else "mark")
    common = {
        "id": str(p.get("id") or fallback_id),
        "at": str(p.get("at") or fallback_at),
        "by": str(p.get("by") or fallback_by),
        "customer": str(p.get("customer") or fallback_customer or DEFAULT_CUSTOMER),
        "episode": str(p.get("episode") or fallback_episode),
    }
    if kind_type == "pick":
        extra = {k: p[k] for k in ("q", "option") if p.get(k) not in (None, "")}
        if isinstance(p.get("answer"), dict) and p["answer"]:
            extra["answer"] = dict(p["answer"])
        return Event(kind="pick", text=str(p.get("qTitle") or p.get("q") or ""),
                     fix=str(p.get("optionLabel") or p.get("option") or ""), note=str(p.get("note") or ""),
                     about=str(p.get("q") or ""), extra=extra, **common)
    if kind_type == "scene":
        sc = p.get("scene") or {}
        cap = sc.get("cap")
        extra = {k: v for k, v in (("sceneId", p.get("sceneId")), ("t", sc.get("t"))) if v not in (None, "")}
        return Event(kind="undo" if p.get("op") == "delete" else "scene", cap=int(cap) if cap not in (None, "") else None,
                     text=str(sc.get("text") or ""), note=str(sc.get("note") or ""), about="場面", extra=extra,
                     **common)
    if kind_type == "comment":
        return Event(kind="comment", note=str(p.get("text") or p.get("comment") or ""), about=str(p.get("about") or ""),
                     **common)
    m = p.get("mark") or {}
    cap = m.get("cap")
    extra = {k: m[k] for k in ("cutTo", "t", "src", "markId") if m.get(k) is not None}
    if p.get("markId"):
        extra["markId"] = p["markId"]
    return Event(kind=classify(str(p.get("op") or "set"), m), cap=int(cap) if cap is not None else None,
                 text=str(m.get("text") or ""), fix=str(m.get("fix") or ""), note=str(m.get("note") or ""),
                 extra=extra, **common)


def rows_to_events(rows: list) -> list[Event]:
    """シート「生の声」の行（見出しつきの配列の配列、または辞書の配列）を声にする。

    json の列が読めればそれを正とし、壊れていれば見える列から作る（人が手で直した行も拾う）。
    """
    if not rows:
        return []
    if isinstance(rows[0], dict):
        dicts = rows
    else:
        head = [str(h) for h in rows[0]]
        dicts = [dict(zip(head, r)) for r in rows[1:]]
    out: list[Event] = []
    for d in dicts:
        rid = str(d.get("記録id") or "").strip()
        if not rid:
            continue
        payload = None
        raw = d.get("json")
        if raw:
            try:
                payload = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except (TypeError, ValueError):
                payload = None
        base = {"fallback_id": rid, "fallback_at": str(d.get("日時") or ""), "fallback_by": str(d.get("人") or ""),
                "fallback_customer": str(d.get("お客様") or ""), "fallback_episode": str(d.get("回") or "")}
        if payload:
            ev = _event_from_payload(payload, **base)
        else:
            kind = LABEL_TO_KIND.get(str(d.get("種類") or ""), "mark")
            cap = d.get("字幕")
            try:
                cap = int(cap) if cap not in (None, "") else None
            except (TypeError, ValueError):
                cap = None
            ev = Event(id=rid, at=base["fallback_at"], by=base["fallback_by"], kind=kind,
                       customer=base["fallback_customer"] or DEFAULT_CUSTOMER, episode=base["fallback_episode"],
                       cap=cap, text=str(d.get("元の字") or ""), fix=str(d.get("選んだ字") or ""),
                       note=str(d.get("ひとこと") or ""))
        ev.check()
        out.append(ev)
    return out


def marks_to_events(marks: Iterable[dict], *, by: str, episode: str, day: str,
                    customer: str = DEFAULT_CUSTOMER) -> list[Event]:
    """前からあるシート「朱入れの印」（いまの答えだけ）を、声として後から入れる。

    いまの答えしか残っていないので、1つの印を1件の声にする。id は回と印と更新の時刻から決めるので、
    同じシートを何度入れても増えない。印に人の名前（by）があればそれを使う。
    """
    out: list[Event] = []
    for m in marks:
        mid = str(m.get("id") or (f"c{m['cap']}" if m.get("cap") is not None else ""))
        if not mid:
            continue
        at = str(m.get("at") or m.get("更新") or day)
        who = str(m.get("by") or "").strip()
        # Artifact の印は by が利用者の番号になっていることがある。名前でなければ渡された名前を使う
        if not who or re.fullmatch(r"[A-Za-z0-9_\-]{12,}", who):
            who = by
        ev = Event(id=f"mark:{episode}:{mid}:{at}", at=at, by=who, kind=classify("set", m), customer=customer,
                   episode=episode, cap=int(m["cap"]) if m.get("cap") is not None else None,
                   text=str(m.get("text") or ""), fix=str(m.get("fix") or ""), note=str(m.get("note") or ""),
                   extra={"from": "朱入れの印", **({"cutTo": m["cutTo"]} if m.get("cutTo") is not None else {})})
        ev.check()
        out.append(ev)
    return out


def _safe(name: str) -> str:
    name = _BAD_NAME.sub("_", name.strip()) or "_"
    return "_" + name if name.startswith(".") else name


def ledger_path(root: str | Path, customer: str, person: str) -> Path:
    return Path(root) / _safe(customer or DEFAULT_CUSTOMER) / f"{_safe(person)}.jsonl"


def _check_root(root: Path) -> None:
    r = root.resolve()
    if r == REPO or REPO in r.parents:
        raise ValueError(f"声はリポジトリの中に置けません（公開のため）: {root}。共有フォルダか Drive を指定してください")


def read(path: str | Path) -> list[Event]:
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            out.append(Event.from_dict(json.loads(line)))
        except (TypeError, ValueError) as e:
            raise ValueError(f"{p} の {n} 行目が読めません: {e}") from e
    return out


def read_all(root: str | Path, customer: str | None = None, person: str | None = None) -> list[Event]:
    base = Path(root)
    if not base.exists():
        return []
    out: list[Event] = []
    for f in sorted(base.glob("*/*.jsonl")):
        if customer and f.parent.name != _safe(customer):
            continue
        if person and f.stem != _safe(person):
            continue
        out.extend(read(f))
    return out


def append(root: str | Path, events: Iterable[Event], *, customer: str | None = None) -> dict:
    """声を足す。前からある行は読むだけで、書き換えも削除もしない（追記だけ）。

    ``customer`` を渡すと、そのお客様の声だけを足す（形B: あるお客様のシートから、ほかのお客様の置き場へ
    書かない。違うお客様の声が1件でもあれば、何も足さずに止める）。省くと今までどおり、声ごとのお客様の置き場へ足す。

    返り値: ``{"added": 足した数, "known": 既にあった数, "files": {置き場: 足した数}}``
    """
    root = Path(root)
    _check_root(root)
    events = list(events)
    if customer is not None:
        others = sorted({ev.customer for ev in events if ev.customer != customer})
        if others:
            raise ValueError(f"{customer} の分だけを足す指定ですが、ほかのお客様の声があります: {', '.join(others)}")
    seen: dict[Path, set[str]] = {}
    pending: dict[Path, list[str]] = {}
    known = 0
    for ev in events:
        ev.check()
        path = ledger_path(root, ev.customer, ev.by)
        if path not in seen:
            seen[path] = {e.id for e in read(path)}
        if ev.id in seen[path]:
            known += 1
            continue
        seen[path].add(ev.id)
        pending.setdefault(path, []).append(ev.to_json())
    files = {}
    for path, lines in pending.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            for line in lines:
                fh.write(line + "\n")
        files[str(path)] = len(lines)
    return {"added": sum(files.values()), "known": known, "files": files}


def pick_answer(ev: Event) -> dict:
    """選んだ声の答え。文字の案は ``{"pick": 案の id}`` か ``{"free": 自分で書いた文}``、スライダーは
    ``{"value": 数}``。絵・曲の問い（answer の無い前からの形）は選んだもの ``{"pick": key}``。何も選ばず
    ひとことだけなら ``{}``。選んだ声でなければ ValueError。
    """
    if ev.kind != "pick":
        raise ValueError(f"声 {ev.id} は選んだ声ではありません（{KINDS.get(ev.kind, ev.kind)}）")
    a = ev.extra.get("answer")
    if isinstance(a, dict):
        if "value" in a:
            return {"value": a["value"]}
        if a.get("free"):
            return {"free": str(a["free"])}
        if a.get("pick"):
            return {"pick": str(a["pick"])}
    return {"pick": str(ev.extra["option"])} if ev.extra.get("option") else {}


def _last_picks(evs: list[Event]) -> list[dict]:
    last: dict[tuple[str, str], Event] = {}
    for e in evs:
        if e.kind == "pick":
            last[(e.episode, e.about or e.text)] = e
    return [{"episode": e.episode, "question": e.text, "choice": e.fix, "note": e.note} for e in last.values()]


def _live_scenes(evs: list[Event]) -> list[dict]:
    """直したい場面のうち、取り消されていない物（同じ場面を書き直したら最後の言葉）。"""
    live: dict[str, Event] = {}
    for e in evs:
        sid = str(e.extra.get("sceneId") or "")
        if e.kind == "scene":
            live[sid or e.id] = e
        elif e.kind == "undo" and sid:
            live.pop(sid, None)
    return [{"episode": e.episode, "t": e.extra.get("t"), "text": e.text, "note": e.note} for e in live.values()]


def summarize(events: Iterable[Event], recent: int = 5) -> dict:
    """人ごと（お客様ごと）のまとめ。次の部品（好みカルテ・月1回の分析）がここから始める。"""
    by_person: dict[tuple[str, str], list[Event]] = {}
    for ev in events:
        by_person.setdefault((ev.customer, ev.by), []).append(ev)
    people = []
    for (customer, person), evs in sorted(by_person.items()):
        evs.sort(key=lambda e: e.at)
        kinds = Counter(e.kind for e in evs)
        decided = kinds["fix"] + kinds["keep"]
        cut_decided = kinds["cut"] + kinds["keep_cut"]
        people.append({
            "customer": customer,
            "person": person,
            "count": len(evs),
            "episodes": sorted({e.episode for e in evs if e.episode}),
            "first": evs[0].at,
            "last": evs[-1].at,
            "kinds": {KINDS[k]: kinds[k] for k in KINDS if kinds[k]},
            # 字幕を見て直した割合（このまま と 直した のうち 直した）。人ごとの見る細かさの目安
            "fix_rate": round(kinds["fix"] / decided, 3) if decided else None,
            # カットの候補を切った割合
            "cut_rate": round(kinds["cut"] / cut_decided, 3) if cut_decided else None,
            "recent_fixes": [{"episode": e.episode, "cap": e.cap, "from": e.text, "to": e.fix}
                             for e in [e for e in evs if e.kind == "fix"][-recent:]],
            "comments": [{"at": e.at, "episode": e.episode, "about": e.about, "text": e.note}
                         for e in evs if e.kind == "comment"],
            # 選ぶ画面の答え（問いごとに最後の答えだけ）と、直したい場面
            "picks": _last_picks(evs),
            "scenes": _live_scenes(evs),
        })
    return {"people": people, "count": sum(p["count"] for p in people)}


def _format(summary: dict) -> str:
    if not summary["people"]:
        return "声はまだありません"
    lines = []
    for p in summary["people"]:
        lines.append(f"■ {p['person']}（{p['customer']}） 声 {p['count']} 件・回 {', '.join(p['episodes']) or 'なし'}")
        lines.append("  " + " / ".join(f"{k} {v}" for k, v in p["kinds"].items()))
        if p["fix_rate"] is not None:
            lines.append(f"  字幕を直した割合 {p['fix_rate']:.0%}")
        if p["cut_rate"] is not None:
            lines.append(f"  カットの候補を切った割合 {p['cut_rate']:.0%}")
        for f in p["recent_fixes"]:
            lines.append(f"  直し: 「{f['from']}」→「{f['to']}」（{f['episode']} #{f['cap']}）")
        for c in p.get("picks", []):
            note = f"（{c['note']}）" if c["note"] else ""
            lines.append(f"  選んだ: {c['question']} → {c['choice']}{note}（{c['episode']}）")
        for c in p.get("scenes", []):
            lines.append(f"  直したい場面: {c['note'] or c['text']}（{c['episode']}）")
        for c in p["comments"]:
            about = f"［{c['about']}］" if c["about"] else ""
            lines.append(f"  ひとこと{about}: {c['text']}")
    return "\n".join(lines)


def _load_json(path: str) -> list:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("values") or data.get("rows") or data.get("marks") or []
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.soul.voice_ledger", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="シート「生の声」の行を足す")
    a.add_argument("rows", help="行の JSON（見出しつきの配列の配列。Sheets の values をそのまま保存した物でよい）")
    a.add_argument("--root", required=True)
    a.add_argument("--customer", help="このお客様の声だけを足す（ほかのお客様の声があれば止める）")
    m = sub.add_parser("add-marks", help="シート「朱入れの印」の印を、声として後から入れる")
    m.add_argument("marks", help="印の JSON（json の列を配列にした物）")
    m.add_argument("--root", required=True)
    m.add_argument("--by", required=True, help="印に人の名前が無いときの名前")
    m.add_argument("--episode", required=True)
    m.add_argument("--day", required=True, help="印に時刻が無いときの日付（YYYY-MM-DD）")
    m.add_argument("--customer", default=DEFAULT_CUSTOMER)
    s = sub.add_parser("summary", help="人ごとのまとめ")
    s.add_argument("--root", required=True)
    s.add_argument("--customer")
    s.add_argument("--person")
    s.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "add":
            r = append(args.root, rows_to_events(_load_json(args.rows)), customer=args.customer)
        elif args.cmd == "add-marks":
            r = append(args.root, marks_to_events(_load_json(args.marks), by=args.by, episode=args.episode,
                                                  day=args.day, customer=args.customer), customer=args.customer)
        else:
            summary = summarize(read_all(args.root, args.customer, args.person))
            print(json.dumps(summary, ensure_ascii=False, indent=2) if args.json else _format(summary))
            return 0
    except ValueError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    print(f"声を {r['added']} 件足しました（既にあった {r['known']} 件は足していません）")
    for path, n in r["files"].items():
        print(f"  {path}: +{n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
