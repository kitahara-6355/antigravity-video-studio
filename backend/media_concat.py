"""取り込んだ素材を、順につないで1本にする（フェーズ1の取り込み・2026-10-18）。

対談の収録は数本に分かれる（raw 4本は 29分58秒・53秒・6分56秒・5分27秒）。パイプラインは1本の
素材を読むので、取り込んだ順につなぐ。

## つなぎ方は2通り

- **そのまま（copy）**: 映像の形（コーデック・大きさ・コマの間隔）と音の形がそろい、1080p 以下で、
  コマの間隔が一定の素材。再エンコードしないので速く、画も変わらない。つなぎ目で音の時刻が少し
  飛ぶことがある（前のファイルの音が映像より短い）が、解析は `media_timeline` が時刻どおりに読む
- **1080p に直す（transcode）**: 4K・形がそろわない・コマの間隔が一定でない素材。1本ずつ大きさと
  コマをそろえ、音を映像と同じ長さにして（足りなければ無音で埋め、余れば切る）つなぐ。中間の
  ファイルは作らない（撮影データは大きく、作業場の空きを2倍使わないため）。大きくはせず、形も変えない

各素材がつないだ1本の何秒から始まるかを、隣の `<名前>.parts.json` に残す（時間の対応づけと出どころ）。
書き出しは `<名前>.part.<拡張子>` に書いてから名前を付けるので、途中で止まっても完成品に見えない。

## 同じ中身の素材を除く（2026-12-18〜）

第2回の raw は11本あり、5本は別の本と同じ中身だった（録画の mkv と、それを mp4 にした物など）。
全部つなぐと同じ話が2回入る。`unique` は音で中身を比べ、ほかの本と同じ中身の本、ほかの本の中に
丸ごと入っている本を除く。残すのは、入れ物がほかの素材と同じ方（mp4 の中の mkv は直しが要る）、
次に長い方・大きい方。除いた本と理由は控え（`dropped`）に残す。音がほとんど無い本は比べない。

    python -m backend.media_concat 出力.mp4 素材1.mp4 素材2.mp4 ...   # 同じ中身は除いてつなぐ
    python -m backend.media_concat 出力.mp4 素材... --keep-all        # 除かずに全部つなぐ
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

MAX_HEIGHT = 1080
FIT = (1920, 1080)
# つないだ後にも作業場に残す空き（書き出しは空き1GB未満だと始まらない）
FREE_MARGIN_BYTES = 2 * 1024 ** 3
# 1080p に直すときの大きさの見積もり（多めに毎秒 12Mbit）
TRANSCODE_BYTES_PER_SEC = 12_000_000 // 8
# 平均のコマの間隔が、宣言の間隔からこれ以上ずれていれば「一定でない」と見る
RATE_TOLERANCE = 0.005

VIDEO_CODEC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
AUDIO_CODEC = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
# 目次（moov）を頭に置く。raw 4本の結合（10-05）もこの形で、同じ素材をつなぎ直すと1バイトずつ同じになる
# （起こしのキャッシュは結合の中身の sha256 で引くので、形が違うと全部呼び直しになる）
FASTSTART = ["-movflags", "+faststart"]


class JoinError(RuntimeError):
    """素材を読めない・つなげない・空きが足りない。"""


def probe(path: str | Path) -> dict:
    """1本の形（ffprobe・ローカル）。映像か音が無ければ JoinError。"""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True)
    name = Path(path).name
    if proc.returncode != 0:
        raise JoinError(f"{name}: 読めません（{proc.stderr.strip()[:200]}）")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None or audio is None:
        raise JoinError(f"{name}: 映像か音がありません")
    duration = float((data.get("format") or {}).get("duration") or 0)
    return {
        "duration": duration,
        "video_duration": float(video.get("duration") or duration),
        "codec": video.get("codec_name", ""),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": video.get("r_frame_rate", ""),
        "avg_fps": video.get("avg_frame_rate", ""),
        "pix_fmt": video.get("pix_fmt", ""),
        "audio_codec": audio.get("codec_name", ""),
        "sample_rate": int(audio.get("sample_rate") or 0),
        "channels": int(audio.get("channels") or 0),
        # 入れ物と時刻の刻み。mkv（1/1000）と mp4（1/90000）を copy でつなぐと時刻が飛ぶ
        # （2026-12-07 第2回の raw: 23分22秒が 35時間になった）
        "container": str((data.get("format") or {}).get("format_name", "")),
        "time_base": str(video.get("time_base", "")),
    }


# 同じ中身の比べ方: 短い方の 1/4 と 3/4 の所の音（各 LISTEN 秒）を、長い方の音の中で探す
LISTEN = 8.0
LISTEN_RATE = 4000
SAME_SOUND = 0.9       # 音の一致度（0〜1）
SAME_PLACE = 0.5       # 2か所の見つかった場所のずれ（秒）
QUIET_DB = -50.0       # これより静かな本は音で比べない


def _container_kind(info: dict) -> str:
    name = info.get("container", "")
    return "mkv" if "matroska" in name or "webm" in name else ("mp4" if "mp4" in name or "mov" in name else name)


def _found(short: Path, short_len: float, whole: np.ndarray, long_len: float) -> tuple[bool, float, float]:
    """短い方の中身が長い方（音 `whole`）のどこにあるか。返り値は (丸ごと入っているか, 一致度, 長い方の何秒から)。"""
    from backend.program_package import compare

    if short_len < LISTEN * 2 or long_len + 1.0 < short_len:
        return False, 0.0, 0.0
    hits = []
    for frac in (0.25, 0.75):
        at = short_len * frac - LISTEN / 2
        clip = compare.pcm(short, at, LISTEN, rate=LISTEN_RATE)
        if len(clip) < LISTEN * LISTEN_RATE * 0.9 or compare.level_db(clip) < QUIET_DB:
            return False, 0.0, 0.0
        corr, where = compare.match(clip, whole, rate=LISTEN_RATE)
        hits.append((corr, where - at))
    (c1, s1), (c2, s2) = hits
    start = (s1 + s2) / 2
    inside = (min(c1, c2) >= SAME_SOUND and abs(s1 - s2) <= SAME_PLACE
              and start >= -1.0 and start + short_len <= long_len + 1.0)
    return inside, min(c1, c2), start


def unique(paths: Sequence[str | Path], infos: Sequence[dict] | None = None) -> tuple[list[Path], list[dict]]:
    """ほかの本と同じ中身の本・ほかの本の中に丸ごと入っている本を除く。返り値は (残す本, 除いた本と理由)。

    並びは渡した順のまま。同じ長さの組は、入れ物がほかと同じ方 → 大きい方 → 先に渡した方を残す。
    長さが違えば、長い方に丸ごと入っている短い方を除く。
    """
    from backend.program_package import compare

    paths = [Path(p) for p in paths]
    infos = list(infos) if infos is not None else [probe(p) for p in paths]
    kinds = [_container_kind(i) for i in infos]
    usual = max(set(kinds), key=kinds.count) if kinds else ""
    sound: dict[int, np.ndarray] = {}

    def heard(i: int) -> np.ndarray:
        if i not in sound:
            sound[i] = compare.pcm(paths[i], rate=LISTEN_RATE)
        return sound[i]

    def priority(i: int) -> tuple:
        return (kinds[i] == usual, infos[i]["height"], -i)

    dropped: dict[int, dict] = {}
    for i in range(len(paths)):
        for j in range(i + 1, len(paths)):
            if i in dropped or j in dropped:
                continue
            di, dj = infos[i]["duration"], infos[j]["duration"]
            long, short = (i, j) if di >= dj else (j, i)
            inside, corr, start = _found(paths[short], infos[short]["duration"], heard(long),
                                         infos[long]["duration"])
            if not inside:
                continue
            same = abs(di - dj) <= max(1.0, max(di, dj) * 0.002)
            if same:
                keep, drop = (i, j) if priority(i) >= priority(j) else (j, i)
                reason = f"{paths[keep].name} と同じ中身"
            else:
                keep, drop = long, short
                reason = f"{paths[keep].name} の {start:.0f} 秒からに丸ごと入っている"
            dropped[drop] = {"name": paths[drop].name, "same_as": paths[keep].name,
                             "corr": round(corr, 3), "at": round(start, 2), "reason": reason}
    keep_paths = [p for k, p in enumerate(paths) if k not in dropped]
    return keep_paths, [dropped[k] for k in sorted(dropped)]


def _rate(value: str) -> Fraction | None:
    try:
        rate = Fraction(value)
    except (ValueError, ZeroDivisionError):
        return None
    return rate if rate > 0 else None


def _constant_rate(info: dict) -> bool:
    declared, average = _rate(info.get("fps", "")), _rate(info.get("avg_fps", ""))
    if declared is None or average is None:
        return False
    return abs(float(average) / float(declared) - 1) <= RATE_TOLERANCE


def _shape(info: dict) -> tuple:
    return (info["codec"], info["width"], info["height"], _rate(info["fps"]), info["pix_fmt"],
            info["audio_codec"], info["sample_rate"], info["channels"],
            info.get("container", ""), info.get("time_base", ""))


def _even(value: float) -> int:
    return max(2, int(value) // 2 * 2)


@dataclass(frozen=True)
class Plan:
    mode: str    # "copy" / "transcode"
    reason: str
    width: int
    height: int
    fps: str


def plan(infos: Sequence[dict]) -> Plan:
    """つなぎ方を決める。そろった 1080p 以下の素材はそのまま、ほかは 1080p に直す。"""
    if not infos:
        raise JoinError("つなぐ素材がありません")
    first = infos[0]
    reasons = []
    tallest = max(i["height"] for i in infos)
    if tallest > MAX_HEIGHT:
        reasons.append(f"{tallest}p の素材を {MAX_HEIGHT}p に縮める")
    if any(_shape(i) != _shape(first) for i in infos):
        reasons.append("素材ごとに形（コーデック・大きさ・コマ・音・入れ物）が違う")
    if not all(_constant_rate(i) for i in infos):
        reasons.append("コマの間隔が一定でない素材がある")
    if not reasons:
        return Plan("copy", "形のそろった 1080p 以下の素材なので、つなぐだけ",
                    first["width"], first["height"], first["fps"])
    # 枠は面積のいちばん大きい素材（主のカメラ）の形。縦と横の最大を別の素材から取ると、縦の素材が
    # 1本混ざっただけで正方形になる。ほかの素材は枠に収めて余りを黒で埋める
    main = max(infos, key=lambda i: i["width"] * i["height"])
    scale = min(1.0, FIT[0] / main["width"], FIT[1] / main["height"])
    return Plan("transcode", "・".join(reasons), _even(main["width"] * scale), _even(main["height"] * scale),
                first["fps"] if _rate(first["fps"]) else "30000/1001")


def manifest_path(out: str | Path) -> Path:
    return Path(out).with_suffix(".parts.json")


def _part_path(out: Path) -> Path:
    return out.with_name(f"{out.stem}.part{out.suffix}")


def _copy_command(paths: Sequence[Path], listing: Path, out: Path) -> list[str]:
    listing.write_text("".join("file '" + str(p.resolve()).replace("'", "'\\''") + "'\n" for p in paths),
                       encoding="utf-8")
    return ["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "concat", "-safe", "0",
            "-i", str(listing), "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", *FASTSTART, str(out)]


def _transcode_command(paths: Sequence[Path], infos: Sequence[dict], p: Plan, out: Path) -> list[str]:
    chains = []
    for i, info in enumerate(infos):
        d = f"{info['video_duration']:.6f}"
        chains.append(
            f"[{i}:v:0]setpts=PTS-STARTPTS,"
            f"scale={p.width}:{p.height}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={p.width}:{p.height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={p.fps},format=yuv420p[v{i}];"
            f"[{i}:a:0]aresample=48000:async=1:min_hard_comp=0.01:first_pts=0,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"apad=whole_dur={d},atrim=end={d},asetpts=N/SR/TB[a{i}]")
    joined = "".join(f"[v{i}][a{i}]" for i in range(len(infos)))
    graph = ";".join(chains) + f";{joined}concat=n={len(infos)}:v=1:a=1[v][a]"
    inputs = [arg for path in paths for arg in ("-i", str(path))]
    return (["ffmpeg", "-hide_banner", "-v", "error", "-y", *inputs, "-filter_complex", graph,
             "-map", "[v]", "-map", "[a]", *VIDEO_CODEC, *AUDIO_CODEC, *FASTSTART, str(out)])


def _run(cmd: list[str], total: float, on_progress: Callable[[float, float], None] | None) -> None:
    """ffmpeg を流す。`-progress` の出力から、書き出した秒数を on_progress に渡す。

    エラーの出力は進み具合と同じ口で読む。別の口にして進み具合を読み終わるまで溜めると、溜め場（64KB）が
    埋まった所で ffmpeg が待ちに入り、どちらも進まなくなる（壊れたコマが続く素材で起きる）。
    """
    proc = subprocess.Popen([*cmd[:-1], "-progress", "pipe:1", "-nostats", cmd[-1]],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    assert proc.stdout is not None
    said: deque[str] = deque(maxlen=20)
    for line in proc.stdout:
        key, eq, value = line.strip().partition("=")
        value = value.strip()  # `bitrate=   0.3kbits/s` のように値の前を空けて書く項目がある
        if eq and key.isidentifier() and " " not in value:  # 進み具合（`out_time_us=1500000` など）
            if on_progress and key == "out_time_us" and value.isdigit():
                on_progress(int(value) / 1_000_000, total)
        elif line.strip():
            said.append(line.strip())
    if proc.wait() != 0:
        raise JoinError("ffmpeg が失敗しました: " + " / ".join(said)[-500:])


def join(paths: Sequence[str | Path], out: str | Path, *,
         free_bytes: Callable[[Path], int] | None = None,
         on_progress: Callable[[float, float], None] | None = None,
         dropped: Sequence[dict] = ()) -> dict:
    """素材を渡した順につないで `out` に書き、控え（`manifest_path(out)`）を返す・書く。

    `dropped` は `unique` が除いた本（控えに残すだけ。つなぐのは `paths` の本）。
    """
    paths = [Path(p) for p in paths]
    if not paths:
        raise JoinError("つなぐ素材がありません")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    infos = [probe(p) for p in paths]
    how = plan(infos)
    total = sum(i["video_duration"] if how.mode == "transcode" else i["duration"] for i in infos)
    estimate = (sum(p.stat().st_size for p in paths) if how.mode == "copy"
                else int(total * TRANSCODE_BYTES_PER_SEC))
    free = (free_bytes or (lambda d: shutil.disk_usage(d).free))(out.parent)
    if free < estimate + FREE_MARGIN_BYTES:
        raise JoinError(f"作業場の空きが足りません（空き {free / 1024 ** 3:.1f} GB / 見込み "
                        f"{estimate / 1024 ** 3:.1f} GB ＋ 残す {FREE_MARGIN_BYTES / 1024 ** 3:.0f} GB）")
    part = _part_path(out)
    listing = out.with_suffix(".list.txt")
    try:
        cmd = (_copy_command(paths, listing, part) if how.mode == "copy"
               else _transcode_command(paths, infos, how, part))
        _run(cmd, total, on_progress)
        part.replace(out)
    finally:
        part.unlink(missing_ok=True)
        listing.unlink(missing_ok=True)
    parts, start = [], 0.0
    for path, info in zip(paths, infos):
        length = info["video_duration"] if how.mode == "transcode" else info["duration"]
        parts.append({"name": path.name, "start": round(start, 6), "duration": round(length, 6),
                      "size": path.stat().st_size, "width": info["width"], "height": info["height"],
                      "codec": info["codec"], "fps": info["fps"]})
        start += length
    result = probe(out)
    expected = sum(p["duration"] for p in parts)
    if expected > 0 and abs(result["duration"] - expected) > max(2.0, expected * 0.01):
        out.unlink(missing_ok=True)
        raise JoinError(f"つないだ長さが合いません（{result['duration']:.1f} 秒、"
                        f"素材の合計は {expected:.1f} 秒）。時刻の付き方が違う素材が混ざっています")
    manifest = {"out": out.name, "mode": how.mode, "reason": how.reason,
                "width": result["width"], "height": result["height"], "fps": result["fps"],
                "duration": result["duration"], "size": out.stat().st_size, "parts": parts}
    if dropped:
        manifest["dropped"] = list(dropped)
    manifest_path(out).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                  encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="取り込んだ素材を順につないで1本にする（ローカル・無料）")
    parser.add_argument("out")
    parser.add_argument("clips", nargs="+")
    parser.add_argument("--keep-all", action="store_true", help="同じ中身の本も除かずにつなぐ")
    args = parser.parse_args(argv)

    def show(done: float, total: float) -> None:
        print(f"\r  {done / 60:5.1f} / {total / 60:.1f} 分", end="", flush=True)

    try:
        clips, dropped = (list(args.clips), []) if args.keep_all else unique(args.clips)
        for d in dropped:
            print(f"  除く: {d['name']}（{d['reason']}・一致度 {d['corr']}）")
        manifest = join(clips, args.out, on_progress=show, dropped=dropped)
    except JoinError as e:
        print(f"\n🚫 {e}", file=sys.stderr)
        return 1
    print(f"\n{manifest['out']}: {manifest['mode']}（{manifest['reason']}）"
          f" {manifest['width']}x{manifest['height']}・{manifest['duration'] / 60:.1f} 分")
    for p in manifest["parts"]:
        print(f"  {p['start']:9.3f} 秒から  {p['name']}（{p['duration']:.3f} 秒）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
