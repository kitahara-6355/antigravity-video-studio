"""編集テンプレートの字と飾り（PIL で描く透明の絵）。何を描くかは型の JSON が決める。"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from backend.program_package import thumbnail

SIZES = {"横": (1920, 1080), "縦": (1080, 1920)}
BREAK_AFTER = "、。？！をにはがでとのもへ"      # 字幕の行を分けてよい字
_TURN = "ー〜～…（）「」"                         # 縦書きで90度回す字


def font(key: str, size: float) -> ImageFont.FreeTypeFont:
    return thumbnail.font(key, max(8, round(size)))


def _spots(text: str, keep: str) -> list[int]:
    at = text.find(keep) if keep else -1
    return [i + 1 for i, c in enumerate(text[:-1])
            if c in BREAK_AFTER and text[i + 1] not in "、。？！」" and not (at >= 0 and at < i + 1 < at + len(keep))]


def wrap(text: str, chars: int, keep: str = "", most: int = 2) -> list[str]:
    """most 行まで。長さがそろう切れ目で分け、目立たせる言葉の中では切らない。"""
    text = text.replace("\n", "")
    if len(text) <= chars:
        return [text]
    count = min(most, math.ceil(len(text) / chars))
    out, rest = [], text
    for left in range(count, 1, -1):
        ideal = len(rest) / left
        # 読点があればそこを優先する
        cut = min(_spots(rest, keep) or [round(ideal)],      # 「さあ、」だけの行は作らない
                  key=lambda i: abs(i - ideal) - (3 if rest[i - 1] in "、。？！" and i >= ideal / 2 else 0))
        out.append(rest[:cut])
        rest = rest[cut:]
    return out + [rest]


def _fold(name: str, size: float, key: str, room: float) -> list[str]:
    """一覧の1行。入りきらず、分けてよい所があれば2行にする（無ければ字を小さくするのは呼ぶ側）。"""
    if font(key, size).getlength(name) <= room:
        return [name]
    gaps = [i for i, c in enumerate(name) if c in " 　"]
    if gaps:
        cut = min(gaps, key=lambda i: abs(i - len(name) / 2))
        return [name[:cut], name[cut + 1:]]
    return wrap(name, len(name) - 1) if len(name) > 5 and _spots(name, "") else [name]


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


class Canvas:
    """横か縦の1枚の大きさに合わせて描く。位置は大きさに対する割合、字の大きさは画素。"""

    def __init__(self, shape: str = "横"):
        self.w, self.h = SIZES[shape]

    def caption(self, text: str, strong: str, c: dict) -> Image.Image:
        lines = wrap(text, int(c.get("chars", 18)), strong, int(c.get("lines", 2)))
        mark = strong if c.get("strong", "none") != "none" else ""
        scale = float(c.get("strong_scale", 1.0))
        size = float(c["size"])
        outline = c.get("outline") or []
        layers = [(outline[i], outline[i + 1]) for i in range(0, len(outline), 2)][::-1]
        room = max([w for _, w in layers], default=0)
        most = self.w * float(c.get("width", 0.92 if "cx" not in c else 0.66)) - 2 * room

        def widths(sz):
            fonts = font(c["font"], sz), font(c["font"], sz * scale)
            return fonts, [sum(fonts[k].getlength(s) for s, k in _pieces(line, mark)) for line in lines]

        fonts, wide = widths(size)
        if max(wide) > most:                     # はみ出す長さは字を小さくする
            size *= most / max(wide)
            fonts, wide = widths(size)
        step = size * (1.42 if len(lines) > 1 else 1)
        base = self.h * float(c["y"]) - step * (len(lines) - 1) / 2 + size * 0.36
        cx, jobs = self.w * float(c.get("cx", 0.5)), []
        for i, line in enumerate(lines):
            x = cx - wide[i] / 2
            for s, k in _pieces(line, mark):
                jobs.append((x, base + step * i, s, fonts[k], c.get("strong_fill", c["fill"]) if k else c["fill"]))
                x += fonts[k].getlength(s)
        img = _paint(layers, (self.w, self.h), jobs)
        if c.get("plate"):                       # 字の後ろの板
            under = Image.new("RGBA", img.size)
            pad = size * 0.5
            ImageDraw.Draw(under).rounded_rectangle(
                [cx - max(wide) / 2 - pad, base - size * 1.12, cx + max(wide) / 2 + pad,
                 base + step * (len(lines) - 1) + size * 0.42], radius=size * 0.22, fill=c["plate"])
            under.alpha_composite(img)
            img = under
        img = _shadow(img, float(c.get("shadow", 0)))
        if c.get("tilt"):
            img = img.rotate(-float(c["tilt"]), Image.BICUBIC, center=(cx, self.h * float(c["y"])))
        return img

    def vertical(self, text: str, s: dict) -> Image.Image:
        """右の端に縦書きで置く見出し。"""
        img = Image.new("RGBA", (self.w, self.h))
        f, size = font(s["font"], s["size"]), float(s["size"])
        x, y = self.w * s["x"], self.h * s["y"]
        for ch in text:
            cell = Image.new("RGBA", (round(size * 1.4),) * 2)
            ImageDraw.Draw(cell).text((size * 0.7, size * 0.7), ch, font=f, fill=s["fill"], anchor="mm")
            if ch in _TURN:
                cell = cell.rotate(-90)
            img.alpha_composite(cell, (round(x - size * 0.7), round(y)))
            y += size * 1.12
        d = ImageDraw.Draw(img)
        d.line([(x - size * 0.95, self.h * s["y"] + size * 0.2), (x - size * 0.95, y + size * 0.1)], fill=s["fill"], width=2)
        return _shadow(img, 0.75)

    def tag(self, text: str, s: dict) -> Image.Image:
        """左上に出し続ける札。"""
        img = Image.new("RGBA", (self.w, self.h))
        d, f = ImageDraw.Draw(img), font(s["font"], s["size"])
        x, y, size = self.w * s["x"], self.h * s["y"], s["size"]
        w = f.getlength(text)
        d.rounded_rectangle([x, y, x + w + size * 1.2, y + size * 1.75], radius=size * 0.5, fill=s["bg"],
                            outline="#FFFFFF", width=5)
        d.text((x + size * 0.6, y + size * 0.87), text, font=f, fill=s["fill"], anchor="lm")
        return _shadow(img, 0.3)

    def steps(self, names: list[str], now: int | None, title: str, s: dict) -> Image.Image:
        """右の余白に手順の一覧。今の手順の字を濃く、済んだ手順の番号に色を付ける。"""
        img = Image.new("RGBA", (self.w, self.h))
        d, size = ImageDraw.Draw(img), s["size"]
        x, y = self.w * s["x"], self.h * s["y"]
        wide = self.w * 0.975 - x
        f = font(s["font"], size * 1.15)
        fit = min(1.0, wide / max(1.0, f.getlength(title)))
        d.text((x, y), title, font=font(s["font"], size * 1.15 * fit), fill=s["fill"], anchor="lt")
        y += size * 1.9
        d.line([(x, y), (x + wide, y)], fill=s["accent"], width=5)
        y += size * 0.9
        full, room = font(s["font"], size), wide - size * 1.94
        folded = [_fold(n, size, s["font"], room) for n in names]   # 長い名前は2行に。字の大きさはそろえる
        k = min([1.0] + [room / max(1.0, full.getlength(x)) for lines in folded for x in lines])
        rows = sum(1.25 * (len(x) - 1) + 2.5 for x in folded)       # 手順が多いときは、画面に収まるまで縮める
        size *= min(1.0, (self.h * 0.96 - y) / (rows * size))
        ff = font(s["font"], size * k)
        for i, name in enumerate(names):
            on, done = i == now, now is not None and i < now
            r = size * 0.72
            d.ellipse([x, y, x + 2 * r, y + 2 * r], fill=s["accent"] if on or done else "#D8D0C0")
            d.text((x + r, y + r), str(i + 1), font=font(s["font"], size * 0.8), fill="#FFFFFF",
                   anchor="mm")
            for j, line in enumerate(folded[i]):
                d.text((x + 2 * r + size * 0.4, y + r + j * size * 1.25), line, font=ff,
                       fill=s["fill"] if on else "#7A7267", anchor="lm")
            y += size * (2.5 + 1.25 * (len(folded[i]) - 1))
        return img

    def progress(self, done: float, s: dict) -> Image.Image:
        img = Image.new("RGBA", (self.w, self.h))
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, self.w, 16], fill=s["bg"])
        d.rectangle([0, 0, round(self.w * done), 16], fill=s["fill"])
        return img

    def big(self, text: str, s: dict, y: float = 0.5) -> Image.Image:
        """画面の真ん中に大きく（つかみ・題）。"""
        c = {"font": s["font"], "size": s["size"], "fill": s["fill"], "y": y, "cx": s.get("cx", 0.5), "width": 0.92, "chars": 10, "shadow": 0.8,
             "outline": s.get("outline") or []}
        return self.caption(text, "", c)

    def scaled(self, img: Image.Image, k: float, cy: float, cx: float = 0.5) -> Image.Image:
        """字の真ん中を動かさずに大きさだけ変える（出てくるときの弾み）。"""
        x, y = self.w * cx, self.h * cy
        return img.transform((self.w, self.h), Image.AFFINE, (1 / k, 0, x - x / k, 0, 1 / k, y - y / k), Image.BICUBIC)

    def points(self, names: list[str], said: list[str], title: str, s: dict) -> Image.Image:
        """よい所の一覧。話に出た物から印と字が濃くなる。横は右の余白、縦は絵の下に並べる。"""
        img = Image.new("RGBA", (self.w, self.h))
        d, size = ImageDraw.Draw(img), float(s["size"])
        x, y, wide = self.w * float(s["x"]), self.h * float(s["y"]), self.w * float(s["w"])
        if s.get("title_y") is not None:
            big = float(s["title_size"])
            lines = _fold(title, big, s["font"], wide)
            f = font(s["font"], big)
            big *= min([1.0] + [wide / max(1.0, f.getlength(t)) for t in lines])
            for j, line in enumerate(lines):
                d.text((x + wide / 2, self.h * float(s["title_y"]) + (j - (len(lines) - 1) / 2) * big * 1.3), line,
                       font=font(s["font"], big), fill=s["fill"], anchor="mm")
        room = wide - size * 2.6
        f = font(s["font"], size)
        f = font(s["font"], size * min([1.0] + [room / max(1.0, f.getlength(n)) for n in names]))
        tall = size * 1.9
        for name in names:
            on = name in said
            d.rounded_rectangle([x, y, x + wide, y + tall], radius=size * 0.35, fill=s["on"] if on else s["off"])
            cx, cy, r = x + size * 1.15, y + tall / 2, size * 0.55
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=s["accent"] if on else "#C9C4BA")
            d.line([(cx - r * 0.5, cy), (cx - r * 0.1, cy + r * 0.42), (cx + r * 0.55, cy - r * 0.42)],
                   fill="#FFFFFF", width=round(size * 0.14), joint="curve")
            d.text((x + size * 2.1, cy), name, font=f, fill=s["fill"] if on else "#A39C90", anchor="lm")
            y += tall + size * 0.45
        return img

    def close(self, title: str, lines: list[str], s: dict) -> Image.Image:
        """終わりの札。題（店・商品・人の名前）と、場所・時間・問い合わせ先。"""
        img = Image.new("RGBA", (self.w, self.h), s["bg"])
        d, size, lines = ImageDraw.Draw(img), float(s["size"]), [x for x in lines if x]
        most, small = self.w * 0.84, size * 0.5
        heads = wrap(title, int(s.get("chars", 9)))
        f = font(s["font"], size)
        size *= min(1.0, most / max(f.getlength(h) for h in heads))
        g = font(s.get("sub", s["font"]), small)
        small *= min([1.0] + [most / max(1.0, g.getlength(x)) for x in lines])
        y = (self.h - size * 1.35 * len(heads) - (small * 1.8 * len(lines) + size * 0.9 if lines else 0)) / 2
        for h in heads:
            d.text((self.w / 2, y + size * 0.67), h, font=font(s["font"], size), fill=s["fill"], anchor="mm")
            y += size * 1.35
        if lines:
            y += size * 0.4
            d.line([(self.w / 2 - size * 0.8, y), (self.w / 2 + size * 0.8, y)], fill=s["accent"], width=6)
            y += size * 0.5
        for x in lines:
            d.text((self.w / 2, y + small * 0.9), x, font=font(s.get("sub", s["font"]), small), fill=s["fill"],
                   anchor="mm")
            y += small * 1.8
        return img

    def plate(self, text: str, s: dict) -> Image.Image:
        """上に出し続ける題の帯（縦の動画の見出し）。"""
        img = Image.new("RGBA", (self.w, self.h))
        d, size, gap = ImageDraw.Draw(img), float(s["size"]), float(s["size"]) * 0.42
        lines = wrap(text, int(s.get("chars", 10)))
        f = font(s["font"], size)
        size *= min(1.0, self.w * 0.86 / max(f.getlength(line) for line in lines))
        f, y = font(s["font"], size), self.h * float(s["y"])
        for line in lines:
            w = f.getlength(line)
            x = (self.w - w) / 2
            if s.get("bg"):
                d.rounded_rectangle([x - gap, y, x + w + gap, y + size * 1.5], radius=size * 0.18, fill=s["bg"])
            d.text((self.w / 2, y + size * 0.75), line, font=f, fill=s["fill"], anchor="mm")
            y += size * 1.62
        return _shadow(img, float(s.get("shadow", 0.35)))

    def number(self, now: int | None, names: list[str], title: str, s: dict) -> Image.Image:
        """縦の手順: 上に題、絵の下に大きな番号と手順の名前。"""
        img = self.plate(title, {**s, "size": s["title_size"], "bg": None, "shadow": 0})
        d, size = ImageDraw.Draw(img), float(s["size"])
        y, r, gap = self.h * float(s["dots_y"]), 15, 64
        x = self.w / 2 - gap * (len(names) - 1) / 2
        for i in range(len(names)):
            on = now is not None and i <= now
            d.ellipse([x + i * gap - r, y - r, x + i * gap + r, y + r], fill=s["accent"] if on else "#D8D0C0")
        if now is not None and now < len(names):
            y = self.h * float(s["name_y"])
            f = font(s["font"], size)
            f = font(s["font"], size * min(1.0, self.w * 0.72 / f.getlength(names[now])))
            w, big_r = f.getlength(names[now]), size * 0.85
            x = (self.w - w - big_r * 2 - size * 0.4) / 2
            d.ellipse([x, y - big_r, x + 2 * big_r, y + big_r], fill=s["accent"])
            d.text((x + big_r, y), str(now + 1), font=font(s["font"], size), fill="#FFFFFF", anchor="mm")
            d.text((x + 2 * big_r + size * 0.4, y), names[now], font=f, fill=s["fill"], anchor="lm")
        return img

    def notice(self, text: str, s: dict) -> Image.Image:
        """「PR」の札。最初から最後まで出す。right があれば右の端から測る。"""
        img = Image.new("RGBA", (self.w, self.h))
        d, size = ImageDraw.Draw(img), float(s.get("size", 50))
        f = font("gothic", size)
        w = f.getlength(text) + size * 1.1
        x = self.w * (1 - float(s["right"])) - w if "right" in s else self.w * float(s.get("x", 0.05))
        y = self.h * float(s["y"])
        d.rounded_rectangle([x, y, x + w, y + size * 1.5], radius=size * 0.2, fill=s.get("bg", "#1B1B1B"),
                            outline="#FFFFFF", width=3)
        d.text((x + w / 2, y + size * 0.75), text, font=f, fill=s.get("fill", "#FFFFFF"), anchor="mm")
        return img

    def headline(self, text: str, name: str, s: dict) -> Image.Image:
        """下の帯（お知らせの見出し）と、左上の札。"""
        img = Image.new("RGBA", (self.w, self.h))
        d, size = ImageDraw.Draw(img), float(s["size"])
        y = self.h * float(s["y"])
        x0, x1 = self.w * 0.05, self.w * 0.95
        d.rectangle([x0, y, x1, y + size * 1.9], fill=s["bg"])
        d.rectangle([x0, y, x0 + size * 0.35, y + size * 1.9], fill=s["accent"])
        room = x1 - x0 - size * 1.5
        f = font(s["font"], size)
        f = font(s["font"], size * min(1.0, room / max(1.0, f.getlength(text))))
        d.text((x0 + size * 0.85, y + size * 0.95), text, font=f, fill=s["fill"], anchor="lm")
        if name:
            g = font(s["font"], size * 0.55)
            w = g.getlength(name) + size * 0.8
            d.rectangle([x0, y - size * 1.05, x0 + w, y], fill=s["accent"])
            d.text((x0 + size * 0.4, y - size * 0.52), name, font=g, fill="#FFFFFF", anchor="lm")
        return img

    def stamp(self, text: str, s: dict) -> Image.Image:
        """隅の小さな手書きの一言。"""
        img = Image.new("RGBA", (self.w, self.h))
        ImageDraw.Draw(img).text((self.w * s["x"], self.h * s["y"]), text, font=font(s["font"], s["size"]),
                                 fill=s["fill"], anchor=s.get("anchor", "lm"), stroke_width=1, stroke_fill=s["fill"])
        return _shadow(img, 0.9)

    def card(self, text: str, s: dict) -> Image.Image:
        """質問の札。画面の真ん中に大きく出す。"""
        img = Image.new("RGBA", (self.w, self.h))
        d, size = ImageDraw.Draw(img), float(s["size"])
        lines = wrap(text, int(s.get("chars", 14)))
        f = font(s["font"], size)
        size *= min(1.0, self.w * 0.7 / max(f.getlength(line) for line in lines))
        f, tall = font(s["font"], size), size * (1.5 * len(lines) + 1.6)
        wide = max(f.getlength(line) for line in lines) + size * 2
        x, y = (self.w - wide) / 2, (self.h - tall) / 2
        d.rounded_rectangle([x, y, x + wide, y + tall], radius=size * 0.5, fill=s["bg"])
        r = size * 0.95
        d.ellipse([self.w / 2 - r, y - r, self.w / 2 + r, y + r], fill=s["accent"])
        d.text((self.w / 2, y), s.get("mark", "Q"), font=font(s["font"], size * 1.1), fill="#FFFFFF", anchor="mm")
        for i, line in enumerate(lines):
            d.text((self.w / 2, y + size * (1.75 + 1.5 * i)), line, font=f, fill=s["fill"], anchor="mm")
        return _shadow(img, 0.4)
