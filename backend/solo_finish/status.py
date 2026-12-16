"""段4 status: 今どこまで済んで、美麗さんが次に何をすればよいかを1〜3行の日本語で出す（スマホの画面に出す文の元）。

段は5つ: plan（Claude が選ぶ画面を作る）→ answer（美麗さんが選ぶ）→ apply（Claude が指示書を作る）→
render（書き出しを待つ。木曜8時のあと）→ post（北原さんが投稿の表を見る）。美麗さんの操作があるのは answer だけ。
"""
from __future__ import annotations

from pathlib import Path

from backend.solo_finish import apply as ap
from backend.solo_finish import folder as fd

STAGES = ("plan", "answer", "apply", "render", "post")


def _rendered(folder: Path, recording: str, keys: list[str]) -> list[str]:
    out = fd.out_dir(folder) / fd.RENDER / "out"
    return [k for k in keys if (out / f"{recording}_{k}.mp4").exists()]


def status(folder: str | Path, events: list) -> dict:
    folder = Path(folder)
    out = fd.out_dir(folder)
    if not (out / fd.PLAN).exists():
        return {"stage": "plan", "missing": [],
                "lines": ["いまは準備中です。Claude が選ぶ画面を作っています。", "美麗さんの操作はまだありません。"]}
    now = ap.collect(folder, events)
    missing = now["missing"]
    others = now.get("others") or []
    problems = [(it["key"], p) for it in now["shorts"] for p in it["problems"]]
    if missing or problems:
        lines = []
        if missing:
            lines.append(f"選ぶ画面で、あと {len(missing)} つ選んでください。")
            lines.append(f"次は「{missing[0]['title']}」です。")
        if problems:
            k, p = problems[0]
            lines.append(f"{k} は{p}")
        if others and len(lines) < 3:
            lines.append(f"「{others[0]['title']}」は、書いてもらったことをもとに Claude が候補を出し直します。")
        return {"stage": "answer", "missing": missing, "others": others, "lines": lines[:3]}
    if others:
        return {"stage": "plan", "missing": [], "others": others,
                "lines": [f"「{others[0]['title']}」は、どれも違うと書いてもらいました。ありがとうございます。",
                          "書いてもらったことをもとに、Claude が候補を出し直します（美麗さんの操作はありません）。"]}
    written = fd.read_json(out / fd.INSTRUCTIONS) if (out / fd.INSTRUCTIONS).exists() else None
    if not written or _picked(written) != _picked(now):
        return {"stage": "apply", "missing": [],
                "lines": ["全部選び終わりました。ありがとうございます。", "Claude が仕上げの指示書を作ります（美麗さんの操作はありません）。"]}
    keys = [it["key"] for it in now["shorts"] if it["ready"]]
    done = _rendered(folder, now["recording"], keys)
    if len(done) < len(keys):
        return {"stage": "render", "missing": [],
                "lines": [f"仕上げの準備ができました（ショート {len(keys)} 本）。",
                          "書き出しは木曜8時のあとに行います。美麗さんの操作はありません。"]}
    return {"stage": "post", "missing": [],
            "lines": [f"ショート {len(keys)} 本ができました。", "北原さんが投稿の表を確かめたら、予約投稿します。"]}


def _picked(doc: dict) -> list:
    """指示書のうち、答えで決まる所だけ（時刻を除いて比べる）。"""
    return [(it["key"], it.get("evidence"), it.get("parts")) for it in doc["shorts"]]
