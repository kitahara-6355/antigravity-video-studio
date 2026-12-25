"""編集テンプレートの字と飾り（PIL で描く透明の絵）。何を描くかは型の JSON が決める。"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from backend.program_package import thumbnail

W, H = 1920, 1080
BREAK_AFTER = "、。？！をにはがでとのもへ"      # 字幕の行を分けてよい字
_TURN = "ー〜～…（）「」"                         # 縦書きで90度回す字


def font(key: str, size: float) -> ImageFont.FreeTypeFont:
    return thumbnail.font(key, max(8, round(size)))


def wrap(text: str, chars: int, keep: str = "") -> list[str]:
    """2行まで。真ん中に近い切れ目で分け、目立たせる言葉の中では切らない。"""
    text = text.replace("\n", "")
    if len(text) <= chars:
        return [text]
    at = text.find(keep) if keep else -1
    spots = [i + 1 for i, c in enumerate(text[:-1])
             if c in BREAK_AFTER and text[i + 1] not in "、。？！」" and not (at >= 0 and at < i + 1 < at + len(keep))]
    mid = len(text) / 2
    # 読点があればそこを優先する
    best = min(spots or [round(mid)], key=lambda i: abs(i - mid) - (3 if text[i - 1] in "、。？！" else 0))
    return [text[:best], text[best:]]


def _pieces(line: str, strong: str) -> list[tuple[str, bool]]:
    if strong and strong in line:
        a, b = line.split(strong, 1)
        return [(s, k) for s, k in ((a, False), (strong, True), (b, False)) if s]
    return [(line, False)]


def _paint(layers: list[tuple[str, float]], size: tuple[int, int], jobs) -> Image.Image:
    """外の縁から順に重ねる。jobs は (x, y, 字, 書体, 塗り)。"""
    img = Image.new("RGBA", size)
    d = ImageDraw.Draw(img)
    for color, width in layers:
        for x, y, s, f, _ in jobs:
            d.text((x, y), s, font=f, fill=color, stroke_width=round(width), stroke_fill=color, anchor="ls")
    for x, y, s, f, fill in jobs:
        d.text((x, y), s, font=f, fill=fill, anchor="ls")
    return img


def _shadow(img: Image.Image, strength: float) -> Image.Image:
    if not strength:
        return img
    alpha = img.getchannel("A").filter(ImageFilter.GaussianBlur(9)).point(lambda v: min(255, round(v * strength * 1.8)))
    base = Image.new("RGBA", img.size, (0, 0, 0, 255))
    base.putalpha(alpha)
    out = Image.new("RGBA", img.size)
    out.alpha_composite(base, (0, 4))
    out.alpha_composite(img)
    return out


def caption(text: str, strong: str, c: dict) -> Image.Image:
    lines = wrap(text, int(c.get("chars", 18)), strong)
    mark = strong if c.get("strong", "none") != "none" else ""
    scale = float(c.get("strong_scale", 1.0))
    size = float(c["size"])
    outline = c.get("outline") or []
    layers = [(outline[i], outline[i + 1]) for i in range(0, len(outline), 2)][::-1]
    room = max([w for _, w in layers], default=0)
    most = W * float(c.get("width", 0.92 if "cx" not in c else 0.66)) - 2 * room

    def widths(sz):
        fonts = font(c["font"], sz), font(c["font"], sz * scale)
        return fonts, [sum(fonts[k].getlength(s) for s, k in _pieces(line, mark)) for line in lines]

    fonts, wide = widths(size)
    if max(wide) > most:                     # はみ出す長さは字を小さくする
        size *= most / max(wide)
        fonts, wide = widths(size)
    step = size * (1.42 if len(lines) > 1 else 1)
    base = H * float(c["y"]) - step * (len(lines) - 1) / 2 + size * 0.36
    cx, jobs = W * float(c.get("cx", 0.5)), []
    for i, line in enumerate(lines):
        x = cx - wide[i] / 2
        for s, k in _pieces(line, mark):
            jobs.append((x, base + step * i, s, fonts[k], c.get("strong_fill", c["fill"]) if k else c["fill"]))
            x += fonts[k].getlength(s)
    img = _shadow(_paint(layers, (W, H), jobs), float(c.get("shadow", 0)))
    if c.get("tilt"):
        img = img.rotate(-float(c["tilt"]), Image.BICUBIC, center=(cx, H * float(c["y"])))
    return img


def vertical(text: str, s: dict) -> Image.Image:
    """右の端に縦書きで置く見出し。"""
    img = Image.new("RGBA", (W, H))
    f, size = font(s["font"], s["size"]), float(s["size"])
    x, y = W * s["x"], H * s["y"]
    for ch in text:
        cell = Image.new("RGBA", (round(size * 1.4),) * 2)
        ImageDraw.Draw(cell).text((size * 0.7, size * 0.7), ch, font=f, fill=s["fill"], anchor="mm")
        if ch in _TURN:
            cell = cell.rotate(-90)
        img.alpha_composite(cell, (round(x - size * 0.7), round(y)))
        y += size * 1.12
    d = ImageDraw.Draw(img)
    d.line([(x - size * 0.95, H * s["y"] + size * 0.2), (x - size * 0.95, y + size * 0.1)], fill=s["fill"], width=2)
    return _shadow(img, 0.75)


def tag(text: str, s: dict) -> Image.Image:
    """左上に出し続ける札。"""
    img = Image.new("RGBA", (W, H))
    d, f = ImageDraw.Draw(img), font(s["font"], s["size"])
    x, y, size = W * s["x"], H * s["y"], s["size"]
    w = f.getlength(text)
    d.rounded_rectangle([x, y, x + w + size * 1.2, y + size * 1.75], radius=size * 0.5, fill=s["bg"],
                        outline="#FFFFFF", width=5)
    d.text((x + size * 0.6, y + size * 0.87), text, font=f, fill=s["fill"], anchor="lm")
    return _shadow(img, 0.3)


def steps(names: list[str], now: int | None, title: str, s: dict) -> Image.Image:
    """右の余白に手順の一覧。今の手順の字を濃く、済んだ手順の番号に色を付ける。"""
    img = Image.new("RGBA", (W, H))
    d, size = ImageDraw.Draw(img), s["size"]
    x, y = W * s["x"], H * s["y"]
    wide = W * 0.975 - x
    f = font(s["font"], size * 1.15)
    fit = min(1.0, wide / max(1.0, f.getlength(title)))
    d.text((x, y), title, font=font(s["font"], size * 1.15 * fit), fill=s["fill"], anchor="lt")
    y += size * 1.9
    d.line([(x, y), (x + wide, y)], fill=s["accent"], width=5)
    y += size * 0.9
    full, room = font(s["font"], size), wide - size * 1.94      # 字の大きさは一番長い手順にそろえる
    ff = font(s["font"], size * min([1.0] + [room / max(1.0, full.getlength(n)) for n in names]))
    for i, name in enumerate(names):
        on, done = i == now, now is not None and i < now
        r = size * 0.72
        d.ellipse([x, y, x + 2 * r, y + 2 * r], fill=s["accent"] if on or done else "#D8D0C0")
        d.text((x + r, y + r), str(i + 1), font=font(s["font"], size * 0.8), fill="#FFFFFF",
               anchor="mm")
        d.text((x + 2 * r + size * 0.4, y + r), name, font=ff, fill=s["fill"] if on else "#8F877A", anchor="lm")
        y += size * 2.5
    return img


def progress(done: float, s: dict) -> Image.Image:
    img = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 16], fill=s["bg"])
    d.rectangle([0, 0, round(W * done), 16], fill=s["fill"])
    return img


def big(text: str, s: dict, y: float = 0.5) -> Image.Image:
    """画面の真ん中に大きく（つかみ・題）。"""
    c = {"font": s["font"], "size": s["size"], "fill": s["fill"], "y": y, "cx": s.get("cx", 0.5), "width": 0.92, "chars": 10, "shadow": 0.8,
         "outline": s.get("outline") or []}
    return caption(text, "", c)


def bars(share: float) -> Image.Image:
    img = Image.new("RGBA", (W, H))
    d, h = ImageDraw.Draw(img), round(H * share)
    d.rectangle([0, 0, W, h], fill="#000000")
    d.rectangle([0, H - h, W, H], fill="#000000")
    return img


def scaled(img: Image.Image, k: float, cy: float, cx: float = 0.5) -> Image.Image:
    """字の真ん中を動かさずに大きさだけ変える（出てくるときの弾み）。"""
    x, y = W * cx, H * cy
    return img.transform((W, H), Image.AFFINE, (1 / k, 0, x - x / k, 0, 1 / k, y - y / k), Image.BICUBIC)
