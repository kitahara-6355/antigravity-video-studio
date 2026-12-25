"""目視OKの完成版に、番組の飾り（OP・章の見出し・補足のテロップ・ED）を足す（AI を呼ばない・0円）。

- 本編は完成版をそのまま使う（字幕は焼き込み済み）。絵の中身は1コマも変えない
- 番組 OP: 文字だけの映像。言葉が左から書き足されていき、最後に番組名（どの回でも同じ・曲を重ねる）
- 今回の OP: 本編の名場面をいくつかつなぎ、最後にタイトル（色紙と番組名・ゲスト名）
- 名前のポップ: あいさつと紹介の所に、肩書きと名前（頭の来る所 avoid には掛けない）
- 章の見出し: 投稿パッケージのチャプターの時刻に、左上（第1章は右上）の壁の所へ8秒出す
- 補足のテロップ: 知らないと分かりにくい言葉に、上の真ん中へ短い説明を出す
- お知らせ画面（``notice``・あれば）: 本編の後・ED の前に、番組の背景で数行（第1回 v70）
- ED: プレゼントの告知（締切は公開日から自動で出す）とチャンネル登録の呼びかけ。右側は YouTube の終了画面を置く余白。
  ``ending.image`` に endscreen の下絵を渡せばそれを使う（2026-11-28 から）
- 書き出しは 1920x1080（2026-11-28「1080p だけ」）。絵は 1280x720 で組み、最後に上げる
- OP の分だけ本編が後ろにずれるので、チャプターもずらして書き出す（YouTube の決まりも確かめる）

使い方（リポジトリ直下で）::

    python -m backend.program_package.episode SPEC.json --out DIR [--cards]   # --cards は静止画だけ
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from backend import render_parts as rp
from backend.program_package import chapters as ch
from backend.program_package import opening as opening_mod
from backend.program_package import thumbnail as th

W, H = 1280, 720
FADE = 0.4
INK = (40, 16, 36)
GOLD_LINE = (214, 164, 70)
PANEL = (40, 14, 36, 170)
CHAPTER_Y = 42  # 章の見出しの上端（絵の上端 37 のすぐ下）
DEFAULT_FRAME = th.FRAME  # 第1回の絵のある所


def stamp(t: float) -> str:
    t = int(t)
    h, rem = divmod(t, 3600)
    return f"{h}:{rem // 60:02d}:{rem % 60:02d}" if h else f"{rem // 60}:{rem % 60:02d}"


def board_of(spec: dict) -> tuple[Image.Image, dict]:
    """色紙の絵と背景の色。kai の回の指定は自分の shikishi（地図から決めた）と theme（番組の型）を持つ。
    手で書いた指定（第1回）はサムネの指定の shikishi と theme を使う。"""
    if spec.get("shikishi") and spec.get("theme"):
        s = spec["shikishi"]
        board = th.board_cut(th.frame({"lock": spec["lock"]}, Path(spec["raw"]), s["at"]), s)
        return th.shikishi(board, 340), {k: v for k, v in spec["theme"].items() if k != "note"}
    if not spec.get("thumbnail"):
        raise ValueError("色紙が決まっていません（shikishi の at と crop、またはサムネの指定 thumbnail）")
    tspec = json.loads(Path(spec["thumbnail"]).read_text(encoding="utf-8"))
    tspec["lock"] = spec.get("lock", tspec["lock"])
    s = tspec["shikishi"]
    return th.shikishi(th.board_cut(th.frame(tspec, Path(spec["raw"]), s["at"]), s), 340), tspec["theme"]


def outlined(d: ImageDraw.ImageDraw, xy, s: str, size: int, fill="white", anchor="ls") -> None:
    d.text(xy, s, font=th.font("mincho", size), fill=fill, anchor=anchor, stroke_width=5, stroke_fill=INK)


def title_card(spec: dict, board: Image.Image, theme: dict) -> Image.Image:
    """OP の最後の1枚（T2: 色紙が左・文字が右）。"""
    t = spec["title"]
    im = th.background(theme)
    th.paste_board(im, board, 360, 360, angle=-3)
    x = 700
    th.gradient_text(im, (x, 200), t["series"], th.font("mincho", 60), th.GOLD, stroke=8)
    th.gradient_text(im, (x, 290), t["episode"], th.font("mincho", 60), th.RED, stroke=8)
    d = ImageDraw.Draw(im)
    d.line([(x, 340), (W - 80, 340)], fill=GOLD_LINE, width=3)
    outlined(d, (x, 420), t["tag"], 36)
    th.gradient_text(im, (x, 520), t["guest"], th.font("mincho", 76), th.GOLD, stroke=9)
    outlined(d, (x, 610), t["host"], 34)
    return im


def name_card(lines: list[str], name: str, y: int, right: int | None = None,
              pitch: int = 30, size: int = 56, sub: int = 24) -> Image.Image:
    """名前のポップ（肩書きと名前）。右寄せで、その人の近くの壁の所に出す（right は右端の x）。

    pitch は肩書きの行の間隔、size は名前の大きさ、sub は肩書きの字の大きさ。頭の上の壁が狭い場面では詰める。
    映っている人の大きさに合わせて大きさを決めるのは vision.pop_style（2026-12-19）。
    """
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    right = right or th.FRAME[2] - 40
    sf, nf = th.font("gothic", sub), th.font("mincho", size)
    for i, line in enumerate(lines):
        d.text((right, y + pitch * i), line, font=sf, fill="white", anchor="ra", stroke_width=4, stroke_fill=INK)
    ly = y + pitch * len(lines) + 8
    w = max(d.textlength(name, font=nf), *(d.textlength(t, font=sf) for t in lines)) if lines else d.textlength(name, font=nf)
    d.line([(right - w, ly), (right, ly)], fill=GOLD_LINE + (255,), width=2)
    th.gradient_text(im, (right, ly + round(size * 1.18)), name, nf, th.GOLD, anchor="rs", stroke=8)
    return im


def pop_card(pop: dict) -> Image.Image:
    """指定ファイルの name_pops の1件から名前のポップを作る。"""
    return name_card(pop["lines"], pop["name"], pop["y"], pop.get("right"), pop.get("pitch", 30), pop.get("size", 56),
                     pop.get("sub", 24))


def pop_hits(pop: dict) -> list[list[int]]:
    """名前のポップが掛かってしまう「頭の来る所」（指定の avoid）を返す。空なら掛からない。"""
    a = np.asarray(pop_card(pop))[..., 3]
    return [z for z in pop.get("avoid", []) if a[z[1]:z[3], z[0]:z[2]].any()]


def use_frame(spec: dict) -> None:
    """回ごとに絵のある所（黒い縁の内側）が違う。指定の frame [左, 上, 右, 下] があれば、それに合わせる。

    第2回は引きの画の左右と、寄りの画の上下に黒い縁があり、第1回の枠のままだと章の見出しが縁に掛かった
    （2026-12-17 北原さん）。見出しの上端は絵の上端の 5px 下（第1回の 37→42 と同じ）。
    """
    global CHAPTER_Y
    f = spec.get("frame")
    if f:
        th.FRAME = tuple(int(v) for v in f)
        CHAPTER_Y = th.FRAME[1] + 5


def chapter_card(n: int, text: str, right: bool = False) -> Image.Image:
    """章の見出し（C2: 帯なし・金の章番号と白い縁取りの明朝）。透明の1枚で、左上の壁の所に出す。

    美麗さんの頭に近づかないよう、絵の上端（th.FRAME の y=37）まで詰める（2026-10-23 北原さん）。
    right=True は右上に寄せる（美麗さん一人の場面は頭が左上に来るため。第1章）。
    """
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = th.font("mincho", 38)
    w = d.textlength(text, font=f)
    x, y = (th.FRAME[2] - 40 - w if right else th.FRAME[0] + 24), CHAPTER_Y
    d.text((x, y), f"第{n}章", font=th.font("mincho", 24), fill=(255, 226, 140), stroke_width=4, stroke_fill=INK)
    d.line([(x, y + 32), (x + w, y + 32)], fill=GOLD_LINE + (255,), width=2)
    d.text((x, y + 38), text, font=f, fill="white", stroke_width=5, stroke_fill=INK)
    return im


def telop_card(head: str, body: str) -> Image.Image:
    """補足のテロップ。上の真ん中（二人の頭の間の壁）に、言葉と短い説明を出す。"""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    hf, bf = th.font("mincho", 34), th.font("gothic", 24)
    lines = body.split("\n")
    w = max([d.textlength(head, font=hf)] + [d.textlength(s, font=bf) for s in lines])
    cx, y = (th.FRAME[0] + th.FRAME[2]) / 2, 62
    x0, x1, y1 = cx - w / 2 - 22, cx + w / 2 + 22, y + 52 + 34 * len(lines)
    d.rectangle([x0, y - 6, x1, y1], fill=PANEL)
    d.rectangle([x0, y1 - 4, x1, y1], fill=GOLD_LINE + (255,))
    d.text((cx, y), head, font=hf, fill=(255, 226, 140), anchor="mt")
    for i, s in enumerate(lines):
        d.text((cx, y + 48 + 34 * i), s, font=bf, fill="white", anchor="mt")
    return im


def deadline_text(e: dict) -> str:
    """プレゼントの締切。公開日（publish_date）の deadline_days 日後。公開日が未定なら【未定】。"""
    if not e.get("publish_date"):
        return "【未定】"
    d = date.fromisoformat(e["publish_date"]) + timedelta(days=e.get("deadline_days", 14))
    return f"{d.month}月{d.day}日（{'月火水木金土日'[d.weekday()]}）まで"


def gift_lines(e: dict) -> list[str]:
    return [s.replace("{deadline}", deadline_text(e)) for s in e.get("gift_lines") or []]


def end_card(spec: dict, board: Image.Image, theme: dict) -> Image.Image:
    """ED。左に告知、右半分は YouTube の終了画面（動画・登録ボタン）を置く余白。"""
    e = spec["ending"]
    im = th.background(theme)
    d = ImageDraw.Draw(im)
    x = 70
    th.gradient_text(im, (x, 130), e["gift_title"], th.font("mincho", 50), th.RED, stroke=8)
    for i, s in enumerate(gift_lines(e)):
        outlined(d, (x, 205 + 50 * i), s, 32)
    small = board.resize((board.width * 3 // 5, board.height * 3 // 5))
    th.paste_board(im, small, x + 110, 470, angle=-3)
    th.gradient_text(im, (x, 680), e["subscribe"], th.font("mincho", 40), th.GOLD, stroke=7)
    d.rectangle([700, 90, W - 60, H - 90], outline=GOLD_LINE, width=2)  # 終了画面の要素を置く所の目安
    return im


def notice_card(spec: dict, theme: dict) -> Image.Image:
    """ED の前のお知らせ画面（第1回 v70・2026-11-26 久木田先生の依頼）。番組の背景に、見出しと数行を真ん中に。

    spec の ``notice``::

        {"seconds": 7, "head": "お知らせ", "lines": ["…", "…", "…"]}

    スマホで読めるよう本文は 40px（1080p で 60px）。1 行が画面の 8 割を超えたら止める（人が改行を決める）。
    """
    n = spec["notice"]
    im = th.background(theme)
    d = ImageDraw.Draw(im)
    if n.get("head"):
        th.gradient_text(im, (W // 2, 200), n["head"], th.font("mincho", 54), th.GOLD, anchor="ms", stroke=7)
    lines = n["lines"]
    f = th.font("mincho", 40)
    too_long = [s for s in lines if d.textlength(s, font=f) > W * 0.8]
    if too_long:
        raise SystemExit("お知らせ画面の行が長すぎます（改行を決めてください）: " + " / ".join(too_long))
    top = 330 - 34 * (len(lines) - 3)
    for i, s in enumerate(lines):
        outlined(d, (W // 2, top + 68 * i), s, 40, anchor="ms")
    return im


def ending_image(spec: dict, board: Image.Image, theme: dict) -> Image.Image:
    """ED の絵。spec の ending.image（endscreen で作った 1920x1080 の下絵・2026-11-28 から）があればそれを、
    無ければ end_card（第1回の 10 月のひな形）。"""
    path = (spec.get("ending") or {}).get("image")
    if path:
        return Image.open(path).convert("RGB").resize((W, H), Image.LANCZOS)
    return end_card(spec, board, theme)


def shifted_chapters(spec: dict, op_len: float) -> list[tuple[int, str]]:
    body = ch.parse(Path(spec["package"]).read_text(encoding="utf-8"))
    out = [(0, spec["op_chapter"])]
    out += [(round(t + op_len), title) for t, title in body]
    return out


def program_of(spec: dict) -> dict | None:
    """番組共通 OP の指定（spec の program が指す番組の指定）。無ければ None。"""
    if not spec.get("program"):
        return None
    p = opening_mod.load(spec["program"])
    # 曲は後で remix が入れ替えるとき（finish）は、番組 OP を無音で作る（仮の曲のファイルが無くても通る）
    return {**p, "music": None} if spec.get("program_silent") else p


def program_length(spec: dict) -> float:
    p = program_of(spec)
    return opening_mod.length(p) if p else 0.0


def op_length(spec: dict) -> float:
    """本編より前の長さ。番組 OP（あれば）→ 今回の名場面 → タイトル。つなぎ目はどれも短く重ねる。"""
    o = spec["opening"]
    cuts = sum(b - a for a, b in o["cuts"])
    n = len(o["cuts"]) + 1
    episode = cuts + o["title_seconds"] - FADE * (n - 1)
    prog = program_length(spec)
    return prog + episode - FADE if prog else episode


def body_cards(spec: dict, body) -> dict:
    """本編に重ねる飾りの絵を作る関数（名前 → 絵を返す関数）。peek は要る分だけ作る。"""
    cards = {}
    for n, (_, title) in enumerate(body, start=1):
        if title not in spec.get("chapters_skip", []):
            cards[f"ch{n:02d}"] = lambda n=n, title=title: chapter_card(n, title, n in spec.get("chapters_right", []))
    for i, pop in enumerate(spec.get("name_pops", [])):
        cards[f"np{i:02d}"] = lambda pop=pop: pop_card(pop)
    for i, tp in enumerate(spec.get("telops", [])):
        cards[f"tp{i:02d}"] = lambda tp=tp: telop_card(tp["head"], tp["body"])
    return cards


def build(spec: dict, out: Path, cards_only: bool = False) -> Path:
    use_frame(spec)
    out.mkdir(parents=True, exist_ok=True)
    board, theme = board_of(spec)
    body = ch.parse(Path(spec["package"]).read_text(encoding="utf-8"))
    cards = {"title": title_card(spec, board, theme), "ending": ending_image(spec, board, theme)}
    if spec.get("notice"):
        cards["notice"] = notice_card(spec, theme)
    cards |= {k: draw() for k, draw in body_cards(spec, body).items()}
    if cards_only:
        for k, im in cards.items():
            im.save(out / f"{k}.png")
        return out
    src = Path(spec["source"])
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(src)], capture_output=True, text=True, check=True).stdout)
    op = op_length(spec)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for k, im in cards.items():
            im.save(tmp / f"{k}.png")
        spec = {**spec, "_theme": theme, "_inserts": _inserts(spec, src, tmp)}
        music = (program_of(spec) or {}).get("music") or {}
        # 仮の曲を入れた版は公開に使わない。名前で分かるようにする
        tag = "_仮曲入り" if music.get("provisional") else ""
        dst = out / f"{spec['recording']}_{spec['version']}{tag}.mp4"
        try:
            done = _by_parts(spec, body, tmp, dst)
        except (rp.PartsError, OSError, subprocess.SubprocessError) as err:
            print(f"  小分けで作れなかったので全編を作る: {err}", flush=True)
            done = False
        if not done:
            graph, inputs = _graph(spec, body, dur, tmp)
            subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
                            *ENCODE, *SOUND, "-movflags", "+faststart", str(dst)], check=True)
    chapters = shifted_chapters(spec, op)
    total = op + dur + notice_seconds(spec) + spec["ending"]["seconds"]
    bad = ch.problems(chapters, total)
    (out / f"{spec['recording']}_{spec['version']}_チャプター.txt").write_text(
        "\n".join(f"{stamp(t)} {s}" for t, s in chapters) + "\n", encoding="utf-8")
    if bad:
        raise SystemExit("チャプターが YouTube の決まりに合わない: " + " / ".join(bad))
    return dst


def notice_seconds(spec: dict) -> float:
    n = spec.get("notice")
    return float(n.get("seconds", 7.0)) if n else 0.0


def out_size(spec: dict) -> tuple[int, int]:
    """書き出しの大きさ。既定は 1920x1080（2026-11-28 北原さん「1080p だけ」）。絵は 1280x720 で組んで最後に上げる。
    確かめのためだけに 720 を選べる（spec の height）。"""
    h = int(spec.get("height", 1080))
    return {1080: (1920, 1080), 720: (W, H)}[h]


def _inserts(spec: dict, src: Path, tmp: Path) -> list[tuple[Path, float, float]]:
    """この回の画像インサートのうち、人が承認した分（backend/config/inserts/<収録ID>.json）。無ければ空。

    spec の inserts に案の置き場を書けばそれを読む。false なら入れない。
    """
    from backend.program_package import inserts as ins
    where = spec.get("inserts")
    if where is False:
        return []
    path = Path(where) if where else ins.store_of(spec)
    if not path.exists():
        return []
    try:
        items = ins.ready(ins.load_plan(path), spec)
    except ins.InsertError as e:
        raise SystemExit(f"止めました: {e}") from e
    root = Path(spec["materials_root"]) if spec.get("materials_root") else None
    return ins.shows(items, src, tmp, 0.0, root)


def _chain(g: list[str], clips: list[tuple[str, str, float]], tag: str) -> tuple[str, str, float]:
    """絵と音の組を順につなぐ。つなぎ目は FADE 秒重ねる。"""
    v, a, length = clips[0]
    for j, (nv, na, nl) in enumerate(clips[1:]):
        g.append(f"[{v}][{nv}]xfade=transition=fade:duration={FADE}:offset={length - FADE:.3f}[{tag}v{j}];"
                 f"[{a}][{na}]acrossfade=d={FADE}[{tag}a{j}]")
        v, a, length = f"{tag}v{j}", f"{tag}a{j}", length + nl - FADE
    return v, a, length


def decorations(spec: dict, body, tmp: Path) -> list[tuple[Path, float, float]]:
    """本編に重ねる飾り（絵・出す秒・長さ）。絵は build が tmp に作ってある。"""
    shows = []
    for n, (t, title) in enumerate(body, start=1):
        if (tmp / f"ch{n:02d}.png").exists():
            shows.append((tmp / f"ch{n:02d}.png", t + (0.5 if n == 1 else 1.0), spec.get("chapter_seconds", 4.0)))
    for i, tp in enumerate(spec.get("telops", [])):
        shows.append((tmp / f"tp{i:02d}.png", tp["at"], tp.get("seconds", 5.0)))
    for i, pop in enumerate(spec.get("name_pops", [])):
        shows.append((tmp / f"np{i:02d}.png", pop["at"], pop.get("seconds", 7.0)))
    # 承認済みの画像インサート（B ロール）。build が絵にして渡す。飾りと同じ出し方
    return shows + [(Path(png), at, sec) for png, at, sec in spec.get("_inserts", [])]


# 絵の RGB は bt709 で映像にし、出来上がりにも同じ印を付ける。場面ごとに別々に書き出してつなぐので、
# 任せると本編と ED で色の変え方と印が違う（小分けの形がそろわずつなげなかった・2026-12-24）
STILL = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
TAGS = "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"


class _Sources:
    """ffmpeg の入力の並び。足すと番号を返す。"""

    def __init__(self) -> None:
        self.args: list[str] = []
        self.n = 0

    def add(self, *args: str) -> int:
        self.args += args
        self.n += 1
        return self.n - 1

    def still(self, png: Path | str, sec: str) -> int:
        return self.add("-loop", "1", "-framerate", "30", "-t", sec, "-i", str(png))


def _opening(spec: dict, tmp: Path, g: list[str], src: _Sources) -> tuple[str, str, float]:
    """本編より前（番組 OP → 今回の名場面 → タイトル）。"""
    o = spec["opening"]

    def cut(path: str, a: float, b: float, tag: str) -> tuple[str, str, float]:
        # 場面ごとに別の入力として読む（本編と同じ入力から切ると、そこまでの本編のコマを
        # 全部メモリに溜めてしまい、42分の本編では落ちる）
        n = src.add("-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", path)
        g.append(f"[{n}:v]setpts=PTS-STARTPTS,fps=30,format=yuv420p,scale={W}:{H}[{tag}v];"
                 f"[{n}:a]asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo[{tag}a]")
        return f"{tag}v", f"{tag}a", b - a

    # 今回の名場面 → タイトル
    clips = [cut(spec["source"], a, b, f"o{i}") for i, (a, b) in enumerate(o["cuts"])]
    n = src.still(tmp / "title.png", str(o["title_seconds"]))
    g.append(f"[{n}:v]{STILL},fps=30[tv];anullsrc=r=48000:cl=stereo,atrim=0:{o['title_seconds']}[ta]")
    op = _chain(g, [*clips, ("tv", "ta", o["title_seconds"])], "x")
    # 番組 OP（どの回でも同じ）。資産の mp4（曲入り）をそのまま頭に付ける。資産が無ければここで作る
    p = program_of(spec)
    if not p:
        return op
    asset = spec.get("program_asset")
    if asset:
        seq = Path(asset)
    else:
        seq = tmp / "program.mp4"
        opening_mod.render(p, seq, "横")
    n = src.add("-i", str(seq))
    g.append(f"[{n}:v]fps=30,format=yuv420p,scale={W}:{H}[pv];"
             f"[{n}:a]aformat=sample_rates=48000:channel_layouts=stereo[pa]")
    return _chain(g, [("pv", "pa", opening_mod.length(p)), op], "z")


def _decorated(shows: list[tuple[Path, float, float]], base: str, g: list[str], src: _Sources) -> str:
    """本編: 章の見出し・テロップ・名前のポップを、時刻の所でふわっと出して消す。"""
    m = base
    for k, (png, at, sec) in enumerate(shows):
        n = src.still(png, f"{sec:.2f}")
        g.append(f"[{n}:v]format=rgba,fade=in:st=0:d={FADE}:alpha=1,fade=out:st={sec - FADE:.2f}:d={FADE}:alpha=1,"
                 f"setpts=PTS+{at:.3f}/TB[s{k}];[{m}][s{k}]overlay=0:0:eof_action=pass[m{k + 1}]")
        m = f"m{k + 1}"
    return m


def _closing(spec: dict, tmp: Path, g: list[str], src: _Sources) -> list[tuple[str, str]]:
    """本編の後（お知らせ・ED）。"""
    e, out = spec["ending"], []
    if spec.get("notice"):  # 本編の後、ED の前（v70）。曲は remix が ED の曲として敷く
        sec = notice_seconds(spec)
        n = src.still(tmp / "notice.png", f"{sec}")
        g.append(f"[{n}:v]{STILL},fps=30,fade=in:st=0:d={FADE}[nv];anullsrc=r=48000:cl=stereo,atrim=0:{sec}[na]")
        out.append(("nv", "na"))
    n = src.still(tmp / "ending.png", str(e["seconds"]))
    g.append(f"[{n}:v]{STILL},fps=30,fade=in:st=0:d={FADE}[ev];"
             f"anullsrc=r=48000:cl=stereo,atrim=0:{e['seconds']}[ea]")
    return [*out, ("ev", "ea")]


def _up(spec: dict) -> str:
    """最後に書き出しの大きさへ上げる式（同じ大きさなら空）。"""
    w, h = out_size(spec)
    return f"scale={w}:{h}:flags=lanczos,setsar=1" if (w, h) != (W, H) else ""


def _raise(spec: dict, clips: list[tuple[str, str]], ed_at: float | None, g: list[str], src: _Sources) -> None:
    """場面を順につなぎ、書き出しの大きさに上げて [v][a] にする。ed_at は ED の始まる秒（ED を含まなければ None）。"""
    segs = "".join(f"[{v}][{a}]" for v, a in clips)
    g.append(f"{segs}concat=n={len(clips)}:v=1:a=1[vc][a]")
    up, img = _up(spec), spec["ending"].get("image")
    if not (up and img) or ed_at is None:
        g.append(f"[vc]{up + ',' if up else ''}{TAGS}[v]")
        return
    # ED の下絵（endscreen・1920x1080）は、上げた後に元の大きさのまま重ね直す。縮めて上げると字が甘くなる
    # （第1回 v67〜v72 と同じ。2026-12-11 #124 の upscale をここへ入れた）
    w, h = out_size(spec)
    n = src.still(img, f"{spec['ending']['seconds']}")
    g.append(f"[vc]{up}[vu];[{n}:v]scale={w}:{h},format=rgba,fade=in:st=0:d={FADE}:alpha=1,setpts=PTS+{ed_at:.3f}/TB[ed];"
             f"[vu][ed]overlay=0:0:eof_action=pass,format=yuv420p,{TAGS}[v]")


def _graph(spec: dict, body, dur: float, tmp: Path) -> tuple[str, list[str]]:
    g, src = [], _Sources()
    main_in = src.add("-i", spec["source"])
    op_v, op_a, op_l = _opening(spec, tmp, g, src)
    g.append(f"[{main_in}:v]fps=30,format=yuv420p[m0]")
    m = _decorated(decorations(spec, body, tmp), "m0", g, src)
    clips = [(op_v, op_a), (m, f"{main_in}:a"), *_closing(spec, tmp, g, src)]
    _raise(spec, clips, op_l + dur + notice_seconds(spec), g, src)
    return ";".join(g), src.args


ENCODE = ["-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p", "-r", "30"]
SOUND = ["-c:a", "aac", "-b:a", "160k", "-ar", "48000"]


def _by_parts(spec: dict, body, tmp: Path, dst: Path) -> bool:
    """本編が小分け（render_parts）でできていれば、飾りの掛かり方が変わった小分けだけを作り直してつなぐ。

    OP・お知らせ・ED は短いので毎回作る。小分けの控えが無い本編（人から受け取った完成版など）は False。"""
    rows = rp.parts_of(Path(spec["source"]))
    if not rows:
        return False
    store = dst.parent / "parts"
    up = _up(spec)
    shows = decorations(spec, body, tmp)
    ink = {png: rp.file_key(png) for png, _, _ in shows}

    def over(p: rp.Part) -> list[tuple[Path, float, float]]:
        return [s for s in shows if s[1] * rp.FPS < p.end and (s[1] + s[2]) * rp.FPS > p.at]

    def args(p: rp.Part, file: Path) -> list[str]:
        g, src = [], _Sources()
        n = src.add("-i", str(file))
        g.append(f"[{n}:v]setpts=round(PTS+{p.at / rp.FPS:.6f}/TB),fps=30,format=yuv420p[m0]")  # 飾りの秒は本編の秒のまま
        m = _decorated(over(p), "m0", g, src)
        g.append(f"[{m}]{up + ',' if up else ''}{TAGS},setpts=round(N/30/TB)[v]")
        return [*src.args, "-filter_complex", ";".join(g), "-map", "[v]", *ENCODE]

    def side(name: str, clips, ed_at: float | None, g: list[str], src: _Sources) -> tuple[Path, Path, int]:
        """本編の前と後ろ。映像は小分けと同じ形、音は圧縮しないで置く。"""
        _raise(spec, clips, ed_at, g, src)
        v, a = tmp / f"{name}.mp4", tmp / f"{name}.wav"
        rp.ffmpeg([*src.args, "-filter_complex", ";".join(g), "-map", "[v]", *ENCODE, "-video_track_timescale",
                   str(rp.TIMESCALE), str(v), "-map", "[a]", "-c:a", "pcm_s16le", str(a)])
        return v, a, len(rp.frame_times(v))

    keys = [rp.key(stage="decorate", part=k, n=p.n, up=up, tags=TAGS, encode=ENCODE, shows=[
        [ink[png], round(at * rp.FPS) - p.at, sec] for png, at, sec in over(p)]) for p, k, _ in rows]
    files, made = rp.make(store, [(k, p.n, lambda p=p, f=f: args(p, f))
                                  for k, (p, _, f) in zip(keys, rows, strict=True)])
    g, src = [], _Sources()
    op_v, op_a, op_l = _opening(spec, tmp, g, src)
    head = side("head", [(op_v, op_a)], None, g, src)
    g, src = [], _Sources()
    tail = side("tail", _closing(spec, tmp, g, src), notice_seconds(spec), g, src)
    if abs(head[2] / rp.FPS - op_l) > 1.5 / rp.FPS:
        raise rp.PartsError(f"OP の長さが違います（{head[2]} コマ・決めた長さ {op_l:.3f} 秒）")
    mid = sum(p.n for p, _, _ in rows)
    lengths = [head[2], mid, tail[2]]
    # 音は場面ごとに映像のコマの数ちょうどにそろえてからつなぐ
    fit = ";".join(f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo,apad,atrim=end_sample={n * 48000 // rp.FPS}[a{i}]"
                   for i, n in enumerate(lengths))
    sound = tmp / "sound.m4a"
    rp.ffmpeg(["-i", str(head[1]), "-vn", "-i", spec["source"], "-i", str(tail[1]), "-filter_complex",
               f"{fit};[a0][a1][a2]concat=n=3:v=0:a=1[a]", "-map", "[a]", *SOUND, str(sound)])
    rp.join([head[0], *files, tail[0]], sum(lengths), sound, dst)
    rp.record(dst, store, [p for p, _, _ in rows], keys)
    print(f"  飾りの小分け {len(rows)} のうち {made} を書き出した（残りは前の物）", flush=True)
    return True


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="完成版に OP・章の見出し・テロップ・ED を足す")
    p.add_argument("spec")
    p.add_argument("--out", default=".")
    p.add_argument("--cards", action="store_true", help="静止画だけ作る（確かめ用）")
    a = p.parse_args(argv)
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    print(build(spec, Path(a.out), a.cards))
    return 0


if __name__ == "__main__":
    sys.exit(main())
