"""段1 plan: 回のフォルダから、美麗さんの選ぶ画面の問い（choice spec）と段の控え（plan.json）を作る。

ショートごとに4つ（サムネの候補が無ければ2つ減る）:

- 場面（image）: 評議会で候補を3つに絞り、好みカルテでこの人が選びそうな順に並べる
- サムネの表情（image・左右）: face_pick の候補のうち、残した場面の中のコマ（無ければ全体から）
- タイトル（text・選ぶ画面の新しい型）: 残した場面のタイトル案。自分で書くこともできる
- 切る強さ（slider・選ぶ画面の新しい型）: 話していない間をどこまで詰めるか。見本に長さを出す

AI は呼ばない（評議会も好みカルテも数えるだけ）。決めるのは美麗さん。
"""
from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from statistics import median

from backend.council import core as council
from backend.solo_finish import folder as fd
from backend.soul import taste_karte as tk
from backend.soul import voice_ledger as vl

KEEP = 3
THUMB_MAX = 6
CUT_DEFAULT = 50
SCENE_HINT = "上から、あなたが選びそうな順に並んでいます。ショートにしたい場面を1つ選んでください"


def _still(folder: Path, ep: dict, short_key: str, cand: dict, parts: list[tuple[float, float]],
           run: Callable[[list[str]], object]) -> Path:
    """場面の見本の静止画。候補に still があればそれ、無ければ完成版の真ん中のコマを1枚出す。"""
    if cand.get("still"):
        p = fd.resolve(folder, cand["still"])
        if not p.exists():
            raise fd.SoloError(f"{short_key} の {cand['key']} の静止画がありません: {p}")
        return p
    video = fd.resolve(folder, ep.get("video"))
    if not video or not video.exists():
        raise fd.SoloError(f"{short_key} の {cand['key']} に静止画（still）が無く、完成版（video）もありません")
    a, b = parts[0]
    dst = fd.out_dir(folder) / "stills" / f"{short_key}_{cand['key']}.jpg"
    dst.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{(a + b) / 2:.3f}", "-i", str(video), "-frames:v", "1",
         "-vf", "scale=1280:-2", "-q:v", "3", str(dst)])
    return dst


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def topics(karte: dict | None, base: str) -> list[str]:
    """カルテの中で、この種類の問い（s1_scene・s2_scene・scene など）の id。回をまたいで同じ種類を学ぶ。"""
    pat = re.compile(rf"^(?:[a-z][a-z0-9]*_)?{re.escape(base)}$")
    return sorted(t for t in ((karte or {}).get("picks") or {}) if pat.match(t))


def rank_by_karte(karte: dict | None, options: list[dict], base: str) -> list[dict]:
    """同じ種類の問いの好みを足し合わせて並べ替える。カルテが無い・記録が少ないときは元の順。"""
    ts = topics(karte, base)
    if not ts:
        return list(options)
    pts = [0.0] * len(options)
    for t in ts:
        for i, s in enumerate(tk.score_candidates(karte, options, t)):
            pts[i] += s
    order = sorted(range(len(options)), key=lambda i: -pts[i])
    return [options[i] for i in order]


def cut_default(events: list, person: str) -> int:
    """切る強さの既定: この人が前の回で選んだ強さのまん中。記録が無ければ 50。"""
    vals = []
    for e in events:
        if e.kind != "pick" or e.by != person:
            continue
        if not re.match(r"^(?:[a-z][a-z0-9]*_)?cut$", str(e.about or "")):
            continue
        try:
            vals.append(float(e.extra.get("option") or e.fix))
        except (TypeError, ValueError):
            continue
    if not vals:
        return CUT_DEFAULT
    return int(round(median(vals) / 5) * 5)


def _candidates(data: dict) -> list[dict]:
    shorts = data.get("shorts")
    if not isinstance(shorts, list) or not shorts:
        raise fd.SoloError(f"{fd.CANDIDATES} に shorts がありません")
    keys = [str(s.get("key") or "") for s in shorts]
    if any(not k for k in keys) or len(set(keys)) != len(keys):
        raise fd.SoloError(f"ショートの key が空か重なっています: {keys}")
    return shorts


def _thumb_options(folder: Path) -> dict[str, list[dict]]:
    p = Path(folder) / fd.THUMBS
    if not p.exists():
        return {}
    data = fd.read_json(p)
    out = {}
    for q in data.get("questions") or []:
        side = {"thumb_left": "left", "thumb_right": "right"}.get(str(q.get("id")))
        if side:
            out[side] = [o for o in q.get("options") or [] if o.get("path") and o.get("t") is not None]
    return out


def _inside(t: float, ranges: list[tuple[float, float]]) -> bool:
    return any(a <= t <= b for a, b in ranges)


