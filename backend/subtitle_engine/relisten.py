"""要確認の所だけを、上の段のモデルに短い音でもう一度聞かせる（人に見せる前の聞き直し）。

2026-12-08 北原さん「ルールの再適用で、もっとクオリティを上げた状態でチェックを開始したい」。
第2回は機械の要確認が 110 か所あった。食い違いの多くは音声認識の聞き違いで、字幕のほうが
正しい。人が全部を聞くのではなく、決まらない所だけを短い音（前後 0.6 秒つき）で上の段
（`model_policy` の工程 ``relisten``・既定 premium）に聞かせ、答えと確からしさを返させる。

- 送るのは、その字幕の音と、前後の字幕・候補（ほかの聞き取り・Claude の案）・台本の名前だけ
- 返り値は 1 か所ずつ ``{"i", "heard", "pick", "conf", "para", "model"}``。``pick`` は
  候補のうち音に合うもの（無ければ heard）。``conf`` 0〜1。``para`` は意味が通らないときの意訳案
- 答えは ``out`` の JSON に足していき、同じ字幕はもう聞かない（途中で止まっても続きから）

使い方（リポジトリ直下で）::

    PYTHONPATH=./backend:. python -m backend.subtitle_engine.relisten \\
        --sheet review_captions.json --video CUT.mp4 --asks asks.json --out relisten.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TASK = "relisten"
PAD_SEC = 0.6
PROMPT = """これは日本語の対談動画の一部の音声です（{dur:.1f}秒）。対談番組「美麗チャンネル」で、
聞き手は書家の北原美麗さん、ゲストは {guest}。関西の言葉が混ざります。

この音の中で話されている「いまの字幕」の部分を、聞こえたとおりに書き起こしてください。
- 前の字幕: {prev}
- いまの字幕（機械が書いた字・まちがいがあるかもしれない）: {text}
- 次の字幕: {next}
- 候補（ほかの聞き取りや案）: {options}
- メモ: {note}
- 固有名詞: {terms}

決まり:
- 音に無い字を足さない。言いよどみ（え・あの・まあ）は書かない。句読点は使わず、区切りは全角スペース
- 候補の中に音と合うものがあれば、その番号を pick に入れる（0 は「いまの字幕」、1 から候補）。どれも合わなければ -1
- conf は、あなたの書き起こしがどれだけ確かかを 0〜1 で
- 話が言い直しや言いよどみで意味が通らないときだけ、言いたいことが伝わる短い言い方を para に（通るなら空）

JSON だけを返す: {{"heard": "...", "pick": 0, "conf": 0.0, "para": ""}}"""


def _resolve_model() -> str:
    try:
        from backend import model_policy
    except ImportError:
        import model_policy  # type: ignore[no-redef]
    return model_policy.resolve(TASK).model


def _client():
    from model_governance import get_governed_client
    client = get_governed_client("relisten")
    if client is None:
        raise RuntimeError("Gemini のクライアントを作れません（GOOGLE_API_KEY が未設定）")
    return client


def clip(video: str | Path, start: float, end: float, out: Path) -> Path:
    s = max(0.0, start - PAD_SEC)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{s:.3f}", "-t", f"{end + PAD_SEC - s:.3f}",
                    "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(out)],
                   check=True, capture_output=True, timeout=120)
    return out


def ask_one(client, model: str, audio: Path, dur: float, ctx: dict) -> dict:
    from google.genai import types
    response = client.models.generate_content(
        model=model,
        contents=[types.Part.from_bytes(data=audio.read_bytes(), mime_type="audio/mp3"), PROMPT.format(dur=dur, **ctx)],
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0, seed=7))
    body = json.loads(response.text or "{}")
    if isinstance(body, list):
        body = body[0] if body else {}
    return {"heard": str(body.get("heard", "")), "pick": int(body.get("pick", -1)),
            "conf": float(body.get("conf", 0)), "para": str(body.get("para", "")),
            "model": getattr(response, "model_version", None) or model}


def run(sheet: dict, video: str | Path, asks: list[dict], out: Path, guest: str, terms: list[str],
        rpm: int = 12, model: str = "", workers: int = 4) -> dict:
    """1 か所ずつ聞き直す。応答が遅い（1 回 30〜60 秒・2026-12-08 実測）ので ``workers`` 本ずつ並べて送る。"""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    done = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
    caps = {c["i"]: c for c in sheet["captions"]}
    order = [c["i"] for c in sheet["captions"]]
    flags = {f["i"]: f for f in sheet.get("flags") or []}
    # 上の段が混んでいる（503）ときは --model で段を下げて走らせる（使ったモデルは答えごとに残る）
    client, model = _client(), (model or _resolve_model())
    gap = 60.0 / max(rpm, 1)
    lock = threading.Lock()
    todo = [a for a in asks if str(a["i"]) not in done and a["i"] in caps]

    def one(a: dict, tmp: str) -> None:
        i = a["i"]
        c = caps[i]
        pos = order.index(i)
        prev = caps[order[pos - 1]]["t"] if pos > 0 else ""
        nxt = caps[order[pos + 1]]["t"] if pos + 1 < len(order) else ""
        options = [o["t"] for o in (flags.get(i) or {}).get("options", [])]
        if a.get("para"):
            options.append(a["para"])
        audio = clip(video, c["s"], c["e"], Path(tmp) / f"{i}.mp3")
        ctx = {"guest": guest, "prev": prev.replace("\n", " "), "text": c["t"].replace("\n", " "),
               "next": nxt.replace("\n", " "),
               "options": " / ".join(f"{n + 1}) {t.replace(chr(10), ' ')}" for n, t in enumerate(options)) or "なし",
               "note": a.get("note") or "なし", "terms": "・".join(terms)}
        res: dict = {}
        for attempt in range(3):
            try:
                res = ask_one(client, model, audio, c["e"] - c["s"] + 2 * PAD_SEC, ctx)
                break
            except Exception as e:  # noqa: BLE001 — 1か所の失敗で全体を止めない
                res = {"error": f"{type(e).__name__}: {e}"[:300]}
                time.sleep(10 * (attempt + 1))
        res["options"] = options
        with lock:
            done[str(i)] = res
            out.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"#{i} {res.get('conf', '?')} {res.get('heard', res.get('error', ''))}", flush=True)

    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = []
        for a in todo:
            futures.append(pool.submit(one, a, tmp))
            time.sleep(gap)  # 送る間隔だけは rpm に合わせる
        for f in futures:
            f.result()
    return done


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="要確認の所だけを上の段のモデルで聞き直す")
    ap.add_argument("--sheet", required=True)
    ap.add_argument("--video", required=True, help="字幕の時刻と同じ時間軸の動画（カット後）")
    ap.add_argument("--asks", required=True, help='[{"i":..,"note":..,"para":..}] の JSON')
    ap.add_argument("--out", required=True)
    ap.add_argument("--guest", default="")
    ap.add_argument("--terms", default="")
    ap.add_argument("--rpm", type=int, default=12)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--model", default="", help="工程 relisten の段のモデルの代わりに使うモデル（混雑のとき）")
    a = ap.parse_args(argv)
    sheet = json.loads(Path(a.sheet).read_text(encoding="utf-8"))
    asks = json.loads(Path(a.asks).read_text(encoding="utf-8"))
    run(sheet, a.video, asks, Path(a.out), a.guest, [t for t in a.terms.split(",") if t], a.rpm, a.model, a.workers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
