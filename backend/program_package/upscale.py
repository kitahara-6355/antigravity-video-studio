"""仕上げ版（1280x720）を投稿用の 1920x1080 に上げ、ED の下絵を 1080p のまま重ね直す（AI なし・0円）。

raw が 720p なので、本編の書き出しも飾りも 720p で作る。YouTube の品質ゲートは 1920x1080 を求めるので、
最後に引き伸ばす（第1回 v67〜v72 と同じ）。ED の下絵（endscreen.py・1920x1080）は 720p に縮めて入っているので、
上げたあとに元の下絵を最後の ED の秒だけ重ねて、文字をくっきりさせる。音はそのまま写す。

使い方（リポジトリ直下で）::

    python -m backend.program_package.upscale 仕上げ版.mp4 投稿用.mp4 --ed ED_終了画面.png --ed-seconds 20
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

W, H = 1920, 1080
FADE = 0.5


def duration(path: str | Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                 str(path)], capture_output=True, text=True, check=True).stdout)


def command(src: str | Path, dst: str | Path, total: float, ed: str | Path | None = None,
            ed_seconds: float = 20.0, crf: int = 19) -> list[str]:
    inputs = ["-i", str(src)]
    g = f"[0:v]scale={W}:{H}:flags=lanczos,format=yuv420p"
    if ed:
        st = max(0.0, total - ed_seconds)
        inputs += ["-loop", "1", "-framerate", "30", "-t", f"{ed_seconds:.3f}", "-i", str(ed)]
        g += (f"[u];[1:v]format=rgba,fade=in:st=0:d={FADE}:alpha=1,setpts=PTS+{st:.3f}/TB[e];"
              f"[u][e]overlay=0:0:eof_action=pass,format=yuv420p")
    g += "[v]"
    return ["ffmpeg", "-nostdin", "-v", "error", "-y", *inputs, "-filter_complex", g, "-map", "[v]", "-map", "0:a",
            "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "copy", "-movflags", "+faststart", str(dst)]


def upscale(src: str | Path, dst: str | Path, ed: str | Path | None = None, ed_seconds: float = 20.0) -> Path:
    subprocess.run(command(src, dst, duration(src), ed, ed_seconds), check=True)
    return Path(dst)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="仕上げ版を 1920x1080 に上げ、ED の下絵を重ね直す")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("--ed")
    p.add_argument("--ed-seconds", type=float, default=20.0)
    a = p.parse_args(argv)
    print(upscale(a.src, a.dst, a.ed, a.ed_seconds))
    return 0


if __name__ == "__main__":
    sys.exit(main())
