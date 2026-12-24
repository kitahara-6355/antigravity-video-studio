"""直した所の前後だけを、360p の短い動画で作る（AI なし・0円）。

全編の書き出しは1本 30〜60 分かかる。字幕の1文字や名前の置き場を直すたびに全編を書き出すと、直してから
確かめるまでが長くなり、点検の輪が日に何度も回らない（2026-12-23 北原さん「高速で何回も回す」）。

- 前に通した版の控え（out/前の版.json。kai run が残す）と今の回の指定・固定を比べ、変わった所を出す。
  **ここまでは書き出さない**ので数秒で済む
- 変わった所だけを、素材から切り、字幕を焼き、飾りを重ねて作る。前の版が残っていれば左に前・右に今を並べる
- 画像インサート（B ロール）は一部だけの版には入らない
- OP・ED・お知らせ・曲・黒い縁・番組の色が変わったときは、一部だけでは確かめられない。通しで作り直す所として知らせる

使い方（リポジトリ直下で）::

    python -m backend.program_package.kai peek 回のフォルダ            # 前の版から変わった所
    python -m backend.program_package.kai peek 回のフォルダ --at 337   # 本編の秒を指定（何回でも）
    python -m backend.program_package.kai peek 回のフォルダ --list     # 変わった所の一覧だけ（作らない）
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from backend.program_package import chapters as ch
from backend.program_package import episode as ep

SNAPSHOT = "前の版.json"
PAD = 2.0           # 変わった所の前後に付ける秒
WHOLE = ("opening", "title", "ending", "notice", "frame", "theme", "program", "chapter_seconds", "shikishi",
         "patches", "inserts", "bgm_quiet", "height")
LISTS = {"telops": ("テロップ", 5.0), "name_pops": ("名前のポップ", 7.0)}


def snapshot(folder: Path, spec: dict, lock: dict, chapters: str, video: str) -> Path:
    """通した版が、どの指定と固定から作られたかを残す（次の peek が比べる）。"""
    p = folder / "out" / SNAPSHOT
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"video": video, "spec": spec, "chapters": chapters,
                             "ranges": lock["ranges"], "segments": lock["segments"]}, ensure_ascii=False),
                 encoding="utf-8")
    return p


def to_source(t: float, ranges: list) -> float:
    """本編の秒 → 素材の秒。"""
    for a, b in ranges:
        if t < b - a:
            return a + t
        t -= b - a
    return float(ranges[-1][1])


def to_body(src: float, ranges: list) -> float:
    """素材の秒 → 本編の秒。切った所なら、切れ目の秒。"""
    t = 0.0
    for a, b in ranges:
        if src < a:
            return t
        if src < b:
            return t + src - a
        t += b - a
    return t


def pieces(start: float, end: float, ranges: list) -> list[tuple[float, float]]:
    """本編の start〜end に当たる、素材の区間。"""
    out, t = [], 0.0
    for a, b in ranges:
        s, e = max(start, t), min(end, t + b - a)
        if e - s > 1e-3:
            out.append((a + s - t, a + e - t))
        t += b - a
    return out


def _cut_marks(old: list, new: list) -> list[float]:
    """残す区間が変わった所（素材の秒）。"""
    a, b = ({round(float(x), 3) for r in rs for x in r} for rs in (old, new))
    return sorted(a ^ b)


def changes(old: dict, new: dict) -> tuple[list[dict], list[str]]:
    """前の版と今の違い。返り値は（本編の違う所 [{at, was, seconds, what}], 通しで作り直す所）。

    秒はどちらも本編の時刻（at は今の版、was は前の版）。区間が変わっていれば、素材の秒を通して合わせる。"""
    out: list[dict] = []
    ro, rn = old["ranges"], new["ranges"]

    def add(src: float, seconds: float, what: str) -> None:
        out.append({"at": round(to_body(src, rn), 3), "was": round(to_body(src, ro), 3), "seconds": seconds, "what": what})

    for src in _cut_marks(ro, rn):
        add(src, 1.0, "カット")

    def rows(side: dict) -> dict:
        return {(round(to_source(float(s["start"]), side["ranges"]), 1), s["text"]): s for s in side["segments"]}

    a, b = rows(old), rows(new)
    for key in sorted(set(a) ^ set(b)):
        s = a.get(key) or b[key]
        add(key[0], float(s["end"]) - float(s["start"]), "字幕: " + key[1].replace("\n", " "))
    so, sn = old["spec"], new["spec"]

    def differ(x: list[tuple], y: list[tuple]) -> list[tuple]:
        """素材の同じ秒に同じ中身があれば、区間が変わって本編の秒がずれただけ。違いに数えない。"""
        def same(i: tuple, others: list[tuple]) -> bool:
            return any(abs(i[0] - o[0]) < 0.05 and i[1] == o[1] for o in others)

        return [i for i in x if not same(i, y)] + [i for i in y if not same(i, x)]

    for k, (label, sec) in LISTS.items():
        x, y = ([(to_source(float(i["at"]), rs), {n: v for n, v in i.items() if n != "at"}) for i in sp.get(k) or []
                 if i.get("at") is not None] for sp, rs in ((so, ro), (sn, rn)))
        for src, item in differ(x, y):
            add(src, float(item.get("seconds", sec)), f"{label}: {item.get('name') or item.get('head', '')}")
    co, cn = ch.parse(old["chapters"]), ch.parse(new["chapters"])
    x, y = ([(to_source(float(t), rs), title) for t, title in c] for c, rs in ((co, ro), (cn, rn)))
    for src, title in differ(x, y):
        add(src, float(sn.get("chapter_seconds", 8.0)), f"章: {title}")
    if so.get("chapters_right") != sn.get("chapters_right"):
        for n in set(so.get("chapters_right") or []) ^ set(sn.get("chapters_right") or []):
            if 0 < n <= len(cn):
                add(to_source(float(cn[n - 1][0]), rn), 8.0, f"章の左右: {cn[n - 1][1]}")
    return sorted(out, key=lambda c: c["at"]), [k for k in WHOLE if so.get(k) != sn.get(k)]


def windows(items: list[dict]) -> list[dict]:
    """近い違いを1つの動画にまとめる。"""
    out: list[dict] = []
    for c in items:
        a, b = max(0.0, c["at"] - PAD), c["at"] + max(1.0, c["seconds"]) + PAD
        if out and a <= out[-1]["to"]:
            out[-1]["to"] = max(out[-1]["to"], b)
            if c["what"] not in out[-1]["what"]:
                out[-1]["what"].append(c["what"])
        else:
            out.append({"from": a, "to": b, "was": max(0.0, c["was"] - (c["at"] - a)), "what": [c["what"]]})
    return out


def picture_at(picture: list[dict], start: float, end: float) -> list[dict]:
    """場面ごとの絵の枠の直しのうち、start〜end 秒に掛かる物を、その始まりからの秒にして返す。"""
    return [{**p, "from": max(0.0, float(p["from"]) - start), "to": min(float(p["to"]), end) - start,
             "fade": p.get("fade", 0) if float(p["to"]) + float(p.get("fade", 0)) <= end else 0}
            for p in picture if float(p["to"]) > start and float(p["from"]) < end]


def clip(spec: dict, lock: dict, start: float, end: float, out: Path) -> Path:
    """本編の start〜end だけを、素材から切り、字幕を焼き、飾りを重ねて 360p にする（全編と同じ組み方）。"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import smart_cut_engine as sce
    from subtitle_engine import edit_lock
    from video_editor_engine import video_editor
    ep.use_frame(spec)
    ps = pieces(start, end, lock["ranges"])
    if not ps:
        raise ValueError(f"本編に {start:.1f}〜{end:.1f} 秒がありません")
    end = start + sum(b - a for a, b in ps)
    segs = [{**s, "start": max(0.0, s["start"] - start), "end": min(end, s["end"]) - start}
            for s in lock["segments"] if s["end"] > start and s["start"] < end]
    body = ch.parse(Path(spec["package"]).read_text(encoding="utf-8"))
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        inputs, g = [], []
        for i, (a, b) in enumerate(ps):
            inputs += ["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", spec["raw"]]
            g.append(f"[{i}:v]fps=30,scale={ep.W}:{ep.H},setsar=1[v{i}];[{i}:a]aresample=48000[a{i}]")
        g.append("".join(f"[v{i}][a{i}]" for i in range(len(ps))) + f"concat=n={len(ps)}:v=1:a=1[v][a]")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(g), "-map", "[v]",
                        "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-c:a", "aac",
                        str(tmp / "cut.mp4")], check=True)
        picture = picture_at(lock.get("picture") or [], start, end)
        extra = {"picture_vf": edit_lock.picture_filter(picture)} if picture else {}
        if sce._burn_subtitles_ffmpeg(str(tmp / "cut.mp4"), segs, str(tmp / "body.mp4"), video_editor.ffmpeg,
                                      **extra) is not True:
            raise RuntimeError("字幕を焼けませんでした（ffmpeg）")
        cards = ep.body_cards(spec, body)
        for k in cards:
            (tmp / f"{k}.png").touch()
        shows = [(p, at - start, sec) for p, at, sec in ep.decorations(spec, body, tmp) if at < end and at + sec > start]
        inputs, g, m = ["-i", str(tmp / "body.mp4")], ["[0:v]null[m0]"], "m0"
        for k, (png, at, sec) in enumerate(shows, start=1):
            cards[png.stem]().save(png)
            inputs += ["-loop", "1", "-framerate", "30", "-t", f"{sec:.2f}", "-i", str(png)]
            g.append(f"[{k}:v]format=rgba,fade=in:st=0:d={ep.FADE}:alpha=1,fade=out:st={sec - ep.FADE:.2f}:d={ep.FADE}:alpha=1,"
                     f"setpts=PTS+{at:.3f}/TB[s{k}];[{m}][s{k}]overlay=0:0:eof_action=pass[m{k}]")
            m = f"m{k}"
        g.append(f"[{m}]scale=640:360:flags=lanczos[v]")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(g), "-map", "[v]",
                        "-map", "0:a", "-t", f"{end - start:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(out)], check=True)
    return out


