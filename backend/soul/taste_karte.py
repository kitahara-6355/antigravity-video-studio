"""好みカルテ（記録から作る分）。生の声の台帳から、人ごとの選び方の傾向を数え、次の回の候補の並びと既定の答えに効かせる。

段取り4（2026-12-16〜）。字幕の直し方・カットの切る／残す・サムネや曲の選び方を、``voice_ledger`` の台帳
（``<root>/<お客様>/<人>.jsonl``）から数える。

守ること:
- **消さずに足す。** カルテは台帳から毎回作り直せる派生物で、台帳は読むだけ。1回学習したら記録が消えた失敗
  （D-44）を繰り返さない。カルテのどの傾向にも、もとの記録（id・日時・回・種類）を付ける
- **決めるのは人。** カルテが変えるのは候補の並び順と「この人はいつもこう直す」という既定の答えだけ。
  カルテが無いとき・記録が少ないときは、今までと同じ並びと答え（既定なし）になる
- **人を混ぜない。** 1人分（お客様 × 人）ずつ作る。全員をまとめる分析は月1回の分析（段取り9）の仕事で、
  ここでは全員分を並べるだけ
- **AI を呼ばない。** 数えるだけ（新しい記録ほど重く、半減期は ``backend/config/taste_karte.json``）

``backend/config/taste/<人>.json``（本人が「そう」と押した言葉の好み）とは別物。こちらは画面での操作から
数えた傾向で、言葉にして決まりにするのは人。曲の好みの推定（#119 の ``taste_model``）がマージされたら、
``rank_candidates(..., scorer=...)`` にその推定を渡してつなぐ（``apply --music-shelf --music-answers``・2026-12-19）。

使い方（リポジトリ直下で。台帳とカルテはリポジトリの外に置く）::

    python -m backend.soul.taste_karte build /mnt/project-files/soul/voice --who 美麗 --out /mnt/project-files/soul/karte/美麗.json \\
        [--customer 美麗書院] [--choices spec.json ...] [--today 2026-12-20]
    python -m backend.soul.taste_karte show /mnt/project-files/soul/karte/美麗.json
    python -m backend.soul.taste_karte apply 美麗.json pre_review_captions.json --out pre_review_captions.json   # 字幕の控え
    python -m backend.soul.taste_karte apply 美麗.json spec.json --out spec.json                                # 選ぶ画面の問い
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

try:  # python -m backend.soul.taste_karte でも、PYTHONPATH=./backend でも読めるように
    from soul import voice_ledger as vl
except ImportError:  # pragma: no cover
    from backend.soul import voice_ledger as vl

KIND = "avs.taste_karte"
JST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "backend" / "config" / "taste_karte.json"
DEFAULTS = {"half_life_days": 90, "confidence_k": 4, "min_records_to_rank": 2, "suggest_confidence": 0.5,
            "suggest_share": 0.7, "cut_default_rate": 0.75, "words": {"weak": 0.4, "strong": 0.7}}

# ── 字幕の直し方の型（edit_standards の決まり番号と結ぶ） ─────────────────────────
PATTERNS = {
    "punct": ("句読点を外す", ["S01"]),
    "connective": ("つなぎ言葉を外す", ["S02"]),
    "filler": ("言いよどみを外す", ["S04"]),
    "to_kanji": ("かなを漢字にする", ["S05"]),
    "to_kana": ("漢字をかなにする", ["S05"]),
    "spoken": ("話し言葉に戻す", ["S07"]),
    "formal": ("書き言葉に寄せる", []),
    "paraphrase": ("言い換え・意訳", ["S33"]),
    "shorten": ("短くする", ["S08"]),
    "line": ("改行・区切りの位置だけ", ["S09"]),
    "mishear": ("聞き違い・誤変換の直し", ["S06"]),
}
# 既定の答えに使わない型（どの直しにも当てはまり、その人の癖を表さない）
_NO_DEFAULT = {"mishear", "line"}
_PUNCT = re.compile(r"[、。，．,.…]")
_SPACE = re.compile(r"[\s　｜]")
_FILLERS = {"え", "ええと", "えっと", "えと", "ま", "まあ", "まぁ", "あの", "その", "こう", "なんか", "うーん", "うん", "ん", "あ"}
_CONNECTIVES = {"それから", "さて", "では", "それでは", "で", "じゃあ", "それで"}
# （話し言葉, 書き言葉）
_COLLOQUIAL = [("じゃない", "ではない"), ("ちゃった", "てしまった"), ("ちゃう", "てしまう"), ("てる", "ている"),
               ("てた", "ていた"), ("けど", "けれど"), ("っていう", "という"), ("やっぱ", "やはり")]
_HIRA = re.compile(r"^[ぁ-ゖー]+$")
_KANJI = re.compile(r"[一-鿿々]")

# ── カットの理由（画面の印の note は「カット候補: <理由>」「カット候補を残す: <理由>」） ─────
CUT_REASONS = {
    "retake": ("撮り直す前のオープニング", ["S32"], re.compile(r"撮り直|オープニング|始まりました")),
    "after_ok": ("「オッケーです」の後", ["S32"], re.compile(r"オッケー|ＯＫ|OK|撮影外|おまけ")),
    "setup": ("収録の段取りの声", ["S21"], re.compile(r"段取り|切ります|撮った")),
    "silence": ("無言・長い間", ["S20"], re.compile(r"無言|沈黙|話さない|間が|揮毫")),
    "tangent": ("本題から外れた話", [], re.compile(r"脱線|余談|関係な|本題")),
    "restart": ("言い直し", [], re.compile(r"言い直|言いよど|噛")),
    "self": ("自分で切ると決めた所", [], re.compile(r"カット希望|一覧でカット")),
}


def load_config(path: str | Path | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    p = Path(path) if path else CONFIG
    if p.is_file():
        cfg.update({k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items() if not k.startswith("_")})
    return cfg


# ── 重さと信頼度 ────────────────────────────────────────────────────────────

def _day(at: str) -> date | None:
    try:
        return date.fromisoformat(str(at)[:10])
    except ValueError:
        return None


def age_weight(at: str, today: date, half_life_days: float) -> float:
    """新しい記録ほど重い。半減期の日数で重さが半分になる。日時が読めない記録は 1（新しい扱い）。"""
    d = _day(at)
    if d is None or half_life_days <= 0:
        return 1.0
    return 0.5 ** (max((today - d).days, 0) / half_life_days)


def confidence(n_eff: float, k: float) -> float:
    """記録の重さの和から信頼度（0〜1）。k 件分でちょうど 0.5。少ない記録では言い切らない。"""
    return round(n_eff / (n_eff + k), 3) if n_eff > 0 else 0.0


def word(conf: float, cfg: dict) -> str:
    w = cfg["words"]
    return "まだ言い切れない" if conf < w["weak"] else "傾向" if conf < w["strong"] else "はっきり"


def _shrunk_rate(yes: float, total: float, prior: float = 1.0) -> float | None:
    """割合を 0.5 に少し寄せる（1件で 100% と言わない）。"""
    return round((yes + prior) / (total + 2 * prior), 3) if total > 0 else None


def _ev(e) -> dict:
    return {"id": e.id, "at": e.at, "episode": e.episode, "kind": vl.KINDS.get(e.kind, e.kind),
            **({"cap": e.cap} if e.cap is not None else {})}


# ── 字幕の直しの型 ─────────────────────────────────────────────────────────

def classify_fix(text: str, fix: str, note: str = "") -> list[str]:
    """元の字と直した字から、直し方の型（PATTERNS の鍵）を返す。1つの直しが複数の型を持つこともある。"""
    a, b = str(text or ""), str(fix or "")
    if _SPACE.sub("", a) == _SPACE.sub("", b):
        return ["line"] if a != b else []
    out: list[str] = []
    if len(_PUNCT.findall(a)) > len(_PUNCT.findall(b)):
        out.append("punct")
    a1, b1 = _SPACE.sub("", _PUNCT.sub("", a)), _SPACE.sub("", _PUNCT.sub("", b))
    if a1 == b1:
        return out
    ops = SequenceMatcher(None, a1, b1, autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in ops:
        x, y = a1[i1:i2], b1[j1:j2]
        if tag == "delete":
            x0 = x.rstrip("ー")
            if x0 in _FILLERS and "filler" not in out:
                out.append("filler")
            elif x0 in _CONNECTIVES and "connective" not in out:
                out.append("connective")
        elif tag == "replace":
            if _HIRA.match(x) and _KANJI.search(y) and "to_kanji" not in out:
                out.append("to_kanji")
            elif _KANJI.search(x) and _HIRA.match(y) and "to_kana" not in out:
                out.append("to_kana")
    for coll, form in _COLLOQUIAL:
        if a1.count(coll) > b1.count(coll) and b1.count(form) > a1.count(form) and "formal" not in out:
            out.append("formal")
        elif a1.count(form) > b1.count(form) and b1.count(coll) > a1.count(coll) and "spoken" not in out:
            out.append("spoken")
    ratio = SequenceMatcher(None, a1, b1, autojunk=False).ratio()
    if "意訳" in str(note or "") or ratio < 0.5:
        out.append("paraphrase")
    elif len(a1) >= 6 and len(b1) <= len(a1) * 0.75 and "filler" not in out and "connective" not in out:
        out.append("shorten")
    if not [p for p in out if p != "punct"]:
        out.append("mishear")
    return out


def cut_reason(text: str) -> str:
    for key, (_, _, rx) in CUT_REASONS.items():
        if rx.search(str(text or "")):
            return key
    return "other"


# ── カルテを作る ───────────────────────────────────────────────────────────

def _final_marks(evs: list) -> dict[tuple[str, int], object]:
    """字幕ごと（回 × 字幕番号）の最後の答え。画面は直すたびに1件足すので、最後の1件をその字幕の答えにする。
    取り消し（undo）で終わった字幕と、印だけの字幕は数えない。台帳そのものは変えない。"""
    last: dict[tuple[str, int], object] = {}
    for e in evs:
        if e.cap is None or e.kind not in ("fix", "keep", "cut", "keep_cut", "mark", "undo"):
            continue
        if e.kind == "undo" and e.about == "場面":
            continue  # 直したい場面の取り消しは字幕の印ではない
        last[(e.episode, e.cap)] = e
    return {k: e for k, e in last.items() if e.kind not in ("undo", "mark")}


def _choice_index(choices: Iterable[dict]) -> dict:
    """問いの控え（choice_pack の spec か choices.json）を、(回, 問い id) と 問い id から引けるようにする。"""
    by_ep: dict[tuple[str, str], dict] = {}
    by_q: dict[str, list[dict]] = {}
    for spec in choices or []:
        ep = str(spec.get("episode") or spec.get("label") or spec.get("title") or "")
        for q in spec.get("questions") or []:
            if not q.get("options"):
                continue
            by_ep[(ep, str(q.get("id")))] = q
            by_q.setdefault(str(q.get("id")), []).append(q)
    return {"ep": by_ep, "q": by_q}


def features(option: dict) -> tuple[dict[str, float], set[str]]:
    """候補の特徴。数の特徴（明るさ・速さなど）と、印（表情=笑顔・ピアノ など）に分ける。
    ``features`` に数・文字・真偽、``tags`` に言葉の列を書く。どちらも無ければ label を印にする。"""
    nums: dict[str, float] = {}
    tags: set[str] = set()
    for k, v in (option.get("features") or {}).items():
        if isinstance(v, bool):
            if v:
                tags.add(str(k))
        elif isinstance(v, (int, float)):
            nums[str(k)] = float(v)
        elif v not in (None, ""):
            tags.add(f"{k}={v}")
    tags |= {str(t) for t in option.get("tags") or [] if str(t).strip()}
    name = option.get("label") or option.get("text")
    if not nums and not tags and name:
        tags.add(f"label={name}")
    return nums, tags


def _zscores(values: list[float]) -> list[float] | None:
    n = len(values)
    m = sum(values) / n
    sd = (sum((v - m) ** 2 for v in values) / n) ** 0.5
    return None if sd == 0 else [(v - m) / sd for v in values]


def _learn_pick(sec: dict, options: list[dict], chosen: int, w: float) -> None:
    """選んだ候補が、ほかの候補に比べてどの特徴に寄っていたか（候補の中でそろえた値）を足す。"""
    feats = [features(o) for o in options]
    for name in sorted({k for f, _ in feats for k in f}):
        idx = [i for i, (f, _) in enumerate(feats) if name in f]
        if chosen not in idx or len(idx) < 2:
            continue
        z = _zscores([feats[i][0][name] for i in idx])
        if z is None:
            continue
        acc = sec["numeric"].setdefault(name, {"sum": 0.0, "w": 0.0})
        acc["sum"] += w * z[idx.index(chosen)]
        acc["w"] += w
    alltags = sorted({t for _, ts in feats for t in ts})
    for t in alltags:
        share = sum(1 for _, ts in feats if t in ts) / len(feats)
        if share in (0.0, 1.0) and len(feats) > 1:
            continue  # みんな同じなら選び方の手がかりにならない
        acc = sec["tags"].setdefault(t, {"sum": 0.0, "w": 0.0})
        acc["sum"] += w * ((1.0 if t in feats[chosen][1] else 0.0) - (share if len(feats) > 1 else 0.0))
        acc["w"] += w


def build(events: Iterable, *, person: str, customer: str = vl.DEFAULT_CUSTOMER, choices: Iterable[dict] = (),
          today: date | None = None, cfg: dict | None = None) -> dict:
    """1人分（お客様 × 人）の好みカルテ。ほかの人・ほかのお客様の記録は読み飛ばす（混ぜない）。"""
    cfg = cfg or load_config()
    today = today or datetime.now(JST).date()
    hl, k = float(cfg["half_life_days"]), float(cfg["confidence_k"])
    evs = [e for e in events if e.by == person and (e.customer or vl.DEFAULT_CUSTOMER) == customer]
    evs.sort(key=lambda e: str(e.at))
    w = {e.id: age_weight(e.at, today, hl) for e in evs}

    # 字幕とカット
    marks = _final_marks(evs)
    cap_fix = [e for e in marks.values() if e.kind == "fix"]
    cap_keep = [e for e in marks.values() if e.kind == "keep"]
    pats: dict[str, dict] = {}
    for e in cap_fix:
        for p in classify_fix(e.text, e.fix, e.note):
            d = pats.setdefault(p, {"w": 0.0, "n": 0, "evidence": []})
            d["w"] += w[e.id]
            d["n"] += 1
            d["evidence"].append(_ev(e))
    w_fix, w_keep = sum(w[e.id] for e in cap_fix), sum(w[e.id] for e in cap_keep)
    patterns = []
    for p, d in sorted(pats.items(), key=lambda kv: (-kv[1]["w"], kv[0])):
        label, rules = PATTERNS[p]
        c = confidence(d["w"], k)
        patterns.append({"type": p, "label": label, "rules": rules, "n": d["n"], "weight": round(d["w"], 3),
                         "share": round(d["w"] / w_fix, 3) if w_fix else 0.0, "confidence": c, "word": word(c, cfg),
                         "evidence": d["evidence"]})
    reasons: dict[str, dict] = {}
    for e in marks.values():
        if e.kind not in ("cut", "keep_cut"):
            continue
        r = cut_reason(e.note)
        d = reasons.setdefault(r, {"cut_w": 0.0, "keep_w": 0.0, "cut": 0, "keep": 0, "evidence": []})
        side = "cut" if e.kind == "cut" else "keep"
        d[side + "_w"] += w[e.id]
        d[side] += 1
        d["evidence"].append(_ev(e))
    cut_rows = []
    for r, d in sorted(reasons.items(), key=lambda kv: -(kv[1]["cut_w"] + kv[1]["keep_w"])):
        label, rules = (CUT_REASONS[r][0], CUT_REASONS[r][1]) if r in CUT_REASONS else ("そのほか", [])
        tot = d["cut_w"] + d["keep_w"]
        c = confidence(tot, k)
        cut_rows.append({"reason": r, "label": label, "rules": rules, "cut": d["cut"], "keep": d["keep"],
                         "cut_rate": _shrunk_rate(d["cut_w"], tot), "confidence": c, "word": word(c, cfg),
                         "evidence": d["evidence"]})

    # 選ぶ画面（サムネ・曲など）: 問いごとに最後の答えだけを数える
    idx = _choice_index(choices)
    last_pick: dict[tuple[str, str], object] = {}
    for e in evs:
        if e.kind == "pick":
            last_pick[(e.episode, e.about or e.text)] = e
    picks: dict[str, dict] = {}
    for (ep, qid), e in last_pick.items():
        ans = e.extra.get("answer") if isinstance(e.extra.get("answer"), dict) else {}
        if "value" in ans:  # スライダーの答えは候補の中から選んだものではないので、ここでは数えない
            continue
        q = idx["ep"].get((ep, qid)) or (idx["q"][qid][0] if len(idx["q"].get(qid, [])) == 1 else None)
        sec = picks.setdefault(qid, {"title": e.text, "n": 0, "w": 0.0, "numeric": {}, "tags": {}, "evidence": []})
        key = str(ans.get("pick") or e.extra.get("option") or "")
        options = list((q or {}).get("options") or [])
        # 絵・曲の候補は key と label、文字の案（kind text）は id と text で持つ
        chosen = next((i for i, o in enumerate(options) if key and str(o.get("key") or o.get("id") or "") == key), None)
        if chosen is None:
            chosen = next((i for i, o in enumerate(options)
                           if e.fix and (o.get("label") or o.get("text")) == e.fix), None)
        if chosen is None:  # 問いの控えが無い・合わない: 選んだ言葉だけを印にする
            if not e.fix:
                continue
            options, chosen = [{"label": e.fix}], 0
        _learn_pick(sec, options, chosen, w[e.id])
        sec["n"] += 1
        sec["w"] += w[e.id]
        sec["evidence"].append(_ev(e))
    for sec in picks.values():
        c = confidence(sec["w"], k)
        sec["confidence"], sec["word"] = c, word(c, cfg)
        for part in ("numeric", "tags"):
            # 寄り（lean）は記録の重さで割り、少ない記録では 0 に寄せる（k の半分を先に足す）
            sec[part] = {n: round(a["sum"] / (a["w"] + k / 2), 3) for n, a in sorted(sec[part].items())}
        sec["w"] = round(sec["w"], 3)

    ids = [e.id for e in evs]
    return {
        "version": 1, "kind": KIND, "person": person, "customer": customer, "built_on": today.isoformat(),
        "note": "生の声の台帳から毎回作り直せる派生物。台帳は書き換えない。決めるのは人（並び順と既定の答えだけに使う）",
        "settings": {k2: cfg[k2] for k2 in ("half_life_days", "confidence_k", "min_records_to_rank")},
        "source": {"events": len(evs), "first": evs[0].at if evs else None, "last": evs[-1].at if evs else None,
                   "episodes": sorted({e.episode for e in evs if e.episode}),
                   "ids_sha1": hashlib.sha1("\n".join(ids).encode("utf-8")).hexdigest()},
        "captions": {"fixed": len(cap_fix), "kept": len(cap_keep), "fix_rate": _shrunk_rate(w_fix, w_fix + w_keep),
                     "confidence": confidence(w_fix + w_keep, k), "patterns": patterns},
        "cuts": {"reasons": cut_rows},
        "picks": picks,
        # ひとことは中身を写さず、何についての声が何件かだけ（中身は台帳と voice_ledger summary で読む）
        "comments": dict(sorted(Counter(e.about or "そのほか" for e in evs if e.kind == "comment").items())),
    }


def build_all(events: Iterable, *, choices: Iterable[dict] = (), today: date | None = None,
              cfg: dict | None = None) -> list[dict]:
    """全員分を並べる（1人ずつ別に作るだけで、まとめない。まとめる分析は段取り9）。"""
    evs = list(events)
    choices = list(choices)
    who = sorted({(e.customer or vl.DEFAULT_CUSTOMER, e.by) for e in evs})
    return [build(evs, person=p, customer=c, choices=choices, today=today, cfg=cfg) for c, p in who]


# ── 候補に効かせる口（カルテが無いときは何も変えない） ─────────────────────────────

def score_candidates(karte: dict | None, candidates: list[dict], topic: str, cfg: dict | None = None) -> list[float]:
    """候補ごとの点（カルテの寄り × 信頼度）。カルテが無い・記録が少ないときは全部 0。"""
    cfg = cfg or load_config()
    sec = ((karte or {}).get("picks") or {}).get(topic)
    if not sec or sec.get("n", 0) < (karte.get("settings") or {}).get("min_records_to_rank", cfg["min_records_to_rank"]):
        return [0.0] * len(candidates)
    feats = [features(c) for c in candidates]
    scores = [0.0] * len(candidates)
    for name, lean in (sec.get("numeric") or {}).items():
        idx = [i for i, (f, _) in enumerate(feats) if name in f]
        if len(idx) < 2:
            continue
        z = _zscores([feats[i][0][name] for i in idx])
        for i, zi in zip(idx, z or []):
            scores[i] += lean * zi
    for t, lean in (sec.get("tags") or {}).items():
        for i, (_, ts) in enumerate(feats):
            if t in ts:
                scores[i] += lean
    c = float(sec.get("confidence") or 0)
    return [round(s * c, 4) for s in scores]


def rank_candidates(karte: dict | None, candidates: list[dict], topic: str = "", *,
                    scorer: Callable[[dict], float] | None = None, cfg: dict | None = None) -> list[dict]:
    """候補を、この人が選びそうな順に並べ直した新しい列を返す（元の列も候補も変えない）。

    - ``topic`` は選ぶ画面の問いの id（``thumb``・``music`` など）
    - ``scorer`` は外から渡す点（例: #119 の曲の好みの推定）。カルテの点に足す
    - カルテも scorer も無い、または記録が少ないときは、元と同じ順（同点は元の順を保つ）
    """
    pts = score_candidates(karte, candidates, topic, cfg)
    if scorer is not None:
        pts = [p + float(scorer(c)) for p, c in zip(pts, candidates)]
    order = sorted(range(len(candidates)), key=lambda i: -pts[i])
    return [candidates[i] for i in order]


def _pattern_strength(karte: dict, cfg: dict) -> dict[str, dict]:
    out = {}
    for p in ((karte or {}).get("captions") or {}).get("patterns") or []:
        if p["type"] in _NO_DEFAULT:
            continue
        if p["confidence"] >= cfg["suggest_confidence"] and p["share"] >= cfg["suggest_share"]:
            out[p["type"]] = p
    return out


def suggest_default(karte: dict | None, mark: dict, cfg: dict | None = None) -> dict | None:
    """「この人はいつもこう直す」という既定の答え。言い切れないとき・カルテが無いときは None。

    mark が字幕の要確認（``text`` と ``options``）なら、その人の強い直し方に当たる候補を返す。
    mark がカットの候補（``why``）なら、同じ理由の候補をその人がいつも切るか残すかを返す。
    答えは既定で、決めるのは人（画面で押し直せる）。
    """
    if not karte:
        return None
    cfg = cfg or load_config()
    if "options" in mark and mark.get("kind") != "cut":
        strong = _pattern_strength(karte, cfg)
        best: list[tuple[float, int, dict]] = []
        for n, o in enumerate(mark.get("options") or []):
            hits = [strong[p] for p in classify_fix(mark.get("text", ""), o.get("t", "")) if p in strong]
            if hits:
                top = max(hits, key=lambda h: h["share"] * h["confidence"])
                best.append((top["share"] * top["confidence"], n, top))
        if not best:
            return None
        best.sort(key=lambda b: -b[0])
        if len(best) > 1 and best[0][0] == best[1][0]:
            return None  # 同じくらいの候補が2つなら決めない
        _, n, p = best[0]
        return {"answer": "option", "option": n, "t": mark["options"][n].get("t", ""), "pattern": p["type"],
                "rules": p["rules"], "confidence": p["confidence"],
                "why": f"いつも{p['label']}直し方をしています（直した {p['n']} 件の {p['share']:.0%}）",
                "evidence": [x["id"] for x in p["evidence"][-5:]]}
    why = mark.get("why")
    if why is None:
        return None
    return _cut_default(karte, cut_reason(why), cfg)


def _cut_default(karte: dict, r: str, cfg: dict) -> dict | None:
    row = next((x for x in ((karte.get("cuts") or {}).get("reasons") or []) if x["reason"] == r), None)
    if not row or row["confidence"] < cfg["suggest_confidence"] or row["cut_rate"] is None:
        return None
    th = cfg["cut_default_rate"]
    if row["cut_rate"] >= th:
        ans, verb = "cut", "切って"
    elif row["cut_rate"] <= 1 - th:
        ans, verb = "keep", "残して"
    else:
        return None
    return {"answer": ans, "reason": r, "rules": row["rules"], "confidence": row["confidence"],
            "why": f"「{row['label']}」はいつも{verb}います（切る {row['cut']}・残す {row['keep']}）",
            "evidence": [x["id"] for x in row["evidence"][-5:]]}


def apply_to_sheet(karte: dict | None, sheet: dict, cfg: dict | None = None) -> dict:
    """字幕の確認の控え（prereview の out-sheet・review_pack の中身）に、既定の答え（``default``）を付け、
    要確認の候補をこの人が選びそうな順に並べ直した写しを返す。カルテが無ければ中身は元と同じ。"""
    out = copy.deepcopy(sheet)
    if not karte:
        return out
    cfg = cfg or load_config()
    caps = {c.get("i"): c.get("t", "") for c in out.get("captions") or []}
    strong = _pattern_strength(karte, cfg)
    for f in out.get("flags") or []:
        text = caps.get(f.get("i"), "")
        opts = f.get("options") or []
        if opts and strong:
            def pts(o, text=text):
                hits = [strong[p] for p in classify_fix(text, o.get("t", "")) if p in strong]
                return max((h["share"] * h["confidence"] for h in hits), default=0.0)
            f["options"] = sorted(opts, key=lambda o: -pts(o))
        d = suggest_default(karte, {"text": text, "options": f.get("options") or []}, cfg)
        if d:
            f["default"] = d
    for c in out.get("cuts") or []:
        d = suggest_default(karte, {"kind": "cut", "why": c.get("why", "")}, cfg)
        if d:
            c["default"] = d
    return out


def apply_to_choices(karte: dict | None, spec: dict, *, scorers: dict[str, Callable[[dict], float]] | None = None,
                     cfg: dict | None = None) -> dict:
    """選ぶ画面の問い（choice_pack の spec か choices.json）の候補を、この人が選びそうな順にした写し。
    ``scorers`` は問い id ごとの外からの点（曲なら #119 の推定）。カルテも scorers も無ければ元と同じ。"""
    out = copy.deepcopy(spec)
    for q in out.get("questions") or []:
        if q.get("options"):
            q["options"] = rank_candidates(karte, q["options"], str(q.get("id")),
                                           scorer=(scorers or {}).get(str(q.get("id"))), cfg=cfg)
    return out


