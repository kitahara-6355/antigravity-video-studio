"""承認した編集の固定 — 承認した書き出しの「残す区間」と「字幕」を、素材と結び付けて残し、そのまま作り直す。

文字起こしと校閲（AI）は呼ぶたびに揺れる。人が見て直した所は校正台帳で毎回同じに当たるが、
人が見ていない所の字は、AI の控え（キャッシュ）が無いと揺れる（raw4 で 13% の字が違った・2026-10-19）。
承認した編集そのものを残せば、控えが無くても、コードが変わっても、raw から同じ字幕の動画を作り直せる。

- ``make``: 承認した書き出しの字幕（``*.subtitles.json``）と素材の鍵から、固定（lock）を作る
- ``render``: 素材を固定の区間で切り、固定の字幕を焼く（本線のプレビューと同じ切り方・焼き方）。
  横に置く字幕（``.subtitles.json``）は固定と同じなので、``review_sheet compare`` で違い 0 になる

AI は呼ばない（課金なし）。素材が違えば（中身の鍵が違えば）作らずに止まる。

使い方（リポジトリ直下で）::

    python -m backend.subtitle_engine.edit_lock make APPROVED.subtitles.json --material RAW.mp4 \\
        --run r61 --label 61回目 --out LOCK.json
    python -m backend.subtitle_engine.edit_lock render LOCK.json --material RAW.mp4 --out OUT.mp4
    python -m backend.subtitle_engine.edit_lock amend LOCK.json --fixes FIXES.json --by 北原 \\
        --evidence "<日時と言葉>" --out LOCK2.json

- ``retake``: 声と照合し直した字幕（文字と時刻）一式への置き換えと、場面ごとの絵の枠の直し。
  区間は、一瞬だけ残った映像を消すときだけ変えられる
- ``amend``: 承認した後の字幕の直し（人の指示）を固定に足す。直しは完成版の時刻と「違う字だけ」。
  区間（カット）は変えない。直しの記録（誰が・いつ・何を）と、直す前の固定の鍵が残る
- ``rebind``: ファイルの鍵だけの前の固定に、映像と音の中身の鍵を足す（つなぎ直した素材でも作り直せる）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

VERSION = 1


class LockError(RuntimeError):
    """固定と素材が合わない・固定が壊れている。"""


def _sidecar_sha(sidecar: dict) -> str:
    return hashlib.sha256(json.dumps(sidecar, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def stream_key(material: str | Path) -> str:
    """映像と音の中身（パケットと時刻）の鍵。読めなければ空。

    ファイルの鍵は、入れ物を書いた ffmpeg の版でも変わる。同じ raw を 6.1.1 と 7.1.1 でつなぐと、映像と音は
    1つも違わないのに鍵が違い、承認した編集を「素材が違います」で作り直せなかった（2026-12-23 第1回の再現）。
    """
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(material), "-map", "0:v:0", "-map", "0:a:0?",
                        "-c", "copy", "-f", "framehash", "-hash", "sha256", "-"],
                       capture_output=True, text=True, check=False)
    rows = [x for x in r.stdout.splitlines() if x and not x.startswith("#")]
    if r.returncode or not rows:
        return ""
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()


def rebind(lock: dict, material: str | Path) -> dict:
    """前の形の固定（ファイルの鍵だけ）に、中身の鍵を足す。固定を作ったのと同じ素材でしかできない。"""
    check(lock, material)
    return {**lock, "material": {**lock["material"], "streams": stream_key(material)}}


def make(sidecar: dict, material: str | Path, *, run: str, label: str) -> dict:
    """承認した書き出しの字幕 ``sidecar`` を、素材 ``material`` に結び付けた固定にする。"""
    from subtitle_engine.video_hash import content_digest

    ranges = sidecar.get("ranges") or []
    segments = sidecar.get("segments") or []
    if not ranges or not segments:
        raise LockError("残す区間か字幕が無い書き出しは固定できません")
    return {"version": VERSION, "material": {"name": Path(material).name, "key": content_digest(Path(material)),
                                             "streams": stream_key(material)},
            "approved": {"run": run, "label": label, "sha256": _sidecar_sha(sidecar)},
            "ranges": ranges, "segments": segments,
            **{k: sidecar[k] for k in ("cut_points", "estimated", "gone", "picture") if k in sidecar}}


def sidecar_of(lock: dict) -> dict:
    """固定から、承認した書き出しと同じ字幕（``*.subtitles.json`` の中身）を戻す。"""
    return {k: lock[k] for k in ("segments", "ranges", "estimated", "cut_points", "gone", "picture") if k in lock}


def check(lock: dict, material: str | Path) -> None:
    """固定が読める形で、素材が固定を作った素材と同じ中身か。違えば ``LockError``。"""
    from subtitle_engine.video_hash import content_digest

    if lock.get("version") != VERSION or not lock.get("ranges") or not lock.get("segments"):
        raise LockError("固定の形が違います（version・ranges・segments）")
    if _sidecar_sha(sidecar_of(lock)) != (lock.get("approved") or {}).get("sha256"):
        raise LockError("固定の字幕が、承認したときと変わっています")
    key = content_digest(Path(material))
    held = lock.get("material") or {}
    if key != held.get("key") and not (held.get("streams") and stream_key(material) == held["streams"]):
        raise LockError(f"素材が違います（固定は {lock['material'].get('name')}・鍵 {lock['material'].get('key', '')[:8]}、"
                        f"渡された素材の鍵 {key[:8]}）")


def picture_filter(picture: list[dict]) -> str:
    """場面ごとの絵の枠の直し（``from``〜``to`` 秒を、``crop`` で切って ``place`` に置く）の ffmpeg フィルター。

    場面で絵の大きさや黒い縁が違うとき、ほかの場面と同じ見え方にそろえる。``crop``・``place`` は
    [左, 上, 右, 下]（素材の画素）で、``place`` の外は黒。縦横の比がずれると顔が伸びるので 1% 以上は止める。
    次の場面へ溶けて替わる所は ``to`` を溶け始め、``fade`` を溶ける秒数にする。
    """
    out, src = [], "[pic_in]"
    for n, p in enumerate(picture):
        (x0, y0, x1, y1), (a0, b0, a1, b1) = p["crop"], p["place"]
        t0, t1, fade = float(p["from"]), float(p["to"]), float(p.get("fade", 0))
        if not t1 > t0 or fade < 0 or min(x1 - x0, y1 - y0, a1 - a0, b1 - b0) <= 0:
            raise LockError(f"絵の枠の直しの形が違います: {p}")
        if abs((x1 - x0) / (y1 - y0) * (b1 - b0) / (a1 - a0) - 1) > 0.01:
            raise LockError(f"絵の枠の直しで縦横の比が変わります: {p}")
        end = t1 + fade
        base = f"[pb{n}]"
        if fade:  # 素材の溶け合いは2つの枠が混ざっている。溶け終わりの1コマを下に敷いて、溶け直す
            out.append(f"{src}split=4[pb{n}][pk{n}][pc{n}][pz{n}];"
                       f"[pz{n}]trim=start={end:.3f},trim=end_frame=1,setpts={t1:.3f}/TB[pq{n}];"
                       f"[pb{n}][pq{n}]overlay=eof_action=repeat:enable='gte(t,{t1:.3f})*lt(t,{end:.3f})'[pd{n}];")
            base = f"[pd{n}]"
        else:
            out.append(f"{src}split=3[pb{n}][pk{n}][pc{n}];")
        clip = f"trim=start={t0:.3f}:end={t1:.3f}"
        last = (f",tpad=stop_mode=clone:stop_duration={fade:.3f},format=yuva420p,"
                f"fade=t=out:st={t1:.3f}:d={fade:.3f}:alpha=1") if fade else ""
        out.append(f"[pk{n}]{clip},drawbox=t=fill:color=black[pf{n}];"
                   f"[pc{n}]{clip},crop={x1 - x0}:{y1 - y0}:{x0}:{y0},scale={a1 - a0}:{b1 - b0}:flags=lanczos,setsar=1[ps{n}];"
                   f"[pf{n}][ps{n}]overlay={a0}:{b0}{last}[pp{n}];"
                   f"{base}[pp{n}]overlay=eof_action=pass:enable='gte(t,{t0:.3f})*lt(t,{end:.3f})'[po{n}];")
        src = f"[po{n}]"
    return f"null[pic_in];{''.join(out)}{src}null"


def render(lock: dict, material: str | Path, out: str | Path, ffmpeg=None) -> Path:
    """素材を固定の区間で切り、固定の字幕を焼いて ``out`` に書く。返り値は横に置いた字幕の場所。"""
    import smart_cut_engine as sce

    check(lock, material)
    if ffmpeg is None:
        from video_editor_engine import video_editor
        ffmpeg = video_editor.ffmpeg
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cut = out.with_name(out.stem + ".cut.tmp.mp4")
    ranges = [(float(a), float(b)) for a, b in lock["ranges"]]
    try:
        if not sce._cut_kept_ranges_exact(ffmpeg, Path(material), ranges, cut):
            raise LockError("残す区間で切れませんでした（ffmpeg）")
        # 焼けなければ字幕なしでコピーして "fallback_no_subtitle" を返す作りなので、True だけを成功とみる
        extra = {"picture_vf": picture_filter(lock["picture"])} if lock.get("picture") else {}
        if sce._burn_subtitles_ffmpeg(str(cut), [dict(s) for s in lock["segments"]], str(out), ffmpeg,
                                      **extra) is not True:
            raise LockError("字幕を焼けませんでした（ffmpeg）")
    finally:
        cut.unlink(missing_ok=True)
    side = sce.subtitle_sidecar_path(out)
    side.write_text(json.dumps(sidecar_of(lock), ensure_ascii=False, indent=1), encoding="utf-8")
    return side


def _find_segment(segments: list[dict], at: float, old: str) -> int:
    """``at`` 秒に出ている字幕のうち、``old`` を含むもの。無ければ前後 3 秒の中で一番近いもの。"""
    hits = [(0.0 if s["start"] <= at <= s["end"] else min(abs(at - s["start"]), abs(at - s["end"])), i)
            for i, s in enumerate(segments) if old in s["text"].replace("\n", "") or old in s["text"]]
    hits = [h for h in hits if h[0] <= 3.0]
    if not hits:
        raise LockError(f"{at:.1f} 秒の前後 3 秒に「{old}」を含む字幕がありません")
    return min(hits)[1]


def amend(lock: dict, fixes: list[dict], *, by: str, evidence: str) -> dict:
    """承認済みの固定の字幕を、人の直し ``fixes``（``at``・``from``・``to``）で直した新しい固定を返す。

    ``from`` は字幕の中の違う字だけ（改行をまたいでもよい）。``to`` が空なら消す。区間は変えない。
    当たらない直しがあれば何も変えずに止まる（黙って捨てない）。
    """
    if not by or not evidence:
        raise LockError("直しには、指示した人（--by）と証拠（--evidence）が要ります")
    segments = [dict(s) for s in lock["segments"]]
    done = []
    for f in fixes:
        at, old, new = float(f["at"]), str(f["from"]), str(f.get("to", ""))
        if not old:
            raise LockError(f"{at:.1f} 秒の直しに from（違う字）がありません")
        i = _find_segment(segments, at, old)
        text = segments[i]["text"]
        if old in text:
            text = text.replace(old, new, 1)
        else:  # 改行をまたぐ字。改行は直した字の後ろに置き直す
            flat = text.replace("\n", "")
            pos = flat.index(old)
            flat = flat[:pos] + new + flat[pos + len(old):]
            brk = pos + len(new)
            text = flat if brk >= len(flat) else flat[:brk] + "\n" + flat[brk:]
        done.append({"at": at, "segment": i, "before": segments[i]["text"], "after": text})
        segments[i]["text"] = text
    out = {**lock, "segments": segments}
    out["approved"] = {**lock["approved"], "sha256": _sidecar_sha(sidecar_of(out))}
    out["amendments"] = [*lock.get("amendments", []),
                         {"by": by, "evidence": evidence, "based_on": lock["approved"]["sha256"], "fixes": done}]
    return out


RANGE_MIN = 1.0      # これより短い区間は、一瞬だけ画が切り替わって見える
RANGE_SLACK = 0.6    # 端を動かしてよい秒数


def _check_ranges(old: list, new: list) -> None:
    """``new`` が ``old`` から短すぎる区間を消し、端を少し動かしただけの物か。違えば ``LockError``。"""
    keep = [r for r in old if float(r[1]) - float(r[0]) >= RANGE_MIN]
    if len(new) != len(keep) or any(abs(float(a) - float(c)) > RANGE_SLACK or abs(float(b) - float(d)) > RANGE_SLACK
                                    for (a, b), (c, d) in zip(new, keep)):
        raise LockError("区間を変えられるのは、一瞬だけの映像を消すときだけです（端は 0.6 秒まで）")
    if any(float(n[0]) < float(p[1]) for p, n in zip(new, new[1:])):
        raise LockError("区間が重なっています")


def retake(lock: dict, segments: list[dict], *, by: str, evidence: str, picture: list[dict] | None = None,
           ranges: list[list[float]] | None = None) -> dict:
    """固定の字幕を、声と照合し直した一式（文字と時刻）に置き換えた新しい固定を返す。

    区間は、一瞬だけ残った映像（``RANGE_MIN`` 秒未満）を消すときだけ ``ranges`` で渡して変えられる。
    ほかの区間の端は ``RANGE_SLACK`` 秒までしか動かせない（内容のカットは make からやり直す）。

    ``amend`` は文字の置き換えだけなので、時刻のずれ・言い落とし・重なりの直しはこちらで行う。
    誰が・何を根拠に・どの固定から変えたかと、変わった枚数を残す。``picture`` は絵の枠の直し（``picture_filter``）。
    """
    if not by or not evidence:
        raise LockError("直しには、指示した人（--by）と証拠（--evidence）が要ります")
    old_ranges = lock["ranges"]
    segs = [{"start": float(s["start"]), "end": float(s["end"]), "text": str(s["text"]).strip()} for s in segments]
    if ranges:
        _check_ranges(lock["ranges"], ranges)
        lock = {**lock, "ranges": [[float(a), float(b)] for a, b in ranges]}
        lock.pop("cut_points", None)  # 前の区間の時刻なので残さない
    length = sum(float(b) - float(a) for a, b in lock["ranges"])
    last = 0.0
    for s in segs:
        if not s["text"] or s["start"] < last - 0.001 or s["end"] <= s["start"] or s["end"] > length + 0.1:
            raise LockError(f"字幕の時刻が重なる・逆・長さの外、または空です: {s}")
        last = s["end"]
    if not segs:
        raise LockError("字幕がありません")
    out = {**lock, "segments": segs, **({"picture": picture} if picture else {})}
    if picture:
        picture_filter(picture)
    old = {(round(float(s["start"]), 2), s["text"]) for s in lock["segments"]}
    out["approved"] = {**lock["approved"], "sha256": _sidecar_sha(sidecar_of(out))}
    out["amendments"] = [*lock.get("amendments", []),
                         {"by": by, "evidence": evidence, "based_on": lock["approved"]["sha256"], "retake": True,
                          "before": len(lock["segments"]), "after": len(segs),
                          **({"ranges_before": old_ranges} if ranges else {}),
                          "changed": sum((round(s["start"], 2), s["text"]) not in old for s in segs)}]
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="承認した編集を固定する・固定から作り直す（AI を呼ばない）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    mk = sub.add_parser("make", help="承認した書き出しの字幕から固定を作る")
    mk.add_argument("sidecar")
    mk.add_argument("--material", required=True)
    mk.add_argument("--run", required=True)
    mk.add_argument("--label", required=True)
    mk.add_argument("--out", required=True)
    rd = sub.add_parser("render", help="固定から動画を作り直す")
    rd.add_argument("lock")
    rd.add_argument("--material", required=True)
    rd.add_argument("--out", required=True)
    am = sub.add_parser("amend", help="承認した後の字幕の直しを固定に足す（区間は変えない）")
    am.add_argument("lock")
    am.add_argument("--fixes", required=True, help='[{"at": 秒, "from": "違う字", "to": "正しい字"}, ...]')
    am.add_argument("--by", required=True)
    am.add_argument("--evidence", required=True)
    am.add_argument("--out", required=True)
    rb = sub.add_parser("rebind", help="前の形の固定に、入れ物に左右されない素材の鍵を足す")
    rb.add_argument("lock")
    rb.add_argument("--material", required=True)
    rb.add_argument("--out", required=True)
    rt = sub.add_parser("retake", help="声と照合し直した字幕（文字と時刻）一式に置き換える（区間は変えない）")
    rt.add_argument("lock")
    rt.add_argument("--segments", required=True, help='[{"start": 秒, "end": 秒, "text": "字幕"}, ...]')
    rt.add_argument("--picture", help='絵の枠の直し [{"from": 秒, "to": 秒, "crop": [左,上,右,下], "place": [左,上,右,下]}]')
    rt.add_argument("--ranges", help="一瞬だけの映像を消した区間の一覧 [[始め, 終わり], ...]")
    rt.add_argument("--by", required=True)
    rt.add_argument("--evidence", required=True)
    rt.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "retake":
            lock = retake(json.loads(Path(args.lock).read_text(encoding="utf-8")),
                          json.loads(Path(args.segments).read_text(encoding="utf-8")), by=args.by, evidence=args.evidence,
                          picture=json.loads(Path(args.picture).read_text(encoding="utf-8")) if args.picture else None,
                          ranges=json.loads(Path(args.ranges).read_text(encoding="utf-8")) if args.ranges else None)
            Path(args.out).write_text(json.dumps(lock, ensure_ascii=False, indent=1), encoding="utf-8")
            a = lock["amendments"][-1]
            print(f"置き換えました: 字幕 {a['before']} → {a['after']} 枚（変わった {a['changed']} 枚）→ {args.out}")
            return 0
        if args.cmd == "amend":
            lock = amend(json.loads(Path(args.lock).read_text(encoding="utf-8")),
                         json.loads(Path(args.fixes).read_text(encoding="utf-8")), by=args.by, evidence=args.evidence)
            Path(args.out).write_text(json.dumps(lock, ensure_ascii=False, indent=1), encoding="utf-8")
            for f in lock["amendments"][-1]["fixes"]:
                print(f"{f['at']:8.1f}s  {f['before']!r} → {f['after']!r}")
            print(f"直しました: {len(lock['amendments'][-1]['fixes'])} 件 → {args.out}")
            return 0
        if args.cmd == "rebind":
            lock = rebind(json.loads(Path(args.lock).read_text(encoding="utf-8")), args.material)
            Path(args.out).write_text(json.dumps(lock, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"素材の鍵を足しました → {args.out}")
            return 0
        if args.cmd == "make":
            lock = make(json.loads(Path(args.sidecar).read_text(encoding="utf-8")), args.material,
                        run=args.run, label=args.label)
            Path(args.out).write_text(json.dumps(lock, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"固定しました: 区間 {len(lock['ranges'])}・字幕 {len(lock['segments'])} 枚 → {args.out}")
            return 0
        side = render(json.loads(Path(args.lock).read_text(encoding="utf-8")), args.material, args.out)
        print(f"作り直しました: {args.out}（字幕 {side}）")
        return 0
    except LockError as e:
        print(f"🚫 {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
