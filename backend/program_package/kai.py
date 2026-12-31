"""1人でカンタン自動編集の入口: 回のフォルダ1つと、init・run・package の3つのコマンド（と、サムネの候補 thumbs）で本編を通す（AI なし・0円・2026-12-18）。

第2回（上野回）は、白紙の下書きから回の指定を作り、40 行の手のコマンドで書き出した。第1回で決めたこと
（美麗さんの名前の高さ、ゲストの名前を出す秒、黒い縁、揮毫中は切らない、曲）が抜けたまま確認用になった
（12-16 北原さん）。ここでは、

- ``init``: 番組の型（program の episode_defaults ＝第1回の決め事）から回の指定を作る。人が書くのはゲストの
  名前・肩書き・見出しだけ（台本.txt を置けば、名前・肩書き・揮毫の言葉は台本から写す）。秒や置き場は空のまま（run が映像と字幕から決める）
- ``run``: 字幕を焼く → 映像を見て地図を作る → 飾りの秒と置き場・黒い縁・OP の名場面を決め、テロップの候補を出す → 仕上げ（飾り・曲）→ 門。
  ED の終了画面（今回の言葉、またはプレゼント）も post.word・ending から作る（out/ED_終了画面.png と置き方の見本）。
  書き出す前に、声の大きさと色紙の切り出しの端を確かめ、本編を点検（qc_rules）にかける。警告は直すか、
  episode.json の rules_ok に直さない理由を書くまで先へ進まない。
  門（頭・黒い縁・名前の出る秒・揮毫・字幕のずれ・色紙の端・第1回と照らす・テロップ・直した部分・品質）を全部通ったときだけ確認用を作る
- ``job``: raw を取ってつなぐ edit_job の job を回の指定から作る（raw はフォルダの動画を全部）
- ``pre``: 人に見せる前の仕上げ。job の出力（ゼロの字幕・確認の控え・音声認識）を 字幕/ に写し、Claude の
  通し読み（字幕/通し読み.json）と聞き直しの答えと決まり（S01・S10）を当てる。決まりの点検が 0 件になるまで
- ``pack``: 字幕の確認の画面に渡す物（字幕を焼かない 360p の小分けと控え）を作り、--parent があれば Drive に置く
- ``lock``: 字幕の確認で選んだ印（直す字・切る所）を当てて、素材に結び付けた固定（lock.json）を作る
- ``chapters``: 番組の型の章（大切にしている言葉・座右の銘・揮毫）の秒を字幕から入れたチャプター案
- ``next``: 回のフォルダを見て、次に打つ1行を出す（どこまで済んだかを人が覚えなくてよい）
- ``telops``: テロップを候補から決める（--take "頭=説明"）か、要らない理由を書く（--none）
- ``shorts``: ショートの回の控え（solo_episode.json）を番組の型（第2回の決定: 額縁・3本に1本だけ縦）と回の指定から作る。
  あとは solo_finish（場面の候補 → 選ぶ画面 → 指示書 → 書き出し）。作らない回は --none で理由を残す
- ``fix``: 字幕の直し（秒・違う字・正しい字・決めた人・証拠）を固定に入れる。固定が変われば run が焼き直す
- ``thumbs``: サムネの候補。左右の人のコマと切り抜き枠を地図から決め（枠は頭が全部入り、相手の側と黒い縁に入らない）、
  候補の一覧と組んだ3枚を サムネ候補/ に作る。字は episode.json の thumb_text（tag・line1・line2）
- ``peek``: 直した所の前後だけを 360p で作る（前の版と並べる・全編を書き出さない）
- ``package``: 門を通った版から 公開用/（本編の投稿用・貼り付け用・ショート・サムネ）と投稿の表を作る。何も上げない

回のフォルダの決まった名前（人が置くのは raw.mp4・lock.json・chapters.txt の3つ）::

    raw.mp4        つないだ素材
    lock.json      承認した編集の固定（残す区間と字幕）
    chapters.txt   本編のチャプター（投稿パッケージの形）
    episode.json   回の指定（init が作る）
    body.mp4       字幕を焼いた本編（run が作る）
    map.json       映像の地図（run が作る）
    out/           仕上げ（run が作る）。本編_貼り付け用.txt（タイトル・説明・タグ）も作る
    登録の丸.png   ED の登録の丸に入れる写真（任意・人物写真はリポジトリに入れない）
    台本.txt       当日手持ち台本（あれば・台本.pdf も可）。init がゲストの名前・肩書き・揮毫の言葉を写し、
                   run が台本の言葉の字幕に無い物（聞き違いの見込み）を知らせる
    直した/        人が直した部分（美麗さんの顔の補正など・あれば）。投稿用の版の同じ所に音で合わせて重ねる
    サムネ.png     決めたサムネ（あれば）。package が本編のサムネにする
    solo/render/投稿用/  ショートの一式（solo_finish render が作る・あれば）。package が 公開用 に並べる
    公開用/        package が作る（投稿の表.md も）

使い方（リポジトリ直下で）::

    python -m backend.program_package.kai init 回のフォルダ --recording 20270110_山田太郎 --episode 第3回 \\
        --guest 山田太郎 --lines 肩書き1 --lines 肩書き2 --tag 見出し
    python -m backend.program_package.kai init 回のフォルダ --recording ... --episode 第3回 --tag 見出し   # 台本.txt から
    python -m backend.program_package.kai run 回のフォルダ --music-dir 曲の置き場 [--version v1]
    python -m backend.program_package.kai thumbs 回のフォルダ        # 選んだ1枚を サムネ.png として置く
    python -m backend.program_package.kai package 回のフォルダ [--main-at 2027-02-20T20:00] [--version v1]

終了コード: 0 = 確認用までできた、2 = 門で止めた（確認用は作らない・何が止めたかを出す）、1 = 作れなかった。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from backend import customer_mode

ROOT = Path(__file__).resolve().parents[2]
PROGRAM = "backend/config/program/美麗の書道対談.json"
NAMES = {"raw": "raw.mp4", "lock": "lock.json", "package": "chapters.txt", "source": "body.mp4"}
SPEC_NAME = "episode.json"
PATCH_DIR = "直した"
CLIPS = (".mp4", ".mov", ".m4v")
MAP_NAME = "map.json"


class KaiError(RuntimeError):
    pass


def defaults_of(program: str | Path) -> dict:
    p = Path(program)
    p = p if p.is_absolute() else ROOT / p
    d = json.loads(p.read_text(encoding="utf-8")).get("episode_defaults")
    if not d:
        raise KaiError(f"番組の指定に episode_defaults（第1回の決め事）がありません: {p}")
    return d


def init(recording: str, episode: str, guest: str, lines: list[str], tag: str,
         program: str = PROGRAM) -> dict:
    """番組の型から回の指定を作る。場所はフォルダの中の決まった名前（相対）で書く。"""
    d = json.loads(json.dumps(defaults_of(program)))
    host = {k: v for k, v in d["host_pop"].items() if k != "note"}
    gp = {k: v for k, v in d["guest_pop"].items() if k != "note"}
    spec = {
        "recording": recording, "version": "v1", **NAMES, "program": program, "program_asset": None,
        "note": f"kai init で番組の型（{program} の episode_defaults ＝第1回の決め事）から作った。"
                "秒と置き場（名前のポップの at・avoid、黒い縁 frame、章の見出しの左右）は kai run が映像と字幕から決める",
        "title": {**d["title"], "episode": episode, "tag": tag, "guest": guest},
        "opening": d["opening"], "op_chapter": d["op_chapter"], "chapter_seconds": d["chapter_seconds"],
        "chapters_skip": d["chapters_skip"], "telops": [], "height": d["height"], "theme": d["theme"],
        "ending": {**d["ending"], "gift_title": "", "gift_lines": [], "publish_date": None, "image": None},
        "face": {k: v for k, v in (d.get("face") or {"light": "なし"}).items() if k != "note"},
        "name_pops": [host, {**gp, "name": guest, "lines": list(lines), "at": None}],
        # 概要欄で回ごとに人が書く所だけ（頭・チャプター・プレゼント・音楽は番組の型と仕上げから作る）
        "post": {"title": "", "summary": "", "intro": "", "word": "", "word_kind": "", "call": "",
                 "hashtags": [], "tags": [guest]},
    }
    return spec


def resolve(spec: dict, folder: Path) -> dict:
    """指定の中の相対の場所を、回のフォルダ（素材）とリポジトリ（番組の型）から引いた場所にする。"""
    out = dict(spec)
    for k in ("raw", "lock", "package", "source", "thumbnail", "inserts"):
        v = out.get(k)
        if isinstance(v, str) and v and not Path(v).is_absolute():
            out[k] = str(folder / v)
    for k in ("program",):
        v = out.get(k)
        if isinstance(v, str) and v and not Path(v).is_absolute():
            out[k] = str(ROOT / v)
    e = out.get("ending") or {}
    if isinstance(e.get("image"), str) and e["image"] and not Path(e["image"]).is_absolute():
        out["ending"] = {**e, "image": str(folder / e["image"])}
    if out.get("patches"):  # 人が直した部分（直した/ に置く）
        out["patches"] = [{**p, "file": str(folder / p["file"])}
                          if isinstance(p.get("file"), str) and not Path(p["file"]).is_absolute() else p
                          for p in out["patches"]]
    return out


def missing(folder: Path) -> list[str]:
    return [n for n in (NAMES["raw"], NAMES["lock"], NAMES["package"], SPEC_NAME) if not (folder / n).is_file()]


def voice_level(source: str, measure=None) -> tuple[float | None, str]:
    """本編の声の大きさ（LUFS）を書き出す前に測る。返り値は（値、ずれていれば理由）。

    曲は声の大きさにそろえるので、仕上げの大きさは録った声で決まる。声が小さい録音のまま書き出すと、
    最後の品質の表で「全体の音の大きさ」が落ち、1080p の書き出しが無駄になる（2026-12-18 通しの試しで
    -34.1 LUFS）。線は品質の表と同じ program_quality.json の loudness_lufs。"""
    from backend.program_package import music
    from backend.revenue import program_quality
    lo, hi = program_quality.load_config()["video"]["loudness_lufs"]
    try:
        v = (measure or music.lufs)(source)
    except (RuntimeError, OSError, ValueError):
        return None, ""
    if lo <= v <= hi:
        return v, ""
    way = "小さい" if v < lo else "大きい"
    return v, (f"本編の声が{way}（{v} LUFS・線 {lo}〜{hi} LUFS）。録音の音量を直した raw で焼き直すか、"
               "音の大きさをそろえてから通す")


STAMP_NAME = "body.stamp.json"


def _sha(obj) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _stamp(folder: Path, lock: dict) -> None:
    """焼いた本編が、どの固定から作られたか（字幕・区間・絵の枠の鍵）を残す。"""
    (folder / STAMP_NAME).write_text(json.dumps({"segments": _sha(lock.get("segments")), "ranges": _sha(lock.get("ranges")),
                                                 "picture": _sha(lock.get("picture")),
                                                 "face": (lock.get("face") or {}).get("key", "")}) + "\n", encoding="utf-8")


def _stale(folder: Path, lock: dict) -> str:
    """焼いた本編が今の固定と違えば、何が違うか（"ranges" か "segments"）。同じ・本編が無い・控えが無いなら空。

    固定を直した（kai fix・edit_lock amend）のに、焼いた本編が残っていると、古い字幕のまま書き出していた。"""
    st = folder / STAMP_NAME
    if not st.is_file() or not (folder / NAMES["source"]).is_file():
        return ""
    was = json.loads(st.read_text(encoding="utf-8"))
    # 絵の枠を直すと顔の位置も変わるので、区間と同じに地図から作り直す。控えに枠の鍵が無い前の本編は、枠の直しがあれば作り直す
    if was.get("ranges") != _sha(lock.get("ranges")) or was.get("picture", _sha(None)) != _sha(lock.get("picture")):
        return "ranges"
    # 顔まわりを直しても、区間と顔の場所は同じなので地図はそのまま
    face = was.get("face", "") != (lock.get("face") or {}).get("key", "")
    return "segments" if face or was.get("segments") != _sha(lock.get("segments")) else ""


def fix(folder: Path, fixes: list[dict], by: str, evidence: str) -> list[dict]:
    """字幕の直し（at・from・to）を固定に入れる。次の run が字幕を焼き直す（区間は変えないので地図はそのまま）。

    第2回は第10章の「手帳」（揮毫の聞き違い）を直すのに、辞書を足して書き出しをやり直した（12-17）。"""
    sys.path.insert(0, str(ROOT / "backend"))
    from subtitle_engine import edit_lock
    path = folder / NAMES["lock"]
    lock = json.loads(path.read_text(encoding="utf-8"))
    if (folder / NAMES["source"]).is_file() and not (folder / STAMP_NAME).is_file():
        _stamp(folder, lock)  # 控えの無い前の本編も、直した後に焼き直すように
    try:
        new = edit_lock.amend(lock, fixes, by=by, evidence=evidence)
    except edit_lock.LockError as e:
        raise KaiError(str(e)) from e
    path.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    return new["amendments"][-1]["fixes"]


JOB_NAME = "job.json"


def job(folder: Path, out: str) -> dict:
    """前半（raw を取ってつなぎ、文字起こし）の edit_job の job を、回の指定から作る。raw はフォルダの動画を全部
    （名前順・同じ名前の mkv と mp4 は mp4・中身の重なりは音で除く）。第2回は raw の名前を人が並べて書いた。"""
    spec_path = folder / SPEC_NAME
    if not spec_path.is_file():
        raise KaiError(f"{SPEC_NAME} がまだありません（先に kai init）")
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    rec = spec["recording"]
    name = re.sub(r"[^\w.-]", "_", rec)
    data = {"name": name, "label": f"{spec.get('title', {}).get('episode', '')} {rec}".strip(),
            "raw": {"folder": rec, "parts": "all"}, "material": "material.mp4",
            "versions": [{"key": "zero", "label": "ゼロからの版"}], "out": out}
    if spec.get("customer"):
        data["customer"] = True   # お客さまの素材（customer_mode）
    (folder / JOB_NAME).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return data


SUB_DIR = "字幕"
SUB = {"zero": "ゼロ.subtitles.json", "zero_sheet": "ゼロ_確認の控え.json", "reading": "通し読み.json",
       "answers": "聞き直し.json", "pre": "仕上げた.subtitles.json", "pre_sheet": "仕上げた_確認の控え.json",
       "pre_log": "仕上げの記録.json", "marks": "確認の印.json", "read": "読んだ.subtitles.json",
       "read_sheet": "読んだ_確認の控え.json", "read_log": "読み手の記録.json"}
READ_CACHE = "読み手"
EXAMPLES_ENV = "AVS_CAPTION_EXAMPLES"
# 直し方の手本（案 → 承認した字幕）。字幕の文が入るので、リポジトリの外に置く
EXAMPLES_DIR = Path("/mnt/project-files/outputs/caption_examples")


def sub_path(folder: Path, key: str) -> Path:
    return folder / SUB_DIR / SUB[key]


def _asr_name(raw: Path) -> str:
    sys.path.insert(0, str(ROOT / "backend"))
    from subtitle_engine.video_hash import content_digest
    return f"_align_rz_{content_digest(raw)[:8]}.json"


def examples_dir() -> Path:
    return Path(os.environ.get(EXAMPLES_ENV) or EXAMPLES_DIR)


def _about(spec: dict, plan: dict | None = None) -> str:
    """読み手に渡す、番組と出る人と言葉（台本があれば、その名前・肩書き・流れ）。名前の字はここが正。"""
    plan = plan or {}
    pops = "、".join("（".join([p["name"], "・".join(p.get("lines") or [])]).rstrip("（") + ("）" if p.get("lines") else "")
                    for p in spec.get("name_pops") or [] if p.get("name"))
    names = "・".join(plan.get("terms") or [])
    flow = " → ".join(plan.get("flow") or [])
    return "書家・北原美麗の対談番組「美麗の書道対談」。" + (f"出る人: {pops}。" if pops else "") + (
        f"出てくる言葉: {names}。" if names else "") + (f"話の流れ: {flow}。" if flow else "")


def read_through(folder: Path, *, reader=None) -> dict:
    """ゼロの字幕を、仕上げの読み手（音と3つの聞き取り・ほかの回の手本）で読み直して 字幕/読んだ… を作る。

    モデルが混んでいて読めなかったまとまりは案のまま残る（記録の pending）。もう一度回すと残りだけを読む。
    通し読み.json を書いた後は、字幕の番号がずれるので読み直さない。"""
    from subtitle_engine import aligner, caption_dictionary, final_reader, review_sheet, tidy
    raw = folder / NAMES["raw"]
    side = json.loads(sub_path(folder, "zero").read_text(encoding="utf-8"))
    asr = folder / SUB_DIR / _asr_name(raw)
    tokens = aligner.cached_tokens(str(asr)) if asr.is_file() else []
    spec_path = folder / SPEC_NAME
    spec = json.loads(spec_path.read_text(encoding="utf-8")) if spec_path.is_file() else {}
    try:
        new, log = (reader or final_reader.run)(side, raw, tokens, folder / SUB_DIR / READ_CACHE, about=_about(spec, script_of(folder)),
                                                examples=examples_dir(), skip=spec.get("recording", ""),
                                                dictionary=caption_dictionary.folder())
    except final_reader.NoClient as e:  # 鍵が無い所でも先へ進める。案のまま残し、読んでいないことを記録に出す
        n = len(side["segments"])
        new, log = side, {"edits": {}, "dropped": [], "pending": [[0, n - 1]], "models": [], "lines": n, "error": str(e)}
    from backend.program_package import kigou
    new, log["mended"] = kigou.mend(new)
    segs, log["scraps"] = tidy.scraps(new["segments"])
    new = dict(new, segments=segs)
    old = json.loads(sub_path(folder, "zero_sheet").read_text(encoding="utf-8"))
    segs, cut = side["segments"], side.get("ranges") or []
    unread = [[review_sheet.source_time(segs[a]["start"], cut), review_sheet.source_time(segs[b]["end"], cut)]
              for a, b in log.get("pending") or [] if b < len(segs)]
    sheet = review_sheet.export(new, old.get("run", ""), old.get("label", ""), old.get("video", ""), tokens or None,
                                ear=log.pop("ear", None), unread=unread)
    for key, data in (("read", new), ("read_sheet", sheet), ("read_log", log)):
        sub_path(folder, key).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return log


def pre(folder: Path, *, reader=None) -> dict:
    """人に見せる前の仕上げ（prereview）を、回のフォルダの決まった名前で通す。

    第2回は、edit_job の出力（ゼロの字幕・確認の控え・音声認識の控え）を探して、prereview に8つの引数を
    手で渡した（12-08）。ここでは job.json の out から 字幕/ に写し、Claude の通し読み（字幕/通し読み.json）と
    聞き直しの答え（字幕/聞き直し.json・あれば）を当てて、字幕/仕上げた.subtitles.json と確認の控え
    （字幕を焼かない確認用・画面が字幕を重ねる）を作る。通し読みがまだなら、写すところで止める。
    固定（lock.json）の後は作り直さない（後の直しは kai fix）。"""
    sys.path.insert(0, str(ROOT / "backend"))
    from subtitle_engine import aligner, prereview

    from backend import edit_standards
    if (folder / NAMES["lock"]).is_file():
        raise KaiError(f"{NAMES['lock']} はもうあります（後の直しは kai fix）")
    raw = folder / NAMES["raw"]
    if not raw.is_file():
        raise KaiError(f"{NAMES['raw']} がまだありません（先に job を回す）")
    d = folder / SUB_DIR
    d.mkdir(exist_ok=True)
    asr = d / _asr_name(raw)
    copied = []
    if not sub_path(folder, "zero").is_file():
        jp = folder / JOB_NAME
        if not jp.is_file():
            raise KaiError(f"{SUB_DIR}/{SUB['zero']} も {JOB_NAME} もありません（ゼロの字幕の置き場が分からない）")
        out = Path(json.loads(jp.read_text(encoding="utf-8"))["out"])
        src = {"zero": out / "assets" / "captions" / "zero.subtitles.json",
               "zero_sheet": out / "zero" / "review_captions.json"}
        gone = [str(p) for p in src.values() if not p.is_file()]
        if gone:
            raise KaiError("job の出力がありません（edit_job run が終わっていない？）: " + "・".join(gone))
        for k, p in src.items():
            shutil.copy2(p, sub_path(folder, k))
            copied.append(SUB[k])
        a = out / "assets" / "ai" / asr.name
        if a.is_file() and not asr.is_file():
            shutil.copy2(a, asr)
            copied.append(asr.name)
    if not sub_path(folder, "reading").is_file():
        return {"copied": copied, "need": "reading", "read": read_through(folder, reader=reader)}
    base = "read" if sub_path(folder, "read").is_file() else "zero"
    side = json.loads(sub_path(folder, base).read_text(encoding="utf-8"))
    sheet = json.loads(sub_path(folder, f"{base}_sheet").read_text(encoding="utf-8"))
    reading = json.loads(sub_path(folder, "reading").read_text(encoding="utf-8"))
    ans_path = sub_path(folder, "answers")
    answers = json.loads(ans_path.read_text(encoding="utf-8")) if ans_path.is_file() else {}
    tokens = aligner.to_output(aligner.cached_tokens(str(asr)), side.get("ranges") or []) if asr.is_file() else None
    plan = script_of(folder) or {}
    people = [(plan["guest"], plan.get("call") or "")] if plan.get("guest") else []
    sc, sh, log = prereview.build(side, sheet, reading, answers, tokens, people, plan.get("titles"),
                                  [w for w in (plan.get("word"), plan.get("motto")) if w])
    sh["overlay"] = True
    sub_path(folder, "pre").write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
    sub_path(folder, "pre_sheet").write_text(json.dumps(sh, ensure_ascii=False, separators=(",", ":")),
                                             encoding="utf-8")
    # 決まりの点検。残った決まりは、直すか、直さない理由を通し読みの standards_ok（{"S08": "理由"}）に書く
    excused = reading.get("standards_ok") or {}
    failed = [r["id"] for r in edit_standards.failed(edit_standards.check(sc, edit_standards.load()))
              if r["id"] not in excused]
    log["standards_failed"] = failed
    log["standards_ok"] = excused
    sub_path(folder, "pre_log").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"copied": copied, "need": "", "stats": log.get("stats") or {}, "standards_failed": failed,
            "flags": len(sh.get("flags") or []), "cuts": len(sh.get("cuts") or []), "asr": asr.is_file()}


PACK_VIDEO = "確認用360p.mp4"
PACK_DIR = "確認用_小分け"


def _cut360(raw: Path, ranges: list, out: Path) -> None:
    """素材を残す区間で切り、字幕を焼かずに 360p にする（確認の画面が字幕を重ねる）。"""
    sys.path.insert(0, str(ROOT / "backend"))
    import smart_cut_engine as sce
    from video_editor_engine import video_editor
    tmp = out.with_name(out.stem + ".cut.tmp.mp4")
    try:
        if not sce._cut_kept_ranges_exact(video_editor.ffmpeg, raw, [(float(a), float(b)) for a, b in ranges], tmp):
            raise KaiError("残す区間で切れませんでした（ffmpeg）")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(tmp), "-vf", "scale=-2:360",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-c:a", "aac", "-b:a", "96k",
                        "-movflags", "+faststart", str(out)], check=True)
    finally:
        tmp.unlink(missing_ok=True)


def pack(folder: Path, parent: str = "", *, cut=None, upload=None) -> dict:
    """字幕の確認の画面に渡す物（字幕を焼かない 360p の小分けと控え）を、仕上げた字幕から作る。

    第2回は確認用の書き出し・控えの時間合わせ・小分け・Drive に置く、を4つのコマンドで手で打った
    （caption-review 3b）。ここでは 字幕/ の仕上げた字幕と控えから作り、parent（Drive の 40_完成/<回> の id）が
    あれば置く。画面の印は 字幕/確認の印.json として戻す（kai lock が読む）。"""
    sys.path.insert(0, str(ROOT / "backend"))
    from subtitle_engine import review_pack as rp
    raw = folder / NAMES["raw"]
    for p in (raw, sub_path(folder, "pre"), sub_path(folder, "pre_sheet")):
        if not p.is_file():
            raise KaiError(f"{p.name} がありません（先に kai pre）")
    side = json.loads(sub_path(folder, "pre").read_text(encoding="utf-8"))
    ranges = side.get("ranges") or []
    if not ranges:
        raise KaiError("仕上げた字幕に残す区間（ranges）がありません")
    d = folder / SUB_DIR
    video = d / PACK_VIDEO
    kept = d / f"{video.stem}.区間.txt"   # 映像を作った時の、残す区間の鍵
    if not video.is_file() or not kept.is_file() or kept.read_text(encoding="utf-8").strip() != _sha(ranges):
        part = video.with_name(video.stem + ".part.mp4")   # 途中で止まった物を使い回さない
        (cut or _cut360)(raw, ranges, part)
        part.replace(video)
        kept.write_text(_sha(ranges) + "\n", encoding="utf-8")
    sheet = json.loads(sub_path(folder, "pre_sheet").read_text(encoding="utf-8"))
    spec_path = folder / SPEC_NAME
    label = sheet.get("label") or ""
    if spec_path.is_file():
        sp = json.loads(spec_path.read_text(encoding="utf-8"))
        label = f"{(sp.get('title') or {}).get('episode', '')} 字幕の確認".strip()
    sheet.update(video=PACK_VIDEO, duration=round(sum(float(b) - float(a) for a, b in ranges), 3),
                 label=label or "字幕の確認", overlay=True)
    sheet_path = d / "確認の画面の控え.json"
    sheet_path.write_text(json.dumps(sheet, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    made = rp.make(video, sheet_path, d / PACK_DIR)
    got = {"pack": str(made), "flags": len(sheet.get("flags") or []), "cuts": len(sheet.get("cuts") or []),
           "folder": ""}
    if parent:
        got["folder"] = (upload or rp.upload)(d / PACK_DIR, parent)
        (d / "確認の画面の置き場.txt").write_text(got["folder"] + "\n", encoding="utf-8")
    return got


def lock(folder: Path, sidecar: Path | None = None, marks: list[dict] | None = None, run_id: str = "r1",
         label: str = "") -> dict:
    """字幕の確認で選んだ印（直す字・切る所）を、仕上げた字幕に当てて、素材（raw.mp4）に結び付けた固定を作る。

    書き出し直し（AI の呼び直し）をしない。印の形は確認の画面の「朱入れの印」（prereview.apply_marks が読む形）。
    第2回は、この当てと固定づくりを手の Python と3行のコマンドでした（12-17）。lock.json は上書きしない。"""
    sys.path.insert(0, str(ROOT / "backend"))
    from subtitle_engine import edit_lock, prereview
    raw = folder / NAMES["raw"]
    if not raw.is_file():
        raise KaiError(f"{NAMES['raw']} がまだありません（固定は素材に結び付ける）")
    out = folder / NAMES["lock"]
    if out.exists():
        raise KaiError(f"{NAMES['lock']} はもうあります（上書きしない。後の直しは kai fix）")
    sidecar = sidecar or sub_path(folder, "pre")
    if not Path(sidecar).is_file():
        raise KaiError(f"仕上げた字幕がありません: {sidecar}（先に kai pre）")
    if marks is None:
        mp = sub_path(folder, "marks")
        marks = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else []
    side = json.loads(Path(sidecar).read_text(encoding="utf-8"))
    n = len(side.get("segments") or [])
    bad = [m for m in marks if not 0 <= int(m.get("cap", -1)) < n or int(m.get("cutTo", m.get("cap", 0))) >= n]
    if bad:
        raise KaiError(f"字幕の番号が字幕の数（{n} 枚）に合わない印が {len(bad)} つ（別の字幕の印では？）")
    new, log = prereview.apply_marks(side, marks)
    try:
        made = edit_lock.make(new, raw, run=run_id, label=label or f"{run_id} 確認の印 {len(marks)} つ")
    except edit_lock.LockError as e:
        raise KaiError(str(e)) from e
    out.write_text(json.dumps(made, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "lock.log.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    return log


def choose(spec: dict, program: dict, today: date) -> list[str]:
    """公開日とタイトルが空なら、AI が1つ入れておく（2026-12-23 北原さん「私の判断回数をもっともっと少なく」）。

    人が書いた物は変えない。入れた物は spec の auto に残し、投稿の表に「AI が入れた物」として出す。"""
    from backend.program_package import description
    auto = spec.setdefault("auto", {})
    rule = program.get("release")
    ending = spec.setdefault("ending", {})
    said = []
    if rule and not ending.get("publish_date"):
        first = today + timedelta(days=rule["lead_days"])
        ending["publish_date"] = (first + timedelta(days=(rule["weekday"] - first.weekday()) % 7)).isoformat()
        auto["公開日"] = ending["publish_date"]
        said.append(f"公開日 {ending['publish_date']} {rule['time']}")
    post = spec.setdefault("post", {})
    if not str(post.get("title") or "").strip():
        title = description.default_title(spec, program.get("description") or {})
        if title:
            post["title"] = auto["タイトル"] = title
            said.append(f"タイトル {title}")
    if not auto:
        del spec["auto"]
    return said


def planned_at(folder: Path) -> datetime:
    """回の指定の公開日と、番組の公開の時刻（日本時間）。"""
    spec = json.loads((folder / SPEC_NAME).read_text(encoding="utf-8"))
    program = json.loads(Path(resolve(spec, folder)["program"]).read_text(encoding="utf-8"))
    day, rule = (spec.get("ending") or {}).get("publish_date"), program.get("release")
    if not day or not rule:
        raise KaiError("公開日（ending.publish_date）が決まっていません（--main-at で渡すか、先に run）")
    return datetime.fromisoformat(f"{day}T{rule['time']}")


RULES_NAME = "点検.json"
PICTURE_NAME = "body.picture.json"   # 映像の点検の控え（全編を読むので数分かかる。本編を焼き直すまで使い回す）


def _kigou(spec: dict) -> list[str]:
    from backend.program_package import finish as fin
    c = fin.kigou_check({**spec, "rules_ok": []})  # 理由のある物も 点検.json に残す
    return [] if c["ok"] else c["detail"] if isinstance(c["detail"], list) else [c["detail"]]


def _unsaid(lock: dict, plan: dict) -> list[str]:
    """台本にあるのに字幕に出てこない言葉。言わなかったなら rules_ok にそう書く。"""
    from backend.program_package import script
    return [f"「{m['term']}」が字幕に出てこない（言わなかったか、聞き違い）"
            + (f"。似た並び {'・'.join(m['near'])}" if m["near"] else "") for m in script.check(lock, plan)["missing"]]


# 撮った時に決まり、編集では直せない映り。1つずつ理由を書かせず、次の撮影の注意として残す（第2回は 13 件で止まった）
SHOT = ("頭の上が詰まっている", "頭の上が空きすぎている", "顔が小さすぎる", "顔に寄りすぎている", "顔のピントが甘い",
        "顔の片側だけ暗い", "相手と逆の外側を向いている", "肌の色や明るさがほかの場面と違う")
SHOT_WHY = "撮影で決まる（編集では直せない）。次の撮影の注意に回す"


UNSEEN = "見ていない"
# 止めずに知らせる点検。書き出しの後に変えられる物（サムネ）と、線を引くにはまだ回が少ない物
NOTED = {"サムネと題名": "次の回の言葉選びの参考に残す", "サムネの言葉": "サムネは後から変えられる。投稿の表にも出る",
         "サムネの中身": "サムネは後から変えられる。投稿の表にも出る", "顔の跳び": "その前後を見て、気になれば継ぎ目をずらす",
         "書き方のそろい": "気になれば kai fix でそろえる", "カットまたぎ": "その前後を見て、気になれば字幕を直す"}


def _voices(spec: dict, lock: dict) -> list[str]:
    """2人の声の大きさの差と、途中で声の質が変わる所。声を分けられないとき（道具が無い・1人だけ）は、見ていないと残す。"""
    from backend.program_package import voices
    try:
        voices.setup()
        who, ranges = voices.of(spec["raw"]), lock.get("ranges") or []
        gap = voices.uneven(who, ranges)
        tone = voices.tone_changes(who, voices.sound(spec["raw"]), ranges)
    except (RuntimeError, OSError, KeyError, subprocess.SubprocessError) as e:
        return [f"{UNSEEN}（{e}）"]
    if tone:   # 続きの区切りは1つにまとめる
        t0, t1, worst = tone[0][0], tone[-1][0] + voices.TONE_PART, max(d for _, d in tone)
        tone_text = [f"素材の {int(t0 // 60)}〜{int(t1 // 60)} 分の間に、声の質がほかと違う所がある（{worst:.0f} dB・{len(tone)} か所）"]
    return ([f"2人の声の大きさが {gap:.0f} dB 違う（{voices.APART:.0f} dB までが目安）"] if gap > voices.APART else []) + (tone_text if tone else [])


def _rules(folder: Path, spec: dict, lock: dict) -> tuple[list[dict], list[str]]:
    """飾りを付ける前の本編を点検（qc_rules）にかける。返り値は（全部の警告、片付いていない警告の文）。

    警告は、直すか、直さない理由を回の指定の rules_ok に書くまで先へ進めない。rules_ok は
    ``[{"check": 点検の名前, "has": 警告の文の一部, "why": 理由}]``。点検の名前だけの免除は、後から出た別の警告まで
    黙って通すので認めない。結果は out/点検.json に残す。"""
    from backend import edit_standards
    from backend.program_package import compare, description, qc_rules
    excused = spec.get("rules_ok") or []
    bad = [e for e in excused if not all(str(e.get(k) or "").strip() for k in ("check", "has", "why"))]
    if bad:
        raise KaiError(f"rules_ok に check・has・why のどれかが無い: {bad}")
    source = Path(spec["source"])
    m = qc_rules.Material(lock=lock, audio=compare.pcm(source), clip=source, spec=spec,
                          post=description.for_folder(folder, None)["text"])
    kept = folder / PICTURE_NAME
    size = source.stat().st_size
    was = json.loads(kept.read_text(encoding="utf-8")) if kept.is_file() else {}
    if was.get("bytes") != size:
        was = {"bytes": size}
    # 固定と台本だけで分かる物も、書き出す前に見る（第2回 v1 は揮毫のカットと聞き違いのまま書き出した）
    plan = script_of(folder)
    more = {"2人の声": lambda _: _voices(spec, lock), "揮毫": lambda _: _kigou(spec),
            "カットまたぎ": lambda _: edit_standards.check_no_cross_cut(lock), "台本の言葉": lambda _: _unsaid(lock, plan) if plan else []}
    found = []
    for name, check in {**qc_rules.CHECKS, **more}.items():
        if qc_rules.NEEDS.get(name) == "clip":
            if name not in was:
                was[name] = check(m)
                kept.write_text(json.dumps(was, ensure_ascii=False) + "\n", encoding="utf-8")
            texts = was[name]
        else:
            texts = check(m)
        for t in texts:
            why = next((e["why"] for e in excused if e["check"] == name and e["has"] in t), "")
            if not why and name == "顔の映り" and any(x in t for x in SHOT):
                why = SHOT_WHY
            if not why and name == "2人の声" and t.startswith(UNSEEN):
                why = "声を2人に分けられなかった。気になれば耳で確かめる"
            if not why and name == "字幕の抜け" and t.startswith(UNSEEN):
                why = "字幕の無い声の点検が代わりに見る"
            if not why and name in NOTED:
                why = f"止めない。{NOTED[name]}"
            found.append({"check": name, "text": t, "why": why})
    out = folder / "out" / RULES_NAME
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(found, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return found, [f"{f['check']}: {f['text']}（直すか、rules_ok に直さない理由を書く）" for f in found if not f["why"]]


LOCK_FILE = ".書き出し中"


def left_behind(folder: Path, proc: Path = Path("/proc")) -> list[int]:
    """回のフォルダの物を扱っている ffmpeg の番号（前の書き出しを強く止めたときに裏へ残った物）。Linux だけ。"""
    out, here = [], str(folder.resolve()).encode()
    for d in proc.glob("[0-9]*"):
        try:
            args = (d / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if Path(args[0].decode("utf-8", "replace")).name == "ffmpeg" and any(a.startswith(here + b"/") for a in args[1:]):
            out.append(int(d.name))
    return sorted(out)


@contextmanager
def alone(folder: Path):
    """同じ回の書き出しを1つだけにする。

    2026-12-23、止めた書き出しの ffmpeg が裏に残り、やり直しと同じファイルに2つが書いて壊れた。
    先に動いている物があれば始めない。途中で止められたら（SIGTERM）、動いている ffmpeg も止めてから終わる。"""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / LOCK_FILE, "a", encoding="utf-8") as f:
        try:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:  # Windows（予備の PC）。確かめずに進む
            pass
        except OSError as e:
            raise KaiError(f"この回は別の所で書き出し中です（{folder}）。終わるのを待つか、そちらを止めてから") from e
        left = left_behind(folder)
        if left:
            raise KaiError(f"前の書き出しの ffmpeg が裏に残っています（番号 {'・'.join(map(str, left))}）。止めてからもう一度")

        def stop(*_):
            raise SystemExit("止めました（途中までの小分けは残っていて、次は続きから）")

        try:
            before = signal.signal(signal.SIGTERM, stop)
        except ValueError:  # 主の流れでない所から呼ばれた
            before = None
        try:
            yield
        finally:
            if before is not None:
                signal.signal(signal.SIGTERM, before)


def run(folder: Path, version: str, music_dir: str | None, *, burn=None, scan=None, finish=None,
        level=None, grab=None) -> dict:
    """回を通す。返り値は仕上げの控え（finish の note）に、place の変更を足したもの。"""
    from backend.program_package import finish as fin
    from backend.program_package import vision

    gone = missing(folder)
    if gone:
        raise KaiError("回のフォルダに無い物: " + "・".join(gone))
    spec_path = folder / SPEC_NAME
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    chosen = choose(spec, json.loads(Path(resolve(spec, folder)["program"]).read_text(encoding="utf-8")), date.today())
    if chosen:
        spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    r = resolve(spec, folder)
    lock = json.loads(Path(r["lock"]).read_text(encoding="utf-8"))
    steps = [f"AI が入れた: {x}" for x in chosen]
    map_path = folder / MAP_NAME
    face_notes: list[str] = []
    if spec.get("face"):   # 冒頭で1人で話す場面の、光と影・肌と、人が掛けた補正（字幕を焼く前の絵に入れる）
        from backend.program_package import face
        sys.path.insert(0, str(ROOT / "backend"))
        try:
            put, face_notes = face.prepare(folder, spec, lock, Path(r["raw"]))
        except face.FaceError as e:
            raise KaiError(str(e)) from e
        if put:
            lock = {**lock, "face": put}
    stale = _stale(folder, lock)
    if stale:
        for f in (Path(r["source"]), *([map_path] if stale == "ranges" else [])):
            if f.is_file():
                f.unlink()
        (folder / PICTURE_NAME).unlink(missing_ok=True)
        steps.append("固定（lock.json）が変わったので" + ("字幕を焼いた本編と地図を作り直す" if stale == "ranges"
                                                      else "字幕か顔まわりを焼き直す（区間は同じなので地図はそのまま）"))
    if not Path(r["source"]).is_file():
        (burn or _burn)(lock, r["raw"], r["source"])
        _stamp(folder, lock)
        steps.append("字幕を焼いた本編を作った")
    if not map_path.is_file():
        m = (scan or vision.scan)(Path(r["source"]), progress=True)
        map_path.write_text(json.dumps(m, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        steps.append("映像の地図を作った")
    m = vision.load(map_path)
    placed = vision.place(r, m, vision._body(r), lock.get("segments") or [])
    keep = ("name_pops", "chapters_right", "frame", "frame_note")
    changed = {k: placed["spec"][k] for k in keep if k in placed["spec"] and placed["spec"].get(k) != spec.get(k)}
    if changed:
        spec.update(changed)
        spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    notices = [*face_notes]
    if not spec.get("shikishi"):
        pick = _shikishi(m, lock, r["raw"], r["lock"], grab)
        if pick and pick.get("problems") and spec.get("thumbnail"):
            notices.append("色紙: 切り出しの端が直らない（" + "・".join(pick["problems"]) + "）。サムネの指定の色紙を使う")
        elif pick and pick.get("problems"):
            placed["unplaced"].append("色紙: 切り出しの端が直らない（" + "・".join(pick["problems"]) +
                                      "）。shikishi に別の at（本編の秒）と crop（raw の画素）を書く")
        elif pick:
            spec["shikishi"] = pick
            spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            placed["changes"].append(f"色紙のコマと切り出し: {pick['at']} 秒 {pick['crop']}（{pick['note']}）")
        elif spec.get("thumbnail"):
            notices.append("色紙: 書いた色紙が映るコマが見つからない（サムネの指定の色紙を使う）")
        else:
            placed["unplaced"].append("色紙: 書いた色紙が映るコマが見つからない（OP の最後と ED の色紙。"
                                      "shikishi に at（本編の秒）と crop（raw の画素）を書く）")
    if not (spec.get("opening") or {}).get("cuts"):
        from backend.program_package import highlights
        h = highlights.propose(lock)
        if h["cuts"]:
            spec["opening"] = {**(spec.get("opening") or {}), "cuts": h["cuts"], "cuts_note": h["note"]}
            spec["opening_candidates"] = h["slots"]
            spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            placed["changes"].append(f"OP の名場面 {len(h['cuts'])} つ: " + " / ".join(
                f"{k} {c[0]['cut'][0]}〜{c[0]['cut'][1]} 秒" for k, c in h["slots"].items() if c))
        else:
            placed["unplaced"].append("OP の名場面: 字幕から候補が出ない（人が決める）")
        if h["missing"] and h["cuts"]:
            notices.append("OP の名場面: 候補が無い枠 " + "・".join(h["missing"]))
    if not spec.get("telops") and not spec.get("telops_none"):
        from backend.program_package import telops
        reading = sub_path(folder, "reading")
        drafts = json.loads(reading.read_text(encoding="utf-8")).get("telops") if reading.is_file() else None
        got, unused = telops.ready(lock, drafts)
        notices += [f"テロップの下書きを使っていない: {u}" for u in unused]
        if got:
            spec["telops"] = got
            spec["auto"] = {**(spec.get("auto") or {}), "テロップ": "・".join(t["head"] for t in got)}
            spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            placed["changes"].append("テロップ: " + " / ".join(f"{t['at']:.0f} 秒 {t['head']}" for t in got))
            rest = [c["head"] for c in telops.propose(lock, spec.get("words"), known=[
                *[p["name"] for p in spec.get("name_pops") or [] if p.get("name")], *[t["head"] for t in got]])]
            if rest:
                notices.append(f"テロップの説明が無い言葉: {'・'.join(rest)}（足すなら {SUB['reading']} の telops か telops --take）")
    if not spec.get("telops") and not spec.get("telops_none") and "telop_candidates" not in spec:
        from backend.program_package import telops
        known = [p.get("name", "") for p in spec.get("name_pops") or []]
        spec["telop_candidates"] = telops.propose(lock, spec.get("words"), known=[k for k in known if k])
        spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    undecided = []
    if not spec.get("telops") and not spec.get("telops_none"):
        heads = "・".join(c["head"] for c in spec.get("telop_candidates") or []) or "無し"
        undecided.append(f"テロップの候補（{heads}）: 説明を確かめて telops に移すか、telops_none に要らない理由を書く")
    found = patches_in(folder)
    if found and not spec.get("patches"):
        spec["patches"] = found
        spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        placed["changes"].append(f"直した部分 {len(found)} 本を重ねる（{PATCH_DIR}/）")
    hard = [u for u in placed["unplaced"] if "元のまま" not in u]
    hard += undecided  # 決めないと仕上げの後の門で必ず止まる。20 分の書き出しの前に止める
    _, loud = voice_level(r["source"], level)
    if loud:
        hard.append(loud)
    rs = resolve(spec, folder)
    if not (spec.get("ending") or {}).get("image") and (spec.get("shikishi") or spec.get("thumbnail")):
        made = ending_screen(rs, folder / "out")
        hard += made["problems"]
        if made.get("image"):
            rs["ending"] = {**rs["ending"], "image": made["image"]}
            placed["changes"].append(made["note"])
    found, left = _rules(folder, rs, lock)
    hard += left
    shot = sorted({x for f in found if f["why"] == SHOT_WHY for x in SHOT if x in f["text"]})
    if shot:
        notices.append(f"次の撮影の注意: {'・'.join(shot)}（秒は out/{RULES_NAME}）")
    seen = [f for f in found if f["check"] in NOTED and f["why"].startswith("止めない")]
    notices += [f"見ておく所（{f['check']}）: {f['text']}" for f in seen]
    if hard:
        raise KaiError("書き出す前に人が決めること: " + " / ".join(hard))
    note = (finish or fin.finish)(rs, folder / "out", version, music_dir=music_dir,
                                  map_path=str(map_path), review=True)
    from backend.program_package import peek as pk
    if note.get("file"):
        pk.snapshot(folder, rs, lock, Path(rs["package"]).read_text(encoding="utf-8"), note["file"])
    note["post"] = _post(folder, note)
    note["rules"] = found
    note["kai"] = {"steps": steps, "placed": placed["changes"],
                   "notices": notices + [u for u in placed["unplaced"] if u not in hard]}
    return note


ED_IMAGE = "ED_終了画面.png"
ED_GUIDE = "ED_置き方の見本.png"
ED_BOARD = "ED_色紙.png"
ED_PHOTO = "登録の丸.png"   # 登録の丸に入れる写真（人物写真はリポジトリに入れない・回のフォルダに置けば使う）
GIFT_HOW = ["ご応募は この動画の", "コメント欄までどうぞ"]   # 第1回のプレゼントの応募の書き方


def ending_spec(spec: dict) -> tuple[dict, list[str]]:
    """ED（YouTube の終了画面の下絵）の指定を、回の指定から作る。返り値は（endscreen の指定, 人が決めること）。

    第1回は endscreen の指定を手で書いて下絵を作り、ending.image に置いた（2026-11-28）。kai はそれを書かず、
    ED は10月のひな形（end_card）に落ちて、プレゼントの無い回は見出しも行も空だった。
    プレゼントがある回（ending.gift_title）は第1回と同じ形、無い回は「今回の言葉」（第2回 2026-12-16 北原さん
    「今回の言葉のまま」）: ゲストの名前と、概要欄に書く言葉（post.word・word_kind）から2行を作る。"""
    from backend.program_package import episode as ep
    e = spec.get("ending") or {}
    post = spec.get("post") or {}
    guest = (spec.get("title") or {}).get("guest", "")
    need = []
    if e.get("gift_title"):
        # 締切は下絵の別の欄に出る（gift_lines の「締切 {deadline}」は10月のひな形の分）
        if not e.get("gift_lines"):
            need.append("ED: プレゼントの説明 ending.gift_lines（2〜3 行）を書く")
        gift = {"title": e["gift_title"], "lines": [x for x in e.get("gift_lines") or [] if "{deadline}" not in x], "how": e.get("gift_how") or GIFT_HOW}
        if not e.get("publish_date"):
            need.append("ED: プレゼントの締切を出すため ending.publish_date（公開日）を書く")
        else:
            gift["deadline"] = "締切 " + ep.deadline_text(e).removesuffix("まで")
    elif post.get("word"):
        gift = {"title": "今回の言葉", "board_text": post["word"][:1],
                "lines": [f"{guest}先生の", f"{post.get('word_kind') or '大切にしている言葉'}「{post['word']}」"],
                "how": list(e.get("word_how") or [])}
    else:
        gift = {}
        need.append("ED: 今回の言葉（post.word と word_kind）か、プレゼント（ending.gift_title と gift_lines）を書く")
    return {"gift": gift}, need


def ending_screen(spec: dict, out: Path, *, board=None) -> dict:
    """ED の下絵と置き方の見本を out/ に作る（spec は resolve 済み）。下絵の文字が YouTube の要素にかかれば止める。"""
    from backend.program_package import endscreen as es
    from backend.program_package import episode as ep
    es_spec, need = ending_spec(spec)
    if need:
        return {"problems": need}
    try:
        img, theme = (board or ep.board_of)(spec)
    except ValueError:
        return {"problems": []}  # 色紙が決まっていない（run の色紙の知らせが先に出る）
    out.mkdir(parents=True, exist_ok=True)
    img.save(out / ED_BOARD)
    es_spec["gift"]["board"] = str(out / ED_BOARD)
    es_spec["theme"] = theme
    photo = Path(spec["raw"]).parent / ED_PHOTO
    if photo.is_file():
        es_spec["subscribe"] = {"photo": str(photo)}
    im, boxes = es.render(es_spec)
    im.save(out / ED_IMAGE)
    es.guide(im).save(out / ED_GUIDE)
    problems = ["ED の文字: " + p for p in es.check(boxes)]
    g = es_spec["gift"]
    return {"image": str(out / ED_IMAGE), "problems": problems,
            "note": f"ED の終了画面を作った（{g['title']}・{' '.join(g['lines'])}）。置き方は out/{ED_GUIDE}"}


def _post(folder: Path, note: dict) -> dict:
    """貼り付け用（タイトル・説明・タグ）を out/ に作る。直す所があれば一覧（確認用は止めない・投稿の前に直す）。"""
    from backend.program_package import compare, description
    final = folder / "out" / note["file"] if note.get("file") else None
    duration = compare.probe(final)["duration"] if final and final.is_file() else None
    r = description.for_folder(folder, duration)
    out = folder / "out" / "本編_貼り付け用.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(r["text"], encoding="utf-8")
    return {"file": out.name, "problems": r["problems"]}


PUBLISH_DIR = "公開用"
SHORTS_DIR = Path("solo") / "render" / "投稿用"
THUMB_NAMES = ("サムネ.png", "サムネ.jpg")
SHORTS_DAYS = 14  # ショートを出し切るまでの既定の日数（第2回: 12/27 → 1/10）


def _place(src: Path, dst: Path) -> None:
    """大きな mp4 は同じ所に二つ作らない（同じドライブならリンク、だめなら写す）。"""
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _thumb_notes(spec: dict, lock: dict, post: str, thumb: Path) -> list[str]:
    """決めたサムネの、言葉（本編・題名と照らす）と2人の表情。字は run の後に書くこともあるので、ここでも見る。"""
    from backend.program_package import qc_rules, vision
    m = qc_rules.Material(lock=lock, spec=spec, post=post)
    out = [x for name in ("サムネの言葉", "サムネの中身", "サムネと題名") for x in qc_rules.CHECKS[name](m)]
    try:
        return out + vision.thumb_faces(thumb)
    except (vision.VisionError, ImportError, OSError) as e:
        return [*out, f"サムネの表情は{UNSEEN}（{e}）"]


def package(folder: Path, version: str, main_at: datetime, deadline: date | None = None) -> dict:
    """門を通った版から、投稿の一式（公開用/）と投稿の表を作る。何も上げない。

    第2回は本編・貼り付け用・ショート・サムネを手で 公開用 に写し、youtube_publish plan を手で打った
    （pc_commands の最後の 8 行）。ここでは run の控えと回のフォルダから同じ物を作る。"""
    from backend import youtube_publish as yp
    spec = json.loads((folder / SPEC_NAME).read_text(encoding="utf-8"))
    rec = spec["recording"]
    note_path = folder / "out" / f"{rec}_{version}_仕上げの控え.json"
    if not note_path.is_file():
        raise KaiError(f"{version} の仕上げの控えがありません（先に run）: {note_path.name}")
    note = json.loads(note_path.read_text(encoding="utf-8"))
    if not note.get("review"):
        raise KaiError("門を通っていない版は投稿の表にしない: " + "・".join(note.get("review_withheld") or ["確認用なし"]))
    final = folder / "out" / note["file"]
    paste = folder / "out" / "本編_貼り付け用.txt"
    for f in (final, paste):
        if not f.is_file():
            raise KaiError(f"run で作った物がありません: {f.name}")
    dst = folder / PUBLISH_DIR
    dst.mkdir(exist_ok=True)
    main_name = f"{rec}_{version}_投稿用.mp4"
    _place(final, dst / main_name)
    for old in dst.glob(f"{glob.escape(rec)}_*_投稿用.mp4"):   # 前の版の本編が残ると、上げる物を取り違える（元は out/ にある）
        if old.name != main_name:
            old.unlink()
    for old in dst.glob("本編_貼り付け用_*.txt"):
        old.unlink()
    shutil.copy2(paste, dst / f"本編_貼り付け用_{rec}.txt")
    steps = [f"本編 {main_name}", f"貼り付け用 本編_貼り付け用_{rec}.txt"]
    shorts = folder / SHORTS_DIR
    if shorts.is_dir():
        from backend.program_package import shorts_kit
        got = [f for f in sorted(shorts.iterdir()) if f.is_file()]
        for f in got:
            (_place if f.suffix == ".mp4" else shutil.copy2)(f, dst / f.name)
        shorts_kit.set_aside(dst, {f.name for f in got})   # 順番を変える前の番号の写しを残さない
        steps.append(f"ショートの一式 {len(got)} 個（{SHORTS_DIR.as_posix()}）")
    thumb = next((n for n in THUMB_NAMES if (folder / n).is_file()), None)
    if thumb:
        shutil.copy2(folder / thumb, dst / thumb)
        steps.append(f"サムネ {thumb}")
    guide = folder / "out" / ED_GUIDE
    if guide.is_file():  # Studio で終了画面の要素を置くとき（投稿の手順の「終了画面」）に見る
        shutil.copy2(guide, dst / ED_GUIDE)
        steps.append(f"終了画面の置き方の見本 {ED_GUIDE}")
    if main_at.tzinfo is None:
        main_at = main_at.replace(tzinfo=yp.JST)
    deadline = deadline or (main_at.astimezone(yp.JST) + timedelta(days=SHORTS_DAYS)).date()
    try:
        items = yp.build_plan(dst, main_at=main_at, deadline=deadline, main=main_name, thumb=thumb)
    except yp.PublishError as e:
        raise KaiError(str(e)) from e
    problems = yp.validate(items, dst, log=yp.load_log(dst))
    from backend.program_package import compare, description
    look = _thumb_notes(spec, json.loads(Path(resolve(spec, folder)["lock"]).read_text(encoding="utf-8")),
                        paste.read_text(encoding="utf-8"), folder / thumb) if thumb else []   # 止めない（好みで選んだこともある）
    if not thumb:
        problems.append(f"本編のサムネがありません（回のフォルダに {THUMB_NAMES[0]} を置く）")
    program = json.loads(Path(resolve(spec, folder)["program"]).read_text(encoding="utf-8"))
    rows = compare.release(items[0].title, main_at.astimezone(yp.JST), folder / thumb if thumb else None, spec, program)
    problems += [f"{x['label']}: {x['value']}（決まり {x['ref']}）" for x in compare.failed(rows) if x["id"] != "thumb"]
    now = {"公開日": (spec.get("ending") or {}).get("publish_date"), "タイトル": (spec.get("post") or {}).get("title"),
           "テロップ": "・".join(t["head"] for t in spec.get("telops") or [])}
    auto = {k: v for k, v in (spec.get("auto") or {}).items() if now.get(k, v) == v}  # 人が書き直した物は出さない
    if thumb and "サムネ" in auto:
        picked = folder / THUMB_DIR / auto["サムネ"]
        if not picked.is_file() or picked.read_bytes() != (folder / thumb).read_bytes():
            del auto["サムネ"]
    if not shorts.is_dir():
        problems.append(f"ショートがまだありません（{SHORTS_DIR.as_posix()}。本編だけ先に予約もできる）")
    problems += description.for_folder(folder, compare.probe(final)["duration"])["problems"]
    table = yp.render_plan(items, yp.load_log(dst))
    text = (f"# 投稿の表（下書き・{version}）\n\n{table}\n\nショートは {deadline} までに出し切る。\n"
            + ("\n## AI が入れた物（変えたければ言ってください）\n" + "".join(f"- {k}: {v}\n" for k, v in auto.items()) if auto else "")
            + ("\n## 見ておく所（そのままでも上げられる）\n" + "".join(f"- {x}\n" for x in look) if look else "")
            + ("\n## 上げる前に直す所\n" + "".join(f"- {x}\n" for x in problems) if problems else "\n直す所はありません。\n")
            + f"\n北原さんの OK の後に `python -m backend.youtube_publish run 公開用 --main-at {main_at.astimezone(yp.JST):%Y-%m-%dT%H:%M} "
              f"--deadline {deadline} --main {main_name}{f' --thumb {thumb}' if thumb else ''} --yes`。\n")
    (dst / "投稿の表.md").write_text(text, encoding="utf-8")
    return {"folder": str(dst), "items": len(items), "steps": steps, "problems": problems, "look": look, "table": table,
            "deadline": deadline.isoformat()}


def telops(folder: Path, take: list[str], none: str = "") -> list[dict]:
    """テロップを決める: 候補の頭を「頭=説明」で選ぶ（説明は人が確かめた言葉）。要らなければ none に理由。

    第1回は 6 つ、第2回 v1〜v3 は 0 だった。決めるには指定の json を手で直す必要があった。"""
    path = folder / SPEC_NAME
    spec = json.loads(path.read_text(encoding="utf-8"))
    if none:
        if take:
            raise KaiError("選ぶ（--take）と要らない（--none）は一緒に使わない")
        spec["telops"], spec["telops_none"] = [], none
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return []
    cands = {c["head"]: c for c in spec.get("telop_candidates") or []}
    chosen = []
    for t in take:
        head, _, body = t.partition("=")
        head, body = head.strip(), body.strip()
        if head not in cands:
            raise KaiError(f"候補に無い言葉: {head}（候補: {'・'.join(cands) or '無し'}）")
        if not body:
            raise KaiError(f"{head} の説明がありません（--take \"{head}=説明\"。説明は人が確かめた言葉）")
        chosen.append({"at": cands[head]["at"], "head": head, "body": body.replace("\\n", "\n")})
    if not chosen:
        raise KaiError("選ぶテロップがありません（--take \"頭=説明\" か --none \"理由\"）")
    spec["telops"] = sorted(chosen, key=lambda c: c["at"])
    spec.pop("telops_none", None)
    path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return spec["telops"]


def table_of(folder: Path, version: str) -> str:
    """この版の投稿の表の文。まだ無い・別の版の表なら空。"""
    path = folder / PUBLISH_DIR / "投稿の表.md"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    return text if f"（下書き・{version}）" in text.split("\n", 1)[0] else ""


def next_step(folder: Path, version: str = "v1") -> dict:
    """回のフォルダを見て、次に打つ1行と、その理由を返す（何も動かさない）。

    1人で回すとき、どこまで済んだか・次は何かを人が覚えていなくてよいようにする。
    返り値 {"step", "why", "command"}。command が空なら、人が選ぶか置く番（why に何をするか）。"""
    f = str(folder)
    kai = "python -m backend.program_package.kai"
    spec_path = folder / SPEC_NAME
    if not spec_path.is_file():
        plan = "台本から名前と肩書きを写します" if script_of(folder) else "台本.txt を置くと名前と肩書きを写します"
        return {"step": "init", "why": f"回の指定がまだ無い（{plan}）",
                "command": f'{kai} init {f} --recording <収録ID> --episode 第N回 --tag <見出し>'}
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if not (folder / NAMES["raw"]).is_file():
        if not (folder / JOB_NAME).is_file():
            return {"step": "job", "why": "つないだ素材 raw.mp4 が無い。raw を取ってつなぐ job を回の指定から作る",
                    "command": f"{kai} job {f} --out <確認用の置き場>"}
        name = json.loads((folder / JOB_NAME).read_text(encoding="utf-8"))["name"]
        return {"step": "raw", "why": "raw を取ってつなぎ、文字起こしまで（無料枠の段）。できた素材を raw.mp4 として置く",
                "command": f"python -m backend.edit_job run {folder / JOB_NAME} && "
                           f"cp pipeline_work/jobs/{name}/material/material.mp4 {folder / NAMES['raw']}"}
    if not (folder / NAMES["lock"]).is_file():
        if not sub_path(folder, "zero").is_file():
            return {"step": "take", "why": f"ゼロの字幕を job の出力から {SUB_DIR}/ に写す（通し読みの前）",
                    "command": f"{kai} pre {f}"}
        if not sub_path(folder, "reading").is_file():
            return {"step": "reading",
                    "why": f"Claude が台本と字幕を通しで読み、直す・そのまま・聞き直す・意訳案・カットの候補を "
                           f"{SUB_DIR}/{SUB['reading']} に書く（caption-review 手順1〜2）",
                    "command": ""}
        if not sub_path(folder, "pre").is_file():
            return {"step": "pre", "why": f"通し読み（と聞き直しの答え {SUB['answers']}・あれば）と決まりを当てて、"
                                          "人に見せる字幕を作る",
                    "command": f"{kai} pre {f}"}
        pre_log = sub_path(folder, "pre_log")
        left = (json.loads(pre_log.read_text(encoding="utf-8")).get("standards_failed") or []) if pre_log.is_file() else []
        if left:
            return {"step": "pre_fix",
                    "why": f"決まりの点検で残った: {'・'.join(left)}。通し読みで直すか、直さない理由を "
                           f"{SUB['reading']} の standards_ok に書いて、もう一度",
                    "command": f"{kai} pre {f}"}
        if not sub_path(folder, "marks").is_file() and not (folder / SUB_DIR / PACK_DIR / "review_pack.json").is_file():
            return {"step": "pack", "why": "字幕の確認の画面に渡す物（字幕を焼かない 360p の小分けと控え）を作って Drive に置く",
                    "command": f"{kai} pack {f} --parent <Drive の 40_完成/回 の id>"}
        if not sub_path(folder, "marks").is_file():
            return {"step": "review",
                    "why": "確認の画面で、カットの候補と要確認だけ選ぶ（1回で締める）。画面の印を "
                           f"{SUB_DIR}/{SUB['marks']} に置く（caption-review 手順4・直しが無ければ [] ）",
                    "command": ""}
        return {"step": "lock", "why": "字幕の固定 lock.json が無い。確認の印を当てて作る（書き出し直しなし）",
                "command": f"{kai} lock {f}"}
    if not (spec.get("ending") or {}).get("image"):
        program = Path(str(resolve(spec, folder).get("program") or ""))
        dated = program.is_file() and json.loads(program.read_text(encoding="utf-8")).get("release")
        ending = {**(spec.get("ending") or {})}
        if dated and not ending.get("publish_date"):
            ending["publish_date"] = date.today().isoformat()   # 公開日は書き出しのときに choose が番組の決まりから入れる
        need = ending_spec({**spec, "ending": ending})[1]
        if need:  # 言葉はチャプターの章・ED・概要欄が使う。プレゼントの締切は公開日から
            return {"step": "ending", "why": " / ".join(need) + f"（{SPEC_NAME}）", "command": ""}
    if not (folder / NAMES["package"]).is_file():
        if not (folder / CHAPTER_DRAFT).is_file():
            return {"step": "chapters", "why": "本編のチャプターがまだ無い。番組の型の章の秒を字幕から入れた案を作る",
                    "command": f"{kai} chapters {f}"}
        return {"step": "chapters_fill", "why": f"{CHAPTER_DRAFT} に話題の章を足し、{NAMES['package']} として保存する",
                "command": ""}
    rec = spec.get("recording", "")
    note_path = folder / "out" / f"{rec}_{version}_仕上げの控え.json"
    reviewed = note_path.is_file() and json.loads(note_path.read_text(encoding="utf-8")).get("review")
    if not reviewed:
        cands = spec.get("telop_candidates")
        if cands is not None and not spec.get("telops") and not spec.get("telops_none"):
            heads = "・".join(c["head"] for c in cands) or "無し"
            first = cands[0]["head"] if cands else ""
            cmd = (f'{kai} telops {f} --take "{first}=説明"' if first
                   else f'{kai} telops {f} --none "説明の要る言葉が無い"')
            return {"step": "telops", "why": f"テロップが決まっていない（候補: {heads}）。説明は人が確かめた言葉",
                    "command": cmd}
        return {"step": "run", "why": "確認用がまだ無い（門を全部通った版だけ確認用になる）",
                "command": f"{kai} run {f} --version {version} --music-dir <曲の置き場>"}
    if not any((folder / n).is_file() for n in THUMB_NAMES):
        if not list((folder / THUMB_DIR).glob("サムネ_*.png")):
            return {"step": "thumbs", "why": "サムネの候補がまだ無い", "command": f"{kai} thumbs {f}"}
        return {"step": "thumb_pick", "why": f"{THUMB_DIR}/ から1枚選び、回のフォルダに {THUMB_NAMES[0]} として置く",
                "command": ""}
    solo_ep = folder / SOLO_EPISODE
    if not solo_ep.is_file() and not spec.get("shorts_none"):
        return {"step": "shorts", "why": "ショートの回の控えが無い。番組の型と回の指定から作る（作らない回は --none で理由を残す）",
                "command": f"{kai} shorts {f} --version {version}"}
    if solo_ep.is_file() and not (folder / SHORTS_DIR).is_dir():
        if not (folder / SOLO_CANDIDATES).is_file():
            return {"step": "shorts_candidates",
                    "why": f"ショートの場面の候補 {SOLO_CANDIDATES} が無い。字幕（{NAMES['lock']}）を全文読んで、"
                           "1本につき候補を4〜6個書く（shorts-cut 手順1）",
                    "command": ""}
        return {"step": "shorts_finish",
                "why": "ショートは選ぶ画面 → 指示書 → 書き出し（solo_finish）。いまの段と次の1手を見る",
                "command": f"python -m backend.solo_finish status {f}"}
    if not table_of(folder, version):
        return {"step": "package", "why": "公開用フォルダと投稿の表がまだ無い（何も上げない）",
                "command": f"{kai} package {f} --version {version}"}
    return {"step": "done", "why": "投稿の表まで済んでいる。表を見て、予約は人が決める", "command": ""}


SOLO_EPISODE = "solo_episode.json"
SOLO_CANDIDATES = "shorts_candidates.json"


def shorts(folder: Path, version: str = "v1", none: str = "") -> dict:
    """ショートの回の控え（solo_episode.json）を、番組の型の既定と回の指定から書く。

    第2回は控えを手で書いた（名前の表記・字幕・lock・raw・見せ方・投稿文の共通部分）。ここでは
    番組の型の episode_defaults.solo（第2回の決定: 額縁・3本に1本だけ縦・2日おき 20:00）と、
    回の指定の収録ID・回の名前・名前のポップから同じ物を作る。字幕は固定（lock.json）をそのまま使う
    （時刻は完成版の時刻）。上書きしない。none を渡すと、この回はショートを作らない理由を回の指定に残す。"""
    spec_path = folder / SPEC_NAME
    if not spec_path.is_file():
        raise KaiError(f"{SPEC_NAME} がありません（先に kai init）")
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if none:
        spec["shorts_none"] = none
        spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"none": none}
    out = folder / SOLO_EPISODE
    if out.is_file():
        raise KaiError(f"{SOLO_EPISODE} はもうあります（上書きしない）")
    if not (folder / NAMES["lock"]).is_file():
        raise KaiError(f"{NAMES['lock']} がまだありません（字幕の固定の後に作る）")
    d = json.loads(json.dumps(defaults_of(spec.get("program") or PROGRAM).get("solo") or {}))
    if not d.get("person"):
        raise KaiError("番組の型に episode_defaults.solo（person など）がありません")
    # 第1回・第2回のショートの名前の表記: 美麗さんは肩書きつき、ゲストは名前だけ（「書家 北原美麗 × 久木田ヒロノブ」）
    pops = spec.get("name_pops") or [{}, {}]
    host = " ".join([*(pops[0].get("lines") or [])[:1], pops[0].get("name", "")]).strip()
    names = " × ".join(x for x in (host, (pops[1] if len(pops) > 1 else {}).get("name", "")) if x)
    rec = spec["recording"]
    note_path = folder / "out" / f"{rec}_{version}_仕上げの控え.json"
    video = ""
    if note_path.is_file():
        made = json.loads(note_path.read_text(encoding="utf-8")).get("file")
        if made and (folder / "out" / made).is_file():
            video = f"out/{made}"
    ep = {"recording": rec, "episode": (spec.get("title") or {}).get("episode", ""),
          "person": d["person"], "customer": d.get("customer", ""), "names": names,
          "subtitles": NAMES["lock"], "lock": NAMES["lock"], "raw": NAMES["raw"], "video": video,
          "speaker_side": {}, "layout": d.get("layout", "frame"), "trial_layout": d.get("trial_layout"),
          "posts": d.get("posts") or {},
          "note": "kai shorts で番組の型（episode_defaults.solo）と回の指定から作った。字幕は固定の字幕（完成版の時刻）。"
                  "main_url は本編の公開後に入れる"}
    if not ep["episode"]:
        raise KaiError(f"{SPEC_NAME} に回の名前（title.episode）がありません")
    out.write_text(json.dumps(ep, ensure_ascii=False, indent=1), encoding="utf-8")
    return ep


CHAPTER_DRAFT = "チャプター案.txt"


def chapters_draft(folder: Path) -> list[tuple[float, str]]:
    """固定の字幕から、番組の型の章（オープニング・大切にしている言葉・座右の銘・揮毫）の秒を入れた案を書く。

    話題の章は、字幕を読んで足す（program-package の決まり: 話題の変わり目・字幕の時刻）。
    できたら chapters.txt として置く。chapters.txt は上書きしない。"""
    from backend.program_package import chapters as ch
    if (folder / NAMES["package"]).is_file():
        raise KaiError(f"{NAMES['package']} はもうあります（上書きしない）")
    lock_path = folder / NAMES["lock"]
    if not lock_path.is_file():
        raise KaiError(f"{NAMES['lock']} がまだありません（字幕の固定の後に作る）")
    spec_path = folder / SPEC_NAME
    post = (json.loads(spec_path.read_text(encoding="utf-8")).get("post") or {}) if spec_path.is_file() else {}
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    got = ch.skeleton(lock.get("segments") or [], post.get("word", ""), post.get("word_kind", ""))
    lines = [f"{ch.stamp(t)} {x}" for t, x in got]
    note = ["# 番組の型の章は字幕から秒を入れた（第2回の人の章と同じ所に立つ）。",
            "# 話題の章を、字幕を読んで2〜3分おきに足す。エンディングが無ければ、締めの話の頭に足す。",
            f"# できたら # の行を消して {NAMES['package']} として保存する（chapters の門が 0:00・3つ以上・10秒以上を確かめる）。"]
    (folder / CHAPTER_DRAFT).write_text("\n".join(note + lines) + "\n", encoding="utf-8")
    return got


THUMB_SPEC = "thumbnail.json"
THUMB_DIR = "サムネ候補"
THUMB_PICKS = 3
THUMB_TRIES = 12     # 組めない組をこれだけ試したらやめる


def thumbs(folder: Path, n: int = 8, *, size=None) -> dict:
    """サムネの候補: 地図から左右の人のコマと切り抜き枠を決め、候補の一覧と組んだ数枚を サムネ候補/ に作る。

    第2回はサムネの指定（コマ・切り抜き枠・色紙）を手で書き、枠が合わずに3回作り直した（12-16〜17）。
    ここでは run が決めた色紙と番組の色を使い、枠は顔の地図から決める（vision.thumb_sides）。字（tag・line1・
    line2）は人が episode.json の thumb_text に書く（無ければ見出しと名前だけ）。顔が枠の端で切れる組は組まずに知らせる。
    選んだ1枚を回のフォルダに サムネ.png として置けば、package が本編のサムネにする。"""
    from backend.program_package import thumbnail as th
    from backend.program_package import vision
    spec = json.loads((folder / SPEC_NAME).read_text(encoding="utf-8"))
    r = resolve(spec, folder)
    if not spec.get("shikishi"):
        raise KaiError("色紙が決まっていません（先に run）")
    map_path = folder / MAP_NAME
    if not map_path.is_file():
        raise KaiError("映像の地図がありません（先に run）")
    m = vision.load(map_path)
    # 絵の枠を直した場面（オープニングの黒い縁など）は、raw のコマと地図の場所が合わないので使わない
    lock = json.loads((folder / r["lock"]).read_text(encoding="utf-8")) if r.get("lock") else {}
    for p in lock.get("picture") or []:
        m = dict(m, frames=[x for x in m["frames"] if not p["from"] <= x["t"] <= p["to"] + p.get("fade", 0.0)])
    left, right = (vision.same_place(vision.thumb_candidates(m, side, n)) for side in ("left", "right"))
    if not left or not right:
        raise KaiError("サムネの候補が片側にありません（地図に二人の顔が無い）")
    w, h = size or vision.probe(Path(r["raw"]))[:2]
    host, guest = spec["name_pops"][0], spec["name_pops"][1]
    text = {"tag": spec["title"].get("tag", ""), "line1": "", "line2": "",
            "left_name": " ".join([*host.get("lines", [])[:1], host.get("name", "")]).strip(),
            "right_name": guest.get("name", ""), **(spec.get("thumb_text") or {})}
    # 二人とも笑っている組が先。足りない分と、組めなかった分は、点の高い順の組み合わせで埋める
    pairs = vision.pairs(left, right)
    pairs += [ab for ab in sorted(((a, b) for a in left for b in right), key=lambda ab: -(ab[0]["score"] + ab[1]["score"]))
              if ab not in pairs]
    lkey = {c["t"]: f"L{i + 1}" for i, c in enumerate(left)}
    rkey = {c["t"]: f"R{i + 1}" for i, c in enumerate(right)}
    tspec = {"recording": spec["recording"], "lock": r["lock"], "layout": "P1",
             "note": "kai thumbs が地図から作った（コマ・切り抜き枠・色紙）。字は episode.json の thumb_text",
             "text": text, "theme": {k: v for k, v in spec["theme"].items() if k != "note"},
             "shikishi": {k: spec["shikishi"][k] for k in ("at", "crop", "clean") if k in spec["shikishi"]},
             "sides": vision.thumb_sides(left, right, (w, h), vision.frame_of(m)),
             "left": {lkey[c["t"]]: c["t"] for c in left}, "right": {rkey[c["t"]]: c["t"] for c in right},
             "chosen": []}
    out = folder / THUMB_DIR
    out.mkdir(exist_ok=True)
    raw = Path(r["raw"])
    th.options(tspec, raw).save(out / "切り抜き_候補.jpg", quality=90)
    board = th.board_cut(th.frame(tspec, raw, tspec["shikishi"]["at"]), tspec["shikishi"])
    made, skipped = [], []
    for a, b in pairs:
        lk, rk = lkey[a["t"]], rkey[b["t"]]
        if len(made) == THUMB_PICKS or len(skipped) >= THUMB_TRIES:
            break
        try:
            im = th.compose(tspec, th.side(tspec, raw, a["t"], "left"), th.side(tspec, raw, b["t"], "right"), board)
        except ValueError as e:
            skipped.append(f"{lk}+{rk}: {e}")
            continue
        path = out / f"サムネ_P1_{lk}_{rk}.png"
        im.save(path)
        made.append(path.name)
        tspec["chosen"].append([lk, rk])
    (folder / THUMB_SPEC).write_text(json.dumps(tspec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if made and not any((folder / n).is_file() for n in THUMB_NAMES):  # AI が1枚入れておく（人は変えたいときだけ選ぶ）
        shutil.copy2(out / made[0], folder / THUMB_NAMES[0])
        spec["auto"] = {**(spec.get("auto") or {}), "サムネ": made[0]}
        (folder / SPEC_NAME).write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    notices = [] if text["line1"] or text["line2"] else ["サムネの字（thumb_text の line1・line2）が空。人が書くと入る"]
    return {"spec": THUMB_SPEC, "sides": tspec["sides"], "made": made, "skipped": skipped, "notices": notices,
            "auto": (spec.get("auto") or {}).get("サムネ", "")}


def script_of(folder: Path) -> dict | None:
    """回のフォルダの台本（あれば）を読んだ形。読めなければ KaiError。"""
    from backend.program_package import script
    path = script.find(folder)
    if path is None:
        return None
    try:
        return script.parse(script.read(path))
    except script.ScriptError as e:
        raise KaiError(str(e)) from e


def patches_in(folder: Path) -> list[dict]:
    """直した/ に置いてある部分（名前の順）。秒は書かない（仕上げが音で測る）。"""
    d = folder / PATCH_DIR
    if not d.is_dir():
        return []
    return [{"file": f"{PATCH_DIR}/{f.name}"} for f in sorted(d.iterdir()) if f.suffix.lower() in CLIPS]


def _shikishi(m: dict, lock: dict, raw: str, lock_path: str = "", grab=None) -> dict | None:
    """書いた色紙のコマと切り出し（raw の画素）。揮毫の門の「書きました」の後を選ぶ。

    切り出しの端に背景や縁の線が入れば内へ詰める。詰めても直らない・指が入るときは、傾きを直して指と縁を消す。
    それでもだめなら problems を付けて返す（人が別のコマか切り出しを決める）。"""
    from backend.program_package import kigou, vision
    spans, _ = kigou.find_spans(lock.get("segments") or [])
    reveal = spans[-1]["body"][1] if spans else None
    try:
        w, h, _ = vision.probe(Path(raw))
    except (subprocess.CalledProcessError, KeyError, IndexError, ValueError):
        return None  # 素材を読めないときは決めない（人が決める）
    pick = vision.shikishi_pick(m, reveal, (w, h))
    if pick is None:
        return None
    from backend.program_package import thumbnail as th
    try:
        shot = (grab or th.frame)({"lock": lock_path}, Path(raw), pick["at"])
        board = shot.crop(tuple(pick["crop"]))
    except (subprocess.CalledProcessError, OSError):
        return pick  # コマを取れないときは仕上げの色紙の門に任せる
    crop = vision.shikishi_trim(board, pick["crop"])
    if crop is None:
        cleaned = vision.board_clean(shot, pick["crop"])
        if cleaned is not None and not vision.shikishi_edges(cleaned)["problems"]:
            return {**pick, "clean": True, "note": pick["note"] + "・傾きを直して指と縁を消した"}
        return {**pick, "problems": vision.shikishi_edges(board)["problems"]}
    if crop != pick["crop"]:
        pick = {**pick, "crop": crop, "note": pick["note"] + "・端の線を避けて内へ詰めた"}
    return pick


def _burn(lock: dict, raw: str, out: str) -> None:
    sys.path.insert(0, str(ROOT / "backend"))  # edit_lock は backend を起点に読む
    from subtitle_engine import edit_lock
    edit_lock.render(lock, raw, out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="1人でカンタン自動編集: 回のフォルダ1つで本編を通す")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init", help="番組の型（第1回の決め事）から回の指定を作る")
    i.add_argument("folder", type=Path)
    i.add_argument("--recording", required=True)
    i.add_argument("--episode", required=True, help="第3回 など")
    i.add_argument("--guest", default="", help="台本（台本.txt / 台本.pdf）があれば省ける")
    i.add_argument("--lines", action="append", default=[], help="肩書き（1行ずつ・何回でも）")
    i.add_argument("--tag", default="", help="タイトルの見出し（肩書きの短い形）")
    i.add_argument("--program", default=PROGRAM)
    r = sub.add_parser("run", help="字幕・地図・置き場・仕上げ・門を通す")
    r.add_argument("folder", type=Path)
    r.add_argument("--version", default="v1")
    r.add_argument("--music-dir")
    jb = sub.add_parser("job", help="raw を取ってつなぐ edit_job の job を回の指定から作る（raw はフォルダの動画を全部）")
    jb.add_argument("folder", type=Path)
    jb.add_argument("--out", required=True, help="確認用ファイルの置き場（共有フォルダ）")
    lk = sub.add_parser("lock", help="字幕の確認の印を当てて固定（lock.json）を作る（書き出し直しをしない）")
    lk.add_argument("folder", type=Path)
    lk.add_argument("--sidecar", type=Path, help="人に見せる前に仕上げた字幕（既定は 字幕/仕上げた.subtitles.json）")
    lk.add_argument("--marks", type=Path, help="確認の画面の印（json の配列。既定は 字幕/確認の印.json・無ければ印なし）")
    lk.add_argument("--run", default="r1")
    pr = sub.add_parser("pre", help="人に見せる前の仕上げ（job の出力を 字幕/ に写し、通し読みと決まりを当てる）")
    pr.add_argument("folder", type=Path)
    pk = sub.add_parser("pack", help="字幕の確認の画面に渡す物（字幕を焼かない 360p の小分け）を作り、Drive に置く")
    pk.add_argument("folder", type=Path)
    pk.add_argument("--parent", default="", help="Drive の 40_完成/<回> の id（無ければ作るだけ）")
    cp = sub.add_parser("chapters", help="番組の型の章（大切にしている言葉・座右の銘・揮毫）の秒を入れたチャプター案を作る")
    cp.add_argument("folder", type=Path)
    nx = sub.add_parser("next", help="回のフォルダを見て、次に打つ1行を出す（何も動かさない）")
    nx.add_argument("folder", type=Path)
    nx.add_argument("--version", default="v1")
    tl = sub.add_parser("telops", help="テロップを候補から決める（頭=説明）か、要らない理由を書く")
    tl.add_argument("folder", type=Path)
    tl.add_argument("--take", action="append", default=[], help='"頭=説明"（何回でも。説明の改行は \\n）')
    tl.add_argument("--none", default="", help="テロップが要らない理由")
    sh_ = sub.add_parser("shorts", help="ショートの回の控え（solo_episode.json）を番組の型から作る（作らない回は --none）")
    sh_.add_argument("folder", type=Path)
    sh_.add_argument("--version", default="v1")
    sh_.add_argument("--none", default="", help="この回はショートを作らない理由")
    x = sub.add_parser("fix", help="字幕の直しを固定に入れる（次の run が焼き直す）")
    x.add_argument("folder", type=Path)
    x.add_argument("--at", type=float, required=True, help="本編の秒")
    x.add_argument("--from", dest="old", required=True, help="違う字（字幕の中のその所だけ）")
    x.add_argument("--to", dest="new", default="", help="正しい字（空なら消す）")
    x.add_argument("--by", required=True, help="直しを決めた人")
    x.add_argument("--evidence", required=True, help="いつ・どこで・どんな言葉で決めたか")
    pe = sub.add_parser("peek", help="前の版から変わった所の前後だけを 360p で作る（左が前・右が今）")
    pe.add_argument("folder", type=Path)
    pe.add_argument("--at", type=float, action="append", default=[], help="本編の秒（何回でも）。省けば変わった所を自分で探す")
    pe.add_argument("--seconds", type=float, default=8.0, help="--at の所から何秒見るか")
    pe.add_argument("--list", action="store_true", help="変わった所の一覧だけ（動画を作らない）")
    t = sub.add_parser("thumbs", help="サムネの候補（コマ・切り抜き枠を地図から決めて数枚組む）")
    t.add_argument("folder", type=Path)
    t.add_argument("-n", type=int, default=8, help="左右それぞれのコマの候補の数")
    k = sub.add_parser("package", help="門を通った版から 公開用/ と投稿の表を作る（上げない）")
    k.add_argument("folder", type=Path)
    k.add_argument("--version", default="v1")
    k.add_argument("--main-at", help="本編の公開日時（JST）例 2027-02-20T20:00。既定は ending.publish_date と番組の時刻")
    k.add_argument("--deadline", help="ショートを出し切る日（既定は公開の 14 日後）")
    a = p.parse_args(argv)
    customer_mode.enter_if(a.folder / SPEC_NAME)
    try:
        if a.cmd == "job":
            got = job(a.folder, a.out)
            print(f"作りました: {a.folder / JOB_NAME}（raw のフォルダ {got['raw']['folder']} の動画を全部）")
            print(f"次: python -m backend.edit_job check {a.folder / JOB_NAME}")
            return 0
        if a.cmd == "lock":
            marks = json.loads(a.marks.read_text(encoding="utf-8")) if a.marks else None
            got = lock(a.folder, a.sidecar, marks, a.run)
            print(f"直した字幕 {len(got['fixed'])} 枚・切った所 {len(got['cuts'])} か所"
                  f"（{got['seconds_before']:.0f} 秒 → {got['seconds_after']:.0f} 秒）")
            print(f"固定しました: {a.folder / NAMES['lock']}")
            return 0
        if a.cmd == "pre":
            got = pre(a.folder)
            if got["copied"]:
                print(f"写しました（{SUB_DIR}/）: " + "・".join(got["copied"]))
            if got["need"] == "reading":
                rd = got["read"]
                print(f"読み手が直した字幕 {len(rd['edits'])} / {rd['lines']} 枚")
                if rd["pending"]:
                    print(f"知らせ: モデルが混んでいて読めなかったまとまりが {len(rd['pending'])} つ（もう一度 pre で残りだけ読む）")
                print(f"次: 字幕（{SUB['read']}）を通しで読んで {a.folder / SUB_DIR / SUB['reading']} を書く（caption-review 手順1〜2）")
                return 0
            print(f"仕上げました: {a.folder / SUB_DIR / SUB['pre']}（要確認 {got['flags']} か所・カットの候補 {got['cuts']}）")
            if got["standards_failed"]:
                print("決まりの点検で残った: " + "・".join(got["standards_failed"])
                      + f"（通し読みで直すか、直さない理由を {SUB['reading']} の standards_ok に書いてもう一度）")
                return 1
            print("決まりの点検: 0 件")
            return 0
        if a.cmd == "pack":
            got = pack(a.folder, a.parent)
            print(f"確認の画面に渡す物: {got['pack']}（カットの候補 {got['cuts']}・要確認 {got['flags']}）")
            if got["folder"]:
                print(f"Drive のフォルダ {got['folder']}（画面の URL に ?pack={got['folder']} を付けて開く）")
            return 0
        if a.cmd == "chapters":
            from backend.program_package import chapters as ch
            for t, x in chapters_draft(a.folder):
                print(f"{ch.stamp(t)} {x}")
            print(f"案: {a.folder / CHAPTER_DRAFT}（話題の章を足して {NAMES['package']} に）")
            return 0
        if a.cmd == "next":
            got = next_step(a.folder, a.version)
            print(f"次: {got['why']}")
            if got["command"]:
                print(got["command"])
            return 0
        if a.cmd == "shorts":
            got = shorts(a.folder, a.version, a.none)
            if a.none:
                print(f"この回はショートを作らない: {a.none}")
                return 0
            print(f"作りました: {a.folder / SOLO_EPISODE}（{got['names']}・{got['episode']}）")
            print(f"次: 字幕を全文読んで {SOLO_CANDIDATES} を書き、python -m backend.solo_finish plan {a.folder}")
            return 0
        if a.cmd == "telops":
            got = telops(a.folder, a.take, a.none)
            for c in got:
                print(f"{c['at']:.1f} 秒  {c['head']}: {c['body']}")
            print("決めました: " + (f"テロップ {len(got)} つ" if got else f"無し（{a.none}）"))
            return 0
        if a.cmd == "fix":
            for d in fix(a.folder, [{"at": a.at, "from": a.old, "to": a.new}], a.by, a.evidence):
                print(f"{d['at']:.1f} 秒  {d['before']!r} → {d['after']!r}")
            print("直しました（次の run が字幕を焼き直します）")
            return 0
        if a.cmd == "peek":
            from backend.program_package import peek as pk
            sp = resolve(json.loads((a.folder / SPEC_NAME).read_text(encoding="utf-8")), a.folder)
            got = pk.peek(a.folder, sp, json.loads(Path(sp["lock"]).read_text(encoding="utf-8")), a.at, a.seconds, a.list)
            for w in got["windows"]:
                print(f"{w['from']:.1f}〜{w['to']:.1f} 秒  " + " / ".join(w["what"]) + (f"  → {w['file']}" if w.get("file") else ""))
            if got["whole"]:
                print("通しで作り直さないと確かめられない所: " + "・".join(got["whole"]))
            if not got["windows"] and not got["whole"]:
                print("前の版から変わった所はありません")
            return 0
        if a.cmd == "thumbs":
            got = thumbs(a.folder, a.n)
            print(f"切り抜き枠: 左 {got['sides']['left']}・右 {got['sides']['right']}（{THUMB_SPEC}）")
            for x in got["made"]:
                print(f"組んだ: {THUMB_DIR}/{x}")
            for x in got["skipped"] + got["notices"]:
                print("知らせ: " + x)
            print(f"{THUMB_NAMES[0]} に1枚入れてあります（{(got['auto'] or '前からある物')}）。変えるときは別の候補を {THUMB_NAMES[0]} として置く")
            return 0 if got["made"] else 2
        if a.cmd == "package":
            got = package(a.folder, a.version, datetime.fromisoformat(a.main_at) if a.main_at else planned_at(a.folder),
                          date.fromisoformat(a.deadline) if a.deadline else None)
            for x in got["steps"]:
                print("置いた: " + x)
            print(got["table"])
            for x in got["look"]:
                print(f"見ておく所: {x}")
            for x in got["problems"]:
                print("❌ " + x)
            print(f"投稿の表: {Path(got['folder']) / '投稿の表.md'}（何も上げていません）")
            return 2 if got["problems"] else 0
        if a.cmd == "init":
            a.folder.mkdir(parents=True, exist_ok=True)
            dst = a.folder / SPEC_NAME
            if dst.exists():
                raise KaiError(f"回の指定はもうあります（上書きしない）: {dst}")
            spec = init(a.recording, a.episode, a.guest, a.lines, a.tag, a.program)
            from backend.program_package import script
            plan = script_of(a.folder)
            if plan:
                for c in script.seed(spec, plan):
                    print(f"台本から: {c}")
            if not spec["name_pops"][1].get("name"):
                raise KaiError("ゲストの名前がありません（--guest か、回のフォルダに 台本.txt）")
            dst.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(f"作りました: {dst}")
            nx = next_step(a.folder)
            print(f"次: {nx['why']}")
            if nx["command"]:
                print(nx["command"])
            return 0
        with alone(a.folder):
            note = run(a.folder, a.version, a.music_dir or os.environ.get("AVS_MUSIC_DIR"))
    except KaiError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    except (RuntimeError, ValueError, FileNotFoundError) as e:  # 曲の置き場・素材が読めないなど（道具ごとの理由をそのまま出す）
        print(f"止めました: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    for c in note["kai"]["placed"]:
        print("決めた: " + c)
    for c in note["kai"]["notices"]:
        print("知らせ: " + c)
    for c in note["checks"]:
        print(("✅ " if c["ok"] else "❌ ") + c["label"] + ("" if c["ok"] else f"  {c['detail']}"))
    if note.get("review"):
        print(f"確認用: {folder_file(a.folder, note['review'])}")
        return 0
    print("門を通らないので、確認用は作っていません（上の ❌ を直して、もう一度 run）")
    return 2


def folder_file(folder: Path, name: str) -> Path:
    return folder / "out" / name


if __name__ == "__main__":
    sys.exit(main())