# ── 読める要約 ─────────────────────────────────────────────────────────────

def _lean_words(sec: dict, n: int = 3) -> list[str]:
    items = [(abs(v), f"{name} {'高め' if v > 0 else '低め'}（{v:+.2f}）") for name, v in sec.get("numeric", {}).items()]
    items += [(abs(v), f"{t.replace('label=', '').replace('=', ' ')} {'を選ぶ' if v > 0 else 'を避ける'}（{v:+.2f}）")
              for t, v in sec.get("tags", {}).items()]
    return [s for a, s in sorted(items, key=lambda x: -x[0])[:n] if a >= 0.05]


def format_karte(karte: dict) -> str:
    s = karte["source"]
    lines = [f"■ {karte['person']}（{karte['customer']}）の好みカルテ　{karte['built_on']} に作成",
             (f"  もとの記録 {s['events']} 件（{(s['first'] or '')[:10]}〜{(s['last'] or '')[:10]}・回 {len(s['episodes'])}）"
              f"・新しい記録ほど重く（半減期 {karte['settings']['half_life_days']} 日）")]
    cap = karte["captions"]
    if cap["fixed"] or cap["kept"]:
        rate = f"・直す割合 {cap['fix_rate']:.0%}" if cap["fix_rate"] is not None else ""
        lines.append(f"字幕: 直した {cap['fixed']}・このまま {cap['kept']}{rate}")
        for p in cap["patterns"]:
            rules = f"（{'・'.join(p['rules'])}）" if p["rules"] else ""
            lines.append(f"  {p['label']}{rules} {p['n']} 件・直しの {p['share']:.0%}・{p['word']}")
    if karte["cuts"]["reasons"]:
        lines.append("カット:")
        for r in karte["cuts"]["reasons"]:
            d = _cut_default(karte, r["reason"], load_config())
            ans = f" → 既定は「{'切る' if d['answer'] == 'cut' else '残す'}」" if d else ""
            lines.append(f"  {r['label']}: 切る {r['cut']}・残す {r['keep']}・{r['word']}{ans}")
    for qid, sec in karte["picks"].items():
        lean = "、".join(_lean_words(sec)) or "まだ寄りが見えない"
        lines.append(f"{sec.get('title') or qid}（{qid}）: 選んだ {sec['n']} 回・{lean}・{sec['word']}")
    if karte.get("comments"):
        lines.append("ひとこと: " + " / ".join(f"{a} {n} 件" for a, n in karte["comments"].items()))
    if len(lines) == 2:
        lines.append("  まだ数えられる記録がありません")
    lines.append("  （並び順と既定の答えに使うだけ。決めるのは人）")
    return "\n".join(lines)


