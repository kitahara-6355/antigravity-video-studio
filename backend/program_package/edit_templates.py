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

お店・商品の型では、ほかに points（よい所。話に出た順に印が付く）・info（終わりの札の、場所や時間）・
場面ごとの label（「はじめ」「店内」などの札）を書ける。題が無ければ終わりの札は出ない。
商品・お店の型には「PR」の札がずっと出る（`"pr": "広告"` で言い換え、`"pr": false` で外す）。お客さまの素材は
`draft --customer` で作る。声を外の AI へ送らず、どの型でも「PR」が付く（docs/CUSTOMER_MATERIAL_20261225.md）。

手元の場面は、筆の動きから手順の区切りと名前を付ける（`hand_steps`・AI なし）。聞き取り済みの収録は、承認した編集の固定（lock）から `draft_of` で作れる。

使い方（リポジトリ直下で）::

    python -m backend.program_package.edit_templates list
    python -m backend.program_package.edit_templates draft --material RAW.mp4 --title 題 --out draft.json   # 聞き取りから
    python -m backend.program_package.edit_templates draft --customer --material RAW.mp4 --title 題 --out draft.json   # お客さまの素材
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

from backend import customer_mode

DIR = Path(__file__).resolve().parents[1] / "config" / "edit_templates"
FPS = 30
LEAST = 0.3        # これより短い切れ端は作らない（秒）
ICONS_MAX = 3
POINTS_MAX = 4        # よい所の一覧に並べられる数
# 画面（ポータル）に出す項目の長さ。gws-apps ops-console/README.md「編集テンプレートの受け渡し」と同じ
LIMITS = {"name": 12, "line": 20}
SHOOT_CHARS = 7        # 8字からスマホで2行に折れる


class TemplateError(Exception):
    pass


@dataclass
class Shot:
    """書き出しの1切れ。start・end は素材の秒、n は出来上がりのコマの数。"""
    kind: str                    # talk / hand / hook / card / close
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
    label: str = ""              # 場面の札（「はじめ」「店内」など。下書きの label）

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


FACE_GAP = 2.0       # 顔がこの秒数より長く映らず、だれも話していない所を「手元」とみなす
HAND_LEAST = 3.0


