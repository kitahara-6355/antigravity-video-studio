"""曲を聞いて、番組 OP のどこから使うかを決める（AI を呼ばない・0円）。

番組 OP は最後に番組名が出る。曲の「山の入り」（音が大きくなって、そのまま続く所）が
番組名の出だしに重なるように、曲の使い始め（start）を決める。これまでは人が聞いて決めていた。

- ``analyze``: 曲の速さ（BPM）・拍・山の入りの候補を出す
- ``fit``: 番組の指定（backend/config/program/*.json）から番組名の出る時刻を読み、start を決める。
  ``--write AUDIO.json`` で remix の指定（op_music.start）に書く
- ``check``: 書き出した OP（または仕上げ版の頭）で、番組名の所で実際に音が上がっているかを測る

山の入りは拍に合わせる（いちばん近い音の立ち上がり）。曲の頭や終わりに近くて OP の長さが取れない山は使わない。

使い方（リポジトリ直下で）::

    python -m backend.program_package.music analyze 曲.m4a
    python -m backend.program_package.music fit 曲.m4a --program backend/config/program/美麗の書道対談.json [--write AUDIO.json]
    python -m backend.program_package.music shape 曲.mp3 --start 12.1 --program backend/config/program/美麗の書道対談.json
    python -m backend.program_package.music scan フルの曲.mp3 --program backend/config/program/美麗の書道対談.json
    python -m backend.program_package.music check 番組OP.mp4 --program backend/config/program/美麗の書道対談.json
    python -m backend.program_package.music plan AUDIO.json --program backend/config/program/美麗の書道対談.json --music-dir 曲の置き場

``plan`` は曲の台帳（backend/config/music.json）から remix の指定を丸ごと作る（OP・BGM・ED）。

本線（render_worker）も同じ台帳から BGM を引く（``mainline_bgm``）。曲をクラウドの作業場に持ってくるのは
``fetch``（Drive の 20_素材/共通 か 30_AVS_作業/番組資産/曲 から、台帳の file の名前で落とす・読み取り専用）::

    python -m backend.program_package.music fetch 曲の置き場
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

SR = 11025
HOP = 256            # 約 23 ミリ秒
WIN = 1024
FPS = SR / HOP
BEFORE, AFTER = 4.0, 4.0   # 山の入りは「前の4秒」と「後の4秒」の音の大きさを比べる
MIN_RISE_DB = 3.0          # これより小さい上がり方は山とみなさない
APART = 8.0                # 山の候補どうしの間隔
SNAP = 0.35                # 山の入りを、この範囲のいちばん強い立ち上がりに合わせる
CHECK_RISE_DB = 2.0        # 書き出した OP で、番組名の所の音がこれだけ上がっていれば合っている


class MusicError(RuntimeError):
    """曲が読めない・合う山が無い。"""


def read(path: str | Path, start: float = 0.0, seconds: float | None = None) -> np.ndarray:
    """音を 1 本（モノラル・11,025Hz）の数の列にする。"""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}"]
    if seconds is not None:
        cmd += ["-t", f"{seconds:.3f}"]
    cmd += ["-i", str(path), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode or not p.stdout:
        raise MusicError(f"音が読めません: {path}")
    return np.frombuffer(p.stdout, np.float32)


def _frames(x: np.ndarray) -> np.ndarray:
    n = 1 + max(0, (len(x) - WIN) // HOP)
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]
    return x[idx]


def loudness(x: np.ndarray) -> np.ndarray:
    """コマごとの音の大きさ（dB）。"""
    f = _frames(x)
    return 10 * np.log10(np.mean(f * f, axis=1) + 1e-10)


def onsets(x: np.ndarray) -> np.ndarray:
    """コマごとの音の立ち上がりの強さ（音の成分が増えた分）。"""
    mag = np.abs(np.fft.rfft(_frames(x) * np.hanning(WIN), axis=1))
    flux = np.maximum(0, np.diff(np.log1p(mag * 100), axis=0)).sum(axis=1)
    return np.concatenate([[0.0], flux])


def tempo(on: np.ndarray) -> float:
    """曲の速さ（BPM・60〜180）。立ち上がりの繰り返しの間隔から。"""
    o = on - on.mean()
    if not o.any():
        return 0.0
    lo, hi = int(FPS * 60 / 180), int(FPS * 60 / 60)
    ac = np.array([np.dot(o[:-k], o[k:]) for k in range(lo, hi + 1)])
    lag, div = lo + int(ac.argmax()), 1
    # 倍の遅さに聞き違えない: 半分の間隔でも同じくらい繰り返していれば、そちらを拍とする
    while (lag // (div * 2)) - 1 >= lo:
        h = lag // (div * 2) - lo
        if ac[max(0, h - 1):h + 2].max() < 0.6 * ac.max():
            break
        div *= 2
    return round(60 * FPS * div / lag, 1)


def _mean_db(db: np.ndarray, a: int, b: int) -> float:
    seg = db[max(0, a):max(0, b)]
    return float(10 * np.log10(np.mean(10 ** (seg / 10)))) if len(seg) else -100.0


def climaxes(db: np.ndarray, on: np.ndarray, top: int = 5) -> list[dict]:
    """山の入りの候補（時刻・上がり方 dB・その後の大きさ dB）。上がり方の大きい順。"""
    nb, na = int(BEFORE * FPS), int(AFTER * FPS)
    rise = np.full(len(db), -np.inf)
    for i in range(nb, len(db) - na):
        rise[i] = _mean_db(db, i, i + na) - _mean_db(db, i - nb, i)
    out: list[dict] = []
    order = np.argsort(rise)[::-1]
    for i in order:
        if rise[i] < MIN_RISE_DB or len(out) >= top:
            break
        if any(abs(i - c["_i"]) < APART * FPS for c in out):
            continue
        w = int(SNAP * FPS)
        j = max(0, i - w) + int(on[max(0, i - w):i + w + 1].argmax())  # いちばん近い強い立ち上がり（拍）へ
        out.append({"_i": int(i), "at": round(float(j / FPS), 2), "rise_db": round(float(rise[i]), 1),
                    "after_db": round(_mean_db(db, j, j + na), 1)})
    for c in out:
        del c["_i"]
    return out


def analyze(path: str | Path) -> dict:
    x = read(path)
    db, on = loudness(x), onsets(x)
    return {"duration": round(len(x) / SR, 2), "bpm": tempo(on), "climaxes": climaxes(db, on)}


def title_at(program: dict) -> float:
    """番組 OP の中で、番組名が出始める時刻。"""
    return len(program["slides"]) * program["slide_seconds"]


MAX_LEAD = 0.0  # 曲の頭を遅らせてよい秒。頭の無音は違和感が強い（2026-11-15 北原さん）ので既定は 0


def fit(analysis: dict, at: float, total: float) -> dict:
    """山の入りが OP の at 秒に来るような、曲の使い始め（start）。使える山のうち、上がり方がいちばん大きい物。"""
    # 山が番組名より早い曲は、頭に無音を足して遅らせる（start が負＝遅らせる秒。MAX_LEAD まで）
    ok = [c for c in analysis["climaxes"]
          if c["at"] - at >= -MAX_LEAD and max(0.0, c["at"] - at) + total <= analysis["duration"] + MAX_LEAD]
    if not ok:
        raise MusicError(f"番組名（{at:.1f}秒）に合わせられる山がありません。"
                         f"候補: {[c['at'] for c in analysis['climaxes']] or 'なし'}（曲の長さ {analysis['duration']}秒）")
    best = ok[0]
    return {"start": round(best["at"] - at, 2), "climax": best,
            "others": [{"start": round(c["at"] - at, 2), **c} for c in ok[1:]]}


def fit_or_head(path: str | Path, program: dict) -> dict:
    """OP の使い始め。山を番組名に合わせられなければ曲の頭から（無音は足さない）。"""
    from backend.program_package import opening
    try:
        f = fit(analyze(path), title_at(program), opening.length(program))
    except MusicError as e:
        return {"start": 0.0, "start_note": f"曲の頭から（{e}）"}
    return {"start": f["start"], "start_note": f"music が決めた（山の入り {f['climax']['at']}秒を番組名に合わせる）"}


# OP の曲の形の決まり（edit_standards S31。2026-11-15 北原さん「しっくりくる。これはルール化しても良い」）。
# 曲を単体で聞くと、静かに始まって育つ曲が良く聞こえるが、15秒の切り出しでは育つ途中を使うので映像の上で薄くなる。
SHAPE_HEAD_DB = 4.0    # 1秒目が、その15秒のふつう（1秒ごとの中央値）よりこれ以上小さいと「頭が薄い」
SHAPE_DIP_DB = 6.0     # 途中の1秒が、ふつうよりこれ以上小さいと「やせる」（終わりのフェードの分は見ない）
SHAPE_RISE_DB = 3.0    # 番組名の後 3.5 秒が、前 5 秒よりこれだけ大きければ「一段上がる」
SHAPE_FADE = 1.5
SHAPE_BEFORE, SHAPE_AFTER = 5.0, 3.5
SHAPE_TAME = 6.5       # 番組名の直前のこの秒数の中で静かになるのは「ため」。ただし後で元の厚さ以上に開くときだけ
SHAPE_OPEN_DB = -2.0   # 開いた後（番組名の後 3.5 秒）が、ための前の大きさからこれ以上小さくないこと


def _shape_of(db: np.ndarray, at: float, total: float) -> dict:
    n = int(total)
    sec = np.array([_mean_db(db, int(i * FPS), int((i + 1) * FPS)) for i in range(n)])
    med = float(np.median(sec))
    end = max(1, int(total - SHAPE_FADE))
    t0 = max(1, int(at - SHAPE_TAME))
    after = _mean_db(db, int(at * FPS), int((at + SHAPE_AFTER) * FPS))
    before_tame = _mean_db(db, 0, int(t0 * FPS))
    # ため→開く（桜色の形）: 番組名の直前で静かになり、番組名の後で、ための前と同じかそれ以上に開く
    opens = after - before_tame >= SHAPE_OPEN_DB
    body = np.concatenate([sec[:t0], sec[int(np.ceil(at)):end]]) if opens else sec[:end]
    idx = list(range(t0)) + list(range(int(np.ceil(at)), end)) if opens else list(range(end))
    k = int(body.argmin())
    head = float(sec[0] - med)
    dip = float(body[k] - med)
    tame = opens and float(sec[t0:int(at)].min() - med) <= -SHAPE_DIP_DB
    rise = after - _mean_db(db, int((at - SHAPE_BEFORE) * FPS), int(at * FPS))
    # 2026-11-18 北原さん: ため→開く を必須に（上位4本はため有り、上がり最大でもため無しは5位）
    ok = {"head": head > -SHAPE_HEAD_DB, "no_dip": dip > -SHAPE_DIP_DB, "rise": rise >= SHAPE_RISE_DB,
          "tame": bool(tame)}
    return {"head_db": round(head, 1), "dip_db": round(dip, 1), "dip_at": float(idx[k]), "rise_db": round(rise, 1),
            "tame": bool(tame), "ok": ok, "pass": all(ok.values())}


def shape(path: str | Path, start: float, at: float, total: float) -> dict:
    """曲を start 秒から total 秒使ったとき、OP の形の決まり3つ（頭から厚い・やせない・番組名で上がる）を満たすか。"""
    return {"start": round(start, 2), **_shape_of(loudness(read(path, start, total)), at, total)}


def scan(path: str | Path, at: float, total: float, step: float = 0.5, top: int = 3) -> list[dict]:
    """長い曲の中から、OP の形の決まりを満たす使い始めを探す。合格の物を上がり方の大きい順に（間隔 APART 以上）。"""
    db = loudness(read(path))
    dur = len(db) / FPS
    found: list[dict] = []
    s = 0.0
    while s + total <= dur:
        i = int(s * FPS)
        r = _shape_of(db[i:i + int(total * FPS) + 1], at, total)
        if r["pass"]:
            found.append({"start": round(s, 2), **r})
        s += step
    found.sort(key=lambda r: -r["rise_db"])
    out: list[dict] = []
    for r in found:
        if all(abs(r["start"] - o["start"]) >= APART for o in out):
            out.append(r)
        if len(out) >= top:
            break
    return out


def compare(base: str | Path, song: str | Path, start: float, out: str | Path, *, cut: float = 15.0,
            target_lufs: float = -18.1) -> Path:
    """聞き比べ用の1本: 仕上げ版の頭（base）の OP の音を曲に入れ替える。曲は start から cut 秒、target_lufs にそろえる
    （本編の声 -15.6 LUFS より 2.5 dB 小さい）。moov を先頭に置く（2026-11-15: 後ろにあった E2・L が Drive の
    プレビューで再生できなかった。本線の書き出しは前から +faststart）。"""
    out = Path(out)
    g = target_lufs - lufs(song, start, cut)
    fade = f"if(lt(t,{cut - 0.4:.2f}),0,if(lt(t,{cut:.2f}),(t-{cut - 0.4:.2f})/0.4,1))"
    graph = (f"[0:a]volume='{fade}':eval=frame[base];"
             f"[1:a]aresample=48000,volume={g:.1f}dB,afade=t=in:d=0.05,afade=t=out:st={cut - 1.5:.2f}:d=1.5,"
             "alimiter=limit=0.84:level=disabled[op];"
             # 本編は持ち上げない（level 既定の自動補正で v69 が +1.3 dB 大きくなった）。AAC の再エンコードで
             # 本編の山が 0 dBFS を超えるので、-2 dBFS で頭だけ抑える
             "[base][op]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.79:level=disabled:attack=1:release=50[a]")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(base), "-ss", f"{start:.3f}", "-t", f"{cut:.3f}",
                    "-i", str(song), "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)], check=True)
    return out


def lufs(path: str | Path, start: float = 0.0, seconds: float | None = None) -> float:
    """音の大きさ（統合ラウドネス、LUFS）。"""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-ss", f"{start:.3f}"]
    if seconds:
        cmd += ["-t", f"{seconds:.3f}"]
    cmd += ["-i", str(path), "-vn", "-af", "ebur128=framelog=quiet", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True, check=False).stderr
    vals = re.findall(r"I:\s+(-?[0-9.]+) LUFS", err)
    if not vals:
        raise MusicError(f"音の大きさが測れません: {path}")
    return float(vals[-1])


def match_voice(op: dict, voice_lufs: float, seconds: float) -> dict:
    """OP の曲の大きさを、本編の声の大きさ + match_voice_db にそろえる volume を決める（2026-11-15 北原さん:
    OP の曲が対談の声より明らかに大きく、そのまま本編に入ると聞き取りづらい）。"""
    target = voice_lufs + float(op["match_voice_db"])
    song = lufs(op["path"], max(0.0, float(op.get("start") or 0.0)), seconds)
    op["volume"] = round(10 ** ((target - song) / 20), 3)
    op["volume_note"] = f"声 {voice_lufs} LUFS に {op['match_voice_db']} dB でそろえた（曲 {song} LUFS）"
    return op


def check(path: str | Path, at: float, window: float = 2.5) -> dict:
    """書き出した OP で、at 秒の前後の音の大きさを比べる。上がっていれば合っている。"""
    x = read(path, max(0.0, at - window), 2 * window)
    db = loudness(x)
    mid = int(min(at, window) * FPS)
    rise = _mean_db(db, mid, len(db)) - _mean_db(db, 0, mid)
    return {"at": at, "rise_db": round(rise, 1), "ok": rise >= CHECK_RISE_DB}


LEDGER = Path(__file__).resolve().parents[1] / "config" / "music.json"
ROLES = {"op": "op_music", "bgm": "bgm", "ed": "ed_music"}


def load_ledger() -> dict:
    return json.loads(LEDGER.read_text(encoding="utf-8"))


def plan(program: dict, ledger: dict, music_dir: str | Path | None, quiet: list[list[float]] | None = None,
         body_seconds: float | None = None, roles: tuple[str, ...] | None = None) -> dict:
    """曲の台帳から、この番組の音の指定（remix の AUDIO.json）を作る。

    - OP: 台帳に start が無ければ、曲の山の入りを番組名の出だしに合わせる
    - BGM: 本編の全体に敷く。quiet（曲を止める区間・本編の秒）があれば、そこを避けて区間を分ける
    - 出どころ（source）の無い曲は使わない。provisional の曲は印を引き継ぐ（名前に「_仮曲入り」が付く）
    - roles を渡すと、その役（op・bgm・ed）だけを作る（本線は bgm だけ）
    """
    use = (ledger.get("programs") or {}).get(program["name"])
    if not use:
        raise MusicError(f"曲の台帳に番組「{program['name']}」がありません")
    out: dict = {"op_music": None, "bgm": None, "ed_music": None, "peak_db": ledger.get("peak_db", -1.5), "tracks": {}}
    for role, key in ROLES.items():
        r = use.get(role)
        if not r or (roles is not None and role not in roles):
            continue
        t = (ledger.get("tracks") or {}).get(r["track"])
        if not t:
            raise MusicError(f"曲の台帳に曲「{r['track']}」がありません（{role}）")
        if not (t.get("source") or "").strip():
            raise MusicError(f"出どころ（source）の無い曲は使いません: {t.get('title', r['track'])}")
        if not t.get("file"):
            raise MusicError(f"曲のファイルが決まっていません: {t['title']}（曲の台帳の tracks.{r['track']}.file）")
        if music_dir is None:
            raise MusicError("曲の置き場が分かりません（--music-dir か環境変数 AVS_MUSIC_DIR）")
        path = Path(music_dir) / t["file"]
        if not path.exists():
            raise MusicError(f"曲のファイルがありません: {path}")
        item = {k: v for k, v in r.items()
                if k != "track" and not k.endswith("_note") and v is not None}
        item.update(path=str(path), provisional=bool(t.get("provisional")))
        if role == "op" and r.get("start") is None:
            item.update(fit_or_head(path, program))
        if role == "bgm" and quiet:
            if body_seconds is None:
                raise MusicError("曲を止める区間を使うには本編の長さが要ります")
            item["ranges"] = bgm_ranges(body_seconds, quiet, float(item.get("fade", 3.0)))
        out[key] = item
        out["tracks"][role] = {k: t.get(k) for k in ("title", "artist", "source")}
        if t.get("ai_generated"):  # 公開のときに開示を考える印。控えまで運ぶ
            out["tracks"][role].update(ai_generated=True, made_with=t.get("made_with"))
    return out


def mainline_bgm(ledger: dict, music_dir: str | Path | None) -> dict:
    """本線（render_worker の最終レンダリング）が敷く BGM の指定。remix と同じ形（bgm だけ）。

    本線の動画には番組 OP も ED も無いので、台帳の ``mainline.program`` の番組の BGM を全体に敷く。
    曲が使えないときは理由つきの MusicError（本線はそれを記録に出して、曲なしで書き出す）。
    """
    name = (ledger.get("mainline") or {}).get("program")
    if not name:
        raise MusicError("曲の台帳に本線の番組（mainline.program）が書いてありません")
    spec = plan({"name": name}, ledger, music_dir, roles=("bgm",))
    if not spec["bgm"]:
        raise MusicError(f"曲の台帳の番組「{name}」に BGM がありません")
    return spec


# 曲を探す Drive の場所（「動画制作」の中）。20_素材 は北原さんが置く所、30_AVS_作業 は AI が置く所
DRIVE_PLACES = ("20_素材/共通", "30_AVS_作業/番組資産/曲")


def missing(ledger: dict, music_dir: str | Path) -> list[str]:
    """台帳の番組で使う曲のうち、置き場に無いファイルの名前。"""
    used = {r["track"] for p in (ledger.get("programs") or {}).values() for r in p.values()
            if isinstance(r, dict) and r.get("track")}
    names = sorted({t["file"] for k, t in (ledger.get("tracks") or {}).items() if k in used and t.get("file")})
    return [n for n in names if not (Path(music_dir) / n).exists()]


def fetch(ledger: dict, music_dir: str | Path, service=None, env=None) -> dict:
    """置き場に無い曲を Drive（DRIVE_PLACES・その下のフォルダも）から、台帳の file の名前で落とす。

    読み取り専用の鍵で読む（raw を読むのと同じ鍵）。同じ名前が 2 つあるときは、どちらか決めずに止まる。
    """
    import os

    from backend import raw_source as rs
    env = os.environ if env is None else env
    music_dir = Path(music_dir)
    music_dir.mkdir(parents=True, exist_ok=True)
    want = missing(ledger, music_dir)
    out: dict = {"dir": str(music_dir), "fetched": [], "not_found": [], "already": len(want) == 0}
    if not want:
        return out
    service = service or rs._build_drive()
    raw = env.get("AVS_RAW_DRIVE_FOLDER_ID")
    if not raw:
        raise MusicError("Drive の場所が分かりません（環境変数 AVS_RAW_DRIVE_FOLDER_ID）")
    base = (service.files().get(fileId=raw, fields="parents", supportsAllDrives=True).execute().get("parents") or [None])[0]
    todo, found = [], {}
    for place in ledger.get("drive") or DRIVE_PLACES:   # 無い場所は飛ばす（どこにも無ければ止まる）
        try:
            folder = base
            for name in place.split("/"):
                folder = rs.find_folder(service, folder, name)
            todo.append(folder)
        except rs.FolderError:
            continue
    if not todo:
        raise MusicError(f"Drive に曲の置き場がありません（{'・'.join(ledger.get('drive') or DRIVE_PLACES)}）")
    while todo:
        folder = todo.pop()
        todo += [f["id"] for f in rs.list_folders(service, folder)]
        for f in rs._list_files(service, f"'{folder}' in parents and trashed = false "
                                         f"and mimeType != '{rs.FOLDER_MIME}'", "id, name, md5Checksum"):
            if f["name"] in want:
                found.setdefault(f["name"], []).append(f)
    for name in want:
        hits = found.get(name) or []
        if len({h.get("md5Checksum") for h in hits}) > 1:
            raise MusicError(f"Drive に「{name}」が中身ちがいで {len(hits)} つあります。1 つにしてください")
        if not hits:
            out["not_found"].append(name)
            continue
        dest = music_dir / name
        part = dest.with_name(dest.name + ".part")
        rs._download(service, hits[0]["id"], part)
        if hits[0].get("md5Checksum") and rs._md5_of(part) != hits[0]["md5Checksum"]:
            part.unlink(missing_ok=True)
            raise MusicError(f"落とした「{name}」の中身が Drive と合いません")
        part.replace(dest)
        out["fetched"].append(name)
    return out


# AI で作った曲を公開に使う条件（2026-11-14 一次情報で確認）:
# - 法人の Workspace: サービス固有規約 12.12 で生成物は顧客のデータ・Google は権利を主張しない、12.4 に商用の制限なし、
#   12.10 の補償の対象に Google Vids（有料の契約のみ）
# - 個人（Google AI Pro）: Google 利用規約（2026-07-30 版）で Google は生成物の所有権を主張しない・商用の制限なし。
#   ただし補償は無く、持ち主は作った個人。法人の動画に使うには、作った人から法人への利用許諾の控え（transfer）を残す
#   （info@ の Workspace では Vids が使えないため、2026-11-14 時点は個人で作る — 北原さん）
AI_CLEAR_DOMAINS = ("kitahara-birei.com",)
AI_PUBLISH_TODO = ("AI で作った曲が入っている。投稿のときに YouTube の「改変・合成コンテンツ」を「はい」にする"
                   "（YouTube ヘルプ 14328491 で「AI で作った音楽」は開示が要る例）")


def _clear_ok(t: dict, account: str | None, transfer: str | None = None) -> None:
    if not t.get("ai_generated") or (account or "").rsplit("@", 1)[-1] in AI_CLEAR_DOMAINS:
        return
    if not (account or "").strip():
        raise MusicError("AI で作った曲は、作ったアカウント（--account）を書いてから公開に使う")
    if not (transfer or t.get("transfer") or "").strip():
        raise MusicError(f"個人のアカウント（{account}）で作った曲を法人の動画に使うには、作った人から法人への"
                         "利用許諾の控え（--transfer、例「2026-11-14 北原（作った人）が美麗書院に利用を許諾・チャット」）が要る")


def clear_track(ledger: dict, key: str, cleared: str, transfer: str | None = None) -> dict:
    """使ってよい根拠を書いて、仮の曲を公開に使える曲にする。AI で作った曲は、法人のアカウントで作った物か、
    個人で作って法人への利用許諾の控え（transfer）がある物だけ。"""
    t = (ledger.get("tracks") or {}).get(key)
    if not t:
        raise MusicError(f"曲の台帳に曲「{key}」がありません")
    if not cleared.strip():
        raise MusicError("使ってよい根拠（--cleared）を書いてください")
    _clear_ok(t, t.get("account"), transfer)
    t.update(cleared=cleared.strip(), provisional=False)
    if (transfer or "").strip():
        t["transfer"] = transfer.strip()
    t["indemnified"] = (t.get("account") or "").rsplit("@", 1)[-1] in AI_CLEAR_DOMAINS if t.get("ai_generated") else None
    return t


def extract_audio(video: str | Path, dest: str | Path) -> Path:
    """Vids で書き出した mp4 から音だけを取り出す（mp3・質は高め）。映像は使わない。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise MusicError(f"同じ名前のファイルがもうあります: {dest}（別の名前にする。前の曲は消さない）")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-vn", "-c:a", "libmp3lame", "-q:a", "2",
                    str(dest)], check=True)
    return dest


