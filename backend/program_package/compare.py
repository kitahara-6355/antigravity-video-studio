"""第1回と照らす門: 書き出した本編を、番組の見本（第1回の公開版 v72 を測った数）と照らす（AI なし・0円）。

2026-12-17 北原さん「OP がそもそもなんで第1回と違うの？」「音楽が違う」。第2回 v1〜v3 は、曲が台帳と同じかしか
確かめておらず、第1回の公開版と比べていなかった。この門は、映像から次を測って見本と照らす。

- 大きさ（1920x1080）
- OP の曲: 番組 OP の音が、台帳の曲の何秒目と一致するか（相互相関）。曲が違えば一致度が下がり、入りの秒がずれれば秒がずれる
- ED の曲: 同じく ED の画面の間
- 音の大きさの釣り合い: OP・ED の曲と、本編の声（1分ごとの大きさの中央値）の差（dB）

見本は数だけ（映像は入れない）。``measure`` で v72 を測った結果を番組の見本として置き、回ごとに ``check`` で照らす。

使い方（リポジトリ直下で）::

    python -m backend.program_package.compare measure 本編.mp4 --spec SPEC.json --music-dir 曲の置き場 --out 測った.json
    python -m backend.program_package.compare check 測った.json --ref backend/config/program_reference/美麗の書道対談.json

終了コード: 0 = 見本の中、1 = 外れあり。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

RATE = 8000
EDGE = 1.0          # 曲の頭と終わりのフェードを避けて測る秒
SEARCH = 4.0        # 台帳の入りの秒の前後をこの秒まで探す
TOLERANCE = {"song_at": 0.25, "corr": 0.5, "level_db": 2.0}
REFERENCE_DIR = Path(__file__).resolve().parents[1] / "config" / "program_reference"


def reference_of(program_name: str | None) -> dict | None:
    """番組の見本（第1回の公開版を測った数）。まだ置いていなければ None。"""
    if not program_name:
        return None
    p = REFERENCE_DIR / f"{program_name}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def pcm(path: str | Path, start: float = 0.0, dur: float | None = None, rate: int = RATE) -> np.ndarray:
    """音を mono・rate Hz の float32 で読む。"""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, start):.3f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", str(path), "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.float32).copy()


def probe(path: str | Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    j = json.loads(r.stdout)
    s = (j.get("streams") or [{}])[0]
    return {"width": s.get("width"), "height": s.get("height"), "duration": float(j["format"]["duration"])}


def match(clip: np.ndarray, ref: np.ndarray, rate: int = RATE) -> tuple[float, float]:
    """clip が ref のどこにあるか。返り値は (一致度 0〜1, ref の頭からの秒)。正規化した相互相関（FFT）。"""
    n = len(clip)
    if n == 0 or len(ref) < n:
        return 0.0, 0.0
    c = clip - clip.mean()
    r = ref - ref.mean()
    size = 1 << int(np.ceil(np.log2(len(r) + n)))
    num = np.fft.irfft(np.fft.rfft(r, size) * np.conj(np.fft.rfft(c, size)), size)[: len(r) - n + 1]
    cs = np.concatenate([[0.0], np.cumsum(r.astype(np.float64) ** 2)])
    energy = np.sqrt(np.maximum(cs[n:] - cs[:-n], 1e-12)) * np.sqrt(max(float((c.astype(np.float64) ** 2).sum()), 1e-12))
    ncc = num / energy
    k = int(np.argmax(ncc))
    return float(max(0.0, min(1.0, ncc[k]))), k / rate


def level_db(x: np.ndarray) -> float:
    return float(20 * np.log10(max(float(np.sqrt(np.mean(x.astype(np.float64) ** 2))) if len(x) else 0.0, 1e-9)))


def voice_level(video: str | Path, head: float, tail: float, total: float, step: float = 60.0) -> float:
    """本編の声の大きさ。OP と ED を除き、1分ごとの大きさの中央値を取る。

    真ん中の 60 秒だけだと、そこが笑い声か間かで 2dB 以上動いた（2026-12-23、第1回 v72 で実測）。"""
    x = pcm(video, head, max(1.0, total - head - tail))
    n = int(step * RATE)
    parts = [x[i:i + n] for i in range(0, max(1, len(x) - n + 1), n)]
    return float(np.median([level_db(q) for q in parts]))


def _song(video: str | Path, track: str | Path, at: float, length: float, song_start: float) -> dict:
    """映像の at〜at+length の音が、曲の何秒目から鳴っているか。"""
    clip = pcm(video, at + EDGE, max(0.5, length - 2 * EDGE))
    lo = max(0.0, song_start - SEARCH)
    ref = pcm(track, lo, length + 2 * SEARCH)
    corr, off = match(clip, ref)
    return {"corr": round(corr, 3), "song_at": round(lo + off - EDGE, 3), "level_db": round(level_db(clip), 2)}


def measure(video: str | Path, times: dict, audio: dict) -> dict:
    """times: {"program": 番組 OP の秒, "ed": ED（お知らせ込み）の秒}。audio: music.plan の出力（曲の path と start）。"""
    p = probe(video)
    total = p["duration"]
    out: dict = {"format": {"width": p["width"], "height": p["height"]}, "duration": round(total, 2)}
    out["voice_db"] = round(voice_level(video, float(times.get("program") or 0), float(times.get("ed") or 0), total), 2)
    op = audio.get("op_music")
    if op and times.get("program"):
        m = _song(video, op["path"], 0.0, float(times["program"]), float(op.get("start", 0.0)))
        out["op"] = {**m, "track": Path(op["path"]).name, "minus_voice_db": round(m["level_db"] - out["voice_db"], 2)}
    ed = audio.get("ed_music")
    if ed and times.get("ed"):
        e = float(times["ed"])
        fo = float(ed.get("fade_out", 3.0))
        m = _song(video, ed["path"], total - e, max(1.0, e - fo), float(ed.get("start", 0.0)))
        out["ed"] = {**m, "track": Path(ed["path"]).name, "minus_voice_db": round(m["level_db"] - out["voice_db"], 2)}
    return out


MUSIC_UNDER = 15.0    # 話している間の曲は、声よりこれだけ小さい（dB。第1回・第2回とも 22〜24）
GAP_BELOW = 20.0      # 曲を入れる前の音が、声よりこれだけ小さい所を「声の間」とする
PART = 60.0           # 秒。この長さごとに見る（1か所だけ曲が大きいのを、全体の真ん中で隠さない）
_FRAME = 0.02


def music_under(before: np.ndarray, after: np.ndarray, start: float, end: float) -> list[tuple[float, float]]:
    """曲が声の邪魔をしていないか。返り値は（区切りの頭の秒, 声と曲の差 dB）。

    曲を入れる前（``before``）と後（``after``）は同じ長さの同じ映像の音。前の音で声が止まっている所を探し、後の音の
    同じ所の大きさを曲とみなす。声の間が 0.4 秒も無い区切りは測らない。"""
    n = int(RATE * _FRAME)

    def db(x: np.ndarray) -> np.ndarray:
        x = x[:len(x) // n * n].reshape(-1, n).astype(np.float64)
        return 20 * np.log10(np.sqrt(np.mean(x * x, axis=1)) + 1e-6)

    b, a = db(before), db(after)
    k = min(len(b), len(a), int(end / _FRAME))
    out = []
    for s in range(int(start / _FRAME), k, int(PART / _FRAME)):
        e = min(k, s + int(PART / _FRAME))
        voice = float(np.percentile(b[s:e], 60))
        gap = b[s:e] < voice - GAP_BELOW
        gap &= np.roll(gap, 3) & np.roll(gap, -3)   # 声の出だしと消え際を除く
        if gap.sum() >= 20:
            out.append((s * _FRAME, float(np.percentile(a[s:e], 60) - np.median(a[s:e][gap]))))
    return out


def check(m: dict, ref: dict, tol: dict | None = None) -> list[dict]:
    """測った数を見本と照らす。1行 = {id, label, value, ref, ok}。"""
    t = {**TOLERANCE, **(ref.get("tolerance") or {}), **(tol or {})}
    rows = []

    def row(id_, label, value, want, ok):
        rows.append({"id": id_, "label": label, "value": value, "ref": want, "ok": bool(ok)})

    f, rf = m.get("format", {}), ref.get("format", {})
    row("format", "大きさ", f"{f.get('width')}x{f.get('height')}", f"{rf.get('width')}x{rf.get('height')}",
        (f.get("width"), f.get("height")) == (rf.get("width"), rf.get("height")))
    for part, name in (("op", "OP"), ("ed", "ED")):
        r = ref.get(part)
        if not r:
            continue
        x = m.get(part)
        if not x:
            row(f"{part}_song", f"{name} の曲", "無し", r["track"], False)
            continue
        row(f"{part}_track", f"{name} の曲", x["track"], r["track"], x["track"] == r["track"])
        row(f"{part}_corr", f"{name} の曲が台帳どおり鳴っているか（一致度）", x["corr"], f"{t['corr']} 以上",
            x["corr"] >= t["corr"])
        row(f"{part}_song_at", f"{name} の曲の入り（曲の秒）", x["song_at"], r["song_at"],
            abs(x["song_at"] - r["song_at"]) <= t["song_at"])
        row(f"{part}_level", f"{name} の曲と本編の声の差（dB）", x["minus_voice_db"], r["minus_voice_db"],
            abs(x["minus_voice_db"] - r["minus_voice_db"]) <= t["level_db"])
    return rows


THUMB_SIZE = (1280, 720)
THUMB_MAX_BYTES = 2 * 1024 * 1024   # YouTube の API が受け付ける大きさ
WEEKDAYS = "月火水木金土日"


def release(title: str, publish_at: datetime, thumb: Path | None, spec: dict, program: dict,
            others: dict[str, str] | None = None) -> list[dict]:
    """公開前の点検: タイトル・公開日・サムネを、回の指定と番組の決まりに照らす。行の形は ``check`` と同じ。

    publish_at は日本時間。others は {ほかの回: タイトル}（使い回しを見つける）。"""
    from backend.program_package import description
    rows = []

    def row(id_, label, value, want, ok):
        rows.append({"id": id_, "label": label, "value": value, "ref": want, "ok": bool(ok)})

    def flat(x):
        return "".join(str(x or "").split())

    guest = next((p.get("name") for p in (spec.get("name_pops") or [])[1:]), "") or (spec.get("title") or {}).get("guest")
    row("title_guest", "タイトルのゲストの名前", title, guest, flat(guest) and flat(guest) in flat(title))
    suffix = (program.get("description") or {}).get("title_suffix", "").format(n=description.episode_number(spec))
    row("title_number", "タイトルの回の番号", title, suffix, suffix in title)
    same = [k for k, v in (others or {}).items() if flat(v) == flat(title)]
    row("title_new", "タイトルがほかの回と同じでない", "・".join(same) or "同じ物は無い", "同じ物は無い", not same)

    planned = (spec.get("ending") or {}).get("publish_date")
    row("date", "公開日（ED の締切の元の日と同じか）", publish_at.date().isoformat(), planned,
        planned == publish_at.date().isoformat())
    rule = program.get("release")
    if rule:
        row("date_rule", "公開の曜日と時刻", f"{WEEKDAYS[publish_at.weekday()]}曜 {publish_at:%H:%M}",
            f"{WEEKDAYS[rule['weekday']]}曜 {rule['time']}",
            (publish_at.weekday(), f"{publish_at:%H:%M}") == (rule["weekday"], rule["time"]))

    if thumb is None:
        row("thumb", "サムネ", "無し", "1枚", False)
        return rows
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(thumb) as im:
            size = im.size
    except UnidentifiedImageError:
        size = None
    row("thumb_size", "サムネの大きさ", "x".join(map(str, size)) if size else "開けない", "1280x720", size == THUMB_SIZE)
    mb = thumb.stat().st_size / 1024 / 1024
    row("thumb_bytes", "サムネの重さ", f"{mb:.1f} MB", "2 MB まで", thumb.stat().st_size <= THUMB_MAX_BYTES)
    return rows


def failed(rows: list[dict]) -> list[dict]:
    return [r for r in rows if not r["ok"]]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="書き出した本編を第1回の見本と照らす")
    sub = p.add_subparsers(dest="cmd", required=True)
    me = sub.add_parser("measure")
    me.add_argument("video")
    me.add_argument("--spec", required=True)
    me.add_argument("--music-dir")
    me.add_argument("--out")
    ch = sub.add_parser("check")
    ch.add_argument("measured")
    ch.add_argument("--ref", required=True)
    a = p.parse_args(argv)
    if a.cmd == "measure":
        import os

        from backend.program_package import episode, music, remix
        spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
        program = episode.program_of(spec)
        if not program:
            print("この回の指定に番組（program）がありません", file=sys.stderr)
            return 2
        audio = music.plan(program, music.load_ledger(), a.music_dir or os.environ.get("AVS_MUSIC_DIR"))
        tl = remix.timeline(spec)
        r = measure(a.video, {"program": tl["program"], "ed": tl["ed"]}, audio)
        text = json.dumps(r, ensure_ascii=False, indent=1)
        if a.out:
            Path(a.out).write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    m = json.loads(Path(a.measured).read_text(encoding="utf-8"))
    ref = json.loads(Path(a.ref).read_text(encoding="utf-8"))
    rows = check(m, ref)
    for r in rows:
        print(("✅" if r["ok"] else "❌"), r["label"], r["value"], "／見本", r["ref"])
    return 1 if failed(rows) else 0


if __name__ == "__main__":
    sys.exit(main())
