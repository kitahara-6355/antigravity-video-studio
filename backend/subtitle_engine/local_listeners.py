"""手元の5つの聞き取り — 声を外の AI へ送らずに文字起こしする（お客さまの素材用・``customer_mode``）。

1つずつでは、今の作り方（Gemini の聞き取りと校閲）に届かない。落とす言葉が道具ごとに違うので、5つを並べ、
Claude が**文字だけ**を読んで1つの文にする（2026-12-25 第2回の実測は docs/CUSTOMER_MATERIAL_20261225.md）。

    python -m backend.subtitle_engine.local_listeners setup            道具を取ってくる（GitHub の配布物・無料・約4GB）
    python -m backend.subtitle_engine.local_listeners listen <素材>     5つで聞いて、読む表を作る（4コアで音の長さくらい）
    python -m backend.subtitle_engine.local_listeners check <素材>      読んだ答えの抜けを見る

1. 音を静かな所で ``MAX_SEC`` 秒以下に切る（長いと、どの道具も言葉を落とす。最長55秒で切ると半分が落ちた）
2. 5つが同じ区切りを聞く。道具ごとに控え（``_local_<道具>_<鍵>.json``）を残し、落ちたら続きから
3. 読む表（``_local_sheet_<鍵>.md``）を書く。Claude が読んで、答え（``_local_reading_<鍵>.json``）を書く:
   ``{"rows": {"0": "はい、皆さんこんにちは。／よろしくお願いします。", ...}}``。人が替わる所と文の切れ目は ``／``
4. 文字起こしの工程（``TranscribeWorker``）が答えを字幕の行にする。答えが無ければ、表の場所を言って止まる
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

RATE = 16000
MAX_SEC = 12.0
MIN_PART = 0.4            # 区切りは MAX_SEC のこの割合より後ろの、一番静かな所に置く
PAD_SEC = 0.05
BREAK = "／"
URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
# 名前: (配布物の名前, 使うファイル)。商用に使える物だけ（MIT・Apache 2.0・CC BY 4.0。parakeet は作り手の表示が要る）
MODELS = {
    "whisper": ("sherpa-onnx-whisper-turbo",
                ("turbo-encoder.int8.onnx", "turbo-decoder.int8.onnx", "turbo-tokens.txt")),
    "parakeet": ("sherpa-onnx-nemo-parakeet-tdt_ctc-0.6b-ja-35000-int8", ("model.int8.onnx", "tokens.txt")),
    "funasr": ("sherpa-onnx-sense-voice-funasr-nano-int8-2025-12-17", ("model.int8.onnx", "tokens.txt")),
    "qwen": ("sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25",
             ("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx", "tokenizer")),
    "cohere": ("sherpa-onnx-cohere-transcribe-14-lang-int8-2026-04-01",
               ("encoder.int8.onnx", "encoder.int8.onnx.data", "decoder.int8.onnx", "tokens.txt")),
}


class ReadingNeeded(RuntimeError):
    """5つの聞き取りは済んだ。Claude が表を読んで答えを書くのを待つ。"""


def models_dir() -> Path:
    return Path(os.environ.get("AVS_LOCAL_MODELS_DIR") or Path.home() / ".cache" / "avs" / "models")


def missing() -> list[str]:
    return [k for k, (name, files) in MODELS.items() if not all((models_dir() / name / f).exists() for f in files)]


def setup() -> None:
    root = models_dir()
    root.mkdir(parents=True, exist_ok=True)
    for key in missing():
        name = MODELS[key][0]
        archive = root / f"{name}.tar.bz2"
        subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(archive), f"{URL}{name}.tar.bz2"], check=True, timeout=3600)
        half = root / f"{name}.part"        # 途中で落ちた物を、そろったと数えないように
        shutil.rmtree(half, ignore_errors=True)
        half.mkdir()
        subprocess.run(["tar", "xjf", str(archive), "-C", str(half)], check=True, timeout=3600)
        shutil.rmtree(root / name, ignore_errors=True)
        (half / name).rename(root / name)
        half.rmdir()
        archive.unlink()


def _recognizer(key: str):
    import sherpa_onnx
    make, d = sherpa_onnx.OfflineRecognizer, models_dir() / MODELS[key][0]
    f = [str(d / x) for x in MODELS[key][1]]
    n = max(1, min(8, os.cpu_count() or 2))
    if key == "whisper":
        return make.from_whisper(f[0], f[1], f[2], language="ja", num_threads=n)
    if key == "parakeet":
        return make.from_nemo_ctc(f[0], f[1], num_threads=n)
    if key == "funasr":
        return make.from_sense_voice(f[0], f[1], language="ja", use_itn=True, num_threads=n)
    if key == "qwen":
        return make.from_qwen3_asr(f[0], f[1], f[2], f[3], num_threads=n, max_new_tokens=256)
    return make.from_cohere_transcribe(f[0], f[2], f[3], language="ja", num_threads=n)


def cut(pcm, max_sec: float = MAX_SEC) -> list[tuple[float, float]]:
    """音を静かな所で切る。返り値は (始まり, 終わり) の秒。すき間も重なりも無い。"""
    import numpy as np
    hop = RATE // 100
    if len(pcm) < hop * 3:
        return [(0.0, round(len(pcm) / RATE, 2))] if len(pcm) else []
    power = np.square(pcm[:len(pcm) // hop * hop]).reshape(-1, hop).mean(axis=1)
    level = np.convolve(np.sqrt(power), np.ones(15) / 15, "same")
    out, at, most, least = [], 0, int(max_sec * 100), int(max_sec * 100 * MIN_PART)
    while at < len(level):
        end = len(level) if at + most >= len(level) else at + least + int(np.argmin(level[at + least:at + most]))
        out.append((at / 100, end / 100))
        at = end
    return out


def _cache(media, name: str, ext: str = ".json") -> Path:
    from subtitle_engine.video_hash import material_cache
    return material_cache(media, f"_local_{name}_", ext)


def _write(path: Path, data) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
    part.replace(path)


def listen(media, *, recognizer=_recognizer, pcm=None) -> dict:
    """5つの聞き取り。``{"spans": [(始, 終)], "heard": {道具: [字]}}``。控えのある道具は聞き直さない。"""
    if pcm is None:
        from subtitle_engine import aligner
        pcm = aligner._read_pcm(str(media))
    spans = cut(pcm)
    heard = {}
    for key in MODELS:
        path = _cache(media, key)
        kept = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if kept.get("max_sec") == MAX_SEC and len(kept.get("texts") or []) == len(spans):
            heard[key] = kept["texts"]
            continue
        logger.info(f"🎙️ 手元の聞き取り（{key}）: {len(spans)} 区間")
        rec, texts = recognizer(key), []
        for a, b in spans:
            st = rec.create_stream()
            if key == "whisper" and hasattr(st, "set_option"):
                st.set_option("max_tokens_per_second", "14")    # 既定の6では、早口が途中で切れる
            st.accept_waveform(RATE, pcm[int(max(0, a - PAD_SEC) * RATE):int((b + PAD_SEC) * RATE)])
            rec.decode_stream(st)
            texts.append(re.sub(r"<[^>]*>", "", st.result.text).strip())
        heard[key] = texts
        _write(path, {"max_sec": MAX_SEC, "model": MODELS[key][0], "texts": texts})
        del rec
    return {"spans": spans, "heard": heard}


def sheet(got: dict) -> str:
    out = ["# 5つの聞き取り（Claude が読んで、1つの文にする）", "",
           "- 話したとおりに書く。5つのどれにも無い言葉は足さない。名前と用語は台本に合わせる",
           f"- 人が替わる所と文の切れ目に {BREAK} を入れる。声の無い区間は空の字にする",
           '- 答えの形: {"rows": {"0": "…", "1": "…"}}（全部の番号）', ""]
    for i, (a, b) in enumerate(got["spans"]):
        out += [f"## {i}　{a:.1f}〜{b:.1f} 秒", *(f"- {k}: {v[i]}" for k, v in got["heard"].items()), ""]
    return "\n".join(out)


def bare(text: str) -> str:
    return re.sub(r"[\s、。！？!?・「」『』／,.]", "", text)


def problems(rows: dict, got: dict) -> list[str]:
    """答えの抜けと、聞き取りから離れすぎた長さ。"""
    out = []
    for i in range(len(got["spans"])):
        if not isinstance(rows.get(str(i)), str):
            out.append(f"{i} 番の答えが無い")
            continue
        n = len(bare(rows[str(i)]))
        most = max(len(bare(v[i])) for v in got["heard"].values())
        if n > most * 1.4 + 6:
            out.append(f"{i} 番の答えが、どの聞き取りよりもずっと長い（{n} 字と {most} 字）")
        elif sorted(len(bare(v[i])) for v in got["heard"].values())[len(got["heard"]) // 2] > 12 and n < 4:
            out.append(f"{i} 番は声があるのに、答えがほとんど無い")
    return out


def segments(rows: dict, spans: list) -> list[dict]:
    """答えを文字起こしの行にする。区切りの中は字数で分け、細かい時刻は後の時刻合わせ（aligner）に任せる。"""
    out = []
    for i, (a, b) in enumerate(spans):
        parts = [p.strip() for p in rows[str(i)].split(BREAK) if bare(p)]
        total, at = sum(len(bare(p)) for p in parts), a
        for p in parts:
            end = at + (b - a) * len(bare(p)) / total
            out.append({"start": round(at, 3), "end": round(end, 3), "text": p,
                        "sourceStart": round(at, 3), "sourceEnd": round(end, 3), "words": []})
            at = end
    return out


def transcribe(media, **kw) -> list[dict]:
    """文字起こしの行。答えがまだなら表を書いて ReadingNeeded。"""
    reading = _cache(media, "reading")
    if missing() and not kw:
        raise RuntimeError("手元の聞き取りの道具がありません: python -m backend.subtitle_engine.local_listeners setup")
    got = listen(media, **kw)
    if not reading.is_file():
        page = _cache(media, "sheet", ".md")
        page.write_text(sheet(got), encoding="utf-8")
        raise ReadingNeeded(f"5つの聞き取りが済みました。{page} を Claude が読んで、答えを {reading} に書いてください")
    rows = json.loads(reading.read_text(encoding="utf-8")).get("rows") or {}
    left = problems(rows, got)
    if left:
        raise ReadingNeeded(f"{reading} を直してください: " + " / ".join(left[:10]))
    return segments(rows, got["spans"])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="手元の5つの聞き取り（声を外の AI へ送らない）")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    for name in ("listen", "check"):
        sub.add_parser(name).add_argument("media", type=Path)
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if a.cmd == "setup":
        setup()
        print("そろいました: " + str(models_dir()))
        return 0
    try:
        print(f"答えがそろっています（{len(transcribe(a.media))} 行）")
    except ReadingNeeded as e:
        print(e)
        return 0 if a.cmd == "listen" else 1
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.exit(main())
