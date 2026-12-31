"""取り込みから、公開の手前まで1つの命令で進む（人が決める所は AI が1つ入れて、控えに残す）。

``kai next`` は次に打つ1行を出すだけで、打つのは人か Claude だった。ここでは、その1行を自分で打って次へ進む。

    python -m backend.program_package.auto <回のフォルダ> --out <確認用の置き場> [--music-dir 曲の置き場] [--version v1]

- 回の指定（episode.json）は先に ``kai init`` で作っておく。raw が Drive に着いていれば、ここから先は止まらない
- 人か Claude が読んで決める所も、止まらずに決まりの範囲で1つ入れる。入れた物は ``自動で決めた所.json`` に
  理由つきで残し、最後に並べて見せる。人が先に書いた物（通し読み.json・確認の印.json・chapters.txt・テロップ）は変えない
  - 通し読み: 仕上げの読み手（``final_reader``）の直しと、決まりの点検だけで進む
  - カット: 決まり S32 の候補（撮り直す前・「オッケーです」の後）のうち「切る」がおすすめの物だけを切る
  - チャプター・要約・サムネの言葉: 字幕から案を書き、話していない言葉が入った案は落とす（``write_up``）
  - テロップ: 用語集にある言葉だけ
  - 説明の絵: 話に合う書道の図の候補を一覧にするだけ（動画には入れない）
- 字幕の読み手が無料枠切れなどで読めなかった所が残れば、書き出す前に止まる（枠が戻ってから同じ命令で続き）
- 門を通らない・決まりの点検が残る・ED の言葉が無いときは、足りない物を1つずつ言って止まる。直して同じ命令を
  もう一度打つと、続きから進む
- 予約も公開もしない。Drive にも上げない（投稿の表まで）

終了コード: 0 = 投稿の表まで済んだ ／ 1 = 門か点検で止まった ／ 2 = 足りない物がある
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from backend import customer_mode
from backend.program_package import kai

DECIDED = "自動で決めた所.json"
PICTURES = "説明の絵の候補.jpg"
MAX_STEPS = 30
# 続きを人が決める段。ここまで来たら、ショートは作らずに本編の投稿の表へ進む
SHORTS = ("shorts", "shorts_candidates", "shorts_finish")


class Stop(RuntimeError):
    """ここから先は、足りない物がそろうまで進めない。"""

    def __init__(self, step: str, why: str, code: int = 2):
        super().__init__(why)
        self.step, self.code = step, code


def note(folder: Path, step: str, what: str) -> None:
    """自動で決めた所を控えに足す（同じ段は書き換える）。"""
    path = folder / DECIDED
    book = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    book[step] = what
    path.write_text(json.dumps(book, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _raw(folder: Path, runner=None) -> None:
    from backend import edit_job
    job = folder / kai.JOB_NAME
    if (runner or (lambda p: edit_job.main(["run", str(p)])))(job):
        raise Stop("raw", "raw の取り込みか文字起こしが途中で止まった（edit_job status で理由を見る。もう一度打つと続きから）", 1)
    data = _json(job)
    made = edit_job.WORK_ROOT / data["name"] / "material" / data["material"]
    if not made.is_file():
        raise Stop("raw", f"つないだ素材が見つからない: {made}", 1)
    shutil.copy2(made, folder / kai.NAMES["raw"])


def _reading(folder: Path, unread_ok: bool = False) -> None:
    """通し読みの控えを、直しなしで置く（読み手の直しは、もう字幕に入っている）。

    読み手が読めなかった所が残れば、ここで止まる。機械の案のまま書き出すと、固定の後は読み直せず、聞き違いが
    そのまま残る（2026-12-24、枠切れの日に通した第2回は、直しの要る字幕が 100枚あたり 44 ではなく 53 だった）。"""
    log_path = kai.sub_path(folder, "read_log")
    log = _json(log_path) if log_path.is_file() else {}
    if not log or log.get("pending"):
        kai.read_through(folder)
        log = _json(log_path)
    left = len(log.get("pending") or [])
    if left and customer_mode.on():
        # 文字起こしの段で、Claude が5つの聞き取りを読んで直してある（local_listeners）。無料枠の読み手には渡さない
        note(folder, "通し読み", "お客さまの素材なので、外の読み手は使っていない（手元の聞き取りを Claude が読んだ字のまま）")
        left = 0
    elif left and not unread_ok:
        raise Stop("reading", f"字幕の読み手が読めなかったまとまりが {left} つある（無料枠切れか、混雑か、鍵が無い）。枠は 17:00 に戻る。"
                   "同じ命令をもう一度打つと、残りだけを読んで続きから進む。読まずに進めるなら --unread-ok")
    data = {"by": "auto", "items": [], "cuts": []}
    kai.sub_path(folder, "reading").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    if log.get("mended"):
        note(folder, "揮毫", " / ".join(log["mended"]))
    if not customer_mode.on():
        note(folder, "通し読み", f"読み手が {len(log.get('edits') or {})} 枚を直した")
    if log.get("ear_missing"):
        note(folder, "聞き残し", f"3つ目の耳が聞けなかった区切りが {log['ear_missing']} つある（声の無い所も数に入る）")
    if left:
        note(folder, "読み残し", f"モデルが混んでいて読めなかったまとまりが {left} つある（機械の案のまま）")


def _standards(folder: Path) -> bool:
    """決まりの点検で残った物のうち、書き出しに差し支えない決まりを、見直す所として残して進める。残せない物があれば偽。"""
    left = _json(kai.sub_path(folder, "pre_log")).get("standards_failed") or []
    if not left or set(left) - SHOW_LATER:
        return False
    path = kai.sub_path(folder, "reading")
    data = _json(path)
    data["standards_ok"] = {**(data.get("standards_ok") or {}), **dict.fromkeys(left, "自動: 見せる前に Claude が見直す")}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    kai.pre(folder)
    note(folder, "見直す決まり", "・".join(left) + "（edit_standards --check で場所が出る）")
    return True


def _marks(folder: Path) -> None:
    sheet = _json(kai.sub_path(folder, "pre_sheet"))
    cuts = [c for c in sheet.get("cuts") or [] if c.get("rec") == "cut"]
    marks = [{"cap": c["first"], "cutTo": c["last"], "cut": True, "state": "fixed", "by": "auto"} for c in cuts]
    kai.sub_path(folder, "marks").write_text(json.dumps(marks, ensure_ascii=False, indent=1), encoding="utf-8")
    note(folder, "カット", " / ".join(f"{c['s']:.0f}〜{c['e']:.0f} 秒: {c['why']}" for c in cuts) or "切る候補は無かった")
    note(folder, "要確認の字幕", f"{len(sheet.get('flags') or [])} 枚（読み手の案のまま進めた）")


def _frames(folder: Path) -> None:
    """場面によって黒い縁の幅が違う所を、ほかの場面にそろえる指定を固定に書く。"""
    from backend.program_package import scene_frame
    path = folder / kai.NAMES["lock"]
    lock = _json(path)
    if lock.get("picture"):
        return
    got, left = scene_frame.find(folder / kai.NAMES["raw"], lock["ranges"])
    if got:
        from subtitle_engine import edit_lock
        new = edit_lock.retake(lock, lock["segments"], by="auto", evidence="scene_frame（素材の絵の所を測った）", picture=got)
        path.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
        note(folder, "絵の枠", " / ".join(f"{p['from']:.1f}〜{p['to']:.1f} 秒の黒い縁を、ほかの場面とそろえた" for p in got))
    if left:
        note(folder, "見直す絵の枠", " / ".join(left))


def _voices(folder: Path) -> None:
    """声があるのに字幕が無い所に、聞き取った字（3つ目の耳。無ければ音声認識）で字幕を足す。本編を書き出す前に、素材の音で見る。

    前は書き出した後の点検で止まっていた（第2回の通しで2回、360p でも8分後）。字が取れない所は点検が見直す所に挙げる。"""
    import numpy as np
    from subtitle_engine import aligner, edit_lock, final_reader, review_sheet

    from backend.program_package import compare, qc_rules
    path, raw = folder / kai.NAMES["lock"], folder / kai.NAMES["raw"]
    asr = folder / kai.SUB_DIR / kai._asr_name(raw)
    if not asr.is_file():
        return
    lock = _json(path)
    sound = compare.pcm(raw)
    audio = np.concatenate([sound[int(a * compare.RATE):int(b * compare.RATE)] for a, b in lock["ranges"]])
    tokens, more = aligner.cached_tokens(str(asr)), []
    ear_path = folder / kai.SUB_DIR / kai.READ_CACHE / final_reader.EAR_CACHE
    ear = [(*map(float, k.split("+")), final_reader.clean(t)) for k, t in (_json(ear_path) if ear_path.is_file() else {}).items()]
    for a, b, _ in qc_rules.voice_without_caption(qc_rules.Material(lock=lock, audio=audio)):
        lo, hi = (review_sheet.source_time(t, lock["ranges"]) for t in (a, b))
        near = [[s["text"] for s in lock["segments"] if x <= s["start"] < y] for x, y in ((a - EAR_AROUND, a), (b - 0.1, b + EAR_AROUND))]
        heard = "".join(t for at, sec, t in sorted(ear) if at < hi + EAR_AROUND and at + sec > lo - EAR_AROUND)
        text = final_reader.between(*(final_reader.clean("".join(x)) for x in near), heard)
        if not MIN_HEARD <= len(text) <= (b - a) * EAR_FAST:
            text = "".join(c for c, t in tokens if lo <= t < hi and any(x <= t < y for x, y in lock["ranges"]))
        if len(final_reader.bare(text)) >= max(MIN_HEARD, (b - a) * EAR_SLOW):
            blank = {"segments": [{"start": round(a + 0.05, 3), "end": round(b - 0.05, 3), "text": ""}]}
            more += final_reader.apply(blank, {0: final_reader.clean(text)})["segments"]
    if not more:
        return
    segments = sorted([*lock["segments"], *more], key=lambda s: s["start"])
    new = edit_lock.retake(lock, segments, by="auto", evidence="字幕の無い声に聞き取った字を足した")
    path.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    note(folder, "足した字幕", "声があるのに字幕が無かった所に、聞き取った字を入れた（聞き直しが要る）: "
         + " / ".join(f"{s['start']:.0f} 秒「{s['text']}」".replace("\n", "") for s in more))


def _after_lock(folder: Path) -> None:
    """固定を作った後の手当て。途中で止まっても、印（LOCKING）が残っていれば次に打ったときにここからやり直す。"""
    _voices(folder)
    _frames(folder)
    (folder / LOCKING).unlink(missing_ok=True)


def _shorts(folder: Path) -> None:
    """ショートの場面の候補を、選ぶ画面に出せる形で書く。使える場面が足りなければ、作らないことを残す。"""
    from backend.program_package import write_up
    got, dropped = write_up.scenes(_json(folder / kai.NAMES["lock"])["segments"], kai.script_of(folder) or {},
                                   folder / kai.SUB_DIR / write_up.SCENE_CACHE)
    if got:
        (folder / kai.SOLO_CANDIDATES).write_text(json.dumps(got, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        n = sum(len(x["candidates"]) for x in got["shorts"])
        note(folder, "ショート", f"{len(got['shorts'])} 本分・場面の候補 {n} つを書いた（選ぶのは人）")
    if dropped:
        note(folder, "使わなかった場面", " / ".join(dropped))


def _chapters(folder: Path) -> None:
    """番組の型の章に、話題の章の案を足す。同じ呼び出しで、空いている要約・ゲストの紹介・サムネの言葉も入れる。"""
    from backend.program_package import chapters as ch
    from backend.program_package import write_up
    have = ch.parse((folder / kai.CHAPTER_DRAFT).read_text(encoding="utf-8"))
    plan = kai.script_of(folder) or {}
    lock = folder / kai.NAMES["lock"]
    segments = _json(lock)["segments"] if lock.is_file() else []
    got = {"chapters": have, "dropped": [], "model": "", "summary": "", "line1": "", "line2": ""}
    if segments:
        got = write_up.draft(segments, [(float(t), x) for t, x in have], plan, folder / kai.SUB_DIR / write_up.CACHE)
    if len(got["chapters"]) < 3:
        raise Stop("chapters_fill", f"章が {len(got['chapters'])} つしか見つからない（YouTube は3つ以上）。"
                                    f"{kai.CHAPTER_DRAFT} に話題の章を足して {kai.NAMES['package']} として置く")
    lines = [f"{ch.stamp(t)} {x}" for t, x in got["chapters"]]
    (folder / kai.NAMES["package"]).write_text("\n".join(lines) + "\n", encoding="utf-8")
    more = f"・話題の章 {len(lines) - len(have)}（{got['model']} の案）" if got["model"] else "（話題の章は足していない）"
    note(folder, "チャプター", f"番組の型の章 {len(have)}{more}")
    path = folder / kai.SPEC_NAME
    spec = _json(path) if path.is_file() else {}
    post = spec.setdefault("post", {})
    for key, value, label in (("summary", got["summary"], "要約"),
                              ("intro", "、".join(plan["titles"]) + "の" if plan.get("titles") else "", "ゲストの紹介")):
        if value and not str(post.get(key) or "").strip():
            post[key] = value
            note(folder, label, value.replace("\n", " / "))
    if got["line1"] and not spec.get("thumb_text"):
        spec["thumb_text"] = {"tag": (spec.get("title") or {}).get("tag", ""), "line1": got["line1"], "line2": got["line2"]}
        note(folder, "サムネの言葉", f"{got['line1']}／{got['line2']}")
    if path.is_file():
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if got["dropped"]:
        note(folder, "使わなかった案", " / ".join(got["dropped"]))


# 直すか決めるかしないと書き出せない点検のうち、言葉の聞き直しが要る物。止めずに進め、見直す所として並べる
LOCKING = ".固定の手当て中"   # lock.json を書いてから、声と黒い縁を見終わるまでの印
SHOW_LATER = {"S10", "S13", "S14", "S15", "S26"}   # 長く出る2行・一瞬の字幕・カットをまたぐ字幕・外れた言葉・割れた名前。画面は壊れない
LATER = {"字幕の時刻", "台本の言葉", "同じ字幕", "書き方の混ざり", "サムネの言葉", "字幕の無い声", "字幕の抜け", "話の運び",
         "声の途中のカット"}
EAR_AROUND = 15.0     # 前後の字幕と聞き取りを並べる幅（秒）
EAR_FAST = 12.0       # 1秒にこれより多い字は、前後の話が混ざったとみなす
EAR_SLOW = 1.0        # 1秒にこれより少ない字は、笑い声などとみて足さない（点検が見直す所に挙げる）
MIN_HEARD = 4         # 字幕の無い声の所で、音声認識の字がこれより少なければ足さない


def excuse(folder: Path, checks: set[str] | None = LATER, why: str = "自動: 見せる前に Claude が見直す") -> list[dict]:
    """点検で残った物のうち checks（None なら全部）を、見直す所として控えに残し、書き出しへ進めるようにする。"""
    kept = folder / "out" / kai.RULES_NAME
    left = [x for x in _json(kept) if not x["why"] and (checks is None or x["check"] in checks)] if kept.is_file() else []
    if left:
        path = folder / kai.SPEC_NAME
        spec = _json(path)
        spec["rules_ok"] = [*(spec.get("rules_ok") or []),
                            *({"check": x["check"], "has": x["text"], "why": why} for x in left)]
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        rows = [f"{x['check']}: {x['has']}" for x in spec["rules_ok"] if x.get("why") == why]   # 前に残した分も並べる
        note(folder, "見直す所", " / ".join(dict.fromkeys(rows)))
    return left


def _run(folder: Path, version: str, music: str | None) -> None:
    with kai.alone(folder):
        try:
            got = kai.run(folder, version, music)
        except kai.KaiError:
            spec = _json(folder / kai.SPEC_NAME)
            undecided = "telop_candidates" in spec and not spec.get("telops") and not spec.get("telops_none")
            if undecided:
                heads = "・".join(c["head"] for c in spec["telop_candidates"])
                _no_telops(folder, f"。説明を付けられる言葉: {heads}" if heads else "")
            if not excuse(folder) and not undecided:
                raise
            got = kai.run(folder, version, music)
    for x in got["kai"]["placed"]:
        print("決めた: " + x, flush=True)
    told = [x for x in got["kai"].get("notices") or [] if x.startswith("顔の直し")]
    if told:
        note(folder, "顔の直し", " / ".join(x.split(": ", 1)[-1] for x in told))
    if not got.get("review"):
        raise Stop("run", "門を通らない: " + " / ".join(f"{c['label']}（{c['detail']}）" for c in got["checks"] if not c["ok"]), 1)
    _pictures(folder)


def _pictures(folder: Path) -> None:
    """話に合う説明の絵（書道の図）の候補を、差し込んだ見え方の一覧にする。動画には入れない（入れるのは人が承認した分だけ）。

    候補が作れなくても本編の仕上げは止めない。"""
    from backend.program_package import diagrams, inserts, vision
    root = Path(os.environ.get(diagrams.DIR_ENV) or diagrams.DIR)
    if not (root / diagrams.FOLDER).is_dir():
        return
    try:
        spec = kai.resolve(_json(folder / kai.SPEC_NAME), folder)
        plan = inserts.propose(spec, _json(folder / kai.NAMES["lock"])["segments"], vision.load(folder / kai.MAP_NAME),
                               root=root, diagrams=diagrams.load())
        (folder / PICTURES).with_suffix(".json").write_text(json.dumps(plan, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        said = [f"{it['source']['title']}（{int(it['at']) // 60}:{int(it['at']) % 60:02d}）" for it in plan["items"]]
        if said:
            inserts.sheet(plan, folder / kai.NAMES["source"], folder / PICTURES, root=root)
        held = [f"{e['title']}（{int(e['at']) // 60}:{int(e['at']) % 60:02d}）" for e in plan["excluded"]]
        what = [f"候補 {len(said)} 枚: {'・'.join(said)}（{PICTURES} で見られる。動画にはまだ入れていない）"] if said else []
        what += [f"書道家に確かめれば使える絵: {'・'.join(held)}"] if held else []
        if what:
            note(folder, "説明の絵", " / ".join(what))
    except (inserts.InsertError, diagrams.DiagramError, vision.VisionError, OSError, subprocess.CalledProcessError) as e:
        note(folder, "説明の絵", f"候補を作れなかった（本編には関係ない）: {e}")


def _no_telops(folder: Path, more: str = "") -> None:
    kai.telops(folder, [], "自動: 用語集にある言葉が出てこない（足すときは kai telops）")
    note(folder, "テロップ", "用語集にある言葉が無いので、入れていない" + more)


def from_script(folder: Path) -> bool:
    """ED と概要欄の言葉が空いていれば、台本から入れる。1つでも入れたら真。"""
    from backend.program_package import script
    plan = kai.script_of(folder)
    if not plan:
        return False
    path = folder / kai.SPEC_NAME
    spec = _json(path)
    said = script.seed(spec, plan)
    if said:
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        note(folder, "台本から", " / ".join(said))
    return bool(said)


def advance(folder: Path, step: str, *, out: str, version: str, music: str | None, unread_ok: bool = False) -> None:
    """``kai next`` の1段を自分で進める。"""
    if step == "job":
        kai.job(folder, out)
    elif step == "raw":
        _raw(folder)
    elif step == "take":
        kai.pre(folder)
    elif step == "reading":
        _reading(folder, unread_ok)
    elif step == "pre":
        kai.pre(folder)
    elif step in ("pack", "review"):
        _marks(folder)
    elif step == "lock":
        (folder / LOCKING).touch()
        kai.lock(folder)
        _after_lock(folder)
    elif step == "chapters":
        kai.chapters_draft(folder)
    elif step == "chapters_fill":
        _chapters(folder)
    elif step == "telops":
        _no_telops(folder)
    elif step == "run":
        _run(folder, version, music)
    elif step == "thumbs":
        kai.thumbs(folder)
        note(folder, "サムネ", "候補の1枚目を入れてある")
    elif step in (*SHORTS, "package"):
        if step == "shorts":
            kai.shorts(folder, version)
        if step != "package" and not (folder / kai.SOLO_CANDIDATES).is_file():
            _shorts(folder)
        got = kai.package(folder, version, kai.planned_at(folder))
        left = [x for x in got["problems"] if not x.startswith("ショートがまだありません")]   # 場面を選んだ後に作る
        if left:
            raise Stop("package", "投稿の表に足りない物: " + " / ".join(left), 1)
    else:
        raise KeyError(step)


def go(folder: Path, *, out: str = "", version: str = "v1", music: str | None = None,
       unread_ok: bool = False, act: Callable | None = None, say: Callable[[str], None] = print) -> list[str]:
    """進める所まで進む。進んだ段の名前を返す。"""
    done: list[str] = []
    if (folder / LOCKING).is_file() and (folder / kai.NAMES["lock"]).is_file():
        _after_lock(folder)
    for _ in range(MAX_STEPS):
        at = kai.next_step(folder, version)
        step = at["step"]
        if any(x in done for x in ("package", *SHORTS)):
            return done
        if step == "done" or (step in SHORTS and kai.table_of(folder, version)):
            # 前に作った表は、足りない物があって止まった時の物かもしれない。毎回作り直して確かめる（写すだけなので数秒）
            step, at = "package", {"why": "投稿の表を作り直して、足りない物を確かめる"}
        if step == "ending" and from_script(folder):
            continue
        if step == "pre_fix" and "pre_fix" not in done and _standards(folder):
            done.append(step)
            continue
        if step in ("init", "ending", "thumb_pick", "pre_fix"):
            raise Stop(step, at["why"], 1 if step == "pre_fix" else 2)
        if done and done[-1] == step:
            raise Stop(step, f"同じ所で止まっている: {at['why']}", 1)
        if step == "job" and not out:
            raise Stop(step, "確認用の置き場（--out）が要る")
        say(f"▶ {at['why']}")
        (act or advance)(folder, step, out=out, version=version, music=music, unread_ok=unread_ok)
        done.append(step)
    raise Stop("loop", "段が多すぎる（進み具合の見分けが壊れている）", 1)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="取り込みから公開の手前まで、1つの命令で進む")
    p.add_argument("folder", type=Path)
    p.add_argument("--out", default="", help="文字起こしの確認用ファイルの置き場（raw から始めるとき）")
    p.add_argument("--version", default="v1")
    p.add_argument("--music-dir", default=os.environ.get("AVS_MUSIC_DIR"))
    p.add_argument("--unread-ok", action="store_true", help="字幕の読み手が読めなかった所を、機械の案のまま進める")
    a = p.parse_args(argv)
    if customer_mode.enter_if(a.folder / kai.SPEC_NAME):
        print("お客さまの素材として進めます（外の AI へは何も送りません）", flush=True)
    code = 0
    try:
        done = go(a.folder, out=a.out, version=a.version, music=a.music_dir, unread_ok=a.unread_ok)
        print(f"投稿の表まで済みました（進めた段 {len(done)}）: {a.folder / kai.PUBLISH_DIR}")
    except Stop as e:
        print(f"止めました（{e.step}）: {e}", file=sys.stderr)
        code = e.code
    except (kai.KaiError, RuntimeError, ValueError, FileNotFoundError) as e:
        print(f"止めました: {type(e).__name__}: {e}", file=sys.stderr)
        code = 1
    book = a.folder / DECIDED
    if book.is_file():
        print("自動で決めた所:")
        for k, v in _json(book).items():
            print(f"  {k}: {v}")
    return code


if __name__ == "__main__":
    sys.exit(main())
