"""番組の ED（YouTube の終了画面の下絵）を 1920x1080 で作る。下絵と同じ所に要素を置くための見本も出す（AI なし・0円）。

第1回（久木田回・2026-11-28）で分かったこと（北原さん）:

- 最初の見本どおりには置けなかった。YouTube の要素には「最小の大きさ」と「置ける範囲」があり、
  右下に小さな動画を2つ並べる形は無理だった → **やめる**（2026-11-28 北原さん）
- 文字が小さかった。終了画面はスマホで見られるので、**本文も 52px 以上**、余白を取って大きくする
- 登録の丸は 300px より小さくできず、左下の決まった所より下には行かなかった

そこで、第1回の編集画面で実際に置けた枠（LAYOUT）を正として下絵を組み、
文字がその枠と画面の端にかからないことを check() で確かめる。
guide() は、どこに何を置くかを書き込んだ見本（YouTube の編集画面で合わせる用）。

使い方（リポジトリ直下で）::

    python -m backend.program_package.thumbnail --fetch-fonts   # 書体（初回だけ）
    python -m backend.program_package.endscreen SPEC.json --out DIR
    # → DIR/ED_終了画面.png（動画に入れる下絵）と DIR/ED_置き方の見本.png

SPEC.json の形（パスは SPEC.json からの相対でもよい）::

    {"theme": {"light": [214,178,196], "deep": [92,52,78]},
     "gift": {"title": "「縁」の作品をプレゼント", "board": "board.png",
              "lines": ["久木田先生が書いた", "「縁」を1名さまに"],
              "how": ["ご応募は この動画の", "コメント欄までどうぞ"],
              "deadline": "締切 12月13日（日）"},
     "next": {"label": "次はこちら", "second": "あなたへのおすすめ"},
     "subscribe": {"photo": "host_circle.png",
                   "head": ["次は、どんな言葉が", "生まれる？"],
                   "body": ["チャンネル登録で", "次回の対談をお届けします"]}}

gift が無い回は「今回の言葉」（gift.title を "今回の言葉" にして board と lines だけ）にする。
next.second を空にすると、右下の2つ目の動画枠を作らない。人物写真はリポジトリに入れない（spec で渡す）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from backend.program_package import thumbnail as th

W, H = 1920, 1080

# 第1回の編集画面（スクショ 82d1e1b8、プレビュー 574x324 → 1920x1080 は約3.34倍）で実際に置けた枠。
# 目安なので ±10px ほどずれる。次の回で編集画面を見たら測り直して直す。
LAYOUT = {
    "video_a": (1092, 160, 1720, 514),   # 次はこちら（628x354。これ以上は大きくならなかった）
    "video_b": (1092, 548, 1720, 902),   # 2つ目（「視聴者に適したコンテンツ」）
    "subscribe": (77, 615, 377, 915),    # 登録の丸（直径300。これより小さく・下にはできない）
}
MARGIN = 60          # 文字を画面の端から離す
GAP = 28             # 文字を要素の枠から離す
TEXT_RIGHT = LAYOUT["video_a"][0] - 50   # 左の告知の右端
MIN_BODY = 52        # 本文の最小（第1回の 44px は小さかった）
MIN_HEAD = 64

GOLD_LINE = (206, 170, 104)


def _path(spec: dict, key: str | None) -> Path | None:
    if not key:
        return None
    p = Path(key)
    return p if p.is_absolute() else Path(spec.get("_dir", ".")) / p


def fit(d: ImageDraw.ImageDraw, lines: list[str], face: str, size: int, width: float, floor: int) -> int:
    """全部の行が width に収まる大きさ。floor より小さくはしない（収まらなければ check が知らせる）。"""
    while size > floor and max(d.textlength(s, font=th.font(face, size)) for s in lines) > width:
        size -= 2
    return size


class Card:
    """下絵を描きながら、置いた文字の枠を控える（check 用）。"""

    def __init__(self, spec: dict):
        self.spec = spec
        self.im = th.background(spec.get("theme") or {"light": [214, 178, 196], "deep": [92, 52, 78]},
                                size=(W, H))
        self.d = ImageDraw.Draw(self.im)
        self.boxes: list[tuple[str, tuple[int, int, int, int], int]] = []

    def text(self, xy, s: str, face: str, size: int, colors=None, stroke: int = 6) -> None:
        f = th.font(face, size)
        if colors:
            th.gradient_text(self.im, xy, s, f, colors, anchor="ls", stroke=stroke)
        else:
            self.d.text(xy, s, font=f, fill=(255, 246, 226), anchor="ls", stroke_width=stroke, stroke_fill=(30, 12, 26))
        box = self.d.textbbox(xy, s, font=f, anchor="ls", stroke_width=stroke)
        self.boxes.append((s, tuple(round(v) for v in box), size))


def _board(spec: dict, g: dict) -> Image.Image:
    p = _path(spec, g.get("board"))
    if p and p.exists():
        b = Image.open(p).convert("RGB")
        return b.resize((300, round(300 * b.height / b.width)), Image.LANCZOS)
    # 色紙がまだ無い回は、文字を書いた仮の色紙（あとで差し替える）
    b = Image.new("RGB", (300, 336), (246, 240, 226))
    bd = ImageDraw.Draw(b)
    bd.rectangle([0, 0, 299, 335], outline=(196, 156, 72), width=7)
    bd.text((150, 168), g.get("board_text", "書"), font=th.font("mincho", 150), fill=(18, 14, 16), anchor="mm")
    return b


def _circle(spec: dict, s: dict, d: int) -> Image.Image | None:
    p = _path(spec, s.get("photo"))
    if not (p and p.exists()):
        return None
    ph = Image.open(p).convert("RGB")
    side = min(ph.size)
    ph = ph.crop(((ph.width - side) // 2, (ph.height - side) // 2,
                  (ph.width + side) // 2, (ph.height + side) // 2)).resize((d, d), Image.LANCZOS)
    m = Image.new("L", (d, d), 0)
    ImageDraw.Draw(m).ellipse([0, 0, d - 1, d - 1], fill=255)
    out = Image.new("RGBA", (d, d), (0, 0, 0, 0))
    out.paste(ph, (0, 0), m)
    return out


def render(spec: dict) -> tuple[Image.Image, list]:
    c = Card(spec)
    g = spec.get("gift") or {}
    nx = spec.get("next") or {}
    sb = spec.get("subscribe") or {}

    # 左上: プレゼント（または今回の言葉）
    title = g.get("title", "今回の言葉")
    ts = fit(c.d, [title], "mincho", 80, TEXT_RIGHT - MARGIN - 20, MIN_HEAD)
    c.text((MARGIN + 20, 140), title, "mincho", ts, th.RED, stroke=9)
    th.paste_board(c.im, _board(spec, g), MARGIN + 190, 375, angle=-3)
    x = MARGIN + 380
    body = g.get("lines", []) + g.get("how", [])
    bs = fit(c.d, body + [g.get("deadline", "")], "mincho", 54, TEXT_RIGHT - x, MIN_BODY)
    y = 245
    for s in g.get("lines", []):
        c.text((x, y), s, "mincho", bs)
        y += round(bs * 1.25)
    y += round(bs * 0.45)
    for s in g.get("how", []):
        c.text((x, y), s, "mincho", bs)
        y += round(bs * 1.25)
    if g.get("deadline"):
        c.text((x, y + round(bs * 0.3)), g["deadline"], "mincho", bs, th.GOLD, stroke=6)

    # 左下: 登録の丸（写真はちょうど YouTube の丸の下に入る）と一言
    sl, t, r, b = LAYOUT["subscribe"]
    c.d.line([(MARGIN + 20, t - 30), (TEXT_RIGHT, t - 30)], fill=GOLD_LINE, width=2)
    c.d.ellipse([sl - 10, t - 10, r + 10, b + 10], outline=(214, 182, 110), width=6)
    circle = _circle(spec, sb, r - sl)
    if circle:
        c.im.paste(circle, (sl, t), circle)
    x = r + GAP + 20
    head = sb.get("head", ["次は、どんな言葉が", "生まれる？"])
    hs = fit(c.d, head, "mincho", 68, TEXT_RIGHT - x, MIN_HEAD)
    y = t + 70
    for s in head:
        c.text((x, y), s, "mincho", hs, th.GOLD, stroke=7)
        y += round(hs * 1.22)
    sub = sb.get("body", ["チャンネル登録で", "次回の対談をお届けします"])
    ss = fit(c.d, sub, "mincho", 52, TEXT_RIGHT - x, MIN_BODY - 6)
    y += round(ss * 0.4)
    for s in sub:
        c.text((x, y), s, "mincho", ss)
        y += round(ss * 1.25)

    # 右: 動画の枠（YouTube の要素がここにかぶさる。下絵は暗い板と金の縁だけ）
    a = LAYOUT["video_a"]
    label = nx.get("label", "次はこちら")
    c.text((a[0], a[1] - 34), label, "mincho", 64, th.GOLD, stroke=7)
    tx = c.boxes[-1][1][2] + 24  # ▶ は明朝に無いので描く
    c.d.polygon([(tx, a[1] - 92), (tx + 44, a[1] - 66), (tx, a[1] - 40)], fill=(236, 200, 120), outline=(30, 12, 26), width=4)
    slots = [("video_a", "")]
    if nx.get("second", "あなたへのおすすめ"):
        slots.append(("video_b", nx.get("second", "あなたへのおすすめ")))
    for key, label in slots:
        L, T, R, B = LAYOUT[key]
        c.d.rectangle([L - 8, T - 8, R + 8, B + 8], outline=GOLD_LINE, width=4)
        c.d.rectangle([L, T, R, B], fill=(52, 30, 48))
        if label:  # YouTube が下に動画を出すまでの一瞬だけ見える
            c.d.text(((L + R) / 2, (T + B) / 2), label, font=th.font("gothic", 44), fill=(236, 220, 200), anchor="mm")
    return c.im, c.boxes


def _hits(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def check(boxes: list, second: bool = True) -> list[str]:
    """文字が画面の端・要素の枠にかからないか、小さすぎないか。問題の一覧（空なら合格）。"""
    out = []
    keys = ["video_a", "subscribe"] + (["video_b"] if second else [])
    for s, box, size in boxes:
        x0, t, r, b = box
        if x0 < MARGIN - 20 or t < MARGIN - 40 or r > W - MARGIN or b > H - MARGIN:
            out.append(f"端に近い: 「{s}」 {box}")
        for k in keys:
            L, T, R, B = LAYOUT[k]
            if _hits(box, (L - GAP, T - GAP, R + GAP, B + GAP)) and not (k == "video_a" and b <= T):
                out.append(f"{k} の枠にかかる: 「{s}」 {box}")
        if size < MIN_BODY - 6:
            out.append(f"小さい: 「{s}」 {size}px")
    return out


def guide(im: Image.Image, second: bool = True) -> Image.Image:
    """YouTube の編集画面で、どこに何を置くかを書き込んだ見本。"""
    g = im.convert("RGBA")
    ov = Image.new("RGBA", g.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    f = th.font("gothic", 34)
    notes = {
        "video_a": "① 動画（特定の動画 or 再生リスト）\n右上の枠いっぱいに",
        "video_b": "② 動画「視聴者に適したコンテンツ」\n①の下にそろえる",
        "subscribe": "③ チャンネル登録\n金の輪の中に",
    }
    for k, (L, T, R, B) in LAYOUT.items():
        if k == "video_b" and not second:
            continue
        d.rectangle([L, T, R, B], fill=(0, 160, 255, 70), outline=(0, 200, 255, 255), width=5)
        d.multiline_text(((L + R) / 2, (T + B) / 2), notes[k], font=f, fill=(255, 255, 255, 255), anchor="mm",
                         align="center", stroke_width=5, stroke_fill=(0, 0, 0, 255))
    d.text((W - MARGIN, H - 24), "置き方の見本（動画には入れない）。要素は最後の20秒、全部同じ長さで",
           font=th.font("gothic", 28), fill=(255, 255, 255, 255), anchor="rs", stroke_width=4, stroke_fill=(0, 0, 0, 255))
    return Image.alpha_composite(g, ov).convert("RGB")


def build(spec_path: Path, out: Path) -> list[str]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    spec["_dir"] = str(spec_path.parent)
    second = bool((spec.get("next") or {}).get("second", "あなたへのおすすめ"))
    im, boxes = render(spec)
    out.mkdir(parents=True, exist_ok=True)
    im.save(out / "ED_終了画面.png")
    guide(im, second).save(out / "ED_置き方の見本.png")
    return check(boxes, second)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("spec", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    problems = build(a.spec, a.out)
    for s in problems:
        print("NG", s)
    print("OK" if not problems else f"{len(problems)} 件")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
