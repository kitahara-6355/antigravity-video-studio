"""編集テンプレートの書き出し。切れごとに小さく作ってつなぎ、音は最後に1回で乗せる（映像を圧縮し直さない）。"""
from __future__ import annotations

import math
import subprocess
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

from backend.program_package import template_look as look
from backend.program_package.edit_templates import FPS, Shot, TemplateError, pr_of, shots, title_of, total

RATE = 48000
FADE = 0.25        # 字の出入り（秒）
WORKERS = 2


def _run(args: list[str]) -> bytes:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-nostdin", *args], capture_output=True)
    if r.returncode:
        raise TemplateError("ffmpeg: " + r.stderr.decode(errors="replace")[-600:])
    return r.stdout


def duration(path: str | Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    if r.returncode:
        raise TemplateError(f"素材を読めません: {path}")
    return float(r.stdout)


def measure(path: str | Path) -> tuple[tuple[int, int], float]:
    """素材の縦横と長さ（秒）。"""
    from backend.program_package import vision
    try:
        w, h, sec = vision.probe(Path(path))
    except (subprocess.CalledProcessError, KeyError, IndexError) as e:
        raise TemplateError(f"素材を読めません: {path}") from e
    return (w, h), sec


def has_sound(path: str | Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of",
                        "csv=p=0", str(path)], capture_output=True, text=True)
    return bool(r.stdout.strip())


# ─── 絵 ────────────────────────────────────────────────

Overlay = tuple[Image.Image, int, int, bool]     # 絵、何コマ目から、何コマ目まで（含まない）、ふわっと出すか


def overlays(t: dict, draft: dict, rows: list[Shot], i: int) -> list[Overlay]:
    out = _looks(t, draft, rows, i)
    words = pr_of(t, draft)
    if words:                                    # 広告だと分かる札は、終わりの札の上にも、ずっと出す
        place = t["pr"] if isinstance(t.get("pr"), dict) else PR[t.get("shape", "横")]
        out.append((look.Canvas(t.get("shape", "横")).notice(words, place), 0, rows[i].n, False))
    return out


# 「PR」の札の置き場。横は右上、縦は右上の少し下（アプリの検索の印と重ならない所）
PR = {"横": {"right": 0.025, "y": 0.04, "size": 50}, "縦": {"right": 0.055, "y": 0.145, "size": 56}}


def _looks(t: dict, draft: dict, rows: list[Shot], i: int) -> list[Overlay]:
    s, out, n = rows[i], [], rows[i].n
    draw = look.Canvas(t.get("shape", "横"))
    cap, side, title = t["caption"], t.get("side") or {}, title_of(t, draft)
    if s.kind == "card":
        return out + [(draw.card(s.text, t["card"]), 0, n, True)]
    if s.kind == "close":
        name, info = draft.get("name", ""), draft.get("info") or []
        head, lines = (name, [title, *info]) if t["close"].get("main") == "name" and name else (s.text, info or [name])
        return out + [(draw.close(head, lines, t["close"]), 0, n, True)]
    out += _side(draw, t, side, draft, rows, i, title)
    if s.label and t.get("label"):
        more = 0.0                               # 題が2行のときは、その分だけ札を下げる
        if side.get("kind") == "plate" and title:
            more = (len(look.wrap(title, int(side.get("chars", 10)))) - 1) * side["size"] * 1.62 / draw.h
        out.append((draw.tag(s.label, {**t["label"], "y": t["label"]["y"] + more}), 0, n, False))
    if s.kind == "hook":
        y = float(t["hook"].get("y", 0.5))
        big = draw.big(s.text, {**t["hook"], "outline": cap.get("outline")}, y)
        for k, (a, b) in zip((1.6, 1.15, 1.0), ((0, 2), (2, 4), (4, n))):
            out.append((draw.scaled(big, k, y) if k != 1 else big, a, min(b, n), False))
    if t.get("title") and i == 0 and title:
        until = t["title"].get("seconds")
        out.append((draw.big(title, t["title"], float(t["title"].get("y", 0.5))), 0,
                    min(n, round(until * FPS)) if until else n, True))
    text, strong = s.text, s.strong
    if s.kind == "hand" and s.step is not None and s.steps and side.get("kind") != "number":
        text, strong = s.steps[s.step], ""
    text = text.rstrip("、")                     # 次の字幕へ続く読点は残さない
    if s.kind != "hook" and text:
        img = draw.caption(text, strong, cap)
        if cap.get("anim") == "pop" and s.first and n > 8:
            cy, cx = float(cap["y"]), float(cap.get("cx", 0.5))
            out += [(draw.scaled(img, 0.7, cy, cx), 0, 2, False), (draw.scaled(img, 1.1, cy, cx), 2, 4, False),
                    (img, 4, n, False)]
        else:
            out.append((img, 0, n, cap.get("anim") == "fade"))
    return out


