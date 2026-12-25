"""本編の貼り付け用（タイトル・説明・タグ）を、番組の型と回の指定から作る（D17・AI なし・0円）。

第1回は ``本編_貼り付け用_久木田回.txt`` を手で書いた。第2回の下書きは「美麗書院【仮】（第1回の概要欄の定型を
ここに写す）」のまま残り、音楽の表記も無かった。型（番組の指定の ``description``）に第1回の頭・ゲストの紹介・
揮毫の一文・プレゼント・音楽の表記・タイトルの番号を置き、回ごとに人が書くのは ``post`` だけにする::

    "post": {"title": "…（番号は型が足す）", "summary": "話の要約（1〜3行）", "intro": "ゲストの紹介（〜の）",
             "word": "一生懸命", "word_kind": "座右の銘", "call": "上野", "hashtags": ["#一生懸命"], "tags": ["上野雅巳", …]}

チャプターは本編のチャプターに OP の長さを足した物（飾りの章の見出しと同じ計算）。音楽は曲の台帳の credit
（BGMer の曲は「BGMer https://bgmer.net」）。プレゼントは ED の指定（gift_title があれば・公開日・締切の日数）と post.call（呼び名）から。

確かめ: 書いていない所・【仮】【未定】が残っていない・タイトル 100 字以内・説明 5000 バイト以内・``<`` ``>`` 無し・
チャプターが YouTube の決まりに合う・使う曲に表記がある。

使い方（リポジトリ直下で）::

    python -m backend.program_package.description 回のフォルダ [--duration 本編の秒] [--out 本編_貼り付け用.txt]

終了コード: 0 = そのまま貼れる、2 = 直す所あり（一覧を出す）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from backend.program_package import chapters as ch

TITLE_MAX = 100
DESCRIPTION_MAX_BYTES = 5000
PLACEHOLDER = re.compile(r"【(仮|未定)】|\{[a-z_]+\}")
POST_KEYS = ("title", "summary", "intro", "word", "word_kind")
ROLE_LABEL = {"op": "OP", "ed": "ED", "bgm": "本編"}


def stamp(t: float) -> str:
    t = round(t)
    h, rest = divmod(t, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def episode_number(spec: dict) -> int | None:
    m = re.search(r"(\d+)", str((spec.get("title") or {}).get("episode") or spec.get("episode") or ""))
    return int(m.group(1)) if m else None


def credit_of(track: dict | None) -> str | None:
    if not track:
        return None
    if track.get("credit"):
        return track["credit"]
    if track.get("artist") == "BGMer":
        return "BGMer https://bgmer.net"
    return None


def music_lines(program_name: str, ledger: dict) -> tuple[list[str], list[str]]:
    """音楽の表記（同じ表記の役はまとめる: OP・ED：…）と、表記の無い曲。"""
    roles = (ledger.get("programs") or {}).get(program_name) or {}
    by_credit: dict[str, list[str]] = {}
    missing = []
    for role in ("op", "ed", "bgm"):
        r = roles.get(role)
        if not r:
            continue
        t = (ledger.get("tracks") or {}).get(r.get("track"))
        c = credit_of(t)
        if c is None:
            missing.append(f"{ROLE_LABEL[role]} の曲（{(t or {}).get('title', r.get('track'))}）の表記が曲の台帳に無い（credit）")
            continue
        by_credit.setdefault(c, []).append(ROLE_LABEL[role])
    return [f"{'・'.join(labels)}：{c}" for c, labels in by_credit.items()], missing


def default_title(spec: dict, template: dict) -> str:
    """タイトルが空の回に入れておく1つ。材料（見出し・ゲスト・書いた言葉）がそろわなければ空。"""
    guest_pop = next((p for p in (spec.get("name_pops") or [])[1:]), {})
    got = {"tag": (spec.get("title") or {}).get("tag"), "guest": guest_pop.get("name"),
           "word": (spec.get("post") or {}).get("word")}
    form = template.get("title_default")
    return form.format(**got) if form and all(got.values()) else ""


def build(spec: dict, template: dict, program_name: str, ledger: dict, op_len: float,
          body_chapters: list[tuple[int, str]], duration: float | None = None) -> dict:
    """{text, title, problems}。"""
    post = spec.get("post") or {}
    problems = [f"post.{k} が書いていない" for k in POST_KEYS if not str(post.get(k) or "").strip()]
    n = episode_number(spec)
    if n is None:
        problems.append("回の番号（title.episode の「第N回」）が無い")
    guest_pop = next((p for p in (spec.get("name_pops") or [])[1:]), {})
    guest = guest_pop.get("name") or (spec.get("title") or {}).get("guest") or ""
    nth = (template.get("nth") or {}).get(str(n)) or (template.get("nth") or {}).get("default", "第{n}回").format(n=n)

    title = str(post.get("title") or "").strip()
    suffix = template.get("title_suffix", "").format(n=n)
    if title and suffix and suffix not in title:
        title = f"{title}{suffix}"

    lines = [template["head"], template["guest_line"].format(nth=nth, intro=post.get("intro", ""), guest=guest), ""]
    if post.get("summary"):
        lines += [str(post["summary"]).strip()]
    lines += [template["closing_line"].format(word_kind=post.get("word_kind", ""), word=post.get("word", "")), ""]
    e = spec.get("ending") or {}
    if e.get("gift_title"):
        from backend.program_package import episode as ep
        deadline = ep.deadline_text(e).removesuffix("まで")
        call = post.get("call") or (guest.split() or [""])[0]
        if not post.get("call"):
            problems.append("post.call（プレゼントの文の呼び名「〇〇先生」）が書いていない")
        lines += [template["gift"].format(call=call, word=post.get("word", ""), deadline=deadline), ""]

    chapters = [(0, spec.get("op_chapter") or "番組オープニング")] + [(round(t + op_len), s) for t, s in body_chapters]
    lines += ["▼チャプター", *[f"{stamp(t)} {s}" for t, s in chapters], ""]
    if duration:
        problems += [f"チャプター: {p}" for p in ch.problems(chapters, duration)]
    if guest:
        lines += ["▼ゲスト", f"{guest}（{'／'.join(guest_pop.get('lines') or [])}）", ""]
    music, missing = music_lines(program_name, ledger)
    problems += missing
    if music:
        lines += ["▼音楽", *music, ""]
    tags_h = list(dict.fromkeys([*(template.get("fixed_hashtags") or []), *(post.get("hashtags") or [])]))
    if tags_h:
        lines += [" ".join(h if h.startswith("#") else f"#{h}" for h in tags_h)]
    description = "\n".join(lines).rstrip() + "\n"
    tags = list(dict.fromkeys([*(template.get("fixed_tags") or []), *(post.get("tags") or [])]))

    if len(title) > TITLE_MAX:
        problems.append(f"タイトルが {len(title)} 字（{TITLE_MAX} 字まで）")
    if len(description.encode("utf-8")) > DESCRIPTION_MAX_BYTES:
        problems.append(f"説明が {len(description.encode('utf-8'))} バイト（{DESCRIPTION_MAX_BYTES} まで）")
    for label, s in (("タイトル", title), ("説明", description), ("タグ", ", ".join(tags))):
        if "<" in s or ">" in s:
            problems.append(f"{label}に < か > がある（YouTube が受け付けない）")
        left = PLACEHOLDER.findall(s)
        if left:
            problems.append(f"{label}に書いていない所が残っている")
    if len(", ".join(tags)) > 500:
        problems.append("タグが合わせて 500 字を超える")
    text = f"■ タイトル\n{title}\n\n■ 説明\n{description}\n■ タグ\n{', '.join(tags)}\n"
    return {"text": text, "title": title, "description": description, "tags": tags, "problems": problems}


def for_folder(folder: Path, duration: float | None = None) -> dict:
    """回のフォルダ（kai の決まった名前）から作る。"""
    from backend.program_package import episode as ep
    from backend.program_package import kai
    from backend.program_package import music as mu
    spec = kai.resolve(json.loads((folder / kai.SPEC_NAME).read_text(encoding="utf-8")), folder)
    program = json.loads(Path(spec["program"]).read_text(encoding="utf-8"))
    ledger = json.loads(mu.LEDGER.read_text(encoding="utf-8"))
    body = ch.parse(Path(spec["package"]).read_text(encoding="utf-8"))
    return build(spec, program["description"], program["name"], ledger, ep.op_length(spec), body, duration)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="本編の貼り付け用（タイトル・説明・タグ）を作る")
    ap.add_argument("folder", type=Path)
    ap.add_argument("--duration", type=float, help="本編（投稿用）の秒。チャプターが長さを超えないか見る")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    r = for_folder(a.folder, a.duration)
    out = a.out or a.folder / "out" / "本編_貼り付け用.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(r["text"], encoding="utf-8")
    print(f"作った: {out}")
    for p in r["problems"]:
        print(f"直す所: {p}")
    return 2 if r["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