# ── CLI ───────────────────────────────────────────────────────────────────

def _check_out(path: Path) -> None:
    r = path.resolve()
    if r == REPO or REPO in r.parents:
        raise ValueError(f"カルテはリポジトリの中に置けません（公開のため）: {path}。共有フォルダか Drive を指定してください")


def _read_events(src: str, customer: str | None, person: str | None) -> list:
    p = Path(src)
    if p.is_file():
        return vl.read(p)
    if not p.is_dir():
        raise ValueError(f"台帳が見つかりません: {src}")
    return vl.read_all(p, customer, person)


def _music_scorer(shelf_path: str, answers_path: str, topic: str) -> Callable[[dict], float]:
    """#119 の曲の好みの推定（taste_model）から、問い music の候補に足す点を作る。棚にお題の曲が無ければ止める。"""
    try:
        from program_package import taste_model as tm
    except ImportError:  # pragma: no cover
        from backend.program_package import taste_model as tm
    shelf = json.loads(Path(shelf_path).read_text(encoding="utf-8"))
    answers = json.loads(Path(answers_path).read_text(encoding="utf-8"))
    try:
        return tm.scorer(shelf, answers, topic)
    except tm.ModelError as e:
        raise ValueError(str(e)) from e


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.soul.taste_karte", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="台帳から好みカルテを作る（台帳は読むだけ）")
    b.add_argument("ledger", nargs="?", help="台帳の置き場（<root>）か、1人分の .jsonl（--soul-root のときは省く）")
    b.add_argument("--soul-root", help="記録の置き場の根（tenancy）。--customer と一緒に。--out を省くとカルテの置き場へ書く")
    b.add_argument("--who", help="人の名前。省くと全員分を並べる")
    b.add_argument("--customer", help="お客様（同じ名前の人が複数のお客様にいるときは必須）")
    b.add_argument("--choices", nargs="*", default=[], help="選ぶ画面の問い（choice_pack の spec か choices.json）")
    b.add_argument("--today", help="今日の日付（YYYY-MM-DD。重さの基準）")
    b.add_argument("--half-life", type=float, help="半減期の日数（設定の値を上書き）")
    b.add_argument("--out", help="カルテの JSON（リポジトリの外）。省くと画面に出す")
    s = sub.add_parser("show", help="カルテを日本語で短く読む")
    s.add_argument("karte")
    a = sub.add_parser("apply", help="字幕の控えか選ぶ画面の問いに、カルテの並びと既定の答えを付ける")
    a.add_argument("karte")
    a.add_argument("target")
    a.add_argument("--out", required=True)
    a.add_argument("--music-shelf", help="曲の棚（taste_pack の控え）。--music-answers と一緒に渡すと、問い music の候補に"
                   "二択で学んだ曲の好み（taste_model）の点を足す")
    a.add_argument("--music-answers", help="曲の二択の答え（JSON の列）")
    a.add_argument("--music-topic", default="op", help="曲のお題（op・ed・short など。棚の roles）")
    a.add_argument("--music-question", default="music", help="点を足す問いの id（既定 music）")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "show":
            data = json.loads(Path(args.karte).read_text(encoding="utf-8"))
            kartes = data.get("kartes") if isinstance(data, dict) and "kartes" in data else [data]
            print("\n\n".join(format_karte(k) for k in kartes))
            return 0
        if args.cmd == "apply":
            karte = json.loads(Path(args.karte).read_text(encoding="utf-8"))
            target = json.loads(Path(args.target).read_text(encoding="utf-8"))
            scorers = None
            if bool(args.music_shelf) != bool(args.music_answers):
                raise ValueError("--music-shelf と --music-answers は2つそろえて渡してください")
            if args.music_shelf:
                scorers = {args.music_question: _music_scorer(args.music_shelf, args.music_answers, args.music_topic)}
            out = (apply_to_choices(karte, target, scorers=scorers) if "questions" in target
                   else apply_to_sheet(karte, target))
            Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"カルテを当てました → {args.out}")
            return 0
        cfg = load_config()
        if args.half_life is not None:
            cfg["half_life_days"] = args.half_life
        today = date.fromisoformat(args.today) if args.today else None
        choices = [json.loads(Path(c).read_text(encoding="utf-8")) for c in args.choices]
        if args.soul_root:
            try:
                from soul import tenancy
            except ImportError:  # pragma: no cover
                from backend.soul import tenancy
            if not args.customer:
                raise ValueError("--soul-root には --customer も要ります（お客様ごとに分けて持つため）")
            t = tenancy.Tenancy(Path(args.soul_root))
            evs = t.read_voice(args.customer, args.who)
            if args.who and not args.out:
                args.out = str(t.karte_path(args.customer, args.who))
        elif args.ledger:
            evs = _read_events(args.ledger, args.customer, args.who)
        else:
            raise ValueError("台帳の置き場（ledger）か --soul-root を指定してください")
        if args.who:
            custs = sorted({e.customer or vl.DEFAULT_CUSTOMER for e in evs if e.by == args.who})
            if args.customer:
                custs = [args.customer]
            if len(custs) > 1:
                raise ValueError(f"{args.who} さんの記録が複数のお客様にあります（{', '.join(custs)}）。--customer で選んでください")
            result = build(evs, person=args.who, customer=custs[0] if custs else vl.DEFAULT_CUSTOMER,
                           choices=choices, today=today, cfg=cfg)
        else:
            result = {"kartes": build_all(evs, choices=choices, today=today, cfg=cfg)}
        text = json.dumps(result, ensure_ascii=False, indent=1)
        if args.out:
            out = Path(args.out)
            _check_out(out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            print(f"カルテを作りました → {out}")
        else:
            print(text)
    except ValueError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