def _title_lines(text: str) -> list[str]:
    parts = [x.strip() for x in re.split(r"[／/\n]", text) if x.strip()]
    return parts or [text.strip()]


def build(folder: str | Path, *, karte: dict | None = None, events: list | None = None,
          metrics: list | None = None, keep: int = KEEP, run: Callable[[list[str]], object] = _run) -> dict:
    """問いの控えと段の控えを作って solo/ に書き、段の控えを返す。"""
    folder = Path(folder)
    fd.check_outside(folder)
    ep = fd.episode(folder)
    segs = fd.segments(folder, ep)
    shorts = _candidates(fd.read_json(folder / fd.CANDIDATES))
    thumbs = _thumb_options(folder)
    events = list(events or [])
    out = fd.out_dir(folder)
    used: set[str] = set()
    questions: list[dict] = []
    plan_shorts: list[dict] = []
    skipped: list[dict] = []
    default_cut = cut_default(events, ep["person"])
    for s in shorts:
        key = str(s["key"])
        p = fd.prefix(key, used)
        cands_raw = s.get("candidates") or []
        if len(cands_raw) < 2:
            skipped.append({"short": key, "why": "場面の候補が2つ未満なので、選ぶ画面に出せません"})
            continue
        info: dict[str, dict] = {}
        cands = []
        for c in cands_raw:
            ck = str(c.get("key") or "")
            if not ck:
                raise fd.SoloError(f"{key} の場面の候補に key がありません")
            parts = fd.parts_seconds(c.get("parts") or [], segs)
            catch = [str(x) for x in c.get("catch") or []]
            still = _still(folder, ep, key, {**c, "key": ck}, parts, run)
            sec = fd.length(parts)
            # 評議会の長さの決まり（60秒）は、いちばん強く詰めたときの長さで見る（詰めれば入る場面を落とさない）
            fit = fd.length(fd.tighten(parts, segs, 100))
            label = str(c.get("label") or "／".join(catch) or ck)
            info[ck] = {"label": label, "parts": [list(x) for x in parts], "seconds": sec, "seconds_tightest": fit, "catch": catch,
                        "titles": [str(t) for t in c.get("titles") or []], "body": [str(b) for b in c.get("body") or []],
                        "tags": [str(t) for t in c.get("tags") or []], "post_label": str(c.get("post_label") or ""),
                        "hook": str(c.get("hook") or ""), "still": str(still)}
            cands.append(council.Candidate(key=ck, kind="short", label=label, text=" ".join(catch), path=str(still),
                                           meta={"seconds": fit, "seconds_as_is": sec, "hook": c.get("hook") or "", "catch": catch,
                                                 "starts_on_caption": True, "ends_on_caption": True}))
        result = council.rank(cands, keep=keep, metrics=metrics)
        council.record(out, result, episode=ep["episode"], note=f"solo_finish plan {key}")
        try:
            q_scene = council.to_question(result, f"{p}_scene", f"{key}：ショートにする場面はどれにしますか",
                                          SCENE_HINT)
        except ValueError as e:
            skipped.append({"short": key, "why": str(e)})
            continue
        for o in q_scene["options"]:
            ci = info[o["council_key"]]
            o["features"] = {"秒": ci["seconds"], **({"山": ci["hook"]} if ci["hook"] else {})}
        q_scene["options"] = rank_by_karte(karte, q_scene["options"], "scene")
        scenes = {o["key"]: {**info[o["council_key"]], "council_key": o["council_key"]} for o in q_scene["options"]}
        qs = [q_scene]
        ids = {"scene": q_scene["id"]}

        kept_ranges = [tuple(x) for sc in scenes.values() for x in sc["parts"]]
        thumb_map: dict[str, dict] = {}
        for side, word in (("left", "左"), ("right", "右")):
            opts = thumbs.get(side) or []
            near = [o for o in opts if _inside(float(o["t"]), kept_ranges)]
            from_near = len(near) >= 2
            pick = near if from_near else opts
            pick = rank_by_karte(karte, [dict(o) for o in pick], f"thumb_{side}")[:THUMB_MAX]
            if len(pick) < 2:
                continue
            qid = f"{p}_thumb_{side}"
            qs.append({"id": qid, "kind": "image", "title": f"{key}：サムネに使う{word}の方の表情はどれにしますか",
                       "hint": "このショートの場面の近くで、表情のよいコマを機械が選びました" if from_near
                       else "表情のよいコマを機械が選びました（場面の中には少なかったので全体から）",
                       "options": [{k: o[k] for k in ("key", "label", "path", "note", "features", "tags") if o.get(k)}
                                   for o in pick]})
            ids[f"thumb_{side}"] = qid
            thumb_map[side] = {str(o["key"]): {"path": str(o["path"]), "t": float(o["t"]),
                                               "label": str(o.get("label") or "")} for o in pick}

        titles: dict[str, dict] = {}
        t_opts = []
        for sk, sc in scenes.items():
            for text in sc["titles"] or (["／".join(sc["catch"])] if sc["catch"] else []):
                if any(t["text"] == text for t in titles.values()):
                    continue
                tid = f"t{len(titles) + 1}"
                titles[tid] = {"text": text, "scene": sk}
                t_opts.append({"id": tid, "text": text, "note": f"場面「{sc['label']}」の案"})
        if t_opts:
            qs.append({"id": f"{p}_title", "kind": "text", "title": f"{key}：タイトルはどれにしますか",
                       "hint": "画面の上に2行で出て、投稿のタイトルにもなります。「／」が改行です。自分で書いてもかまいません",
                       "options": t_opts, "allow_free": True})
        else:
            qs.append({"id": f"{p}_title", "kind": "text", "title": f"{key}：タイトルを書いてください",
                       "hint": "画面の上に2行で出て、投稿のタイトルにもなります。「／」が改行です", "options": [],
                       "allow_free": True})
        ids["title"] = f"{p}_title"

        top = scenes[q_scene["options"][0]["key"]]
        qs.append({"id": f"{p}_cut", "kind": "slider",
                   "title": f"{key}：話していない間を、どのくらい詰めますか",
                   "hint": f"いちばん上の場面（{top['label']}）のときの長さです。ショートは60秒までです",
                   "min": 0, "max": 100, "step": 5, "default": default_cut, "unit": "%",
                   "labels": {"0": "切らない", "100": "強く切る"},
                   "preview": fd.preview([tuple(x) for x in top["parts"]], segs)})
        ids["cut"] = f"{p}_cut"
        questions += qs
        plan_shorts.append({"key": key, "prefix": p, "questions": ids, "scenes": scenes, "titles": titles,
                            "thumbs": thumb_map, "council": {"kept": result["kept"], "dropped": result["dropped"]}})
    if not plan_shorts:
        raise fd.SoloError("選ぶ画面に出せるショートが1つもありません: "
                           + "・".join(f"{x['short']} {x['why']}" for x in skipped))
    fd.assign_layouts(plan_shorts, ep)
    by_id = {q["id"]: q for q in questions}
    for ps in plan_shorts:
        if ps["trial"]:
            q = by_id[ps["questions"]["scene"]]
            q["hint"] = f"{q['hint']}　{fd.TRIAL_HINT}" if q.get("hint") else fd.TRIAL_HINT
    _check_images(questions)
    spec = {"title": f"{ep['episode']}のショート", "episode": ep["episode"],
            "intro": "ショートを1本ずつ、上から順に選んでください。問いは上から順に並んでいます。押すとその場で保存されます",
            **({"due": ep["due"]} if ep.get("due") else {}), "questions": questions}
    fd.write_json(out / fd.SPEC, spec)
    plan = {"version": 1, "kind": "avs.solo_finish.plan", "made_at": fd.now_iso(), "episode": ep["episode"],
            "recording": ep["recording"], "person": ep["person"], "customer": ep["customer"],
            "karte": bool(karte), "spec": fd.SPEC, "shorts": plan_shorts, "skipped": skipped,
            "note": "決めるのは美麗さん。評議会は場面を3つに絞るだけで、外した候補も council_log.jsonl に残す"}
    fd.write_json(out / fd.PLAN, plan)
    return plan


def _check_images(questions: list[dict]) -> None:
    """選ぶ画面が読める型（image・text・slider など）を、選ぶ画面の決まり（choice_pack.check）で確かめる。"""
    # 重い読み込み（字幕のパッケージ）があるので、使う時だけ読む。choice_pack と同じく PYTHONPATH=./backend が要る
    try:
        from backend.subtitle_engine import choice_pack as cp
    except ImportError as e:
        raise fd.SoloError(f"選ぶ画面の検査を読み込めません（{e}）。PYTHONPATH=./backend を付けて流してください") from e

    old = [q for q in questions if q.get("kind") in cp.QUESTION_KINDS]
    if old:
        cp.check({"questions": old})


def load_karte(path: str | None, voice: str | None, ep: dict) -> tuple[dict | None, list]:
    """カルテ（ファイルか、声の記録から作る）と、その人の声。"""
    events = vl.read_all(voice, ep["customer"], ep["person"]) if voice else []
    if path:
        return fd.read_json(Path(path)), events
    if events:
        return tk.build(events, person=ep["person"], customer=ep["customer"]), events
    return None, events
