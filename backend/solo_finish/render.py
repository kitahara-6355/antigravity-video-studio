"""段3 render: 指示書から、縦切りの書き出しの命令と、投稿の表の下書きを作る（投稿はしない）。

- 書き出しは ``backend.program_package.shorts``（話している人の顔を追う縦切り ``layout: vertical``・
  字幕とタイトル2行の焼き込み。中で ffmpeg を呼ぶ）の指定ファイルと命令にする
- **既定は命令を書くだけ。** 重い書き出しは木曜8時のあとに置く決まりなので、``run=True``（CLI の ``--run``）は人が決める
- 投稿の表は ``youtube_publish`` の日程と表の形で下書きにする。北原さんが見るのはこの表だけ。
  投稿そのもの（``youtube_publish run --yes``）はしない
"""
from __future__ import annotations

import shlex
import subprocess
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from backend import youtube_publish as yp
from backend.solo_finish import folder as fd

PY = "python"


def _post_item(item: dict, scene: dict, common: list[str]) -> dict:
    """1本の投稿文。どの回にも付くハッシュタグ（common）と同じものは外す（shorts_kit が重なりで止めるため）。"""
    title = item["title"]["text"].replace("／", " ").replace("/", " ")
    body = scene.get("body") or []
    label = scene.get("post_label") or scene.get("label") or item["key"]
    tags = [t for t in dict.fromkeys(scene.get("tags") or []) if t not in common]
    return {"title": " ".join(title.split()), "body": body, "tags": tags,
            "label": label.replace("／", "_").replace("/", "_").replace(" ", "_")}


def spec_for(folder: Path, doc: dict, plan: dict, ep: dict) -> tuple[dict, list[dict]]:
    """shorts.py と shorts_kit.py がそのまま読める指定ファイル。出せない1本は理由つきで外す。"""
    scenes = {s["key"]: s["scenes"] for s in plan["shorts"]}
    clips, items, held = [], {}, []
    posts = ep.get("posts") or {}
    common = posts.get("tags") or ["#Shorts"]
    for it in doc["shorts"]:
        if not it["ready"]:
            held.append({"short": it["key"], "why": "・".join(it["problems"]) or "まだ答えがそろっていません"})
            continue
        clips.append({"key": it["key"], "title": it["title"]["lines"], "parts": it["parts"], "layout": it["layout"]})
        items[it["key"]] = _post_item(it, scenes[it["key"]][it["scene"]["key"]], common)
    spec = {
        "recording": ep["recording"],
        "lock": str(fd.resolve(folder, ep.get("lock")) or ""),
        "names": ep.get("names", ""),
        "layout": ep["layout"],
        **{k: ep[k] for k in ("speaker_side", "channels", "background", "frame") if ep.get(k)},
        "note": "solo_finish render が美麗さんの答え（生の声の記録）から作った。時刻は完成版の秒"
                + ("。仮の答え（いちばん上の案）を含む" if doc.get("provisional") else ""),
        "clips": clips,
        "trials": {it["key"]: it["trial"] for it in doc["shorts"] if it.get("trial") and it["key"] in items},
        "post_order": {"order": [c["key"] for c in clips], "pace": posts.get("pace", "本編の翌日から2日おき"),
                       "decided": "下書き（北原さんが投稿の表を見て決める）"},
        "posts": {"main_url": posts.get("main_url"), "footer": posts.get("footer") or [],
                  "tags": common, "items": items},
    }
    return spec, held


def commands(folder: Path, ep: dict, spec_path: Path, keys: list[str]) -> list[list[str]]:
    rd = fd.out_dir(folder) / fd.RENDER
    raw = fd.resolve(folder, ep.get("raw"))
    subs = fd.resolve(folder, ep["subtitles"])
    if not keys:
        return []
    return [
        [PY, "-m", "backend.program_package.shorts", str(spec_path), "--raw", str(raw or "<つないだ raw>"),
         "--subs", str(subs), "--out", str(rd / "out"), "--only", *keys],
        [PY, "-m", "backend.program_package.shorts_kit", str(spec_path), "--rendered", str(rd / "out"),
         "--out", str(rd / "投稿用")],
    ]


def post_table(doc: dict, spec: dict, *, main_at: datetime, deadline: date, hour: int = 20) -> str:
    """ショートの投稿の表の下書き（youtube_publish plan と同じ表の形）。"""
    order = spec["post_order"]["order"]
    times = yp.short_schedule(main_at, len(order), deadline, hour=hour)
    thumbs = {it["key"]: it.get("thumb") for it in doc["shorts"]}
    items = []
    for n, (k, at) in enumerate(zip(order, times), 1):
        p = spec["posts"]["items"][k]
        th = thumbs.get(k) or {}
        thumb = " / ".join(Path(v["path"]).name for v in th.values()) or None
        items.append(yp.Item("short", f"{n:02d}_{k}_{p['label']}.mp4", p["title"], "",
                             list(dict.fromkeys(spec["posts"]["tags"] + p["tags"])), at.isoformat(), thumb, None))
    table = yp.render_plan(items)
    trials = spec.get("trials", {})
    if trials:
        table += "\n\n試し: " + "、".join(f"{k} は{v}" for k, v in trials.items()) + "。美麗さんの感想と再生の数を見て、次の回の既定を決めます。"
    prov = [it["key"] for it in doc["shorts"] if it.get("provisional") and it["key"] in order]
    if prov:
        table += ("\n\n仮の答え: " + "・".join(prov) + " は、美麗さんがまだ選んでいない所を、選ぶ画面でいちばん上の案で"
                  "埋めています。美麗さんが選んだら、変わった1本だけ書き出し直します。")
    return table


