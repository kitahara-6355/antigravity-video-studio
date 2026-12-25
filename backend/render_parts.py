"""変わった所だけを書き出す（AI なし・0円）。

44分の回で字幕を1枚直すと、切る・字幕を焼く・飾りを重ねて 1080p にする、を全編やり直して約45分かかっていた
（2026-12-23 実測）。圧縮は CPU を使い切るので並べても速くならない。そこで、本編を素材の 20 秒ごと（と残す区間の
端）で小分けにし、中身（素材・コマの範囲・掛かる字幕・掛かる飾り・圧縮の設定）から作った鍵で取っておく。
同じ鍵の小分けはそのまま使い、無い物だけを書き出してつなぐ。

- 切れ目は素材の時刻で決める。前の方を切り足しても、後ろの小分けの中身は変わらないので使い回せる
- 書き出しの途中で止まっても、できた小分けは残り、次は続きから
- つないだ後にコマの数と時刻を全部確かめる。合わなければ ``PartsError``（呼んだ側は全編を作り直す）
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

FPS = 30            # 番組の素材と書き出しのコマ数
EVERY = 20          # 小分けの長さ（素材の秒）
LEAST = 30          # これより短い小分け（コマ）は隣に入れる
TIMESCALE = 15360   # つなぐ物どうしで時刻の刻みをそろえる
WORKERS = 1         # 小分けは短く、x264 が中で全部の CPU を使うので1つずつ
RULE = 1            # 作り方を変えたら増やす（前の小分けを使わない）


class PartsError(Exception):
    pass


@dataclass(frozen=True)
class Part:
    src: int     # 素材の何コマ目から
    n: int       # コマの数
    at: int      # 本編の何コマ目に来るか

    @property
    def end(self) -> int:
        return self.at + self.n


def plan(ranges: Iterable, keep: Iterable[tuple[float, float]] = (), every: int = EVERY) -> list[Part]:
    """残す区間（素材の秒）を小分けにする。keep（本編の秒の範囲）の中では切らない。"""
    step, out, at = every * FPS, [], 0
    holds = [(a * FPS, b * FPS) for a, b in keep]
    for a, b in ranges:
        a, b = round(float(a) * FPS), round(float(b) * FPS)
        if b <= a:
            continue
        cuts = [c for c in range((a // step + 1) * step, b, step) if c - a >= LEAST and b - c >= LEAST]
        cuts = [c for c in cuts if not any(lo <= at + c - a <= hi for lo, hi in holds)]
        for lo, hi in zip([a, *cuts], [*cuts, b], strict=True):
            out.append(Part(lo, hi - lo, at + lo - a))
        at += b - a
    return out


def key(**facts) -> str:
    text = json.dumps({"rule": RULE, **facts}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def file_key(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def probe(path: str | Path, entries: str, stream: str = "v:0") -> str:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", entries, "-of", "csv=p=0",
                        str(path)], capture_output=True, text=True, check=True)
    return r.stdout.strip()


def frame_times(path: str | Path) -> list[float]:
    return sorted(float(x.split(",")[0]) for x in probe(path, "packet=pts_time").split())


def ffmpeg(args: list[str]) -> None:
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], capture_output=True, text=True)
    if r.returncode:
        raise PartsError(f"ffmpeg: {r.stderr.strip()[-400:]}")


def make(store: Path, jobs: list[tuple[str, int, Callable[[], list[str]]]]) -> tuple[list[Path], int]:
    """小分けをそろえる。jobs は（鍵, コマの数, ffmpeg の引数を返す関数）。返り値は（ファイル, 新しく作った数）。

    引数には出力の名前を含めない。別の名前で書き、コマの数を確かめてから鍵の名前にする。"""
    store.mkdir(parents=True, exist_ok=True)
    todo = {k: (n, args) for k, n, args in jobs if not (store / f"{k}.mp4").is_file()}

    def one(item) -> None:
        k, (n, args) = item
        tmp = store / f"{k}.{os.getpid()}.tmp.mp4"
        try:
            ffmpeg([*args(), "-an", "-video_track_timescale", str(TIMESCALE), str(tmp)])
            got = len(frame_times(tmp))
            if got != n:
                raise PartsError(f"小分けのコマの数が違います（{got}・決めた数 {n}）")
            tmp.replace(store / f"{k}.mp4")
        finally:
            tmp.unlink(missing_ok=True)

    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(one, todo.items()))
    return [store / f"{k}.mp4" for k, _, _ in jobs], len(todo)


def join(files: list[Path], frames: int, audio: Path, out: Path) -> None:
    """小分けを圧縮し直さずにつなぎ、音を付ける。コマが1つでも抜けたりずれたりすれば ``PartsError``。"""
    codecs = {probe(f, "stream=codec_name,width,height,pix_fmt,time_base,extradata_size") for f in files}
    if len(codecs) != 1:
        raise PartsError(f"小分けの形がそろっていません: {sorted(codecs)}")
    tmp = out.with_name(f"{out.stem}.{os.getpid()}.tmp.mp4")
    with tempfile.TemporaryDirectory(dir=out.parent) as d:
        names = Path(d) / "list.txt"
        names.write_text("".join(f"file '{f.resolve()}'\n" for f in files), encoding="utf-8")
        try:
            ffmpeg(["-f", "concat", "-safe", "0", "-i", str(names), "-i", str(audio), "-map", "0:v", "-map", "1:a",
                    "-c", "copy", "-movflags", "+faststart", str(tmp)])
            times = frame_times(tmp)
            if len(times) != frames or any(abs(t - i / FPS) > 0.25 / FPS for i, t in enumerate(times)):
                raise PartsError(f"つないだ後のコマが合いません（{len(times)}・決めた数 {frames}）")
            tmp.replace(out)
        finally:
            tmp.unlink(missing_ok=True)


def _note(video: Path) -> Path:
    return video.with_name(video.stem + ".parts.json")


def record(video: Path, store: Path, parts: list[Part], keys: list[str]) -> None:
    """つないだ動画が、どの小分けからできているかを残す。前の版と今の版で使わない小分けは消す。"""
    note, old = _note(video), []
    if note.is_file():
        old = [p["key"] for p in json.loads(note.read_text(encoding="utf-8"))["parts"]]
    st = video.stat()
    rows = [{"key": k, "src": p.src, "n": p.n, "at": p.at} for p, k in zip(parts, keys, strict=True)]
    note.write_text(json.dumps({"size": st.st_size, "mtime_ns": st.st_mtime_ns, "store": store.name, "parts": rows}),
                    encoding="utf-8")
    prune(store, {*keys, *old})


def prune(store: Path, keep: set[str]) -> None:
    for f in store.glob("*.mp4"):
        if f.name.split(".")[0] not in keep:
            f.unlink(missing_ok=True)


def parts_of(video: Path) -> list[tuple[Part, str, Path]]:
    """動画の小分け（場所・鍵・ファイル）。控えが無い・動画が控えの後に変わった・小分けが欠けていれば空。"""
    note = _note(video)
    if not note.is_file() or not video.is_file():
        return []
    d, st = json.loads(note.read_text(encoding="utf-8")), video.stat()
    if (d["size"], d["mtime_ns"]) != (st.st_size, st.st_mtime_ns):
        return []
    store = video.parent / d["store"]
    rows = [(Part(p["src"], p["n"], p["at"]), p["key"], store / f"{p['key']}.mp4") for p in d["parts"]]
    return rows if all(f.is_file() for _, _, f in rows) else []
