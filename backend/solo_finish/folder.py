"""回のフォルダの読み書きと、ショートの区間の計算（切る強さ・60秒）。AI は呼ばない。

回のフォルダ（リポジトリの外。共有フォルダか Drive の写し）に置くもの::

    <回のフォルダ>/
      solo_episode.json        回の控え（収録ID・回の名前・字幕・lock・raw・投稿文の共通部分）
      shorts_candidates.json   ショートごとの場面の候補（Claude が字幕を読んで書く。shorts-cut の手順1）
      thumb_choices.json       サムネの表情の候補（face_pick の出力。無ければサムネの問いは出さない）
      <字幕>.subtitles.json    承認済みの字幕（solo_episode.json の subtitles）
      solo/                    この道具が書く物（問いの控え・段の控え・指示書・書き出しの命令）

時刻はすべて**完成版の時刻**（shorts-cut と同じ）。書き出しの道具（shorts.py）が lock をたどって raw に直す。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path

from backend.program_package import shorts as sh

REPO = Path(__file__).resolve().parents[2]
JST = timezone(timedelta(hours=9))
EPISODE = "solo_episode.json"
CANDIDATES = "shorts_candidates.json"
THUMBS = "thumb_choices.json"
OUT = "solo"
SPEC = "choices_spec.json"
PLAN = "plan.json"
INSTRUCTIONS = "instructions.json"
RENDER = "render"
MAX_SECONDS = 60.0
# 切る強さ（0〜100）: 字幕と字幕の間（話していない所）を、この秒まで残す。0 は切らない
GAP_LOOSE = 1.45  # 強さ 1 のときに残す間（秒）
GAP_TIGHT = 0.25  # 強さ 100 のときに残す間（秒）
_PREFIX = re.compile(r"[^a-z0-9]")
# 見せ方の試し: 既定は額縁、3本に1本だけ縦（2026-12-16 北原さんの決定）。回の控えの trial_layout で変えられる
TRIAL_LAYOUT = {"layout": "vertical", "every": 3}
TRIAL_NOTE = "縦長の試し（{every}本に1本）"
TRIAL_HINT = "このショートは縦長（スマホの画面いっぱい）で書き出す試しの1本です。見え方の感想があれば、ひとことで教えてください"


class SoloError(ValueError):
    """止める理由（平易な日本語）。"""


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def out_dir(folder: Path) -> Path:
    return Path(folder) / OUT


def check_outside(path: Path) -> None:
    """声・選ぶもの・出演者の情報はリポジトリ（公開）に入れない。"""
    r = Path(path).resolve()
    if r == REPO or REPO in r.parents:
        raise SoloError(f"回のフォルダはリポジトリの中に置けません（公開のため）: {path}。共有フォルダか Drive の写しを指定してください")


def read_json(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise SoloError(f"ファイルがありません: {path}") from e
    except ValueError as e:
        raise SoloError(f"{path} が JSON として読めません: {e}") from e


def write_json(path: Path, data: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def episode(folder: Path) -> dict:
    """回の控え。足りない欄は止める（あとの段で困らないように最初に言う）。"""
    ep = read_json(Path(folder) / EPISODE)
    for k in ("recording", "episode", "person", "subtitles"):
        if not str(ep.get(k) or "").strip():
            raise SoloError(f"{EPISODE} に {k} がありません")
    ep.setdefault("customer", "美麗書院")
    ep.setdefault("layout", "frame")
    ep.setdefault("trial_layout", dict(TRIAL_LAYOUT))
    return ep


def trial_positions(n: int, every: int) -> list[int]:
    """n 本のうち、試しの形にする本の番号（0 から）。every 本に1本、各組の最後。

    every 本に満たない回でも1本は試す（試さないと次の回の決め手が残らない）。
    """
    if n < 1 or every < 1:
        return []
    picks = [i for i in range(n) if (i + 1) % every == 0]
    return picks if picks else [n - 1]


def assign_layouts(shorts: list[dict], ep: dict) -> list[dict]:
    """ショートごとの見せ方（layout）と、試しかどうか（trial）を決めて shorts に書き込む。

    回の既定（ep["layout"]）が額縁のとき、trial_layout の形を every 本に1本だけ試す
    （憲法 第6条の5 の試し枠と同じ考え。2026-12-16 北原さん「3本に1本だけ縦」）。
    trial_layout を null にした回や、既定がもう試しの形の回では試さない。
    """
    base = ep["layout"]
    trial = ep.get("trial_layout")
    lay = str(trial.get("layout", "")) if isinstance(trial, dict) else ""
    every = int(trial.get("every", 0)) if isinstance(trial, dict) else 0
    picks = set(trial_positions(len(shorts), every)) if lay and lay != base else set()
    for i, s in enumerate(shorts):
        s["layout"] = lay if i in picks else base
        s["trial"] = TRIAL_NOTE.format(every=every) if i in picks else ""
    return shorts


def resolve(folder: Path, p: str | None) -> Path | None:
    if not p:
        return None
    q = Path(p)
    return q if q.is_absolute() else Path(folder) / q


def segments(folder: Path, ep: dict) -> list[dict]:
    data = read_json(resolve(folder, ep["subtitles"]))
    segs = data.get("segments") if isinstance(data, dict) else data
    if not segs:
        raise SoloError(f"字幕に segments がありません: {ep['subtitles']}")
    return sorted(segs, key=lambda s: float(s["start"]))


def prefix(key: str, used: set[str]) -> str:
    """ショートの key（S1 など）から、問いの id の頭（s1）を作る。選ぶ画面の id の形に合わせる。"""
    p = _PREFIX.sub("", str(key).lower())[:8]
    if not p or not p[0].isalpha():
        p = "s" + p
    base, n = p, 2
    while p in used:
        p = f"{base[:6]}{n}"
        n += 1
    used.add(p)
    return p


# ---- 区間 ----

def parts_seconds(parts: list, segs: list[dict]) -> list[tuple[float, float]]:
    """候補の区間（"m:ss" は字幕の出だし、数は秒）を秒にする。shorts.py と同じ読み方。"""
    try:
        out = [sh.snap(p, segs) for p in parts]
    except ValueError as e:  # 字幕の無い所を "m:ss" で書いた
        raise SoloError(f"区間 {parts} の近くに字幕がありません。秒の数で書いてください") from e
    if not out or any(b <= a for a, b in out):
        raise SoloError(f"区間が読めません: {parts}")
    return out


def length(parts: list[tuple[float, float]]) -> float:
    return round(sum(b - a for a, b in parts), 2)


def allowed_gap(level: float) -> float | None:
    """切る強さから、残す間（秒）。0 は切らない（None）。"""
    lv = max(0.0, min(100.0, float(level)))
    if lv <= 0:
        return None
    return round(GAP_LOOSE - (GAP_LOOSE - GAP_TIGHT) * (lv - 1) / 99, 3)


def tighten(parts: list[tuple[float, float]], segs: list[dict], level: float) -> list[tuple[float, float]]:
    """字幕と字幕の間が長い所を、残す間まで縮めた区間（完成版の秒）。言葉は1つも切らない。

    間の真ん中を抜くので、言い終わりと言い出しの前後は少しずつ残る。字幕の無い区間（揮毫など）は縮めない。
    """
    keep = allowed_gap(level)
    if keep is None:
        return [(round(a, 3), round(b, 3)) for a, b in parts]
    out: list[tuple[float, float]] = []
    for a, b in parts:
        inside = [(max(a, float(s["start"])), min(b, float(s["end"]))) for s in segs
                  if float(s["end"]) > a and float(s["start"]) < b]
        inside = [x for x in inside if x[1] > x[0]]
        if len(inside) < 2:
            out.append((a, b))
            continue
        cur = a
        for (_, e1), (s2, _) in pairwise(inside):
            gap = s2 - e1
            if gap > keep:
                cut_from, cut_to = e1 + keep / 2, s2 - keep / 2
                if cut_from > cur:
                    out.append((cur, cut_from))
                cur = cut_to
        out.append((cur, b))
    return [(round(x, 3), round(y, 3)) for x, y in out if y - x > 0.05]


def preview(parts: list[tuple[float, float]], segs: list[dict], levels=(0, 25, 50, 75, 100)) -> list[dict]:
    """スライダーの見本の文（強さごとの長さ）。"""
    out = []
    for lv in levels:
        sec = length(tighten(parts, segs, lv))
        over = "（60秒を超えます）" if sec > MAX_SECONDS else ""
        out.append({"at": lv, "text": f"約{round(sec)}秒になります{over}"})
    return out