def add_track(ledger: dict, key: str, *, title: str, file: str, source: str, by: str, artist: str | None = None,
              ai_generated: bool = False, made_with: str | None = None, prompt: str | None = None,
              cleared: str | None = None, today: str | None = None, account: str | None = None,
              original: str | None = None, transfer: str | None = None) -> dict:
    """曲を台帳に足す（人が作った・選んだ曲の控え）。

    Vids などで作った曲は ai_generated と、作った道具・指示文（prompt）を残す。指示文が資産になる。
    使ってよい根拠（cleared）を書くまでは provisional（公開に使わない・名前に「_仮曲入り」が付く）。
    """
    import datetime as dt
    if not re.fullmatch(r"[a-z0-9_]+", key):
        raise MusicError(f"曲の名前（key）は半角の小文字・数字・_ だけ: {key}")
    if key in (ledger.get("tracks") or {}):
        raise MusicError(f"同じ名前の曲がもうあります: {key}（別の名前で足す。前の曲は消さない）")
    if not source.strip() or not by.strip():
        raise MusicError("出どころ（--source）と、足した人（--by）を書いてください")
    if ai_generated and not ((made_with or "").strip() and (prompt or "").strip()):
        raise MusicError("AI で作った曲は、作った道具（--made-with）と指示文（--prompt）を残してください")
    t = {"title": title, "artist": artist, "source": source, "file": file, "provisional": not (cleared or "").strip(),
         "added": {"by": by, "on": today or dt.date.today().isoformat()}}
    if ai_generated:
        t.update(ai_generated=True, made_with=made_with, prompt=prompt)
        if account:
            t["account"] = account
        if original:  # Vids の書き出し（mp4）の置き場。指示文と並ぶ資産
            t["original"] = original
        if (transfer or "").strip():
            t["transfer"] = transfer.strip()
        if (cleared or "").strip():
            _clear_ok(t, account, transfer)
    if (cleared or "").strip():
        t["cleared"] = cleared.strip()
    ledger.setdefault("tracks", {})[key] = t
    return t