def beside(before: Path, at: float, after: Path, out: Path) -> Path:
    """左に前の版、右に今の版を並べる（音は今の版）。"""
    from backend.program_package import remix
    d = remix.duration(after)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{max(0.0, at):.3f}", "-t", f"{d:.3f}", "-i",
                    str(before), "-i", str(after), "-filter_complex",
                    "[0:v]fps=30,scale=640:360,setsar=1[a];[1:v]fps=30,setsar=1[b];[a][b]hstack=shortest=1[v]", "-map", "[v]",
                    "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "copy", "-movflags", "+faststart", str(out)], check=True)
    return out


def peek(folder: Path, spec: dict, lock: dict, at: list[float] | None = None, seconds: float = 8.0,
         only_list: bool = False) -> dict:
    """spec は場所を引いた後（kai.resolve 済み）の物。"""
    p = folder / "out" / SNAPSHOT
    old = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    whole: list[str] = []
    if at:
        items = [{"at": t, "was": to_body(to_source(t, lock["ranges"]), old["ranges"]) if old else t,
                  "seconds": seconds, "what": f"{t:g} 秒"} for t in sorted(at)]
    elif old:
        new = {"spec": spec, "chapters": Path(spec["package"]).read_text(encoding="utf-8"),
               "ranges": lock["ranges"], "segments": lock["segments"]}
        items, whole = changes(old, new)
    else:
        raise ValueError("比べる前の版がありません（--at で本編の秒を指定するか、先に kai run）")
    made = []
    wins = windows(items)
    before = folder / "out" / old["video"] if old else None
    for w in wins if not only_list else []:
        dst = folder / "out" / "見比べ" / f"{int(w['from']):05d}.mp4"
        clip(spec, lock, w["from"], w["to"], dst)
        if before and before.is_file():
            both = dst.with_name(dst.stem + "_前と今.mp4")
            beside(before, w["was"] + ep.op_length(old["spec"]), dst, both)
            dst.unlink()
            dst = both
        w["file"] = str(dst)
        made.append(dst)
    return {"changes": items, "windows": wins, "whole": whole, "made": made}