def _side(draw: look.Canvas, t: dict, side: dict, draft: dict, rows: list[Shot], i: int, title: str) -> list[Overlay]:
    """字幕のほかに出す物（題・名前・手順・進み具合）。"""
    s, n, kind = rows[i], rows[i].n, side.get("kind", "none")
    name = draft.get("name", "")
    if kind == "vertical":
        if i == 0 and title:
            return [(draw.vertical(title, side), 0, n, True)]
        first = s.kind == "talk" and s.first and not any(r.kind == "talk" for r in rows[:i])
        return [(draw.vertical(name, side), 0, n, True)] if name and first else []
    if kind == "progress":
        return [(draw.progress((s.at + n) / (rows[-1].at + rows[-1].n), side), 0, n, False)]
    if kind in ("steps", "number"):
        names = next((r.steps for r in rows if r.steps), [])
        now = s.step
        if now is None:                          # 手元の後の話は、全部済んだ形で出す
            now = len(names) if any(r.steps for r in rows[:i]) else None
        img = draw.steps(names, now, title, side) if kind == "steps" else draw.number(now, names, title, side)
        return [(img, 0, n, False)]
    if kind == "points":                         # 話に出てきた順に、よい所の一覧へ印が付く
        names = draft.get("points") or []
        if not names:
            return []
        said = "".join(r.text for r in rows[:i] if r.first)
        before = [p for p in names if p in said]
        out, now, a = [], list(before), 0
        for p in sorted((p for p in names if p in s.text and p not in before), key=s.text.find):
            b = max(a + 1, round(n * s.text.find(p) / len(s.text))) if s.text.find(p) else a
            if b > a:
                out.append((draw.points(names, now, title, side), a, b, False))
            now, a = [*now, p], b
        return [*out, (draw.points(names, now, title, side), a, n, False)]
    if not title:
        return []
    if kind == "tag":
        return [(draw.tag(title, side), 0, n, False)]
    if kind == "plate":
        return [(draw.plate(title, side), 0, n, False)]
    if kind == "headline":
        if s.kind == "hand" and not side.get("on_hand", True):       # 手元の仕事を隠さない
            return []
        main, tag = (name, title) if side.get("main") == "name" and name else (title, name)
        return [(draw.headline(main, tag, side), 0, n, False)]
    if kind == "stamp":
        words = "　".join(w for w in (draft.get("date", ""), title) if w)
        return [(draw.stamp(words, side), 0, n, False)]
    return []


def cover(size: tuple[int, int], box: tuple[int, int], focus: tuple[float, float]) -> tuple[str, tuple[float, float]]:
    """見せたい所を真ん中に寄せて、枠いっぱいに切り抜く。切り抜いた後の、見せたい所の位置も返す。"""
    (sw, sh), (w, h) = size, box
    k = max(w / sw, h / sh)
    vw, vh = max(w, round(sw * k / 2) * 2), max(h, round(sh * k / 2) * 2)
    x = min(max(0, round(vw * focus[0] - w / 2)), vw - w)
    y = min(max(0, round(vh * focus[1] - h / 2)), vh - h)
    return (f"scale={vw}:{vh}:flags=bicubic,crop={w}:{h}:{x}:{y}",
            ((vw * focus[0] - x) / w, (vh * focus[1] - y) / h))


def frame(t: dict) -> dict | None:
    """絵を入れる枠。上下の黒い帯がある型は、帯の間に絵をまるごと収める（頭が帯に隠れないように）。"""
    if t.get("layout") or not t.get("bars"):
        return t.get("layout")
    W, H = look.SIZES[t.get("shape", "横")]
    top = round(H * float(t["bars"]) / 2) * 2
    return {"pic": [0, top, W, H - 2 * top], "bg": "#000000"}


