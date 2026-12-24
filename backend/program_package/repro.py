"""作り直した本編を、公開済みの見本の映像と全編で照らす（AI なし・0円）。

``compare`` は数（大きさ・曲・音の釣り合い）だけを見本と比べる。ここでは見本の映像そのものがあるときに、
コマと音を頭から終わりまで比べ、違う所を「いつ・画面のどこ・どれくらい」の一覧にする。

- 一致: 圧縮の揺れの中
- 幅の中: 目では分かりにくい違い（同じ形が数画素ずれただけの所も）
- 決めた変更: 見本の後に決めて変えた所。episode.json の repro_known に理由つきで書いた物だけ
- 要確認: 見て分かる違い。直すか、これでよいとするかを決める

字幕の帯（画面の下 2/9）は絵と分け、書体や行間の違いは1行に、片方にしか字幕が無い所は一覧にする。

使い方（リポジトリ直下で）::

    python -m backend.program_package.repro 作った版.mp4 見本.mp4 --out 違い.json [--spec episode.json] [--stills 置き場]

見本の映像や、字幕の全文が読めるコマは、公開リポジトリに置かない（--stills は回のフォルダか Drive へ）。

終了コード: 0 = 要確認が無い、1 = 要確認あり。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from backend.program_package import compare

SIZE = (640, 360)
BLOCK = 40          # 画面を 16x9 の升に分ける（1文字の違いが升1つに出る大きさ）
STEP = 0.5          # 何秒ごとに比べるか
SAME, NEAR = 5.0, 12.0   # 升の明るさの差（0〜255 の平均）。SAME 以下は一致、NEAR 以下は幅の中
BAND = 7            # この段から下（画面の下 2/9）は字幕の帯。書体が違うだけで全編が違いになるので、絵と分けて見る
DARK, DARK_GAP = 60, 0.05   # 字幕の黒い板の広さ（暗い画素の割合）の差がこれを超えたら、片方にしか字幕が無い
SLIP, SHAPE = 3, 0.9   # 同じ形のずれとみなす幅（640x360 の画素）と、形の一致度
LOOK, LONG = 1.5, 30.0  # ずれだけかを見る間隔（秒）と、これより長い違いは見ずに要確認にする長さ
JOIN = 1.5          # これより近い違いは1つの所にまとめる（秒）
SOUND_WIN = 4.0
SOUND_DB = 2.0      # 音の大きさの差がこれを超えたら要確認
SYNC = 0.05         # 音の時刻のずれ（秒）


def _frames(path: str | Path, step: float, start: float = 0.0, seconds: float | None = None):
    """step 秒ごとのコマを小さい灰色で順に返す（start 秒から seconds 秒だけにもできる）。"""
    w, h = SIZE
    cut = [*(["-ss", f"{start:.4f}"] if start > 0 else []), *(["-t", f"{seconds:.4f}"] if seconds else [])]
    p = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", *cut, "-i", str(path), "-an", "-vf",
                          f"fps={1 / step:g}:round=near,scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"],
                         stdout=subprocess.PIPE)
    try:
        while len(buf := p.stdout.read(w * h)) == w * h:
            yield np.frombuffer(buf, dtype=np.uint8).reshape(h, w)
    finally:
        p.stdout.close()
        p.terminate()
        p.wait()


def blocks(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """升ごとの明るさの差。"""
    d = np.abs(a.astype(np.int16) - b.astype(np.int16))
    h, w = d.shape
    return d.reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK).mean(axis=(1, 3))


def where(hit: np.ndarray) -> str:
    """違う升の広がりを、人が読む場所にする。"""
    if hit.mean() > 0.6:
        return "画面全体"
    ys, xs = np.nonzero(hit)
    rows, cols = hit.shape
    y, x = ys.mean() / max(1, rows - 1), xs.mean() / max(1, cols - 1)
    v = "上" if y < 0.34 else ("下" if y > 0.66 else "中ほど")
    side = "左" if x < 0.34 else ("右" if x > 0.66 else "中央")
    return f"{side}の{v}"


def _span(spans: list[dict], t: float, worst: float, hit: np.ndarray) -> None:
    """違うコマを、近ければ前の所にまとめて足す。"""
    if spans and t - spans[-1]["to"] <= JOIN:
        s = spans[-1]
        s["to"] = t
        s["_hit"] |= hit
        if worst > s["worst"]:
            s["worst"], s["worst_at"] = worst, t
    else:
        spans.append({"from": t, "to": t, "worst": worst, "worst_at": t, "_hit": hit.copy()})


def _dark(im: np.ndarray) -> float:
    """字幕の帯の真ん中の、暗い画素の割合。"""
    w = im.shape[1]
    return float((im[BAND * BLOCK:, w // 5:w * 4 // 5] < DARK).mean())


def nudged(made: str | Path, ref: str | Path, start: float, end: float) -> bool:
    """start〜end 秒の違いが、同じ形がわずかにずれているだけか。1080p で描き直した見出しは字の間が 1〜5 画素ずれ、
    細い線の濃さも変わるが、見ても分からない（第1回で 14 か所の見出しがこれだった）。

    続く見出しとテロップは1つの違いにまとまるので、1コマではなく LOOK 秒ごとに見る。長く続く違いは人に見せる。"""
    if end - start > LONG:
        return False
    return all(_same_shape(made, ref, float(t)) for t in {*np.arange(start, end, LOOK), end})


def slipped(made: str | Path, ref: str | Path, start: float, end: float) -> bool:
    """start〜end 秒の違いが、映像が1コマ（1/30 秒）ずれているだけか（見出しのわずかなずれが重なっていてもよい）。

    小分けで焼く前の道具はカットの段で1コマ落とすことがあり、公開版の第1回は 31 分から後ろの映像が音より1コマ早い。
    見て分からないが、動いている手は違いに出る（22 か所が要確認になった）。音の時刻は sound が別に見る。"""
    s0 = max(1 / 30, start - STEP)   # 1コマ前も読めるように
    n = end - s0 + STEP
    for shift in (1 / 30, -1 / 30):
        shots = zip(_frames(made, STEP, s0, n), _frames(ref, STEP, s0, n), _frames(ref, STEP, s0 + shift, n), strict=False)
        seen = 0
        for i, (a, b, c) in enumerate(shots):
            at = s0 + i * STEP
            if min(float(blocks(a, x)[:BAND].max()) for x in (b, c)) > NEAR \
                    and not _same_shape(made, ref, at) and not _same_shape(made, ref, at, shift):
                break
            seen += 1
        else:
            if seen:
                return True
    return False


def _same_shape(made: str | Path, ref: str | Path, at: float, shift: float = 0.0) -> bool:
    import cv2

    from backend.program_package import patch
    k, w, h = 2, SIZE[0] * 2, SIZE[1] * 2
    a, b = (patch.gray(x, t, (w, h)) for x, t in ((made, at), (ref, at + shift)))
    if a is None or b is None:
        return False
    a, b = a.reshape(h, w), b.reshape(h, w)
    d = blocks(*(cv2.resize(x, SIZE, interpolation=cv2.INTER_AREA) for x in (a, b)))
    a, b = (cv2.GaussianBlur(x, (0, 0), 1.5) for x in (a, b))
    size, slip = BLOCK * k, SLIP * k
    for y, x in zip(*np.nonzero(d[:BAND] > SAME), strict=True):
        y0, x0 = y * size, x * size
        piece = a[y0:y0 + size, x0:x0 + size]
        near = b[max(0, y0 - slip):y0 + size + slip, max(0, x0 - slip):x0 + size + slip]
        if piece.std() < 2 or cv2.matchTemplate(near, piece, cv2.TM_CCOEFF_NORMED).max() < SHAPE:
            return False
    return True


def picture(made: str | Path, ref: str | Path, step: float = STEP) -> tuple[list[dict], dict]:
    """（絵の違う所の一覧, 字幕の帯のまとめ）。1つ = {from, to, where, worst, level}（秒は見本の時刻）。

    字幕の帯は、書体や行間が違うだけなら1行にまとめ（look）、片方にしか字幕が無い所だけを一覧（missing）にする。"""
    spans: list[dict] = []
    missing: list[dict] = []
    looks, n = [], 0
    for i, (a, b) in enumerate(zip(_frames(made, step), _frames(ref, step))):
        n += 1
        t, d = i * step, blocks(a, b)
        art, band = d[:BAND], d[BAND:]
        if art.max() > SAME:
            _span(spans, t, float(art.max()), d * (np.arange(len(d)) < BAND)[:, None] > SAME)
        if band.max() > SAME:
            looks.append(float(band.max()))
            if abs(_dark(a) - _dark(b)) > DARK_GAP:
                _span(missing, t, abs(_dark(a) - _dark(b)) * 100, d > SAME)
    for s in spans:
        s["where"] = where(s.pop("_hit"))
        s["worst"] = round(s["worst"], 1)
        s["level"] = "幅の中" if s["worst"] <= NEAR or nudged(made, ref, s["from"], s["to"]) \
            or slipped(made, ref, s["from"], s["to"]) else "要確認"
    for s in missing:
        s.pop("_hit")
        s.update(where="字幕の帯", worst=round(s["worst"], 1), level="要確認" if s["to"] > s["from"] else "幅の中")
    look = {"share": round(len(looks) / max(1, n), 3), "median": round(float(np.median(looks)), 1) if looks else 0.0}
    look["level"] = "一致" if look["median"] <= SAME else ("幅の中" if look["median"] <= NEAR else "要確認")
    return spans, {"look": look, "missing": missing}


def sound(made: str | Path, ref: str | Path, total: float) -> list[dict]:
    """音の時刻のずれと大きさの差。30 秒おきに測る。"""
    rows = []
    for at in np.arange(2.0, max(2.1, total - SOUND_WIN - 2.0), 30.0):
        a = compare.pcm(made, float(at), SOUND_WIN)
        b = compare.pcm(ref, max(0.0, float(at) - 1.0), SOUND_WIN + 2.0)
        la, lb = compare.level_db(a), compare.level_db(b[compare.RATE:compare.RATE + len(a)])
        corr, off = compare.match(a, b)
        shift = off - 1.0
        bad = abs(la - lb) > SOUND_DB or (corr > 0.5 and abs(shift) > SYNC) or (corr <= 0.5 and max(la, lb) > -45)
        rows.append({"at": round(float(at), 1), "shift": round(shift, 3), "corr": round(corr, 3),
                     "db": round(la - lb, 2), "level": "要確認" if bad else "一致"})
    return rows


def parts_of(spec: dict, total: float) -> list[tuple[str, float, float]]:
    """回の指定から、版の区切り（番組 OP・今回の OP・本編・お知らせ・ED）。"""
    from backend.program_package import remix
    tl = remix.timeline(spec)
    n = remix.notice_seconds(spec)
    ed = total - tl["ed"]
    out = [("番組 OP", 0.0, tl["program"]), ("今回の OP", tl["program"], tl["body"]), ("本編", tl["body"], ed)]
    if n:
        out.append(("お知らせ", ed, ed + n))
    return out + [("ED", ed + n, total)]


def decided(known: list[dict], pic: list[dict], band: dict) -> None:
    """見本の後に決めて変えた所を「決めた変更」にする。known は {part: 区切りの名前} か {look: true} と、必ず why（理由）。

    音と長さは対象にしない（画を変えても、変わってよい理由が無い）。"""
    for k in known:
        if not k.get("why") or bool(k.get("part")) == bool(k.get("look")):
            raise ValueError(f"repro_known は part か look の片方と why（理由）が要る: {k}")
        for x in [band["look"]] if k.get("look") else [x for x in [*pic, *band["missing"]] if x.get("part") == k["part"]]:
            if x["level"] == "要確認":
                x.update(level="決めた変更", why=k["why"])


def diff(made: str | Path, ref: str | Path, spec: dict | None = None) -> dict:
    t0 = time.time()
    a, b = compare.probe(made), compare.probe(ref)
    rows = [{"id": "size", "label": "大きさ", "made": f"{a['width']}x{a['height']}", "ref": f"{b['width']}x{b['height']}"},
            {"id": "duration", "label": "長さ（秒）", "made": round(a["duration"], 2), "ref": round(b["duration"], 2)}]
    rows[0]["level"] = "一致" if rows[0]["made"] == rows[0]["ref"] else "要確認"
    gap = abs(a["duration"] - b["duration"])
    rows[1]["level"] = "一致" if gap <= 0.05 else ("幅の中" if gap <= 0.2 else "要確認")
    (pic, band), snd = picture(made, ref), sound(made, ref, min(a["duration"], b["duration"]))
    if spec:
        parts = parts_of(spec, b["duration"])
        for x in [*pic, *band["missing"]]:
            x["part"] = next((n for n, s, e in parts if s <= x["worst_at"] < e), parts[-1][0])
    decided((spec or {}).get("repro_known") or [], pic, band)
    counts = {k: sum(r["level"] == k for r in [*rows, *pic, *snd, *band["missing"], band["look"]])
              for k in ("幅の中", "決めた変更", "要確認")}
    return {"made": Path(made).name, "ref": Path(ref).name, "numbers": rows, "picture": pic, "captions": band,
            "sound": snd, "counts": counts, "seconds": round(time.time() - t0, 1)}


def stills(made: str | Path, ref: str | Path, spans: list[dict], out: Path, limit: int = 40) -> list[Path]:
    """違う所のコマを、作った版（左）と見本（右）で並べて置く。"""
    out.mkdir(parents=True, exist_ok=True)
    done = []
    for s in sorted(spans, key=lambda s: -s["worst"])[:limit]:
        p = out / f"{s['worst_at']:07.1f}.jpg"
        t = f"{s['worst_at']:.3f}"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", t, "-i", str(made), "-ss", t, "-i", str(ref),
                        "-filter_complex", "[0:v]scale=960:540[a];[1:v]scale=960:540[b];[a][b]hstack",
                        "-frames:v", "1", "-q:v", "3", str(p)], check=True)
        done.append(p)
    return done


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="作り直した本編を、公開済みの見本の映像と全編で照らす")
    p.add_argument("made")
    p.add_argument("ref")
    p.add_argument("--spec")
    p.add_argument("--out")
    p.add_argument("--stills")
    a = p.parse_args(argv)
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8")) if a.spec else None
    r = diff(a.made, a.ref, spec)
    if a.out:
        Path(a.out).write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if a.stills:
        stills(a.made, a.ref, [s for s in r["picture"] if s["level"] == "要確認"], Path(a.stills))
    for x in r["numbers"]:
        print(f"{x['level']}  {x['label']}: {x['made']}（見本 {x['ref']}）")
    look = r["captions"]["look"]
    print(f"{look['level']}  字幕の見た目: 全体の {look['share']:.0%} で違う（差の真ん中 {look['median']}）")
    for x in [*r["picture"], *r["captions"]["missing"]]:
        print(f"{x['level']}  画 {x['from']:.1f}〜{x['to']:.1f} 秒 {x.get('part', '')} {x['where']} 差 {x['worst']}")
    for x in r["sound"]:
        if x["level"] != "一致":
            print(f"{x['level']}  音 {x['at']:.1f} 秒 ずれ {x['shift']} 秒・大きさ {x['db']:+} dB・一致度 {x['corr']}")
    print(f"幅の中 {r['counts']['幅の中']}・決めた変更 {r['counts']['決めた変更']}・要確認 {r['counts']['要確認']}（{r['seconds']} 秒で照らした）")
    return 1 if r["counts"]["要確認"] else 0


if __name__ == "__main__":
    sys.exit(main())
