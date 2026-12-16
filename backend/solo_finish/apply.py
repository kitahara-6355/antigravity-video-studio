"""段2 apply: 生の声の記録から美麗さんの答えを読み、ショートごとの仕上げの指示書を書く。

答えは ``backend.soul.voice_ledger`` の台帳（種類「選んだ」= pick）から読む。問いごとに**最後の答え**を使う
（選び直したら新しい方）。どの答えにも、もとの記録の id を根拠として付ける。

選ぶ画面の答えの読み方（pick の声の ``extra.option`` と ``fix``＝選んだものの名前）:

- image（場面・サムネ）: ``option`` が選んだものの key
- text（タイトル）: ``option`` が案の id（t1 など）なら案、空か "free" なら ``fix``（無ければ ``note``）を自分で書いた文として読む
- slider（切る強さ）: ``option`` の数（無ければ ``fix`` の頭の数）

選ぶ画面が ``answer``（``{pick}``・``{free}``・``{value}``、#131 の形）を付けて送った答えは、そちらを先に読む。

仮の答え（``provisional=True``、2026-12-16 北原さん「ミレイさんが選ぶ工程を一旦スキップして進められませんか？」）:
美麗さんがまだ選んでいない問いだけ、選ぶ画面でいちばん上に出る案（好みカルテと評議会の順の1番目）、
その場面のタイトル案、切る強さの既定で埋める。美麗さんの答えとしては記録せず、``provisional`` に
どこを仮にしたかを残す（evidence は ``仮``）。美麗さんの答えが届いた問いは、いつも答えの方を使う。
「どれも違う」とひとことを書いた問いは仮で埋めない（候補の出し直しに回す）。
"""
from __future__ import annotations

import re
from pathlib import Path

from backend.solo_finish import folder as fd
from backend.soul import voice_ledger as vl

_NUM = re.compile(r"-?\d+(?:\.\d+)?")
PROVISIONAL = "仮"  # 仮の答えの evidence（美麗さんの記録の id ではない）


def last_picks(events: list, episode: str, person: str) -> dict[str, object]:
    """問い id → 最後の答えの声（この回・この人だけ）。"""
    last: dict[str, object] = {}
    for e in sorted(events, key=lambda e: str(e.at)):
        if e.kind == "pick" and e.episode == episode and e.by == person:
            qid = str(e.about or e.extra.get("q") or "")
            if qid:
                last[qid] = e
    return last


def _answer(e) -> dict:
    """選ぶ画面が付けた答え（``extra.answer``）。無ければ空。"""
    a = e.extra.get("answer")
    return a if isinstance(a, dict) else {}


def _option(e) -> str:
    a = _answer(e)
    if a.get("pick"):
        return str(a["pick"]).strip()
    return str(e.extra.get("option") or "").strip()


def _wants_other(e) -> bool:
    """絵の問いで、候補を選ばずにひとことだけ書いた答え（選ぶ画面の「ほかの案」）。"""
    return not _option(e) and not _answer(e) and bool(str(e.note or "").strip())


def read_image(e, known: dict) -> str | None:
    k = _option(e)
    if k in known:
        return k
    return next((key for key, v in known.items() if e.fix and (v.get("label") == e.fix)), None)


def read_text(e, titles: dict) -> dict | None:
    a = _answer(e)
    if str(a.get("free") or "").strip():
        free = str(a["free"]).strip()
        same = next((tid for tid, t in titles.items() if t["text"] == free), None)
        return {"text": free, "from": "pick" if same else "free", **({"option": same} if same else {})}
    k = _option(e)
    if k in titles:
        return {"text": titles[k]["text"], "from": "pick", "option": k}
    free = str(e.fix or e.note or "").strip()  # 自分で書いた文は名前（fix）か、ひとこと（note）に入る
    if k in ("", "free") and free:
        same = next((tid for tid, t in titles.items() if t["text"] == free), None)
        return {"text": free, "from": "pick" if same else "free", **({"option": same} if same else {})}
    return None


def read_slider(e) -> float | None:
    v = _answer(e).get("value")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return max(0.0, min(100.0, float(v)))
    for raw in (_option(e), str(e.fix or "")):
        m = _NUM.search(raw)
        if m:
            return max(0.0, min(100.0, float(m.group())))
    return None


def _first(options: dict) -> str | None:
    return next(iter(options), None)


def _title_for(titles: dict, scene: str | None) -> str | None:
    """仮のタイトル: その場面の案。無ければいちばん上の案。"""
    return next((tid for tid, t in titles.items() if t.get("scene") == scene), None) or _first(titles)


