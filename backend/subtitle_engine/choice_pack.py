"""美麗さんがスマホで選ぶ画面（ウェブアプリの ``?ui=pick``）に、問いと選ぶもの（サムネの絵・曲の音）を渡す。

2026-12-16 北原さん「上野さんの回から、後送にしていた物も全部入れて美麗さんに使ってもらう」。
段1の案の2番目「美麗さんがスマホでサムネ・直したい場面・曲を選べる画面」。答えはシートの
「選んだもの」「直したい場面」タブに入り、どの操作も「生の声」に1行足す（``backend.soul.voice_ledger``）。

置き場は字幕の確認用と同じフォルダ（``review_pack`` の ``_確認用_<label>_小分け``）。画面は同じフォルダの
動画で場面を選べるので、問いの控え ``choices.json`` と絵・音だけを足す。

問いの書き方（リポジトリの外に置く。絵と音の元はローカルのファイル）::

    {"title": "上野さんの回", "due": "2026-12-20", "intro": "サムネと曲を選んでください",
     "questions": [
       {"id": "thumb", "kind": "image", "title": "サムネはどれにしますか", "hint": "…",
        "options": [{"key": "a", "label": "笑顔の二人", "path": "/…/thumb_a.png"}, …]},
       {"id": "music", "kind": "audio", "title": "オープニングの曲はどれにしますか",
        "options": [{"key": "a", "label": "明るい曲", "path": "/…/song.wav", "start": 30, "seconds": 40}, …]},
       {"id": "scenes", "kind": "scenes", "title": "直したい場面はありますか", "hint": "…"}]}

選ぶものに ``features``（例 ``{"表情": "笑顔", "明るさ": 0.7}``）や ``tags`` を書くと choices.json にも残り、
好みカルテ（``backend.soul.taste_karte``）がその人の選び方の傾向を数えて、次の回の候補の並びに使う。

使い方（リポジトリ直下で。Drive に置くには AVS_ASSETS_GOOGLE_TOKEN_JSON = drive.file が要る）::

    PYTHONPATH=./backend python -m backend.subtitle_engine.choice_pack make spec.json OUTDIR
    PYTHONPATH=./backend python -m backend.subtitle_engine.choice_pack upload OUTDIR --pack <小分けのフォルダ id>

開く: ``<ウェブアプリの URL>?pack=<フォルダ id>&ui=pick``
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

try:  # python -m backend.subtitle_engine.choice_pack でも、PYTHONPATH=./backend でも読めるように
    from subtitle_engine import review_pack as rp
except ImportError:  # pragma: no cover
    from backend.subtitle_engine import review_pack as rp

KIND = "avs.choice_pack"
CHOICES = "choices.json"
QUESTION_KINDS = ("image", "audio", "scenes")
MAX_ASSET_BYTES = 5 * 1024 * 1024  # Apps Script から base64 で渡すので小さく保つ
IMAGE_WIDTH = 1280
AUDIO_SECONDS = 45
MIME = {".jpg": "image/jpeg", ".m4a": "audio/mp4"}
_ID = re.compile(r"^[a-z][a-z0-9_]{0,23}$")


def check(spec: dict) -> None:
    """問いの控えの形を確かめる（画面が読めない物を Drive に置かない）。"""
    qs = spec.get("questions")
    if not isinstance(qs, list) or not qs:
        raise ValueError("問いがありません（questions）")
    seen: set[str] = set()
    for q in qs:
        qid = str(q.get("id") or "")
        if not _ID.match(qid):
            raise ValueError(f"問いの id は英小文字で始まる短い名前にしてください: {qid!r}")
        if qid in seen:
            raise ValueError(f"問いの id が重なっています: {qid}")
        seen.add(qid)
        if q.get("kind") not in QUESTION_KINDS:
            raise ValueError(f"問い {qid} の kind は {', '.join(QUESTION_KINDS)} のどれかです: {q.get('kind')!r}")
        if not str(q.get("title") or "").strip():
            raise ValueError(f"問い {qid} に title がありません")
        if q["kind"] == "scenes":
            if q.get("options"):
                raise ValueError(f"問い {qid}（場面）に options は要りません")
            continue
        opts = q.get("options") or []
        if len(opts) < 2:
            raise ValueError(f"問い {qid} は選ぶものを2つ以上にしてください")
        keys = [str(o.get("key") or "") for o in opts]
        if any(not _ID.match(k) for k in keys) or len(set(keys)) != len(keys):
            raise ValueError(f"問い {qid} の選ぶもの（key）が空か重なっています: {keys}")
        for o in opts:
            if not str(o.get("label") or "").strip():
                raise ValueError(f"問い {qid} の {o.get('key')} に label がありません")
            if not o.get("path"):
                raise ValueError(f"問い {qid} の {o.get('key')} に元のファイル（path）がありません")


def image_cmd(ffmpeg: str, src: str | Path, dst: str | Path, width: int = IMAGE_WIDTH) -> list[str]:
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
            "-vf", f"scale='min({width},iw)':-2", "-frames:v", "1", "-q:v", "3", str(dst)]


def audio_cmd(ffmpeg: str, src: str | Path, dst: str | Path, start: float = 0.0,
              seconds: float = AUDIO_SECONDS) -> list[str]:
    fade = max(0.0, seconds - 2)
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}",
            "-i", str(src), "-vn", "-af", f"afade=t=in:d=0.5,afade=t=out:st={fade:.3f}:d=2",
            "-c:a", "aac", "-b:a", "96k", "-ac", "2", str(dst)]


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def make(spec: dict, outdir: str | Path, base: str | Path = ".",
         run: Callable[[list[str]], None] = _run) -> Path:
    """絵は横 1280 までの jpg、曲は頭 45 秒（``start``・``seconds`` で変える）の m4a にして、問いの控えと置く。"""
    check(spec)
    outdir, base = Path(outdir), Path(base)
    outdir.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    out_qs = []
    for q in spec["questions"]:
        oq = {k: q[k] for k in ("id", "kind", "title", "hint") if q.get(k)}
        if q["kind"] != "scenes":
            oq["options"] = []
            for o in q["options"]:
                src = Path(o["path"])
                src = src if src.is_absolute() else base / src
                if not src.exists():
                    raise ValueError(f"元のファイルがありません: {src}")
                ext = ".jpg" if q["kind"] == "image" else ".m4a"
                name = f"choice_{q['id']}_{o['key']}{ext}"
                dst = outdir / name
                if q["kind"] == "image":
                    run(image_cmd(ffmpeg, src, dst))
                else:
                    run(audio_cmd(ffmpeg, src, dst, float(o.get("start") or 0), float(o.get("seconds") or AUDIO_SECONDS)))
                size = dst.stat().st_size
                if size > MAX_ASSET_BYTES:
                    raise ValueError(f"{name} が大きすぎます（{size / 1048576:.1f} MB）。曲を短くするか絵を小さくしてください")
                # features・tags は好みカルテ（backend.soul.taste_karte）が選び方の傾向を数えるのに使う（画面は読まない）
                oq["options"].append({k: o[k] for k in ("key", "label", "note", "features", "tags") if o.get(k)}
                                     | {"file": name, "mime": MIME[ext]})
        out_qs.append(oq)
    doc = {"version": 1, "kind": KIND, **{k: spec[k] for k in ("title", "due", "intro") if spec.get(k)},
           "questions": out_qs}
    p = outdir / CHOICES
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    n = sum(len(q.get("options", [])) for q in out_qs)
    print(f"問い {len(out_qs)} つ・選ぶもの {n} 個 → {p}")
    return p


# ---- Drive（小分けのフォルダに足す。drive.file なので、アプリが作ったフォルダとファイルだけ触れる） ----

def _find(token: str, folder: str, name: str) -> str | None:
    q = f"'{folder}' in parents and name = '{name}' and trashed = false"
    url = rp.DRIVE + "?" + urllib.parse.urlencode({"q": q, "fields": "files(id)", "supportsAllDrives": "true",
                                                    "includeItemsFromAllDrives": "true"})
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})) as r:
        files = json.load(r).get("files") or []
    return files[0]["id"] if files else None


def _replace(token: str, file_id: str, data: bytes, mime: str) -> None:
    url = f"{rp.UPLOAD}/{file_id}?uploadType=media&supportsAllDrives=true"
    req = urllib.request.Request(url, data, method="PATCH",
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": mime})
    with urllib.request.urlopen(req):
        pass


def _put(token: str, folder: str, name: str, data: bytes, mime: str) -> str:
    """同じ名前があれば中身を差し替え（id は変えない）、無ければ作る。"""
    fid = _find(token, folder, name)
    if fid:
        _replace(token, fid, data, mime)
        return fid
    return rp._create(token, {"name": name, "parents": [folder]}, data, mime)["id"]


def upload(outdir: str | Path, pack: str) -> str:
    """絵・音と問いの控えを、字幕の確認用の小分けのフォルダに置く。開く URL の続きを返す。"""
    outdir = Path(outdir)
    doc = json.loads((outdir / CHOICES).read_text(encoding="utf-8"))
    token = rp.access_token()
    for q in doc["questions"]:
        for o in q.get("options", []):
            o["id"] = _put(token, pack, o["file"], (outdir / o["file"]).read_bytes(), o["mime"])
            print(f"置きました {o['file']}")
    (outdir / CHOICES).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    _put(token, pack, CHOICES, (outdir / CHOICES).read_bytes(), "application/json")
    tail = f"?pack={pack}&ui=pick"
    print(f"選ぶ画面: <ウェブアプリの URL>{tail}")
    return tail


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="choice_pack", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("spec")
    m.add_argument("outdir")
    u = sub.add_parser("upload")
    u.add_argument("outdir")
    u.add_argument("--pack", required=True, help="字幕の確認用の小分けのフォルダ id")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "make":
            spec_path = Path(a.spec)
            make(json.loads(spec_path.read_text(encoding="utf-8")), a.outdir, base=spec_path.parent)
        else:
            upload(a.outdir, a.pack)
    except ValueError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
