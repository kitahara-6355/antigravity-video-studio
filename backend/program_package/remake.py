"""公開済みの回を raw から作り直し、公開版と全編で比べる（道具が壊れていないかの定期の確かめ）。

    python -m backend.program_package.remake <回のフォルダ> <結果の置き場>

- 足りない入力は Drive から自分で取ってくる（読み取り専用の鍵 ``ANTIGRAVITY_GOOGLE_TOKEN_JSON`` だけ）。
  - 回の入力（回の指定・固定・チャプター・曲・ED の下絵・直した部分・公開版）: フォルダの id は
    ``AVS_REMAKE_INPUTS_FOLDER_ID``。中の ``入力.json`` が、置き場ごとの名前を持つ
  - raw: ``AVS_RAW_DRIVE_FOLDER_ID`` の中の、収録ID のフォルダ
- AI は呼ばない（0円）。字幕は固定（lock.json）を使う
- 結果の置き場に書くのは ``比較.json`` と ``まとめ.md`` だけ。人の名前と字幕の文は入れない。動画は回のフォルダに残る

``入力.json`` の形::

    {"files": {"episode.json": "episode.json", "ref/公開版.mp4": "v72.mp4"}, "ref": "ref/公開版.mp4", "music": "曲"}

``files`` は「回のフォルダの中の場所 → Drive のフォルダの中の名前」。

終了コード: 0 = 合格 ／ 1 = 違いがある・門を通らない ／ 2 = 入力か鍵が足りない
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path

INPUTS_ENV = "AVS_REMAKE_INPUTS_FOLDER_ID"
MANIFEST = "入力.json"


class InputError(RuntimeError):
    """入力か鍵が足りない。"""


def _drive():
    from backend import raw_source
    from backend.services.google_oauth import GoogleAuthError, read_token_info
    try:
        info, _, _ = read_token_info()
        raw_source.check_read_only(info)
        return raw_source._build_drive()
    except (GoogleAuthError, ImportError) as e:
        raise InputError(f"Drive を読む鍵が使えません: {e}") from e


def _fetch(service, rows: dict[str, dict], name: str, dest: Path) -> None:
    """1つ落とす。大きさと md5 が Drive と合わなければ残さない。"""
    from backend import raw_source
    if name not in rows:
        raise InputError(f"回の入力のフォルダに {name} がありません")
    f = rows[name]
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        raw_source._download(service, f["id"], part)
        if part.stat().st_size != int(f.get("size") or 0) or (
                f.get("md5Checksum") and raw_source._md5_of(part) != f["md5Checksum"]):
            raise InputError(f"{name} の中身が Drive と合いません")
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)


def gather(folder: Path, env: Mapping[str, str], *, drive: Callable = _drive, fetch: Callable = _fetch) -> dict:
    """回のフォルダに足りない入力をそろえる。返り値は ``入力.json`` の中身。"""
    from backend import raw_source
    folder.mkdir(parents=True, exist_ok=True)
    book = folder / MANIFEST
    service, rows = None, {}

    def need():
        nonlocal service, rows
        if service is None:
            if not env.get(INPUTS_ENV):
                raise InputError(f"{INPUTS_ENV} が未設定です（回の入力を置いた Drive のフォルダの id）")
            service = drive()
            q = f"'{env[INPUTS_ENV]}' in parents and trashed = false"
            rows = {r["name"]: r for r in raw_source._list_files(service, q, "id, name, size, md5Checksum")}

    if not book.is_file():
        need()
        fetch(service, rows, MANIFEST, book)
    data = json.loads(book.read_text(encoding="utf-8"))
    for place, name in data["files"].items():
        dest = folder / place
        if folder.resolve() not in dest.resolve().parents:
            raise InputError(f"入力の置き場が回のフォルダの外です: {place}")
        if not dest.is_file():
            need()
            fetch(service, rows, name, dest)
    if not (folder / "raw.mp4").is_file():
        _raw(folder, env, drive)
    return data


def _raw(folder: Path, env: Mapping[str, str], drive: Callable) -> None:
    from backend import edit_job, media_concat, raw_source
    if not env.get(raw_source.FOLDER_ENV):
        raise InputError(f"{raw_source.FOLDER_ENV} が未設定です")
    rec = json.loads((folder / "episode.json").read_text(encoding="utf-8"))["recording"]
    service = drive()
    try:
        files = raw_source.list_videos(service, raw_source.find_folder(service, env[raw_source.FOLDER_ENV], rec))
        names = edit_job.pick_parts([f["name"] for f in files])
        by = {f["name"]: f for f in files}
        paths = raw_source.fetch_videos(service, [by[n] for n in names], folder / "raw")
    except (raw_source.FolderError, raw_source.FetchError) as e:
        raise InputError(str(e)) from e
    keep, _ = media_concat.unique(paths)
    media_concat.join(keep, folder / "raw.mp4")


def plain(diff: dict) -> dict:
    """人の名前と字幕の文を除いた比較（ファイルの名前・理由の文は入れない）。"""
    span = ("from", "to", "worst", "worst_at", "where", "level", "part")
    return {"counts": diff["counts"],
            "numbers": [{k: r.get(k) for k in ("id", "label", "made", "ref", "level")} for r in diff["numbers"]],
            "picture": [{k: r.get(k) for k in span} for r in diff["picture"]],
            "sound": [{k: v for k, v in r.items() if isinstance(v, int | float) or k == "level"} for r in diff["sound"]]}


def summary(result: dict) -> str:
    c = result.get("counts") or {}
    rows = [f"# 公開版との比較: {'合格' if result['ok'] else '違いあり'}", "",
            f"- 要確認 {c.get('要確認', '—')}・幅の中 {c.get('幅の中', '—')}・決めた変更 {c.get('決めた変更', '—')}",
            f"- 門: {result['gates_ok']} / {result['gates']} 合格" + (f"（公開の後に増えた点検で掛かった物: {'・'.join(result['late_checks'])}）" if result.get("late_checks") else ""),
            f"- 時間: 入力 {result['seconds']['inputs']} 秒・書き出し {result['seconds']['make']} 秒・比較 {result['seconds']['compare']} 秒"]
    look = [r for r in result.get("picture") or [] if r.get("level") == "要確認"]
    if look:
        rows += ["", "| 秒 | 場所 | 差 |", "|---|---|---|"]
        rows += [f"| {r['from']:.1f}〜{r['to']:.1f} | {r['part']}・{r['where']} | {r['worst']} |" for r in look[:40]]
    return "\n".join(rows) + "\n"


def run(folder: Path, out: Path, env: Mapping[str, str], *, make: Callable | None = None,
        compare: Callable | None = None, gather_: Callable = gather) -> int:
    from backend.program_package import auto, kai, repro
    t0 = time.time()
    data = gather_(folder, env)
    t1 = time.time()
    version = data.get("version", "remake")
    make = make or kai.run
    late: list[dict] = []
    with kai.alone(folder):
        try:
            note = make(folder, version, str(folder / data["music"]))
        except kai.KaiError:
            # 公開した後に増えた点検には、公開済みの回が掛かることがある。止めずに、掛かった点検の名前を結果に残す
            late = auto.excuse(folder, None, "公開済みの回の作り直し。公開した後に増えた点検")
            if not late:
                raise
            note = make(folder, version, str(folder / data["music"]))
    t2 = time.time()
    spec = json.loads((folder / "episode.json").read_text(encoding="utf-8"))
    made = folder / "out" / f"{spec['recording']}_{version}.mp4"
    ok = [bool(c["ok"]) for c in note["checks"]]
    result: dict = {"gates": len(ok), "gates_ok": sum(ok), "late_checks": sorted({x["check"] for x in late})}
    if made.is_file():
        result.update(plain((compare or repro.diff)(made, folder / data["ref"], spec)))
    result["ok"] = made.is_file() and all(ok) and not (result["counts"].get("要確認") or 0)
    result["seconds"] = {"inputs": round(t1 - t0), "make": round(t2 - t1), "compare": round(time.time() - t2)}
    out.mkdir(parents=True, exist_ok=True)
    (out / "比較.json").write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    text = summary(result)
    (out / "まとめ.md").write_text(text, encoding="utf-8")
    print(text)
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="公開済みの回を作り直して、公開版と全編で比べる")
    p.add_argument("folder", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args(argv)
    try:
        return run(a.folder, a.out, os.environ)
    except InputError as e:
        print(f"入力が足りません: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 — 自動実行の終了コードを決まった3つにする
        print(f"作り直せませんでした: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