LAYOUTS = ("frame", "vertical")


def set_layouts(folder: Path, layouts: dict[str, str], *, who: str = "北原さん") -> list[str]:
    """指示書の見た目を1本ずつ変える（例 {"S3": "frame"}）。変えた本は試し枠から外し、notes に残す。

    2026-12-17 上野回の S3（縦の試し）が「近すぎて見てられない」で額縁に戻したとき、
    長い python の一行を PC に貼ってもらったので、render の口（--layout S3=frame）にした。
    """
    out = fd.out_dir(folder)
    doc = fd.read_json(out / fd.INSTRUCTIONS)
    items = {it["key"]: it for it in doc["shorts"]}
    changed = []
    for key, lay in layouts.items():
        if lay not in LAYOUTS:
            raise fd.SoloError(f"見た目は {' か '.join(LAYOUTS)} です: {key}={lay}")
        if key not in items:
            raise fd.SoloError(f"指示書に {key} がありません（あるのは {' '.join(items)}）")
        it = items[key]
        if it.get("layout") == lay and not it.get("trial"):
            continue
        it.setdefault("notes", []).append(
            f"{datetime.now(fd.JST).date().isoformat()} {who}: 見た目を {it.get('layout')} から {lay} に変えた")
        it["layout"], it["trial"] = lay, ""
        changed.append(key)
    if changed:
        fd.write_json(out / fd.INSTRUCTIONS, doc)
    return changed


def _fonts_ready() -> None:
    from backend.program_package import thumbnail as th
    if th.ensure_fonts():
        print("字の形（フォント）が無かったので取ってきました")


def build(folder: str | Path, *, run: bool = False, runner: Callable[[list[str]], object] | None = None,
          main_at: datetime | None = None, deadline: date | None = None,
          only: list[str] | None = None, fonts: Callable[[], object] | None = None) -> dict:
    """only: 書き出す本を絞る（例 ["S3"]。見た目を変えた1本だけ出し直すとき）。投稿用はいつも全部作り直す。"""
    folder = Path(folder)
    fd.check_outside(folder)
    ep = fd.episode(folder)
    out = fd.out_dir(folder)
    doc = fd.read_json(out / fd.INSTRUCTIONS)
    plan = fd.read_json(out / fd.PLAN)
    spec, held = spec_for(folder, doc, plan, ep)
    rd = out / fd.RENDER
    spec_path = fd.write_json(rd / "shorts_spec.json", spec)
    keys = [c["key"] for c in spec["clips"]]
    if only:
        unknown = [k for k in only if k not in keys]
        if unknown:
            raise fd.SoloError(f"書き出せる本に {' '.join(unknown)} がありません（あるのは {' '.join(keys) or 'なし'}）")
        keys = [k for k in keys if k in only]
    cmds = commands(folder, ep, spec_path, keys)
    if keys and not ep.get("lock"):
        held.append({"short": "全部", "why": f"{fd.EPISODE} に lock（編集の固定）がないので、書き出しの前に足してください"})
    lines = ["# 美麗さんの答えから作った、ショートの書き出しの命令（リポジトリ直下で流す）",
             "# 重い書き出しなので、木曜8時のあとに流す。流すかどうかは人が決める",
             *[shlex.join(c) for c in cmds]]
    (rd / "commands.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    table = None
    if main_at and deadline and keys:
        table = post_table(doc, spec, main_at=main_at, deadline=deadline)
        (out / "投稿の表_下書き.md").write_text(
            f"# {ep['episode']} ショートの投稿の表（下書き）\n\n{table}\n\n"
            "投稿はまだしていません。北原さんが見て OK なら、本編とあわせて "
            "`python -m backend.youtube_publish plan <回フォルダ> ...` で確かめてから予約します。\n",
            encoding="utf-8")
    ran = []
    if run and cmds and not any(h["short"] == "全部" for h in held):
        (fonts or _fonts_ready)()
        go = runner or (lambda c: subprocess.run(c, check=True, cwd=fd.REPO))
        for c in cmds:
            go(c)
            ran.append(shlex.join(c))
    return {"spec": str(spec_path), "commands": [shlex.join(c) for c in cmds], "keys": keys, "held": held,
            "table": table, "ran": ran}
