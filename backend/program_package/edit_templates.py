"""編集テンプレート（型）— 同じ素材を、選んだ型の見た目とテンポで書き出す（AI なし・0円）。

2026-12-25 北原さん「対談動画以外の自動編集テンプレートを増やし、テンプレート選択による自動編集の幅を広げたい」。
当初構想の4つの型（`backend/template_constants.py` の PRODUCTION_TEMPLATES）は、字の速さや間の数字だけで絵が無かった。
ここでは型ごとに、間の詰め方・寄り・つなぎ・色味・字幕・見出し・曲と効果音まで決め、1つの下書きから書き出す。

型は `backend/config/edit_templates/<id>.json`。足すときはファイルを1つ増やすだけで、コードは変えない
（新しい見せ方の部品が要るときだけ `template_look.py` に足す）。対談の型 `talk_birei` は今までの道具（kai）で作る。

下書き（draft）は、素材の時刻で書く::

    {"title": "米を書く", "name": "北原美麗", "material": "RAW.mp4",
     "items": [{"kind": "talk", "start": 0.3, "end": 4.1, "text": "…", "strong": "生まれつき", "focus": [0.48, 0.27]},
               {"kind": "hand", "start": 4.6, "end": 21.1, "steps": [{"at": 5.4, "text": "点をふたつ"}]}]}

聞き取り済みの収録は、承認した編集の固定（lock）から `draft_of` で作れる。

使い方（リポジトリ直下で）::

    python -m backend.program_package.edit_templates list
    python -m backend.program_package.edit_templates draft --lock LOCK.json --material RAW.mp4 --out draft.json
    python -m backend.program_package.edit_templates render doc_quiet --draft draft.json --out OUT.mp4 --music-dir 曲
    python -m backend.program_package.edit_templates sheet doc_quiet --draft draft.json --out 一覧.jpg   # 書き出す前の下見
    python -m backend.program_package.edit_templates portal --media media.json --out templates.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

DIR = Path(__file__).resolve().parents[1] / "config" / "edit_templates"
FPS = 30
LEAST = 0.3        # これより短い切れ端は作らない（秒）
ICONS_MAX = 3
# 画面（ポータル）に出す項目の長さ。gws-apps ops-console/README.md「編集テンプレートの受け渡し」と同じ
LIMITS = {"name": 12, "line": 20}
SHOOT_CHARS = 7        # 8字からスマホで2行に折れる


class TemplateError(Exception):
    pass


@dataclass
class Shot:
    """書き出しの1切れ。start・end は素材の秒、n は出来上がりのコマの数。"""
    kind: str                    # talk / hand / hook
    start: float
    end: float
    n: int
    at: int                      # 出来上がりの何コマ目から
    speed: float = 1.0
    zoom: tuple[float, float] = (1.0, 1.0)
    focus: tuple[float, float] = (0.5, 0.5)
    text: str = ""
    strong: str = ""
    step: int | None = None      # 手順の番号（0 から）
    steps: list[str] = field(default_factory=list)
    first: bool = True           # 元の1つ（発話・手元）の最初の切れか
    last: bool = True

    @property
    def seconds(self) -> float:
        return self.n / FPS


def load_all(folder: Path = DIR) -> dict[str, dict]:
    out = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]
    return {t["id"]: t for t in sorted(out, key=lambda t: t.get("order", 99))}


def load(key: str, folder: Path = DIR) -> dict:
    """id か、当初構想の型の id（legacy）で1つ読む。"""
    every = load_all(folder)
    for t in every.values():
        if key in (t["id"], t.get("legacy")):
            return t
    raise TemplateError(f"「{key}」という型はありません（{'・'.join(every)}）")


# ─── 下書き ──────────────────────────────────────────────

def draft_of(lock: dict, material: str | Path, *, title: str = "", name: str = "") -> dict:
    """承認した編集の固定（字幕は切った後の時刻）を、素材の時刻の下書きにする。"""
    items, at, spans = [], 0.0, []
    for a, b in lock["ranges"]:
        spans.append((at, float(a), float(b)))
        at += float(b) - float(a)
    for seg in lock["segments"]:
        for t0, a, b in spans:
            if t0 - 1e-6 <= seg["start"] < t0 + (b - a):
                items.append({"kind": "talk", "start": round(a + seg["start"] - t0, 3),
                              "end": round(min(b, a + seg["end"] - t0), 3), "text": seg["text"].replace("\n", "")})
                break
    return {"title": title, "name": name, "material": str(material), "items": items}


_RUNS = (re.compile(r"「([^」]{2,10})」"), re.compile(r"[0-9０-９]+[^\s、。0-9０-９]{0,2}"),
         re.compile(r"[ァ-ヶー]{3,10}"), re.compile(r"[一-龥々]{2,6}"))


def strong_of(item: dict) -> str:
    """字幕で目立たせる言葉。決めてあればそれ、無ければ「」の中・数字・カタカナ・漢字の順で一番長い物。"""
    if "strong" in item:
        return item["strong"]
    for run in _RUNS:
        found = [m.group(m.lastindex or 0) for m in run.finditer(item.get("text", ""))]
        if found:
            return max(found, key=len)
    return ""


# ─── 切り方 ──────────────────────────────────────────────

def _frames(seconds: float) -> int:
    return max(1, round(seconds * FPS))


def _zoom(t: dict, count: int) -> tuple[float, float]:
    z = t.get("zoom") or {}
    a, b = float(z.get("from", 1.0)), float(z.get("to", 1.0))
    punch = z.get("punch")
    base = float(punch[count % len(punch)]) if punch else 1.0
    return a * base, b * base


def _hand_spans(item: dict, rule: dict) -> list[tuple[float, float, int | None]]:
    """手元の場面から使う所（素材の秒）。早送りにしても決めた長さに収める。"""
    a, b, speed = float(item["start"]), float(item["end"]), float(rule.get("speed", 1.0))
    budget = float(rule.get("seconds", b - a)) * speed      # 使える素材の秒
    steps = item.get("steps") or []
    if rule.get("mode") == "steps" and steps:
        ends = [float(s["at"]) for s in steps[1:]] + [b]
        each = budget / len(steps)
        out = []
        for i, (s, e) in enumerate(zip(steps, ends)):
            s0 = float(s["at"])
            # 長い手順は終わりの側を残す（書き上がりが見える所）
            out.append((max(s0, e - each), e, i))
        return out
    if b - a <= budget:
        return [(a, b, None)]
    cuts = int(rule.get("cuts", 1)) if rule.get("mode") == "even" else 1
    each = budget / cuts
    if cuts == 1:
        return [(b - each, b, None)]                         # 書き上がりまで
    gap = (b - a - each) / (cuts - 1)
    return [(a + k * gap, a + k * gap + each, None) for k in range(cuts)]


def shots(template: dict, draft: dict, length: float | None = None) -> list[Shot]:
    """型の間の詰め方・手元の見せ方・寄りの順で、下書きを切れに分ける。length は素材の長さ（秒）。"""
    items = draft["items"]
    order = (draft.get("pick") or {}).get(template["id"])
    use = [items[i] for i in order] if order is not None else items
    if not use:
        raise TemplateError("下書きに場面がありません")
    pace, out, at, count = template["pace"], [], 0, 0
    every = float((template.get("zoom") or {}).get("every", 0))

    def add(kind, a, b, speed=1.0, **more):
        nonlocal at, count
        n = _frames((b - a) / speed)
        out.append(Shot(kind, a, b, n, at, speed, _zoom(template, count), **more))
        at += n
        count += 1

    hook = template.get("hook")
    hands = [i for i in use if i["kind"] == "hand"]
    if hook and draft.get("title") and hands:                # 結果を先に見せる
        end = float(hands[-1]["end"])
        add("hook", max(float(hands[-1]["start"]), end - hook["seconds"]), end, text=draft["title"])
    for item in use:
        a, b = float(item["start"]), float(item["end"])
        focus = tuple(item.get("focus") or (0.5, 0.5))
        if item["kind"] == "hand":
            rule = {**template["hand"], **(item.get("hand") or {})}
            names, spans = [s["text"] for s in item.get("steps") or []], _hand_spans(item, rule)
            for k, (s, e, step) in enumerate(spans):
                add("hand", s, e, float(rule.get("speed", 1.0)), focus=focus, step=step, steps=names,
                    first=k == 0, last=k == len(spans) - 1)
            continue
        # 前後の間は、次の発話に食い込まない所まで
        others = [i for i in items if i is not item and i["kind"] == "talk"]
        before = max((float(i["end"]) for i in others if float(i["end"]) <= a + 1e-6), default=0.0)
        after = min((float(i["start"]) for i in others if float(i["start"]) >= b - 1e-6), default=length or b + 60)
        head = min(pace["head"], max(0.0, (a - before) / 2))
        gap = max(0.0, after - b)
        tail = min(pace["tail"], gap / 2 if gap < pace["pause_max"] else pace["tail"], gap)
        a, b = max(0.0, a - head), b + tail
        if length:
            b = min(b, length)
        parts = max(1, round((b - a) / every)) if every else 1
        for k in range(parts):
            s, e = a + (b - a) * k / parts, a + (b - a) * (k + 1) / parts
            add("talk", s, e, text=item["text"], strong=strong_of(item), focus=focus,
                first=k == 0, last=k == parts - 1)
    return out


def total(rows: list[Shot]) -> float:
    return (rows[-1].at + rows[-1].n) / FPS


# ─── 画面（ポータル）へ渡す一覧 ────────────────────────────

def problems(t: dict) -> list[str]:
    out = []
    for key, most in LIMITS.items():
        if not t.get(key) or len(t[key]) > most:
            out.append(f"{t['id']}: {key} は1〜{most}字")
    if t.get("status") not in ("使える", "準備中"):
        out.append(f"{t['id']}: status は「使える」か「準備中」")
    if t.get("shape") not in ("横", "縦"):
        out.append(f"{t['id']}: shape は「横」か「縦」")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", t["id"]):
        out.append(f"{t['id']}: id は英小文字・数字・_")
    shoot = t.get("shoot") or []
    if len(shoot) > ICONS_MAX or any(len(s["text"]) > SHOOT_CHARS for s in shoot):
        out.append(f"{t['id']}: shoot は{ICONS_MAX}つまで、1つ{SHOOT_CHARS}字まで")
    return out


def portal(templates: dict[str, dict], media: dict[str, dict]) -> dict:
    """運用の画面が読む JSON。media は {id: {"poster": Drive の id, "sample": Drive の id}}。"""
    bad = [p for t in templates.values() for p in problems(t)]
    if bad:
        raise TemplateError("／".join(bad))
    keys = ("id", "name", "line", "like", "status", "shape", "length")
    rows = []
    for key, t in templates.items():
        m = media.get(key) or {}
        if not m.get("poster"):          # 絵の無い型は画面に出ない
            continue
        rows.append({**{k: t[k] for k in keys if k in t}, "poster": m["poster"],
                     **({"sample": m["sample"]} if m.get("sample") else {}), "shoot": t.get("shoot") or []})
    return {"kind": "avs.edit_templates", "version": 1, "templates": rows}


def _read(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write(path: str, data: dict) -> None:
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="edit_templates", description="編集テンプレート（型）で書き出す")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    d = sub.add_parser("draft")
    d.add_argument("--lock", required=True)
    d.add_argument("--material", required=True)
    d.add_argument("--title", default="")
    d.add_argument("--name", default="")
    d.add_argument("--out", required=True)
    for cmd in ("render", "sheet"):
        r = sub.add_parser(cmd)
        r.add_argument("template")
        r.add_argument("--draft", required=True)
        r.add_argument("--out", required=True)
        if cmd == "render":
            r.add_argument("--music-dir")
            r.add_argument("--crf", type=int, default=18)
    o = sub.add_parser("portal")
    o.add_argument("--media", required=True)
    o.add_argument("--out", required=True)
    a = p.parse_args(argv)
    try:
        if a.cmd == "list":
            for t in load_all().values():
                print(f"{t['id']:<15} {t['name']}（{t['status']}）{t['line']}")
        elif a.cmd == "draft":
            _write(a.out, draft_of(_read(a.lock), a.material, title=a.title, name=a.name))
        elif a.cmd == "portal":
            _write(a.out, portal(load_all(), _read(a.media)))
        else:
            from backend.program_package import template_render as tr
            t = load(a.template)
            if t.get("engine") != "template":
                raise TemplateError(f"「{t['name']}」は対談の道具で作ります: "
                                    f"python -m backend.program_package.kai init --program {t.get('program')}")
            if a.cmd == "sheet":
                tr.sheet(t, _read(a.draft), a.out)
            else:
                tr.render(t, _read(a.draft), a.out, music_dir=a.music_dir, crf=a.crf)
            print(a.out)
    except TemplateError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
