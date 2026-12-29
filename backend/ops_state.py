"""回ごとの運用の状態（段取り10・2026-12-16）。

対談1本を「今どの工程か・誰の番か・締切・次の画面」でスマホから見られるように、
回のフォルダに状態のファイル ``ops_state.json`` を作る。GWS の運用の画面
（``.claude/skills/ops-console/webapp``）がこのファイルを読んで一覧に出す。

工程と、済み・まだの決め方（どれも回のフォルダにある物だけで決める。推測で埋めない）:

| 工程 | 誰の番 | 用意できた印 | 済みの印 |
| --- | --- | --- | --- |
| 字幕の確認 | 美麗・北原 | ``review_pack.json``（確認用の小分け） | ``marks*.json``（Claude が印を取り込んだ控え） |
| 選ぶ画面 | 美麗 | ``choices.json`` | 生の声の記録に、問い（場面の問いを除く）すべての答え（pick）がある |
| 仕上げの確認 | 北原 | 名前に「確認用」が入った mp4 | 承認の台帳（program_approvals.json）にこの収録の本編が「承認済み」 |
| 投稿の表 | 北原 | ``publish_plan.json``（このモジュールの ``publish-plan`` が書く） | ``publish_ok.json`` が OK で、表の id が今の表と同じ |
| 予約投稿 | Claude | 投稿の表が済み | ``youtube_upload_log.json`` に表の全部の行が上がった記録 |

印が無い工程は「用意中」（Claude の番）。前の工程が済んでいないうちは「まだ」。
字幕の確認と選ぶ画面は同じ日に頼むので、選ぶ画面は字幕の確認を待たない。

人が決めたこと（締切・手で付けた済み）は ``ops_state.json`` に残し、作り直しても消さない。
手で付けた済みには、付けた人と証拠が要る。

使い方（リポジトリ直下で。回のフォルダは Drive の 40_完成/<収録ID> を手元に写した物など、リポジトリの外）::

    python -m backend.ops_state update <回フォルダ> [--voice-root <声の台帳>] [--recording <収録ID>]
    python -m backend.ops_state show <回フォルダ>
    python -m backend.ops_state due <回フォルダ> <工程> 2026-12-20        # 締切（none で消す）
    python -m backend.ops_state set <回フォルダ> <工程> 済み --by 北原 --evidence "<日時と言葉>"   # auto で戻す
    python -m backend.ops_state publish-plan <回フォルダ> --main-at 2026-12-20T20:00 --deadline 2027-01-03
    python -m backend.ops_state rows <回フォルダ>...                    # 案件台帳のシートに貼る行（JSON）

費用は0円（AI も外のサービスも呼ばない）。投稿・予約はしない（それは youtube_publish run --yes）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "backend" / "config" / "ops_console.json"
STATE_NAME = "ops_state.json"
PLAN_NAME = "publish_plan.json"
OK_NAME = "publish_ok.json"
UPLOAD_LOG_NAME = "youtube_upload_log.json"  # youtube_publish.LOG_NAME と同じ
KIND = "avs.ops_state"
PLAN_KIND = "avs.publish_plan"
JST = timezone(timedelta(hours=9))

# 工程の並び（id・画面に出す名前・誰の番）
STAGES: tuple[tuple[str, str, str], ...] = (
    ("caption", "字幕の確認", "美麗・北原"),
    ("pick", "選ぶ画面", "美麗"),
    ("finish", "仕上げの確認", "北原"),
    ("publish", "投稿の表", "北原"),
    ("upload", "予約投稿", "Claude"),
)
STAGE_IDS = tuple(s[0] for s in STAGES)
STAGE_NAMES = {s[0]: s[1] for s in STAGES}
# 名前でも id でも指せるように
STAGE_ALIASES = {**{s[0]: s[0] for s in STAGES}, **{s[1]: s[0] for s in STAGES}}
# 前の工程（これが済むまで「まだ」）。字幕の確認と選ぶ画面は同じ日に頼むので並ぶ
DEPENDS = {"caption": None, "pick": None, "finish": "caption", "publish": "finish", "upload": "publish"}

DONE, TURN, PREP, WAIT = "済み", "番", "用意中", "まだ"
STATUSES = (DONE, TURN, PREP, WAIT)
CLAUDE = "Claude"


class OpsError(ValueError):
    """状態のファイルを作れない・変えられない理由。"""


# ---------------------------------------------------------------- 小道具


def _now() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _rel(folder: Path, p: Path) -> str:
    return p.relative_to(folder).as_posix()


def _find(folder: Path, pattern: str) -> list[Path]:
    """回のフォルダの中（下のフォルダも）で名前が合う物。隠しファイルは見ない。"""
    return sorted(p for p in folder.rglob(pattern)
                  if p.is_file() and not any(part.startswith(".") for part in p.relative_to(folder).parts))


def load_config(path: Path = CONFIG_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def stage_id(name: str) -> str:
    sid = STAGE_ALIASES.get(name)
    if sid is None:
        raise OpsError(f"工程は {'・'.join(STAGE_IDS)}（または {'・'.join(STAGE_NAMES.values())}）のどれか: {name}")
    return sid


# ---------------------------------------------------------------- 工程ごとの判定
# どれも (status, detail, evidence) を返す。status は DONE / TURN / PREP（WAIT は後で前の工程から決める）


def judge_caption(folder: Path) -> tuple[str, str, list[str]]:
    packs = _find(folder, "review_pack.json")
    if not packs:
        return PREP, "確認用の小分け（review_pack.json）をまだ置いていません", []
    marks = _find(folder, "marks*.json")
    if marks:
        return DONE, f"印を取り込みました（{len(marks)} ファイル）", [_rel(folder, p) for p in marks]
    return TURN, "字幕の画面で確かめてください", [_rel(folder, p) for p in packs]


def _episode_label(pack_dir: Path, choices: Mapping[str, Any]) -> str:
    """生の声の「回」の名前。ウェブアプリは review_pack.json の label か run を使う（Code.js の packInfo_）。"""
    pack = _read_json(pack_dir / "review_pack.json")
    if isinstance(pack, dict) and (pack.get("label") or pack.get("run")):
        return str(pack.get("label") or pack.get("run"))
    return str(choices.get("label") or choices.get("episode") or "")


def required_questions(choices: Mapping[str, Any]) -> list[str]:
    """答えが要る問いの id。場面の問い（直したい所を書く・任意）は数えない。"""
    return [str(q["id"]) for q in choices.get("questions") or []
            if isinstance(q, dict) and q.get("id") and q.get("kind") != "scenes"]


def answered_questions(events: Sequence[Any], episode: str) -> set[str]:
    """生の声の記録（voice_ledger.Event）から、この回で答えのある問いの id。"""
    out = set()
    for e in events:
        if getattr(e, "kind", "") != "pick" or getattr(e, "episode", "") != episode:
            continue
        q = (getattr(e, "extra", {}) or {}).get("q") or getattr(e, "about", "")
        if q:
            out.add(str(q))
    return out


def judge_pick(folder: Path, events: Sequence[Any] | None) -> tuple[str, str, list[str]]:
    files = _find(folder, "choices.json")
    if not files:
        return PREP, "選ぶもの（choices.json）をまだ置いていません", []
    need: dict[str, str] = {}  # 問いの id → 回の名前
    for f in files:
        choices = _read_json(f)
        if not isinstance(choices, dict):
            return PREP, f"{_rel(folder, f)} が JSON として読めません", [_rel(folder, f)]
        label = _episode_label(f.parent, choices)
        for q in required_questions(choices):
            need[q] = label
    evidence = [_rel(folder, f) for f in files]
    if not need:
        return DONE, "答えが要る問いはありません", evidence
    if events is None:
        return TURN, f"問い {len(need)} 件（答えは生の声の記録で確かめます。--voice-root を付けて更新）", evidence
    got = {q for q, label in need.items() if q in answered_questions(events, label)}
    if len(got) == len(need):
        return DONE, f"問い {len(need)} 件すべてに答えがあります", evidence
    return TURN, f"問い {len(need)} 件のうち {len(got)} 件に答えがあります", evidence


def judge_finish(folder: Path, recording: str, ledger: Mapping[str, Any] | None) -> tuple[str, str, list[str]]:
    reviews = [p for p in _find(folder, "*.mp4") if "確認用" in p.name]
    items = [i for i in (ledger or {}).get("items", [])
             if i.get("recording") == recording and i.get("kind") == "episode"]
    approved = [i for i in items if i.get("state") == "承認済み"]
    if approved:
        keys = "・".join(str(i.get("key")) for i in approved)
        return DONE, f"本編 {keys} が承認済み", [_rel(folder, p) for p in reviews]
    if not reviews and not items:
        return PREP, "仕上げの確認用（名前に「確認用」の mp4）をまだ置いていません", []
    waiting = [i for i in items if i.get("state") == "承認待ち"]
    detail = ("確認用を見て、品質確認のラベルか OK をください"
              + (f"（承認待ち: {'・'.join(str(i.get('key')) for i in waiting)}）" if waiting else ""))
    return TURN, detail, [_rel(folder, p) for p in reviews]


def judge_publish(folder: Path) -> tuple[str, str, list[str]]:
    plan = _read_json(folder / PLAN_NAME)
    if not isinstance(plan, dict):
        return PREP, "投稿の表（publish_plan.json）をまだ作っていません", []
    ev = [PLAN_NAME]
    if plan.get("errors"):
        return PREP, f"投稿の表に直す所が {len(plan['errors'])} 件あります（Claude が直します）", ev
    ok = _read_json(folder / OK_NAME)
    if not isinstance(ok, dict) or ok.get("plan_id") != plan.get("plan_id"):
        return TURN, "投稿の表を見て、OK か直しを押してください", ev
    ev.append(OK_NAME)
    if ok.get("decision") == "ok":
        return DONE, f"{ok.get('by') or '北原'}さんが OK（{ok.get('at', '')}）", ev
    note = str(ok.get("note") or "").strip()
    return PREP, "直しの依頼があります" + (f": {note[:60]}" if note else "") + "（Claude が直します）", ev


def judge_upload(folder: Path) -> tuple[str, str, list[str]]:
    try:
        from backend import youtube_publish as yp
    except ImportError:  # pragma: no cover - backend/ を直接 sys.path に載せている経路向け
        import youtube_publish as yp  # type: ignore[no-redef]
    plan = _read_json(folder / PLAN_NAME)
    files = [str(i.get("file")) for i in plan.get("items", [])] if isinstance(plan, dict) else []
    log = _read_json(folder / UPLOAD_LOG_NAME)
    log = log if isinstance(log, dict) else {}
    done = [f for f in files if (yp.uploaded(log, f) or {}).get("video_id")]
    ev = [UPLOAD_LOG_NAME] if log else []
    if files and len(done) == len(files):
        return DONE, f"{len(files)} 本を予約しました", ev
    if done:
        return PREP, f"{len(files)} 本のうち {len(done)} 本を予約しました（続きを上げます）", ev
    return PREP, "表の OK の後に予約投稿します", ev


# ---------------------------------------------------------------- 組み立て


def build(folder: str | Path, *, recording: str | None = None, events: Sequence[Any] | None = None,
          ledger: Mapping[str, Any] | None = None, previous: Mapping[str, Any] | None = None,
          now: str | None = None) -> dict:
    """回の状態（JSON にできる辞書）。previous の締切と手で付けた済みは引き継ぐ。"""
    folder = Path(folder)
    if not folder.is_dir():
        raise OpsError(f"回のフォルダがありません: {folder}")
    previous = previous or {}
    recording = recording or str(previous.get("recording") or "") or folder.name
    due = {k: v for k, v in (previous.get("due") or {}).items() if k in STAGE_IDS and v}
    manual = {k: v for k, v in (previous.get("manual") or {}).items() if k in STAGE_IDS}
    judged = {
        "caption": judge_caption(folder),
        "pick": judge_pick(folder, events),
        "finish": judge_finish(folder, recording, ledger),
        "publish": judge_publish(folder),
        "upload": judge_upload(folder),
    }
    stages: list[dict] = []
    status_of: dict[str, str] = {}
    for sid, name, who in STAGES:
        status, detail, evidence = judged[sid]
        by_hand = sid in manual
        if by_hand:
            m = manual[sid]
            status, detail = DONE, f"{m.get('by')}さんが済みにしました（{m.get('evidence')}）"
        dep = DEPENDS[sid]
        if status != DONE and dep and status_of.get(dep) != DONE:
            status = WAIT
            detail = f"{STAGE_NAMES[dep]}が済んでから"
        status_of[sid] = status
        stages.append({"id": sid, "name": name, "status": status,
                       "who": CLAUDE if status == PREP else ("" if status in (DONE, WAIT) else who),
                       "due": due.get(sid, ""), "detail": detail, "evidence": evidence, "by_hand": by_hand})
    current = next((s for s in stages if s["status"] != DONE), None)
    turns = [s for s in stages if s["status"] in (TURN, PREP)]
    return {
        "kind": KIND, "version": 1,
        "recording": recording,
        "updated_at": now or _now(),
        "current": current["id"] if current else "",
        "current_name": current["name"] if current else "すべて済み",
        "turn": list(dict.fromkeys(w for s in turns for w in s["who"].split("・") if w)),  # 出てきた順・重ねない
        "next_due": min((s["due"] for s in stages if s["status"] != DONE and s["due"]), default=""),
        "stages": stages,
        "due": due,
        "manual": manual,
        "notes": ["済み・まだは回のフォルダにある物だけで決めています（推測で埋めない）",
                  "投稿・予約はこのファイルではしません"],
    }


def load_state(folder: Path) -> dict:
    data = _read_json(folder / STATE_NAME)
    return data if isinstance(data, dict) and data.get("kind") == KIND else {}


def write_state(folder: Path, state: Mapping[str, Any]) -> Path:
    p = folder / STATE_NAME
    p.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return p


def set_due(previous: Mapping[str, Any], stage: str, day: str) -> dict:
    sid = stage_id(stage)
    out = dict(previous)
    due = dict(out.get("due") or {})
    if day in ("", "none"):
        due.pop(sid, None)
    else:
        try:
            date.fromisoformat(day)
        except ValueError:
            raise OpsError(f"締切は 2026-12-20 の形で書いてください: {day}") from None
        due[sid] = day
    out["due"] = due
    return out


def set_manual(previous: Mapping[str, Any], stage: str, status: str, *, by: str = "", evidence: str = "") -> dict:
    sid = stage_id(stage)
    out = dict(previous)
    manual = dict(out.get("manual") or {})
    if status == "auto":
        manual.pop(sid, None)
    elif status == DONE:
        if not by.strip() or not evidence.strip():
            raise OpsError("手で済みにするには、決めた人（--by）と証拠（--evidence）が要ります")
        manual[sid] = {"by": by.strip(), "evidence": evidence.strip(), "at": _now()}
    else:
        raise OpsError(f"手で付けられるのは「{DONE}」か「auto」（判定に戻す）だけです: {status}")
    out["manual"] = manual
    return out


# ---------------------------------------------------------------- 投稿の表


def plan_id(items: Sequence[Mapping[str, Any]]) -> str:
    """表の中身の指紋。表が変わったら前の OK は使えない。"""
    body = json.dumps(list(items), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def build_publish_plan(folder: str | Path, *, main_at: datetime, deadline: date, now: datetime | None = None,
                       **kwargs: Any) -> dict:
    """youtube_publish の下書きを、運用の画面が読む JSON にする。上げない・予約しない。"""
    try:
        from backend import youtube_publish as yp
    except ImportError:  # pragma: no cover - backend/ を直接 sys.path に載せている経路向け
        import youtube_publish as yp  # type: ignore[no-redef]
    folder = Path(folder)
    items = yp.build_plan(folder, main_at=main_at, deadline=deadline, **kwargs)
    rows = [asdict(it) for it in items]
    return {
        "kind": PLAN_KIND, "version": 1,
        "plan_id": plan_id(rows),
        "made_at": _now(),
        "items": rows,
        "errors": yp.validate(items, folder, now=now, log=yp.load_log(folder)),
        "markdown": yp.render_plan(items, yp.load_log(folder)),
        "manual_steps": {"main": list(yp.MANUAL_MAIN), "short": list(yp.MANUAL_SHORT)},
        "note": "北原さんが運用の画面で OK を押すと publish_ok.json に残ります。上げるのは youtube_publish run --yes",
    }


# ---------------------------------------------------------------- 案件台帳の行


def ledger_row(state: Mapping[str, Any], columns: Mapping[str, str]) -> dict:
    """案件台帳のシートの1行（列の名前は設定 ops_console.json の columns）。"""
    stage = next((s for s in state.get("stages", []) if s["id"] == state.get("current")), None)
    values = {
        "episode": state.get("recording", ""),
        "stage": state.get("current_name", ""),
        "turn": "・".join(state.get("turn") or []),
        "due": state.get("next_due", ""),
        "detail": stage["detail"] if stage else "",
        "updated": state.get("updated_at", ""),
    }
    return {columns[k]: values.get(k, "") for k in columns}


# ---------------------------------------------------------------- 表示


def render(state: Mapping[str, Any]) -> str:
    lines = [f"{state.get('recording')}  今: {state.get('current_name')}  番: {'・'.join(state.get('turn') or []) or '—'}"]
    for s in state.get("stages", []):
        due = f"  締切 {s['due']}" if s.get("due") else ""
        who = f"（{s['who']}）" if s.get("who") else ""
        lines.append(f"  {s['name']}: {s['status']}{who}{due}  {s['detail']}")
    return "\n".join(lines)


def _voice_events(root: str | None) -> list | None:
    if not root:
        return None
    try:
        from backend.soul import voice_ledger as vl
    except ImportError:  # pragma: no cover
        from soul import voice_ledger as vl  # type: ignore[no-redef]
    return vl.read_all(root)


def _approvals(path: str | None) -> dict:
    try:
        from backend.revenue import program_gate as pg
    except ImportError:  # pragma: no cover
        from revenue import program_gate as pg  # type: ignore[no-redef]
    return pg.load(path)


def _check_outside(folder: Path) -> None:
    r = folder.resolve()
    if r == ROOT or ROOT in r.parents:
        raise OpsError(f"回のフォルダはリポジトリの外に置いてください（公開のため）: {folder}")


# ---------------------------------------------------------------- CLI


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="回ごとの運用の状態（ops_state.json）を作る・見る")
    sub = p.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("update", help="回のフォルダの物から状態を作り直して書く")
    u.add_argument("folder", type=Path)
    u.add_argument("--recording", default=None, help="収録ID（既定はフォルダ名）")
    u.add_argument("--voice-root", default=None, help="生の声の台帳（選ぶ画面の答えを読む）")
    u.add_argument("--approvals", default=None, help="承認の台帳（既定 backend/config/program_approvals.json）")
    u.add_argument("--dry-run", action="store_true", help="書かずに出すだけ")
    s = sub.add_parser("show", help="書いてある状態を出す")
    s.add_argument("folder", type=Path)
    d = sub.add_parser("due", help="工程の締切を決める（none で消す）")
    d.add_argument("folder", type=Path)
    d.add_argument("stage")
    d.add_argument("day")
    m = sub.add_parser("set", help="工程を手で済みにする（auto で判定に戻す）")
    m.add_argument("folder", type=Path)
    m.add_argument("stage")
    m.add_argument("status", help="済み か auto")
    m.add_argument("--by", default="")
    m.add_argument("--evidence", default="")
    for sp in (d, m):
        sp.add_argument("--voice-root", default=None)
        sp.add_argument("--approvals", default=None)
    pp = sub.add_parser("publish-plan", help="投稿の表（publish_plan.json）を書く。上げない")
    pp.add_argument("folder", type=Path)
    pp.add_argument("--main-at", required=True, help="本編の公開日時（JST）例 2026-12-20T20:00")
    pp.add_argument("--deadline", required=True, help="ショートを出し切る日（JST）例 2027-01-03")
    pp.add_argument("--main", default=None)
    pp.add_argument("--thumb", default=None)
    pp.add_argument("--playlist", default=None)
    pp.add_argument("--short-hour", type=int, default=20)
    r = sub.add_parser("rows", help="案件台帳のシートに貼る行（JSON）")
    r.add_argument("folders", type=Path, nargs="+")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    a = _parse(argv)
    if a.cmd == "rows":
        cols = load_config()["columns"]
        rows = [ledger_row(load_state(f), cols) for f in a.folders if load_state(f)]
        print(json.dumps({"head": list(cols.values()), "rows": rows}, ensure_ascii=False, indent=1))
        return 0
    folder: Path = a.folder
    _check_outside(folder)
    if a.cmd == "show":
        state = load_state(folder)
        if not state:
            print(f"{folder / STATE_NAME} がありません。update で作ってください", file=sys.stderr)
            return 1
        print(render(state))
        return 0
    if a.cmd == "publish-plan":
        main_at = datetime.fromisoformat(a.main_at)
        if main_at.tzinfo is None:
            main_at = main_at.replace(tzinfo=JST)
        kw: dict[str, Any] = {"main": a.main, "thumb": a.thumb, "short_hour": a.short_hour}
        if a.playlist:
            kw["playlist"] = a.playlist
        plan = build_publish_plan(folder, main_at=main_at, deadline=date.fromisoformat(a.deadline), **kw)
        (folder / PLAN_NAME).write_text(json.dumps(plan, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(plan["markdown"])
        if plan["errors"]:
            print("\n直す所:\n" + "\n".join(f"- {e}" for e in plan["errors"]), file=sys.stderr)
        print(f"\n{folder / PLAN_NAME} に書きました（表の id {plan['plan_id']}）。上げてはいません")
        return 0
    previous = load_state(folder)
    if a.cmd == "due":
        previous = set_due(previous, a.stage, a.day)
    elif a.cmd == "set":
        previous = set_manual(previous, a.stage, a.status, by=a.by, evidence=a.evidence)
    # 声の台帳の場所は前に使った物を引き継ぐ（締切を決めただけで選ぶ画面の判定が消えないように）
    voice_root = getattr(a, "voice_root", None) or previous.get("voice_root") or None
    state = build(folder, recording=getattr(a, "recording", None), events=_voice_events(voice_root),
                  ledger=_approvals(getattr(a, "approvals", None)), previous=previous)
    state["voice_root"] = voice_root or ""
    print(render(state))
    if not getattr(a, "dry_run", False):
        print(f"\n{write_state(folder, state)} に書きました")
    return 0


def _cli(argv: list[str] | None = None) -> int:
    try:
        return main(argv)
    except ValueError as e:  # OpsError と youtube_publish の PublishError（表を作れない理由）
        print(f"止めました: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