def picture(t: dict, s: Shot, size: tuple[int, int] = (1920, 1080), fade: str = "") -> str:
    """素材の1切れを、切り抜き・寄り・色味・枠の順に整えるフィルタ。"""
    W, H = look.SIZES[t.get("shape", "横")]
    z0, z1 = s.zoom
    box = frame(t)
    w, h = box["pic"][2:] if box else (W, H)
    crop, focus = cover(size, (w, h), s.focus)
    # 絵を止めて見せる切れは、場面の終わりのコマで止める（余分に読んだ次の場面のコマで止めない）
    real = min(s.n, max(1, round((s.end - s.start) / s.speed * FPS)))
    g = [f"setpts=(PTS-STARTPTS)/{s.speed:.6f}", f"fps={FPS}", *([f"trim=end_frame={real}"] if real < s.n else []), crop,
         f"tpad=stop_mode=clone:stop_duration={s.seconds + 1:.2f},trim=end_frame={s.n},setpts=PTS-STARTPTS"]
    if (z0, z1) != (1.0, 1.0):
        # 寄りは小数の位置で補間する（1画素ずつの拡大だと、ゆっくりのときに震えて見える）
        z = f"({z0}+({z1}-{z0})*on/{max(1, s.n - 1)})" if z0 != z1 else f"{z0}"
        fx, fy = focus
        x0, y0 = f"(W*{fx:.4f}*(1-1/{z}))", f"(H*{fy:.4f}*(1-1/{z}))"
        x1, y1 = f"({x0}+W/{z})", f"({y0}+H/{z})"
        g.append(f"perspective=x0='{x0}':y0='{y0}':x1='{x1}':y1='{y0}':x2='{x0}':y2='{y1}':x3='{x1}':y3='{y1}'"
                 f":interpolation=cubic:sense=source:eval={'init' if z0 == z1 else 'frame'}")
    if t.get("grade"):
        g.append(t["grade"])
    if s.kind in ("card", "close"):
        g.append("boxblur=24:2,eq=brightness=-0.12")
    if box:
        if fade:                                 # 暗くするのは絵だけ。まわりの紙の色と題はそのまま
            g.append(fade.lstrip(","))
        x, y = box["pic"][:2]
        edge = int(box.get("edge", 0))           # 絵のまわりの白い縁
        if edge:
            g.append(f"pad={w + 2 * edge}:{h + 2 * edge}:{edge}:{edge}:color=white")
        g.append(f"pad={W}:{H}:{x - edge}:{y - edge}:color=0x{box['bg'].lstrip('#')}")
    return ",".join(g)


