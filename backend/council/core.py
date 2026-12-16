"""評議会の骨組み: 候補・係の点・合計・残す数・記録・選ぶ画面（choice_pack）への渡し方。"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
JST = timezone(timedelta(hours=9))
DEFAULT_KEEP = 3
# 試し枠（憲法 第6条の5・2026-12-16）。全体の案から作った候補（meta の trial に案の id）を、
# 残す数のうち1つまで、点で負けていても入れる。選ばれたかを記録してから、全体の案を採るか決める
DEFAULT_TRIAL_SLOTS = 1
NEUTRAL = 5.0  # 材料が無いときの点（0〜10 のまん中）
MIN_POINTS, MAX_POINTS = 0.0, 10.0
LOG_NAME = "council_log.jsonl"
KINDS = ("title", "thumbnail", "short", "music")
KIND_LABEL = {"title": "タイトル", "thumbnail": "サムネ", "short": "ショートの場面", "music": "曲"}
# choice_pack の問いの id・選ぶものの key と同じ形
_CHOICE_KEY = re.compile(r"^[a-z][a-z0-9_]{0,23}$")


@dataclass
class Candidate:
    """候補1つ。``text`` はタイトルの文やショートのキャッチ、``path`` は絵・音のファイル。

    ``meta`` に係が使う材料を入れる（無ければその係は中立）:
    ``seconds``（ショートの長さ）・``hook``（山の種類: 実績・失敗談・格言・意外な事実）・``catch``（キャッチの行）・
    ``starts_on_caption`` / ``ends_on_caption``・``subtitles``（字幕の控えの場所か中身）・
    ``smile``（表情の数値 0〜1。vision scan の値）・``both_smiling``・``names``（絵の中の名前）・``tags``（数字係の目印）・
    ``trial``（全体の案から作った候補なら、その案の id。例 ``"2027-01:P3"``。試し枠に入る）
    """

    key: str
    kind: str
    label: str = ""
    text: str = ""
    path: str = ""
    meta: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict, kind: str = "") -> Candidate:
        known = {k: d[k] for k in ("key", "kind", "label", "text", "path") if d.get(k) not in (None, "")}
        known.setdefault("kind", kind)
        meta = dict(d.get("meta") or {})
        for k, v in d.items():  # 平らに書いた材料も meta に寄せる
            if k not in ("key", "kind", "label", "text", "path", "meta"):
                meta.setdefault(k, v)
        c = cls(**known, meta=meta)
        c.check()
        return c

    def check(self) -> None:
        if not str(self.key).strip():
            raise ValueError("候補に key がありません")
        if self.kind not in KINDS:
            raise ValueError(f"候補 {self.key} の kind は {', '.join(KINDS)} のどれかです: {self.kind!r}")

    @property
    def words(self) -> str:
        """好み・数字の係が言葉を探す所（文・名前・目印）。"""
        tags = self.meta.get("tags") or []
        return " ".join([self.text, self.label, " ".join(str(t) for t in tags)])


@dataclass
class Score:
    """係1人の点。``block`` があると、その候補は残す側に入らない（番組の決まりに合わない）。"""

    member: str
    role: str
    points: float
    reason: str
    block: str = ""


class Member:
    """係の土台。``score`` を書けば係が1人増える（``rank(members=[...])`` に足すだけ）。"""

    name = "member"
    role = "係"
    weight = 1.0

    def score(self, cand: Candidate, context: dict) -> Score:  # pragma: no cover - 土台
        raise NotImplementedError

    def neutral(self, reason: str) -> Score:
        return Score(self.name, self.role, NEUTRAL, reason)

    def made(self, points: float, reasons: list[str], block: str = "") -> Score:
        pts = max(MIN_POINTS, min(MAX_POINTS, round(points, 1)))
        return Score(self.name, self.role, pts, "・".join(r for r in reasons if r) or "特になし", block)


def load_candidates(data: dict | list) -> tuple[list[Candidate], dict]:
    """``{"kind": "title", "context": {...}, "candidates": [...]}`` か、候補の配列。"""
    if isinstance(data, list):
        data = {"candidates": data}
    kind = str(data.get("kind") or "")
    cands = [Candidate.from_dict(d, kind) for d in data.get("candidates") or []]
    keys = [c.key for c in cands]
    if len(set(keys)) != len(keys):
        raise ValueError(f"候補の key が重なっています: {keys}")
    if not cands:
        raise ValueError("候補がありません（candidates）")
    return cands, dict(data.get("context") or {})


def rank(candidates: list[Candidate], members: list[Member] | None = None, *, keep: int = DEFAULT_KEEP,
         context: dict | None = None, karte=None, metrics: list | None = None,
         trial_slots: int = DEFAULT_TRIAL_SLOTS) -> dict:
    """係ごとに点を付け、重みをかけて合計し、上から ``keep`` 個を残す（同点は出した順）。

    決まりに合わない候補（``block``）は点が高くても残さない。足りなくても決まりに合わない物で埋めない。
    捨てた候補も、点と理由ごと返す（記録に残して後で見返せる）。

    試し枠: 全体の案から作った候補（``meta["trial"]``）が点で残れなかったときは、残す物のいちばん下と
    入れ替えて ``trial_slots`` 個まで入れる（攻め）。いちばん上は入れ替えない（守り）ので、``keep`` が
    1 のときは入れない。決まりに合わない試しの候補は入れない。
    """
    from .members import default_members  # 循環を避ける

    if keep < 1:
        raise ValueError("残す数は1以上にしてください")
    if trial_slots < 0:
        raise ValueError("試し枠の数は0以上にしてください")
    context = dict(context or {})
    members = members if members is not None else default_members(karte=karte, metrics=metrics)
    rows = []
    for order, c in enumerate(candidates):
        scores = [m.score(c, context) for m in members]
        weights = {m.name: m.weight for m in members}
        total = round(sum(s.points * weights[s.member] for s in scores), 1)
        blocks = [s.block for s in scores if s.block]
        rows.append({"key": c.key, "kind": c.kind, "label": c.label, "text": c.text, "path": c.path,
                     "order": order, "total": total, "blocked": "・".join(blocks),
                     "trial": str(c.meta["trial"]) if c.meta.get("trial") else "", "trial_slot": False, "meta": c.meta,
                     "scores": [asdict(s) for s in scores]})
    ordered = sorted(rows, key=lambda r: (bool(r["blocked"]), -r["total"], r["order"]))
    kept = 0
    for n, r in enumerate(ordered, 1):
        r["rank"] = n
        r["kept"] = not r["blocked"] and kept < keep
        kept += r["kept"]
    _fill_trial_slots(ordered, keep, trial_slots)
    for r in ordered:
        r["why"] = _why(r, keep)
    return {
        "kind": candidates[0].kind if candidates else "",
        "keep": keep,
        "members": [{"name": m.name, "role": m.role, "weight": m.weight} for m in members],
        "kept": [r["key"] for r in ordered if r["kept"]],
        "dropped": [r["key"] for r in ordered if not r["kept"]],
        # 見せる物のうち全体の案から作った候補（試し枠で入れた物と、点で残った物の両方）
        "trial": [r["key"] for r in ordered if r["kept"] and r["trial"]],
        "candidates": ordered,
        "decided_by": "人（評議会は絞るだけ）",
    }


def _fill_trial_slots(ordered: list[dict], keep: int, slots: int) -> None:
    """点で残れなかった試しの候補を、残す物のいちばん下（試しでない物）と入れ替える。"""
    if keep < 2 or slots < 1:
        return
    waiting = [r for r in ordered if r["trial"] and not r["kept"] and not r["blocked"]]
    for t in waiting[:slots]:
        kept = [r for r in ordered if r["kept"] and not r["trial_slot"]]
        taken = sum(r["kept"] for r in ordered)
        if taken < keep:  # 空きがあれば入れるだけ
            t["kept"] = t["trial_slot"] = True
            continue
        if len(kept) <= 1:  # いちばん上（点で選んだ物）は入れ替えない
            return
        out = kept[-1]
        out["kept"] = False
        out["bumped_by"] = t["key"]
        t["kept"] = t["trial_slot"] = True


def _why(row: dict, keep: int) -> str:
    if row.get("trial_slot"):
        return f"試し枠（全体の案 {row['trial']} を試す）。合計 {row['total']} で {row['rank']} 番目だが、選ばれるかを見るために入れる"
    if row.get("bumped_by"):
        return f"合計 {row['total']} で {row['rank']} 番目。試し枠（{row['bumped_by']}）に場所をゆずった"
    if row["blocked"]:
        return f"決まりに合わないので残さない（{row['blocked']}）"
    if row["kept"]:
        best = max(row["scores"], key=lambda s: s["points"])
        return f"合計 {row['total']} で {row['rank']} 番目。いちばん点が高かった係: {best['role']}（{best['reason']}）"
    worst = min(row["scores"], key=lambda s: s["points"])
    return f"合計 {row['total']} で {row['rank']} 番目（残すのは {keep} つ）。低かった係: {worst['role']}（{worst['reason']}）"


def format_result(result: dict) -> str:
    """チャットに貼る短い日本語。"""
    label = KIND_LABEL.get(result["kind"], result["kind"])
    lines = [f"■ {label}の候補 {len(result['candidates'])} 個 → 美麗さんに見せる {len(result['kept'])} つ"]
    for r in result["candidates"]:
        mark = ("試し" if r.get("trial_slot") else "残す") if r["kept"] else "外す"
        name = r["label"] or r["text"] or r["key"]
        lines.append(f"{r['rank']}. [{mark}] {r['key']} {name}（合計 {r['total']}）")
        for s in r["scores"]:
            block = f" ×{s['block']}" if s["block"] else ""
            lines.append(f"    {s['role']} {s['points']}: {s['reason']}{block}")
    lines.append("決めるのは人です。外した候補も点と理由ごと残しています。")
    return "\n".join(lines)


# ---- 記録（消さずに足す） ----

def _check_dir(path: Path) -> None:
    r = path.resolve()
    if r == REPO or REPO in r.parents:
        raise ValueError(f"記録はリポジトリの中に置けません（公開のため）: {path}。共有フォルダか Drive を指定してください")


def record(log_dir: str | Path, result: dict, *, episode: str = "", note: str = "",
           now: datetime | None = None) -> dict:
    """評議会の結果を ``<log_dir>/council_log.jsonl`` に1行足す。前の行は読むだけで書き換えない。

    捨てた候補も点と理由ごと残す（後で「なぜ外したか」を見返せる）。同じ結果を2回足さない。
    """
    log_dir = Path(log_dir)
    _check_dir(log_dir)
    body = json.dumps(result, ensure_ascii=False, sort_keys=True)
    rid = "council:" + hashlib.sha256((episode + body).encode("utf-8")).hexdigest()[:16]
    path = log_dir / LOG_NAME
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and json.loads(line).get("id") == rid:
                return {"id": rid, "added": False, "path": str(path)}
    at = (now or datetime.now(JST)).isoformat(timespec="seconds")
    entry = {"id": rid, "at": at, "episode": episode, "note": note, "result": result}
    log_dir.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return {"id": rid, "added": True, "path": str(path)}


# ---- 選ぶ画面（choice_pack の spec）に渡す ----

_PATH_KIND = {".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image",
              ".wav": "audio", ".mp3": "audio", ".m4a": "audio", ".aac": "audio", ".flac": "audio"}


def _choice_key(key: str, n: int, used: set[str]) -> str:
    k = str(key).lower()
    if not _CHOICE_KEY.match(k) or k in used:
        k = f"o{n}"
    used.add(k)
    return k


def to_question(result: dict, qid: str, title: str, hint: str = "") -> dict:
    """残した候補だけを、choice_pack の問い1つにする（美麗さんの選ぶ画面に3つだけ出る）。

    選ぶ画面は絵（image）と音（audio）しか出せない。タイトルのように字だけの候補は、ここでは断る
    （チャットで ``format_result`` を見せる）。
    """
    kept = [r for r in result["candidates"] if r["kept"]]
    if len(kept) < 2:
        raise ValueError("選ぶ画面には2つ以上が要ります（残せた候補が足りません）")
    kinds = set()
    for r in kept:
        if not r["path"]:
            raise ValueError(f"候補 {r['key']} に絵や音のファイルがありません。字だけの候補は選ぶ画面にまだ出せません")
        kinds.add(_PATH_KIND.get(Path(r["path"]).suffix.lower(), ""))
    if len(kinds) != 1 or "" in kinds:
        raise ValueError(f"選ぶ画面に出せる絵か音のファイルにそろえてください: {sorted(kinds)}")
    used: set[str] = set()
    options = []
    for n, r in enumerate(kept, 1):
        best = max(r["scores"], key=lambda s: s["points"])
        options.append({"key": _choice_key(r["key"], n, used), "label": r["label"] or r["text"] or r["key"],
                        "path": r["path"], "note": f"{best['role']}: {best['reason']}"[:80],
                        "council_key": r["key"]})
    q = {"id": qid, "kind": kinds.pop(), "title": title, "options": options}
    if hint:
        q["hint"] = hint
    return q


def merge_question(spec: dict, question: dict) -> dict:
    """問いの控え（choice_pack の spec）に問いを入れる。同じ id があれば入れ替える（ほかの問いはそのまま）。"""
    out = dict(spec)
    qs = [q for q in out.get("questions") or [] if q.get("id") != question["id"]]
    pos = next((i for i, q in enumerate(out.get("questions") or []) if q.get("id") == question["id"]), len(qs))
    qs.insert(pos, question)
    out["questions"] = qs
    return out