def bgm_ranges(body_seconds: float, quiet: list[list[float]], fade: float = 3.0) -> list[list[float]]:
    """本編のうち BGM を敷く区間。quiet の区間（揮毫など、曲を止めたい所）を避ける。短すぎる切れ端は捨てる。"""
    out, t = [], 0.0
    for a, b in sorted(quiet):
        if a - t > 2 * fade + 4:
            out.append([round(t, 2), round(a, 2)])
        t = max(t, b)
    if body_seconds - t > 2 * fade + 4:
        out.append([round(t, 2), round(body_seconds, 2)])
    return out


def main(argv: list[str] | None = None) -> int:
    from backend.program_package import opening
    p = argparse.ArgumentParser(description="曲を聞いて、番組 OP のどこから使うかを決める")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("add", help="曲を台帳に足す（Vids で作った曲は --ai と指示文つき）")
    s.add_argument("key")
    for flag in ("--title", "--file", "--source", "--by"):
        s.add_argument(flag, required=True)
    for flag in ("--artist", "--made-with", "--prompt", "--cleared", "--ledger", "--account", "--original", "--transfer"):
        s.add_argument(flag)
    s.add_argument("--ai", action="store_true")
    s.add_argument("--from-video", help="Vids で書き出した mp4。音だけ取り出して --music-dir に --file の名前で置く")
    s.add_argument("--music-dir")
    s = sub.add_parser("clear", help="使ってよい根拠を書いて、仮の曲を公開に使える曲にする")
    s.add_argument("key")
    s.add_argument("--cleared", required=True)
    s.add_argument("--transfer", help="個人で作った曲を法人で使う利用許諾の控え")
    s.add_argument("--ledger")
    s = sub.add_parser("compare", help="聞き比べ用の1本を作る（仕上げ版の頭の OP の音を曲に入れ替える）")
    s.add_argument("base")
    s.add_argument("song")
    s.add_argument("--start", type=float, default=0.0)
    s.add_argument("--out", required=True)
    for name in ("shape", "scan"):
        s = sub.add_parser(name, help="OP の曲の形の決まり（頭から厚い・やせない・番組名で上がる）を測る"
                           if name == "shape" else "長い曲から、OP の形の決まりを満たす使い始めを探す")
        s.add_argument("path")
        s.add_argument("--program", required=True)
        if name == "shape":
            s.add_argument("--start", type=float, default=0.0)
    for name in ("analyze", "fit", "check", "plan", "fetch"):
        s = sub.add_parser(name)
        s.add_argument("path", help="曲（plan のときは書き出す AUDIO.json・fetch のときは曲の置き場）")
        if name == "plan":
            s.add_argument("--music-dir")
        if name not in ("analyze", "fetch"):
            s.add_argument("--program", required=True)
        if name == "fit":
            s.add_argument("--write", help="remix の指定（AUDIO.json）の op_music.path と start を書き換える")
    a = p.parse_args(argv)
    try:
        if a.cmd == "clear":
            where = Path(a.ledger) if a.ledger else LEDGER
            ledger = json.loads(where.read_text(encoding="utf-8"))
            t = clear_track(ledger, a.key, a.cleared, a.transfer)
            where.write_text(json.dumps(ledger, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(json.dumps({a.key: t}, ensure_ascii=False, indent=1))
            return 0
        if a.cmd == "add":
            where = Path(a.ledger) if a.ledger else LEDGER
            ledger = json.loads(where.read_text(encoding="utf-8"))
            t = add_track(ledger, a.key, title=a.title, file=a.file, source=a.source, by=a.by, artist=a.artist,
                          ai_generated=a.ai, made_with=a.made_with, prompt=a.prompt, cleared=a.cleared,
                          account=a.account, original=a.original or a.from_video, transfer=a.transfer)
            if a.from_video:  # 台帳の確かめが通ってから音を取り出す
                import os
                d = a.music_dir or os.environ.get("AVS_MUSIC_DIR")
                if not d:
                    raise MusicError("曲の置き場が分かりません（--music-dir か環境変数 AVS_MUSIC_DIR）")
                extract_audio(a.from_video, Path(d) / a.file)
            where.write_text(json.dumps(ledger, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(json.dumps({a.key: t}, ensure_ascii=False, indent=1))
            return 0
        if a.cmd == "compare":
            print(compare(a.base, a.song, a.start, a.out))
            return 0
        if a.cmd == "analyze":
            print(json.dumps(analyze(a.path), ensure_ascii=False, indent=1))
            return 0
        if a.cmd == "fetch":
            r = fetch(load_ledger(), a.path)
            print(json.dumps(r, ensure_ascii=False, indent=1))
            return 1 if r["not_found"] else 0
        program = opening.load(a.program)
        if a.cmd == "plan":
            import os
            ledger = load_ledger()
            spec = plan(program, ledger, a.music_dir or os.environ.get("AVS_MUSIC_DIR"))
            Path(a.path).write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(json.dumps(spec, ensure_ascii=False, indent=1))
            return 0
        if a.cmd in ("shape", "scan"):
            at, total = title_at(program), opening.length(program)
            r = shape(a.path, a.start, at, total) if a.cmd == "shape" else scan(a.path, at, total)
            print(json.dumps(r, ensure_ascii=False, indent=1))
            return 0 if (r["pass"] if a.cmd == "shape" else r) else 1
        if a.cmd == "check":
            r = check(a.path, title_at(program))
            print(json.dumps(r, ensure_ascii=False))
            return 0 if r["ok"] else 1
        r = fit(analyze(a.path), title_at(program), opening.length(program))
        print(json.dumps(r, ensure_ascii=False, indent=1))
        if a.write:
            w = Path(a.write)
            spec = json.loads(w.read_text(encoding="utf-8")) if w.exists() else {"op_music": None, "bgm": None}
            spec["op_music"] = {"volume": 0.9, "fade_out": 1.5, "provisional": True, **(spec.get("op_music") or {}),
                                "path": str(a.path), "start": r["start"],
                                "start_note": f"music fit が決めた（山の入り {r['climax']['at']}秒を番組名に合わせる）"}
            w.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except MusicError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