def joins(t: dict, rows: list[Shot], i: int) -> str:
    """切れの端の暗転・白い光。字にも掛かるので最後に入れる。"""
    j, n = t.get("join") or {}, rows[i].n
    if j.get("kind") not in ("black", "flash"):
        return ""
    f = max(1, round(float(j["seconds"]) * FPS))
    f = min(f, n // 2)
    if j["kind"] == "flash":
        return f",fade=t=in:s=0:n={f}:color=white" if i and rows[i].first and f else ""
    return f",fade=t=in:s=0:n={f},fade=t=out:s={n - f}:n={f}" if f else ""


def _shot_args(t: dict, draft: dict, rows: list[Shot], i: int, folder: Path,
               size: tuple[int, int] = (1920, 1080)) -> tuple[list[str], str]:
    s = rows[i]
    args = ["-ss", f"{s.start:.3f}", "-t", f"{s.end - s.start + 0.2:.3f}", "-i", str(draft["material"])]
    edge, inside = joins(t, rows, i), frame(t) is not None
    g, cur = [f"[0:v]{picture(t, s, size, edge if inside else '')},format=yuv420p[v0]"], "v0"
    for k, (img, a, b, soft) in enumerate(overlays(t, draft, rows, i), 1):
        path = folder / f"{i:03d}_{k}.png"
        img.save(path, compress_level=1)
        args += ["-i", str(path)]
        fade = min(round(FADE * FPS), max(1, (b - a) // 3))
        soften = f",fade=t=in:s={a}:n={fade}:alpha=1,fade=t=out:s={b - fade}:n={fade}:alpha=1" if soft else ""
        g.append(f"[{k}:v]format=rgba,loop=loop=-1:size=1,setpts=N/{FPS}/TB,trim=end_frame={s.n + 1}{soften}[o{k}]")
        g.append(f"[{cur}][o{k}]overlay=0:0:eof_action=pass:enable='between(n,{a},{b - 1})'[v{k}]")
        cur = f"v{k}"
    g.append(f"[{cur}]null{'' if inside else edge},format=yuv420p[v]")
    return args, ";".join(g)


def _each(rows: list[Shot], work: Callable[[int], Path]) -> list[Path]:
    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(work, range(len(rows))))


# ─── 音 ────────────────────────────────────────────────

def _pcm(path: str | Path, start: float = 0.0, seconds: float | None = None) -> np.ndarray:
    more = ["-t", f"{seconds:.3f}"] if seconds is not None else []
    raw = _run(["-ss", f"{start:.3f}", *more, "-i", str(path), "-vn", "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"])
    return np.frombuffer(raw, np.float32).reshape(-1, 2).copy()


def _db(v: float) -> float:
    return 10 ** (v / 20)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt((x ** 2).mean())) if len(x) else 0.0


def effect(name: str) -> np.ndarray:
    """効果音。計算で作る（よその音源を使わないので、公開しても申し立ての心配が無い）。"""
    def t(sec):
        return np.arange(round(sec * RATE)) / RATE
    if name == "pop":
        x = t(0.12)
        y = np.sin(2 * math.pi * (520 * x + 2600 * x ** 2)) * np.exp(-x * 38)
    elif name == "tick":
        x = t(0.35)
        y = (np.sin(2 * math.pi * 1318 * x) + 0.5 * np.sin(2 * math.pi * 1976 * x)) * np.exp(-x * 14) * 0.6
    elif name == "hit":
        x = t(0.5)
        y = np.sin(2 * math.pi * (55 * x + 9 * (1 - np.exp(-x * 30)))) * np.exp(-x * 9) * 1.4
    elif name == "whoosh":
        x = t(0.32)
        noise = np.random.default_rng(7).standard_normal(len(x))
        y = np.convolve(noise, np.ones(24) / 24, "same") * np.sin(math.pi * x / 0.32) ** 2 * 1.6
    else:
        raise TemplateError(f"効果音「{name}」はありません")
    return np.repeat((y * 0.35).astype(np.float32)[:, None], 2, 1)


def _soft(x: np.ndarray, sec: float = 0.012) -> np.ndarray:
    """切れ目のプチッという音を消す。"""
    k = min(round(sec * RATE), len(x) // 2)
    if k:
        ramp = np.linspace(0, 1, k, dtype=np.float32)[:, None]
        x[:k] *= ramp
        x[-k:] *= ramp[::-1]
    return x


def sound(t: dict, draft: dict, rows: list[Shot], music_dir: str | Path | None) -> np.ndarray:
    size = round(total(rows) * RATE)
    voice = np.zeros((size + RATE, 2), np.float32)
    active = np.zeros(size + RATE, np.float32)
    talk = [s for s in rows if s.kind == "talk"] if has_sound(draft["material"]) else []
    for k, s in enumerate(talk):
        if not s.first:                          # 分けた発話は、音は通しで1回読む（つなぎ目で鳴らないように）
            continue
        end = next(r for r in talk[k:] if r.last)
        at = round(s.at / FPS * RATE)
        x = _soft(_pcm(draft["material"], s.start, (end.at + end.n - s.at) / FPS))
        voice[at:at + len(x)] += x[: len(voice) - at]
        active[at:at + len(x)] = 1
    a = t["audio"]
    level = _rms(voice[active > 0]) or _db(-22)
    mix = voice.copy()
    if a.get("bgm") and music_dir:
        from backend.program_package import music
        track = music.load_ledger()["tracks"].get(a["bgm"])
        path = Path(music_dir) / (track or {}).get("file", "")
        if not track or not path.is_file():
            raise TemplateError(f"曲「{a['bgm']}」が {music_dir} にありません（python -m backend.program_package.music fetch）")
        bgm = _pcm(path, float(a.get("bgm_start", 0)), total(rows) + 0.5)
        reps = math.ceil(size / max(1, len(bgm)))
        bgm = np.tile(bgm, (reps, 1))[:size]
        bgm *= level * _db(a["bgm_db"]) / (_rms(bgm) or 1)
        # 話している間は下げる。急に動かすと波打って聞こえるので 0.4 秒でならす
        k = round(0.4 * RATE)
        c = np.cumsum(np.pad(active[:size], (k // 2, k - k // 2)))
        near = (c[k:] - c[:-k])[:size] / k
        bgm *= (1 - near * (1 - _db(a.get("duck_db", 0))))[:, None].astype(np.float32)
        out = min(size, round(1.5 * RATE))
        bgm[-out:] *= np.linspace(1, 0, out, dtype=np.float32)[:, None]
        mix[:size] += bgm
    names = a.get("sfx") or []
    if names:
        for k, s in enumerate([s for s in rows if s.first or s.step is not None]):
            e = effect(names[k % len(names)]) * (level / _db(-22))
            at = round(s.at / FPS * RATE)
            mix[at:at + len(e)] += e[: len(mix) - at]
    return mix[:size]


def _lufs(path: Path) -> float:
    from backend.program_package import music
    return music.lufs(path)


# ─── 書き出し ───────────────────────────────────────────

def render(t: dict, draft: dict, out: str | Path, *, music_dir: str | Path | None = None, crf: int = 18) -> Path:
    out = Path(out)
    where = out.resolve().parts
    if "vault-outputs" in where and {"final", "shorts"} & set(where):
        raise TemplateError("完成品の置き場には書けません。承認の後に置きます")
    out.parent.mkdir(parents=True, exist_ok=True)
    size, length = measure(draft["material"])
    rows = shots(t, draft, length)
    look.thumbnail.ensure_fonts()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)

        def one(i: int) -> Path:
            args, graph = _shot_args(t, draft, rows, i, folder, size)
            path = folder / f"{i:03d}.mp4"
            _run([*args, "-filter_complex", graph, "-map", "[v]", "-frames:v", str(rows[i].n), "-r", str(FPS),
                  "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-video_track_timescale", "15360", str(path)])
            return path

        files = _each(rows, one)
        (folder / "list.txt").write_text("".join(f"file '{p.name}'\n" for p in files), encoding="utf-8")
        wav = folder / "mix.f32"
        wav.write_bytes(sound(t, draft, rows, music_dir).astype("<f4").tobytes())
        pcm = ["-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", str(wav)]
        flat = folder / "mix.wav"
        _run([*pcm, "-c:a", "pcm_f32le", str(flat)])
        gain = float(t["audio"]["lufs"]) - _lufs(flat) if _rms(np.frombuffer(wav.read_bytes(), "<f4")) > 1e-4 else 0.0
        limit = f"volume={gain:.2f}dB,aresample=192000,alimiter=limit={_db(-1.5):.4f}:level=0,aresample={RATE}"
        _run(["-y", "-f", "concat", "-safe", "0", "-i", str(folder / "list.txt"), *pcm, "-map", "0:v", "-map", "1:a",
              "-c:v", "copy", "-af", limit, "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])
    want, got = total(rows), duration(out)
    if abs(want - got) > 0.15:
        raise TemplateError(f"出来上がりの長さが合いません（{want:.2f} 秒のはずが {got:.2f} 秒）")
    return out


def sheet(t: dict, draft: dict, out: str | Path, width: int = 480) -> Path:
    """書き出す前の下見。切れごとに真ん中の1コマを並べる。"""
    size, length = measure(draft["material"])
    rows = shots(t, draft, length)
    look.thumbnail.ensure_fonts()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)

        def one(i: int) -> Path:
            args, graph = _shot_args(t, draft, rows, i, folder, size)
            path = folder / f"{i:03d}.png"
            _run([*args, "-filter_complex", graph + f";[v]select='eq(n,{rows[i].n // 2})',scale={width}:-2[s]",
                  "-map", "[s]", "-frames:v", "1", str(path)])
            return path

        cells = [Image.open(p).convert("RGB") for p in _each(rows, one)]
        cols = min(4, len(cells))
        h = cells[0].height
        img = Image.new("RGB", (cols * width, math.ceil(len(cells) / cols) * h), "#222222")
        for k, c in enumerate(cells):
            img.paste(c, (k % cols * width, k // cols * h))
    img.save(out, quality=90)
    return Path(out)
