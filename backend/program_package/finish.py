"""目視OKの完成版から、番組の飾り・承認済みの画像インサート・曲まで入った「承認待ちの1本」を通しで作る（AI なし・0円）。

1. 飾り（episode）: 番組 OP・今回の OP・章の見出し・名前のポップ・テロップ・ED。
   承認済みの画像インサート（inserts）があれば一緒に重ねる
2. 曲（music → remix）: 曲の台帳から音の指定を作り、OP の曲・インタビュー中の BGM（声の下で下げる）・ED の曲・音割れ止め
3. 確かめ: 飾りと差し込みが頭に掛かっていないか（地図があれば）、番組名の所で曲が上がっているか、品質ゲート（実測）
4. 控え: 何を入れたか・何を確かめたかを ``<版>_仕上げの控え.json`` に残す

できた物は **承認待ち**。40_完成 の投稿する棚に置くには、いつもどおり ``program_gate`` の提案と北原さんの承認が要る。

使い方（リポジトリ直下で）::

    python -m backend.program_package.finish backend/config/episode/<収録ID>.json --version v68 --out OUT \\
        --music-dir 曲の置き場 [--map 地図.json] [--audio AUDIO.json] [--no-music] [--review]

``--audio`` を渡すと、曲の台帳ではなくその指定をそのまま使う（打ち合わせで決めた音量を再現するとき）。
OP の曲の ``start`` が無い・null のときは、台帳のときと同じく曲の山の入りを番組名の出だしに合わせる（既定）。
頭から流したいときだけ ``"start": 0.0`` と書く。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from backend.program_package import episode as ep
from backend.program_package import inserts as ins
from backend.program_package import music as mu
from backend.program_package import remix as rx
from backend.program_package import vision


def audio_of(spec: dict, music_dir: str | None, audio_path: str | None, m: dict | None, body_seconds: float) -> dict:
    """音の指定。--audio があればそれ。無ければ曲の台帳から作る（色紙の場面は BGM を止めない — 人が決める所）。"""
    if audio_path:
        audio = json.loads(Path(audio_path).read_text(encoding="utf-8"))
        gone = [str((audio.get(k) or {}).get("path")) for k in mu.ROLES.values()
                if audio.get(k) and not Path(str(audio[k].get("path", ""))).is_file()]
        if gone:  # 長い書き出しの前に分かる事は先に止める
            raise mu.MusicError("音の指定の曲のファイルがありません: " + " / ".join(gone))
        op = audio.get("op_music")
        if op and op.get("start") is None:  # 山合わせが既定（2026-11-14 北原さん: 聞き比べで B が圧倒的に良い）
            program = ep.program_of(spec)
            if not program:
                raise mu.MusicError("OP の使い始めを山に合わせるには番組（program）が要ります")
            op.update(mu.fit_or_head(op["path"], program))
        return audio
    program = ep.program_of(spec)
    if not program:
        raise mu.MusicError("この回の指定に番組（program）がありません")
    ledger = json.loads(mu.LEDGER.read_text(encoding="utf-8"))
    quiet = spec.get("bgm_quiet") or []
    return mu.plan(program, ledger, music_dir or os.environ.get("AVS_MUSIC_DIR"), quiet, body_seconds)


def finish(spec: dict, out: Path, version: str, *, music_dir: str | None = None, audio_path: str | None = None,
           map_path: str | None = None, music: bool = True, review: bool = False) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    spec = {**spec, "version": version}
    m = vision.load(map_path) if map_path else None
    note: dict = {"recording": spec["recording"], "version": version, "steps": [], "checks": []}

    # 先に確かめられる物は書き出す前に確かめる（書き出しは長い）
    plan_path = Path(spec["inserts"]) if spec.get("inserts") else ins.store_of(spec)
    items = ins.ready(ins.load_plan(plan_path), spec) if spec.get("inserts") is not False and plan_path.exists() else []
    note["inserts"] = [{k: it[k] for k in ("id", "at", "seconds", "mode", "keyword")} |
                       {"approved_by": it["decision"]["by"], "evidence": it["decision"]["evidence"]} for it in items]
    heads_label = "飾りと差し込みが頭・黒い縁に掛からず、ゲストの名前は呼んだ後に出る"
    if m:
        bad = [f"{b['level']}: {b.get('label')} {b.get('at')}" for b in vision.check(spec, m, vision._body(spec))
               if b["level"] in vision.STOP_LEVELS]
        bad += [f"差し込み {i}" for i in ins.head_hits(items, m)]
        bad += board_hits(spec, m)
        bad = left_of(spec, "頭と縁", bad)
        note["checks"].append({"id": "heads", "label": heads_label, "ok": not bad, "detail": bad})
    else:
        note["checks"].append({"id": "heads", "label": heads_label, "ok": False,
                               "detail": "地図（--map）が無いので確かめていない"})
    note["checks"].append(kigou_check(spec))
    note["checks"].append(sync_check(spec))
    note["checks"].append(shikishi_check(spec))
    from backend.program_package import telops
    note["checks"].append(telops.decided(spec))
    audio = None
    if music:
        body_seconds = rx.duration(spec["source"])
        audio = audio_of(spec, music_dir, audio_path, m, body_seconds)

    if audio and audio.get("op_music"):
        spec["program_silent"] = True  # OP の曲は remix が入れる
        op = audio["op_music"]
        if op.get("match_voice_db") is not None:  # OP の曲を本編の声の大きさにそろえる
            from backend.program_package import opening
            mu.match_voice(op, mu.lufs(spec["source"], 0.0, 600.0), opening.length(ep.program_of(spec)))
        from backend.program_package import opening
        prog = ep.program_of(spec)
        sh = mu.shape(op["path"], max(0.0, float(op.get("start") or 0.0)), mu.title_at(prog), opening.length(prog))
        bad = [w for k, w in (("head", "頭が薄い"), ("no_dip", f"{sh['dip_at']:.0f}秒目でやせる"),
                              ("rise", "番組名で上がらない"),
                              ("tame", "番組名の前にためが無い")) if not sh["ok"][k]]
        detail = "、".join(bad) or f"上がり {sh['rise_db']} dB"
        if not sh["pass"] and op.get("s31_exception"):  # 人が例外と決めた曲（台帳に決めた人と日付がある）
            detail += f"（例外: {op['s31_exception']}）"
        note["checks"].append({"id": "op_shape", "label": "OP の曲の形（頭から厚い・やせない・ためて番組名で開く）",
                               "ok": sh["pass"] or bool(op.get("s31_exception")), "detail": detail})
    base = ep.build(spec, out / "_飾りまで")
    note["steps"].append({"step": "飾り", "file": base.name, "inserts": len(items)})
    final = base
    if audio:
        final = rx.remix(spec, base, audio, version, out)
        note["steps"].append({"step": "曲", "file": final.name,
                              "tracks": audio.get("tracks") or {k: (audio.get(k) or {}).get("path") for k in mu.ROLES.values()}})
        if audio.get("op_music"):
            c = mu.check(final, mu.title_at(ep.program_of(spec)))
            exc = audio["op_music"].get("s31_exception")  # 番組名で上がらない曲を、人が例外と決めたとき（op_shape と同じ）
            note["checks"].append({"id": "op_climax", "label": "番組名の所で曲が上がっている",
                                   "ok": c["ok"] or bool(exc), "detail": f"{c['rise_db']} dB" + (
                                       f"（例外: {exc}）" if exc and not c["ok"] else "")})
    else:
        final = out / base.name
        base.replace(final)
    if spec.get("patches"):
        final = patches_of(spec, final, out, note)
    note["checks"].append(mouth_check(spec, final))
    from backend.revenue import program_quality as pq
    q = pq.measure("episode", final)
    note["checks"].append({"id": "quality", "label": "品質ゲート（実測）", "ok": bool(q["passed"]),
                           "detail": pq.format_report(q)})
    if audio:
        note["checks"].append(like_first(spec, final, audio))
        note["checks"].append(music_check(spec, base, final))
        note["checks"].append(opening_level(spec, final))
    if review:
        # 門を一つでも通らない版は、確認用（人が見る版）にしない（2026-12-17 北原さん
        # 「品質が低い動画をプレビューに出さないでください」）
        held = [c["label"] for c in note["checks"] if not c["ok"]]
        if held:
            note["review_withheld"] = held
        else:
            note["review"] = rx.review_copy(final).name
    note["file"] = final.name
    note["music"] = bool(audio)
    ai = [f"{role}: {t.get('title')}（{t.get('made_with')}）" for role, t in ((audio or {}).get("tracks") or {}).items()
          if isinstance(t, dict) and t.get("ai_generated")]
    if ai:  # 止めはしない。公開のときに人が決める事を控えに出す
        note["ai_music"] = {"tracks": ai, "todo": mu.AI_PUBLISH_TODO}
    note["state"] = "承認待ち（program_gate propose → 北原さんの承認 → 置く）" + ("" if audio else "。曲は入っていない")
    (out / f"{spec['recording']}_{version}_仕上げの控え.json").write_text(
        json.dumps(note, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return note


def patches_of(spec: dict, final: Path, out: Path, note: dict) -> Path:
    """人が直した部分（美麗さんの顔の補正など）を、投稿用の版の同じ所に重ねる（D07）。"""
    from backend.program_package import patch
    label = "人が直した部分が、音で測った同じ所に入り、外は元のまま"
    made = out / f"{final.stem}_差し込み{final.suffix}"
    try:
        r = patch.run(final, spec["patches"], made)
    except patch.PatchError as e:
        note["checks"].append({"id": "patches", "label": label, "ok": False, "detail": str(e)})
        return final
    note["patches"] = r["patches"]
    note["checks"].append({"id": "patches", "label": label, "ok": not r["problems"],
                           "detail": r["problems"] or [p["note"] if p.get("measured") else f"{p['at']} 秒（指定どおり）"
                                                       for p in r["patches"]]})
    made.replace(final)  # 名前は元の版のまま（控え・確認用が同じ名前を指す）
    note["steps"].append({"step": "直した部分", "file": final.name, "patches": len(r["patches"])})
    return final


def left_of(spec: dict, check: str, found: list[str]) -> list[str]:
    """回の指定の rules_ok に、直さない理由を1つずつ書いた警告を除く（kai の点検と同じ書き方）。"""
    ok = [e for e in spec.get("rules_ok") or [] if e.get("check") == check and e.get("has") and e.get("why")]
    return [d for d in found if not any(e["has"] in d for e in ok)]


def kigou_check(spec: dict) -> dict:
    """揮毫の門（S20）: 揮毫の途中のカットと短い声の字幕。指定の lock の字幕で見る。"""
    from backend.program_package import kigou
    label = "揮毫の途中を切らず、短い声を字幕にしていない（S20）"
    lock = Path(spec["lock"]) if spec.get("lock") else None
    if not lock or not lock.is_file():
        return {"id": "kigou", "label": label, "ok": False, "detail": "固定（lock）が無いので確かめていない"}
    r = kigou.check(json.loads(lock.read_text(encoding="utf-8")), spec.get("kigou_spans"))
    detail = [n["why"] for n in r["ng"]] + [f"分からない: {u.get('why', u)}" for u in r["unsure"]]
    detail = left_of(spec, "揮毫", detail)
    return {"id": "kigou", "label": label, "ok": not detail, "detail": detail or f"揮毫 {len(r['spans'])} か所"}


def sync_check(spec: dict) -> dict:
    """字幕のずれの門: 焼いた字幕（固定の時刻）が本編の声と、頭・真ん中・終わりで合っているか。"""
    import subprocess

    from backend.program_package import sync
    label = "字幕が声と合っている（頭・真ん中・終わり）"
    lock = Path(spec["lock"]) if spec.get("lock") else None
    if not lock or not lock.is_file():
        return {"id": "sync", "label": label, "ok": False, "detail": "固定（lock）が無いので確かめていない"}
    try:
        r = sync.check(spec["source"], json.loads(lock.read_text(encoding="utf-8")))
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        return {"id": "sync", "label": label, "ok": False, "detail": f"本編の音を読めない（{e}）"}
    measured = [x for x in r["rows"] if x["measured"]]
    if not measured:  # 話しっぱなしの対談は声の有無では測れない（第1回・第2回とも）。字幕の出だしと声の立ち上がりで測る
        return {"id": "sync", "label": label, **_sync_by_onset(spec["source"], json.loads(lock.read_text(encoding="utf-8")))}
    return {"id": "sync", "label": label, "ok": r["ok"],
            "detail": r["detail"] or f"{len(measured)} か所で 0.4 秒以内"}


def _sync_by_onset(source: str | Path, lock: dict) -> dict:
    """字幕の出だしと声の立ち上がりで測ったずれ。測れなければ合格にしない（確かめていない版を通さない）。"""
    from backend.program_package import compare, qc_rules
    m = qc_rules.Material(lock=lock, audio=compare.pcm(source))
    lags = [g for _, g in qc_rules.onset_lags(m) if g is not None]
    bad = qc_rules.caption_sync(m)
    if not lags:
        return {"ok": False, "detail": "字幕と声のずれを測れる所が無い（人が頭・真ん中・終わりを聞いて確かめる）"}
    return {"ok": not bad, "detail": bad or f"字幕の出だしで {len(lags)} か所を測り、最大 {max(map(abs, lags)):.1f} 秒"}


def shikishi_place(spec: dict) -> tuple[dict, dict] | None:
    """色紙のコマと切り出しの指定と、そのコマを取る指定（lock）。kai の回は自分の shikishi、手の指定はサムネの指定。"""
    if spec.get("shikishi"):
        return spec["shikishi"], {"lock": spec["lock"]}
    if spec.get("thumbnail") and Path(spec["thumbnail"]).is_file():
        t = json.loads(Path(spec["thumbnail"]).read_text(encoding="utf-8"))
        if t.get("shikishi"):
            return t["shikishi"], {"lock": spec.get("lock", t.get("lock"))}
    return None


def shikishi_check(spec: dict, grab=None) -> dict:
    """色紙の端の門: OP の最後と ED に使う色紙の切り出しの端に、背景・金縁・紙の縁の線や指が入っていないか。"""
    import subprocess

    from backend.program_package import thumbnail as th
    label = "色紙の切り出しの端に背景・縁の線・指が入っていない"
    where = shikishi_place(spec)
    if where is None:
        return {"id": "shikishi", "label": label, "ok": False, "detail": "色紙が決まっていない"}
    s, fspec = where
    try:
        board = th.board_cut((grab or th.frame)(fspec, Path(spec["raw"]), s["at"]), s)
    except (subprocess.CalledProcessError, OSError, KeyError, ValueError) as e:
        return {"id": "shikishi", "label": label, "ok": False, "detail": f"色紙のコマを取れない（{e}）"}
    e = vision.shikishi_edges(board)
    return {"id": "shikishi", "label": label, "ok": not e["problems"],
            "detail": e["problems"] or f"{s['at']} 秒のコマ・四つの端とも紙"}


CAPTION_TOP = 560     # 2行の字幕の上の端（1280x720 で）
BOARD_HIDDEN = 1.0    # 色紙に字幕がこの秒より長く重なったら知らせる


def board_hits(spec: dict, m: dict) -> list[str]:
    """見せている色紙・作品に、字幕が重なる所。"""
    lock = Path(spec["lock"]) if spec.get("lock") else None
    if not lock or not lock.is_file():
        return []
    segs = json.loads(lock.read_text(encoding="utf-8"))["segments"]
    step = 1.0 / float(m.get("fps") or 2.0)
    at = [f["t"] for f in m["frames"] if (b := f.get("board")) and b[3] > CAPTION_TOP
          and any(s["start"] <= f["t"] < s["end"] for s in segs)]
    return [f"字幕が色紙に重なる {int(a // 60)}:{int(a % 60):02d}〜{int(b // 60)}:{int(b % 60):02d}"
            for a, b in vision.spans(at, step, shortest=BOARD_HIDDEN)]


def mouth_check(spec: dict, final: Path) -> dict:
    """口と声が合い、映像が素材と同じくらい細かいか（仕上げた版を素材と照らす）。"""
    import subprocess

    from backend.program_package import avsync
    label = "口と声が合い、映像がぼやけず、素材に無い黒い縁や伸び縮みが無い"
    try:
        ranges = json.loads(Path(spec["lock"]).read_text(encoding="utf-8"))["ranges"]
        body = rx.timeline(spec)["body"]
        rows = avsync.measure(spec["raw"], ranges, final, body)
        bad = avsync.problems(rows) + avsync.soft(rows) + avsync.framing(spec["raw"], ranges, final, body)
    except (subprocess.CalledProcessError, OSError, KeyError, ValueError) as e:
        return {"id": "mouth", "label": label, "ok": False, "detail": f"素材と照らせない（{e}）"}
    lags = [abs(r["lag"]) for r in rows if r["lag"] is not None]
    return {"id": "mouth", "label": label, "ok": not bad,
            "detail": bad or f"{len(lags)} か所で、ずれは最大 {max(lags):.2f} 秒"}


OPENING_APART = 4.0   # 今回の見どころ（冒頭の場面）と本編の音の大きさの差（LUFS）。第2回は 1.7


def opening_level(spec: dict, final: Path) -> dict:
    """曲まで入った後の、冒頭の場面の音の大きさが本編とそろっているか。番組 OP の曲は like_first が見る。"""
    label = "冒頭の場面の音の大きさが、本編とそろっている"
    tl = rx.timeline(spec)
    if tl["body"] - tl["program"] < 3.0:   # 冒頭の場面が無い回
        return {"id": "opening_level", "label": label, "ok": True, "detail": "冒頭の場面が無い"}
    try:
        first = mu.lufs(final, tl["program"], tl["body"] - tl["program"])
        body = mu.lufs(final, tl["body"], max(3.0, rx.duration(final) - tl["body"] - tl["ed"]))
    except mu.MusicError as e:
        return {"id": "opening_level", "label": label, "ok": False, "detail": str(e)}
    gap = first - body
    return {"id": "opening_level", "label": label, "ok": abs(gap) <= OPENING_APART,
            "detail": f"本編より {abs(gap):.1f} dB {'大きい' if gap > 0 else '小さい'}（{OPENING_APART:.0f} dB までが目安）"}


def music_check(spec: dict, base: Path, final: Path) -> dict:
    """話している間の曲が、声の邪魔をしていないか（曲を入れる前と後の音を比べる）。"""
    from backend.program_package import compare
    tl = rx.timeline(spec)
    parts = compare.music_under(compare.pcm(base), compare.pcm(final), tl["program"], rx.duration(final) - tl["ed"])
    loud = [f"{int(t // 60)}:{int(t % 60):02d} から: 声との差 {d:.0f} dB（{compare.MUSIC_UNDER:.0f} 以上が目安）"
            for t, d in parts if d < compare.MUSIC_UNDER]
    return {"id": "music_under", "label": "話している間の曲が、声の邪魔をしない", "ok": not loud,
            "detail": loud or (f"声との差 {min(d for _, d in parts):.0f} dB 以上" if parts else "声の間が無く、曲の大きさは測れない")}


def like_first(spec: dict, final: Path, audio: dict) -> dict:
    """第1回と照らす門: OP・ED の曲と入りの秒、声との差を、番組の見本（第1回の公開版を測った数）と照らす。"""
    from backend.program_package import compare
    label = "第1回の公開版と同じ曲・入り・音の釣り合い"
    prog = ep.program_of(spec) or {}
    ref = compare.reference_of(prog.get("name"))
    if ref is None:
        return {"id": "like_first", "label": label, "ok": False,
                "detail": f"番組の見本がまだ無い（{compare.REFERENCE_DIR}/{prog.get('name')}.json を第1回の公開版から測って置く）"}
    tl = rx.timeline(spec)
    m = compare.measure(final, {"program": tl["program"], "ed": tl["ed"]}, audio)
    bad = compare.failed(compare.check(m, ref))
    return {"id": "like_first", "label": label, "ok": not bad,
            "detail": [f"{r['label']}: {r['value']}（見本 {r['ref']}）" for r in bad] or "見本の中"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="飾り・画像インサート・曲まで入った承認待ちの1本を通しで作る")
    p.add_argument("spec")
    p.add_argument("--version", required=True)
    p.add_argument("--out", default=".")
    p.add_argument("--music-dir")
    p.add_argument("--audio")
    p.add_argument("--map")
    p.add_argument("--no-music", action="store_true")
    p.add_argument("--review", action="store_true")
    a = p.parse_args(argv)
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    try:
        note = finish(spec, Path(a.out), a.version, music_dir=a.music_dir, audio_path=a.audio, map_path=a.map,
                      music=not a.no_music, review=a.review)
    except (mu.MusicError, ins.InsertError, vision.VisionError, ValueError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    print(json.dumps(note, ensure_ascii=False, indent=1))
    return 0 if all(c["ok"] for c in note["checks"]) else 2


if __name__ == "__main__":
    sys.exit(main())