def draft_from(segments: list[dict], frames: list[dict], length: float, material: str | Path, *,
               title: str = "", name: str = "", steps: list[str] | None = None, labelled=None,
               size: tuple[int, int] = (1280, 720)) -> dict:
    """聞き取った字幕と、顔の地図（vision.scan）から下書きを作る。

    だれも話さず顔も映らない所を手元の場面とみなす。話しながら書いている所は、声を残すため話の場面にする。
    steps（手順の名前）を渡すと、一番長い手元の場面を手順の数で等分して付ける。時刻は下書きで直せる。
    labelled は手元の場面を受け取り、角度で分けて手順を付けた場面の並びを返す関数（hand_steps）。
    """
    talk = sorted(({"kind": "talk", "start": round(float(s["start"]), 3), "end": round(float(s["end"]), 3),
                    "text": s["text"].replace("\n", "").rstrip("。")} for s in segments if s["text"].strip()),
                  key=lambda i: i["start"])
    for i, after in zip(talk, talk[1:]):          # 次の発話と重なる尻は切る（同じ声が2度流れないように）
        if after["start"] - i["start"] >= LEAST:
            i["end"] = min(i["end"], after["start"])
    for i in talk:
        boxes = [max(f["faces"], key=lambda x: x["box"][3] - x["box"][1])["box"]
                 for f in frames if i["start"] <= f["t"] <= i["end"] and f["faces"]]
        if boxes:                                # 顔の真ん中（横 1280 に縮めたコマの座標）
            mid = sorted(boxes, key=lambda b: b[0])[len(boxes) // 2]
            i["focus"] = [round((mid[0] + mid[2]) / 2 / 1280, 3), round((mid[1] + mid[3]) / 2 / (1280 * size[1] / size[0]), 3)]
    hands, at = [], 0.0
    for a, b in [(i["start"], i["end"]) for i in talk] + [(length, length)]:
        faces = [f["t"] for f in frames if f["faces"] and at <= f["t"] <= a]
        marks = [at, *faces, a]
        for s, e in zip(marks, marks[1:]):
            if e - s >= max(FACE_GAP, HAND_LEAST):
                edge = 0.5                       # 場面の切れ目をまたがないように端を少し落とす
                hands.append({"kind": "hand", "start": round(s + edge, 3), "end": round(e - edge, 3)})
        at = max(at, b)
    if labelled is not None and hands:
        hands = [new for h in hands for new in (labelled(h) or [h])]
    if steps and hands and not any(h.get("steps") for h in hands):
        longest = max(hands, key=lambda h: h["end"] - h["start"])
        each = (longest["end"] - longest["start"]) / len(steps)
        longest["steps"] = [{"at": round(longest["start"] + each * k, 3), "text": t} for k, t in enumerate(steps)]
    return {"title": title, "name": name, "material": str(material),
            "items": sorted(talk + hands, key=lambda i: i["start"])}


def tighten(segments: list[dict], speech: list[tuple[float, float]]) -> list[dict]:
    """字幕の前後の無音を落とす（間の長さは型が決めるので、下書きには声の所だけを書く）。"""
    out = []
    for s in segments:
        a, b = float(s["start"]), float(s["end"])
        voiced = [(max(a, x), min(b, y)) for x, y in speech if min(b, y) - max(a, x) > 0.1]
        out.append({**s, "start": voiced[0][0], "end": voiced[-1][1]} if voiced else dict(s))
    return out


def short_captions(segments: list[dict], chars: int = 14) -> list[dict]:
    """2行に入らない長い文を、言葉の切れ目で分ける。時刻は字数で割り、あとで声に合わせる。"""
    from backend.subtitle_engine.text_formatter import split_into_captions
    out = []
    for s in segments:
        text = s["text"].replace("\n", "")
        long = split_into_captions(text, chars, 2) if len(text) > chars * 2 else []
        parts = [p.replace("\n", "") for p in long] or [text]          # 分ける道具（BudouX）が無ければそのまま
        at, each = float(s["start"]), (float(s["end"]) - float(s["start"])) / max(1, sum(map(len, parts)))
        for p in parts:
            out.append({**s, "text": p, "start": round(at, 3), "end": round(at + each * len(p), 3)})
            at += each * len(p)
    return out


def _heard(material: str | Path, customer: bool) -> list[dict]:
    """聞き取り。お客さまの素材は手元の5つだけで聞き、Claude が文字だけを読んで直す（声は外へ出ない）。"""
    if not customer:
        from backend.subtitle_engine import gemini_transcriber
        return gemini_transcriber.transcribe(material).segments
    from backend.subtitle_engine import local_listeners
    try:
        return local_listeners.transcribe(material)
    except local_listeners.ReadingNeeded as e:
        raise TemplateError(f"{e}。書けたら同じ命令をもう一度打ちます") from e
    except RuntimeError as e:                    # 道具が無い。Gemini には切り替えない
        raise TemplateError(str(e)) from e


def auto_draft(material: str | Path, *, customer: bool = False, **more) -> dict:
    """撮った動画1本から下書きを作る。聞き取りは Gemini の無料枠、顔の検出は手元（0円）。

    customer はお客さまの素材。声も映像も外の AI へ送らず、下書きにも印を残す（書き出しでも通信を見張り、「PR」を出す）。
    """
    if customer:
        customer_mode.enter()
    customer = customer_mode.on()
    mark = {"customer": True} if customer else {}
    from backend.program_package import face_runtime, hand_steps, vision
    from backend.program_package.template_render import has_sound
    from backend.subtitle_engine import aligner, coverage
    eye = face_runtime.tools(expr=False)[0]
    if eye is None:
        raise TemplateError("顔を見つける道具がありません（pip install onnxruntime）")
    seen = vision.scan(Path(material), fps=1.0, eye=eye)

    def labelled(hand: dict) -> list[dict]:
        rgb = hand_steps.read(material, hand["start"], hand["end"])
        return hand_steps.label(rgb, hand["start"], more.get("title", ""), more.get("steps") or None)
    size = tuple(seen["source_size"])
    if not has_sound(material):                  # 音の無い、手元だけの動画
        return {**draft_from([], seen["frames"], seen["duration"], material, labelled=labelled, size=size, **more), **mark}
    heard = short_captions(_heard(material, customer))
    # Gemini の時刻は長い無音の後でずれる（2026-12-25 実測で約5秒）。字の時刻は手元の音声認識に合わせる
    tokens = aligner.tokens_for(str(material))
    if not tokens:
        raise TemplateError("字幕の時刻を合わせる道具がありません"
                            "（pip install sherpa-onnx のあと python -m backend.subtitle_engine.aligner --setup）")
    aligner.align_captions(heard, tokens)
    speech, _ = coverage.speech_intervals(material)
    return {**draft_from(tighten(heard, speech), seen["frames"], seen["duration"], material,
                         labelled=labelled, size=size, **more), **mark}


_RUNS = (re.compile(r"「([^」]{2,10})」"), re.compile(r"[0-9０-９]+(?:[,.，．\-/:][0-9０-９]+)*(?:つ|[^\s、。0-9０-９ぁ-ん]{0,2})"),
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

def title_of(template: dict, draft: dict) -> str:
    """画面に出す題。型ごとに変えたいときは下書きの titles に書く。"""
    return (draft.get("titles") or {}).get(template["id"], draft.get("title", ""))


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
            if e - s0 >= LEAST:                              # 同じ時刻の手順は1つにする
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
    for i in use:
        if float(i["end"]) <= float(i["start"]) or (length and float(i["end"]) > length + 0.5):
            raise TemplateError(f"下書きの時刻が素材の中にありません: {i['start']}〜{i['end']} 秒（素材は {length or 0:.1f} 秒）")
    pace, out, at, count = template["pace"], [], 0, 0
    every = float((template.get("zoom") or {}).get("every", 0))

    def add(kind, a, b, speed=1.0, rest=0.0, **more):
        nonlocal at, count
        n = _frames((b - a) / speed + rest)                   # rest は最後の絵で止めておく秒
        still = template["hand"].get("zoom") if kind == "hand" else None      # 字が切れないよう、手元だけ別の寄り
        out.append(Shot(kind, a, b, n, at, speed, tuple(still) if still else _zoom(template, count), **more))
        at += n
        count += 1

    hook = template.get("hook")
    hands = [i for i in use if i["kind"] == "hand"]
    title, card = title_of(template, draft), template.get("card")
    if card and title:                                       # 質問の札から始める
        a = float(use[0]["start"])
        add("card", a, a + 0.1, 0.1 / card["seconds"], text=title, focus=tuple(use[0].get("focus") or (0.5, 0.5)))
    if hook and title and hands:                             # 結果を先に見せる
        end = float(hands[-1]["end"])
        add("hook", max(float(hands[-1]["start"]), end - hook["seconds"]), end, text=title, focus=tuple(hands[-1].get("focus") or (0.5, 0.5)))
    for item in use:
        a, b = float(item["start"]), float(item["end"])
        focus = tuple(item.get("focus") or (0.5, 0.5))
        if item["kind"] == "hand":
            rule = {**template["hand"], **(item.get("hand") or {})}
            names, spans = [s["text"] for s in item.get("steps") or []], _hand_spans(item, rule)
            for k, (s, e, step) in enumerate(spans):
                add("hand", s, e, float(rule.get("speed", 1.0)), focus=focus, step=step, steps=names, label=item.get("label", ""),
                    rest=float(rule.get("rest", 0)) if k == len(spans) - 1 else 0.0, first=k == 0, last=k == len(spans) - 1)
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
        whole = _frames(b - a)                               # 分ける所はコマで決める（声と口がずれないように）
        edges = [round(whole * k / parts) for k in range(parts + 1)]
        for k in range(parts):
            s, e = a + edges[k] / FPS, a + edges[k + 1] / FPS if k < parts - 1 else b
            add("talk", s, e, text=item["text"], strong=strong_of(item), focus=focus, label=item.get("label", ""),
                first=k == 0, last=k == parts - 1)
    close = template.get("close")
    if close and title:                                      # 最後に、名前と問い合わせ先の札
        b = min(float(use[-1]["end"]), length or float(use[-1]["end"]))
        add("close", b - 0.1, b, 0.1 / close["seconds"], text=title, focus=tuple(use[-1].get("focus") or (0.5, 0.5)))
    return out


def pr_of(template: dict, draft: dict) -> str:
    """広告だと分かる札の字。商品・お店の型と、お客さまの素材では、何も書かなくても「PR」を出す。

    下書きの pr に字を書くと言い換え（「広告」など）、false で外す（自分の商品を自分のチャンネルで紹介するとき）。
    """
    asked = draft.get("pr")
    if asked is False:
        return ""
    if isinstance(asked, str) and asked.strip():
        return asked.strip()
    place = template.get("pr")                              # 置き場だけを決めて、既定では出さない型もある（on: false）
    usual = place.get("on", True) if isinstance(place, dict) else bool(place)
    return "PR" if asked is True or usual or draft.get("customer") else ""


def cautions(template: dict, draft: dict) -> list[str]:
    """書き出す前に知らせること。外した「PR」の札と、よい所の一覧で話に出てこない（印の付かない）物。"""
    names = draft.get("points") or []
    off = ["「PR」の札を外しています。お金や品物をもらって紹介する動画では外せません"] if (
        not pr_of(template, draft) and pr_of(template, {**draft, "pr": None})) else []
    if (template.get("side") or {}).get("kind") != "points":
        return off
    if len(names) > POINTS_MAX:
        raise TemplateError(f"よい所（points）は{POINTS_MAX}つまでです（今は{len(names)}）")
    said = "".join(s.text for s in shots(template, draft) if s.kind == "talk" and s.first)
    return off + [f"「{n}」は字幕に同じ言葉が無いので、印が付きません" for n in names if n not in said]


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
    inside = str(Path(__file__).resolve().parents[1])            # 聞き取りの道具どうしは subtitle_engine… で呼び合う
    if inside not in sys.path:
        sys.path.append(inside)
    p = argparse.ArgumentParser(prog="edit_templates", description="編集テンプレート（型）で書き出す")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    d = sub.add_parser("draft")
    d.add_argument("--lock", help="承認した編集の固定から作る。無ければ動画を聞き取って作る")
    d.add_argument("--steps", default="", help="手順の名前（、で区切る）。無ければ題の字（「米の書き方」の米）の筆順から付ける")
    d.add_argument("--material", required=True)
    d.add_argument("--title", default="")
    d.add_argument("--name", default="")
    d.add_argument("--customer", action="store_true", help="お客さまの素材。声を外の AI へ送らずに聞き取る")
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
            if a.lock:
                data = {**draft_of(_read(a.lock), a.material, title=a.title, name=a.name),
                        **({"customer": True} if a.customer else {})}
            else:
                data = auto_draft(a.material, customer=a.customer, title=a.title, name=a.name,
                                  steps=[s for s in re.split("[、,]", a.steps) if s])
            _write(a.out, data)
        elif a.cmd == "portal":
            _write(a.out, portal(load_all(), _read(a.media)))
        else:
            from backend.program_package import template_render as tr
            t = load(a.template)
            if t.get("engine") != "template":
                raise TemplateError(f"「{t['name']}」は対談の道具で作ります: "
                                    f"python -m backend.program_package.kai init --program {t.get('program')}")
            draft = _read(a.draft)
            customer_mode.enter_if(draft)
            for note in cautions(t, draft):
                print(f"注意: {note}", file=sys.stderr)
            if a.cmd == "sheet":
                tr.sheet(t, draft, a.out)
            else:
                tr.render(t, draft, a.out, music_dir=a.music_dir, crf=a.crf)
                if pr_of(t, draft):
                    print("「PR」の札入りです。YouTube では「有料プロモーションが含まれています」にも印を付けます")
            print(a.out)
    except TemplateError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