def collect(folder: Path, events: list, provisional: bool = False) -> dict:
    """指示書の中身（書かずに返す）。status も同じものを使う。

    ``provisional`` なら、まだ答えのない問いを仮の答えで埋める（モジュールの説明を参照）。"""
    folder = Path(folder)
    plan = fd.read_json(fd.out_dir(folder) / fd.PLAN)
    ep = fd.episode(folder)
    segs = fd.segments(folder, ep)
    spec = fd.read_json(fd.out_dir(folder) / fd.SPEC)
    titles_of = {q["id"]: q.get("title", q["id"]) for q in spec.get("questions") or []}
    defaults = {q["id"]: q["default"] for q in spec.get("questions") or [] if q.get("default") is not None}
    answers = last_picks(events, plan["episode"], plan["person"])
    shorts, missing, others = [], [], []
    for s in plan["shorts"]:
        ids = s["questions"]
        evidence: dict[str, str] = {}
        prov: list[str] = []

        def guess(e) -> bool:
            """仮で埋めてよいか（仮の答えの時で、「どれも違う」と書かれていない）。"""
            return provisional and not (e is not None and _wants_other(e))

        def need(part: str, e=None, ids=ids, key=s["key"]) -> None:
            row = {"short": key, "question": ids[part], "title": titles_of.get(ids[part], ids[part])}
            if e is not None and _wants_other(e):
                # 候補から選ばず「どれも違う」とひとことを書いた: 選び直しを頼まず、Claude が候補を出し直す
                others.append({**row, "note": str(e.note).strip(), "evidence": e.id})
            else:
                missing.append(row)

        e = answers.get(ids["scene"])
        scene = read_image(e, s["scenes"]) if e else None
        if scene:
            evidence["scene"] = e.id
        elif guess(e) and _first(s["scenes"]):
            scene, evidence["scene"] = _first(s["scenes"]), PROVISIONAL
            prov.append("scene")
        else:
            need("scene", e)
        thumb = {}
        for side in ("left", "right"):
            qid = ids.get(f"thumb_{side}")
            if not qid:
                continue
            e = answers.get(qid)
            k = read_image(e, s["thumbs"].get(side) or {}) if e else None
            if k:
                thumb[side] = {"key": k, **s["thumbs"][side][k]}
                evidence[f"thumb_{side}"] = e.id
            elif guess(e) and _first(s["thumbs"].get(side) or {}):
                k = _first(s["thumbs"][side])
                thumb[side] = {"key": k, **s["thumbs"][side][k]}
                evidence[f"thumb_{side}"] = PROVISIONAL
                prov.append(f"thumb_{side}")
            else:
                need(f"thumb_{side}", e)
        e = answers.get(ids["title"])
        title = read_text(e, s["titles"]) if e else None
        if title:
            evidence["title"] = e.id
        elif provisional and _title_for(s["titles"], scene):
            tid = _title_for(s["titles"], scene)
            title, evidence["title"] = {"text": s["titles"][tid]["text"], "from": "provisional", "option": tid}, PROVISIONAL
            prov.append("title")
        else:
            need("title")
        e = answers.get(ids["cut"])
        level = read_slider(e) if e else None
        if level is not None:
            evidence["cut"] = e.id
        elif provisional:
            level, evidence["cut"] = float(defaults.get(ids["cut"], 50)), PROVISIONAL
            prov.append("cut")
        else:
            need("cut")
        item: dict = {"key": s["key"], "ready": False, "layout": s["layout"] if s.get("layout") else ep["layout"],
                      "trial": str(s["trial"]) if s.get("trial") else "", "evidence": evidence, "problems": []}
        if prov:
            item["provisional"] = prov
        if scene:
            sc = s["scenes"][scene]
            item["scene"] = {"key": scene, "label": sc["label"], "parts": sc["parts"], "seconds": sc["seconds"],
                             "council_key": sc.get("council_key", scene)}
        if title:
            item["title"] = {**title, "lines": [x.strip() for x in re.split(r"[／/\n]", title["text"]) if x.strip()]}
        if thumb:
            item["thumb"] = thumb
        if level is not None:
            item["cut_level"] = level
        if scene and level is not None:
            parts = fd.tighten([tuple(x) for x in s["scenes"][scene]["parts"]], segs, level)
            item["parts"] = [list(x) for x in parts]
            item["seconds"] = fd.length(parts)
            if item["seconds"] > fd.MAX_SECONDS:
                item["problems"].append(f"{item['seconds']:.0f}秒で60秒を超えます。切る強さを上げるか、場面を選び直してください")
        need_parts = ["scene", "title", "cut"] + [f"thumb_{x}" for x in ("left", "right") if ids.get(f"thumb_{x}")]
        item["ready"] = all(p in evidence for p in need_parts) and not item["problems"]
        shorts.append(item)
    return {"version": 1, "kind": "avs.solo_finish.instructions", "made_at": fd.now_iso(),
            "episode": plan["episode"], "recording": plan["recording"], "person": plan["person"],
            "shorts": shorts, "missing": missing, "others": others,
            **({"provisional": True} if provisional else {}),
            "note": "答えは生の声の記録（pick）から読んだ。evidence はもとの記録の id"
                    + ("。evidence が「仮」の所は美麗さんがまだ選んでいない仮の答え（いちばん上の案）" if provisional else "")}


def build(folder: str | Path, events: list, provisional: bool = False) -> dict:
    folder = Path(folder)
    fd.check_outside(folder)
    doc = collect(folder, events, provisional)
    fd.write_json(fd.out_dir(folder) / fd.INSTRUCTIONS, doc)
    return doc


def read_events(voice: str | Path, ep: dict) -> list:
    return vl.read_all(voice, ep["customer"], ep["person"])
