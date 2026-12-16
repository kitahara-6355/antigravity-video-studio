"""選ぶ画面の「テンプレートはどれにしますか」の問いを作る（kind "image"・選ぶものに ``template``）。

2026-12-16 北原さん「予定は全て前倒しで」。憲法 §27 の「テンプレート選択を今から作る」を、美麗さんの
選ぶ画面（``choice_pack``・``pick.html``）に載せる。番組の型の一覧は ``template_constants.PRODUCTION_TEMPLATES``、
並べる順は ``template_recommender``（素材の字幕があれば、合いそうな型を先に・「おすすめ」を付ける）。

見本の静止画は ``stills``（``{型の id: 絵のパス}``）で渡す。無い型は、その型の色（``RECOMMENDED_COMBOS`` の
最初の雰囲気）と字の見本を PIL で描く（0 円・AI の画像生成は使わない）。背景は薄い色にする（北原さんの好み）。

使い方（できた問いを choice_pack の spec の questions に足して ``choice_pack make``）::

    from subtitle_engine import choice_template
    q = choice_template.template_question(OUTDIR, segments=sidecar["segments"])
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

try:  # PYTHONPATH=./backend でも、リポジトリ直下からの backend.… でも読めるように
    from template_constants import MOOD_THEMES, PRODUCTION_TEMPLATES, RECOMMENDED_COMBOS
except ImportError:  # pragma: no cover
    from backend.template_constants import (
        MOOD_THEMES,
        PRODUCTION_TEMPLATES,
        RECOMMENDED_COMBOS,
    )

SIZE = (1280, 720)
TITLE = "テンプレートはどれにしますか"
HINT = "番組の見た目と切り方の型です。見本の色と字幕の大きさを見て選んでください"
SAMPLE_CAPTION = "字幕はこのくらいの大きさで出ます"
RECOMMENDED_NOTE = "おすすめ"


def _font(size: int):
    try:
        from font_resolver import load_japanese_font
    except ImportError:  # pragma: no cover
        from backend.font_resolver import load_japanese_font
    return load_japanese_font(size, bold=True, fallback_to_default=True)


def palette(template_id: str) -> dict:
    """型の色（その型に合う雰囲気の最初の1つ）。"""
    mood = (RECOMMENDED_COMBOS.get(template_id) or ["warm"])[0]
    return MOOD_THEMES.get(mood, MOOD_THEMES["warm"])["design_tokens"]["color_palette"]


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int, lines: int) -> list[str]:
    out, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=font) > width:
            out.append(cur)
            cur = ch
            if len(out) == lines:
                break
        else:
            cur += ch
    if len(out) < lines and cur:
        out.append(cur)
    if len(out) == lines and "".join(out) != text:
        out[-1] = out[-1][:-1] + "…"
    return out


def draw_sample(template_id: str, path: str | Path, size: tuple[int, int] = SIZE) -> Path:
    """型の色と字の見本の静止画（png）を描く。"""
    t = PRODUCTION_TEMPLATES[template_id]
    pal = palette(template_id)
    rules = t.get("subtitle_rules") or {}
    w, h = size
    img = Image.new("RGB", size, pal["background"])
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, int(w * 0.018), h], fill=pal["main"])  # 左の帯は型の主色
    x = int(w * 0.06)
    d.text((x, int(h * 0.08)), t["name"], font=_font(int(h * 0.1)), fill=pal["text"])
    small = _font(int(h * 0.045))
    pacing = (t.get("engagement_rules") or {}).get("pacing") or t.get("description", "")
    for i, line in enumerate(_wrap(d, pacing, small, int(w * 0.86), 2)):
        d.text((x, int(h * 0.24) + i * int(h * 0.065)), line, font=small, fill=pal["sub"])
    # 映像の代わりの面（薄い主色）と、その上の字幕の見本
    top, bottom = int(h * 0.42), int(h * 0.94)
    d.rounded_rectangle([x, top, w - x, bottom], radius=int(h * 0.03), fill=_mix(pal["main"], pal["background"], 0.25))
    d.rectangle([x, top, w - x, top + int(h * 0.012)], fill=pal["accent"])
    chars = int(rules.get("max_chars_per_line") or 18)
    cap_font = _font(int(min((w - 2 * x) * 0.9 / chars, h * 0.075)))
    caption = SAMPLE_CAPTION[:chars]
    tw = d.textlength(caption, font=cap_font)
    cy = bottom - int(h * 0.14)
    if rules.get("outline_required", True):
        d.text(((w - tw) / 2, cy), caption, font=cap_font, fill="#ffffff", stroke_width=max(2, int(h * 0.006)),
               stroke_fill=pal["text"])
    else:
        d.text(((w - tw) / 2, cy), caption, font=cap_font, fill=pal["text"])
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path


def _mix(a: str, b: str, ratio: float) -> tuple[int, int, int]:
    """色 a を ratio、色 b を残りで混ぜる（#rrggbb）。"""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    r, g, bl = (round(x * ratio + y * (1 - ratio)) for x, y in zip(ca, cb, strict=True))
    return (r, g, bl)


def ordered(segments=None, total_sec: float = 0.0, templates=None) -> tuple[list[str], str | None]:
    """型の id を並べる順と、おすすめの型。字幕が無ければ一覧の順のまま・おすすめ無し。"""
    ids = [tid for tid in (templates or PRODUCTION_TEMPLATES) if tid in PRODUCTION_TEMPLATES]
    if not ids:
        raise ValueError("テンプレート（型）がありません")
    if not segments:
        return ids, None
    try:
        from template_recommender import TemplateRecommender
    except ImportError:  # pragma: no cover
        from backend.template_recommender import TemplateRecommender
    ranked = TemplateRecommender().recommend_with_alternatives(segments, total_sec)
    order = [r["template_id"] for r in ranked if r["template_id"] in ids]
    order += [tid for tid in ids if tid not in order]
    best = next((r["template_id"] for r in ranked if r.get("is_recommended") and r["template_id"] in ids), None)
    return order, best


def template_question(outdir: str | Path, *, segments=None, total_sec: float = 0.0, stills: dict | None = None,
                      templates=None, qid: str = "template") -> dict:
    """「テンプレートはどれにしますか」の問い（choice_pack の spec の1問）。見本が無い型は描いて outdir に置く。"""
    order, best = ordered(segments, total_sec, templates)
    stills = stills or {}
    outdir = Path(outdir)
    options = []
    for tid in order:
        t = PRODUCTION_TEMPLATES[tid]
        src = stills.get(tid)
        path = Path(src) if src else draw_sample(tid, outdir / f"template_{tid}.png")
        opt = {"key": tid, "label": t["name"], "path": str(path), "template": tid,
               "features": {"型": tid}, "tags": list(t.get("target_genre") or [])}
        if tid == best:
            opt["note"] = RECOMMENDED_NOTE
        options.append(opt)
    return {"id": qid, "kind": "image", "title": TITLE, "hint": HINT, "options": options}
