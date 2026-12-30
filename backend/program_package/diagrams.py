"""説明の絵（書道の図）を、対談の話に合わせて差し込みの候補に出す（AI を呼ばない・0円）。

- 絵の表（番号・題名・使う場面の言葉・絵の中の文字・書道家の確認 …）を ``backend/config/diagrams.json`` に写し、
  字幕に「使う場面の言葉」が出た所で、差し込み（inserts）の候補にする。入るのは人が承認した分だけ
- **書道家の確認が要る絵は、確認が済むまで候補に出さない。** 話に出たときだけ「確認待ち」として理由と一緒に知らせる
  （その回で使いたい数枚だけを見てもらえばよい）。承認の後に「要」に戻った絵は、書き出しで止まる
- 言葉の拾いすぎを防ぐ。「はね」は「僕はね」に、「のど」は「文字のどこ」に、「額」は「金額」に当たる。
  それだけでは話題と言えない言葉は、同じ絵のほかの言葉が近くに出たときだけ拾う

絵（PNG・透明 1920x1080）は公開リポジトリに置かず、素材の置き場（--materials-root）の ``diagrams/`` に置く。

    python -m backend.program_package.diagrams import 絵の表.csv --png 絵の置き場
    python -m backend.program_package.diagrams list
    python -m backend.program_package.inserts propose SPEC.json --captions LOCK.json --map 地図.json \\
        --diagrams --materials-root 素材の置き場
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "backend" / "config" / "diagrams.json"
FOLDER = "diagrams"
DIR = "/mnt/project-files/outputs/setsumei_zu"   # 絵の置き場（この中の diagrams/）。公開リポジトリの外
DIR_ENV = "AVS_DIAGRAMS_DIR"

NEAR = 20.0            # ほかの言葉がこの秒数以内に出ていれば、その絵の話とみなす
CRAFT = "筆墨硯鋒穂毛紙款印書画漉楮腕鉤軸巻冊額"   # 書の道具・作品の字。2 文字以上でこれを含む言葉は、それだけで拾う
SPECIAL = {"半切", "にじみ止め", "落潮", "左はらい", "右はらい", "永字八法", "波磔", "蚕頭燕尾", "万葉仮名", "風帯",
           "はんこの種類", "白文", "朱文", "採煙", "油煙", "煤", "楮", "灰乾燥", "簀桁", "ねべし", "板干し", "糸じめ", "ねりまぜ"}
WEAK = {"新聞紙"}   # 書の字を含むが、ふだんの話にも出る言葉
PAPER = (246, 239, 224)
PAD = 52
OK_EXPERT = ("not_needed", "confirmed")
KANJI = r"[\u4e00-\u9fff々]"


class DiagramError(RuntimeError):
    """表が読めない・絵がそろわない。"""


def norm(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or "")).lower()


# ---- 言葉 ----

def _kana(word: str) -> bool:
    return not re.search(KANJI, word)


def strong(word: str) -> bool:
    """その言葉だけで、この絵の話だと言えるか。"""
    w = norm(word)
    return w in SPECIAL or (len(w) >= 2 and w not in WEAK and any(c in CRAFT for c in w))


def says(text: str, word: str) -> bool:
    """字幕にその言葉があるか。漢字 1 文字は、ほかの漢字とくっついた語（金額・毛筆）と「ご縁」を数えない。"""
    t, w = norm(text), norm(word)
    if len(w) == 1 and not _kana(w):
        return bool(re.search(rf"(?<!{KANJI})(?<![ごお]){re.escape(w)}(?!{KANJI})", t))
    return w in t


def support(src: dict, word: str) -> tuple[set[str], set[str]]:
    """弱い言葉を支える、同じ絵のほかの言葉（漢字入り・かなだけ）。"""
    w = norm(word)
    parts = [norm(p) for s in src["keywords"] + src.get("labels", []) for p in re.split(r"[・（）()、。「」]", s)]
    near = {p for p in parts if p and p != w and (len(p) >= 2 or p in CRAFT)}
    near |= {c for p in parts for c in p if c in "筆墨硯紙" and c != w}
    return {p for p in near if not _kana(p)}, {p for p in near if _kana(p)}


def mentions(captions: list[dict], word: str, src: dict) -> list[int]:
    """この絵の話として、その言葉が出た字幕。"""
    out = []
    kanji, kana = support(src, word)
    only_kana = _kana(norm(word))
    for i, c in enumerate(captions):
        if not says(c["text"], word):
            continue
        if not strong(word):
            around = " ".join(o["text"] for o in captions if o["end"] >= c["start"] - NEAR and o["start"] <= c["end"] + NEAR)
            k = [p for p in kanji if says(around, p) and not (only_kana and len(p) < 2)]
            if not k and sum(says(around, p) for p in kana) < 2:
                continue
        out.append(i)
    return out


def words_near(captions: list[dict], i: int, src: dict) -> int:
    """その字幕のまわりに、この絵の言葉がいくつ出ているか。同じ所に何枚も当たったとき、いちばん合う絵を先にする。"""
    c = captions[i]
    around = " ".join(o["text"] for o in captions if o["end"] >= c["start"] - 5 and o["start"] <= c["end"] + 5)
    return len({norm(w) for w in src["keywords"] + src.get("labels", []) if says(around, w)})


# ---- 一覧 ----

def pixels_sha(path: Path) -> str:
    """絵の中身（画素）の鍵。共有フォルダに置くと PNG に出どころの記録が足されてファイルの中身が変わるので、画素で比べる。"""
    with Image.open(path) as im:
        return hashlib.sha256(f"{im.size}".encode() + im.convert("RGBA").tobytes()).hexdigest()


def unusable(d: dict) -> str | None:
    if d.get("expert") not in OK_EXPERT:
        return f"書道家の確認待ち（{d.get('check') or '絵の全体'}）"
    if d["expert"] == "confirmed" and not (d.get("expert_by") and d.get("expert_at")):
        return "書道家の確認が済んだ印はあるが、だれがいつ確かめたかが無い"
    if not d.get("sources"):
        return "出典が無い"
    return None


def load(path: Path = CATALOG) -> list[dict]:
    rows = json.loads(path.read_text(encoding="utf-8"))["diagrams"]
    return [{**d, "kind": "diagram", "file": f"{FOLDER}/{d['file']}"} for d in rows]


def stale(source: dict, path: Path = CATALOG) -> str | None:
    """案に入っている絵が、今の一覧でも使えるか。使えないならその理由。"""
    now = next((d for d in load(path) if d["id"] == source.get("id")), None)
    return "一覧に無い" if now is None else unusable(now)


def _split(cell: str) -> list[str]:
    return [p.strip() for p in (cell or "").split("｜") if p.strip()]


def from_table(values: list[list[str]], png: Path, old: list[dict] | None = None) -> list[dict]:
    """絵の表（1行目が見出し）から一覧を作る。確認の欄は「不要」と「済」だけを使ってよい物とする。

    「済」には、だれがいつ確かめたかが要る（表の「確認した人」「書道家が確認した日」。無ければ前の一覧から引き継ぐ）。
    """
    head = values[0]
    before = {d["id"]: d for d in old or []}
    out = []
    for row in values[1:]:
        r = dict(zip(head, [*row, *[""] * (len(head) - len(row))]))
        if not r["番号"].strip():
            continue
        name = Path(r["ファイル名"]).stem + ".png"
        if not (png / name).exists():
            raise DiagramError(f"絵がありません: {name}")
        with Image.open(png / name) as im:
            if im.size != (1920, 1080) or im.mode != "RGBA":
                raise DiagramError(f"{name} は透明の 1920x1080 ではありません（{im.size} {im.mode}）")
        cell = r["書道家の確認"].strip()
        d = {"id": f"zu{int(r['番号']):02d}", "title": r["題名"], "group": r["分類"], "file": name,
             "sha256": pixels_sha(png / name),
             "keywords": _split(r["使う場面の言葉"]), "labels": _split(r["絵の中の文字"]),
             "seconds": float(r["秒数の目安"]), "sources": [u for u in (r["出典URL1"], r["出典URL2"]) if u],
             "expert": {"不要": "not_needed", "済": "confirmed"}.get(cell, "needed"),
             "check": r["確認してほしい所"], "note": r["注意"]}
        if d["expert"] == "confirmed":
            prev = before.get(d["id"], {})
            d["expert_by"] = r.get("確認した人") or prev.get("expert_by", "")
            d["expert_at"] = r.get("書道家が確認した日") or prev.get("expert_at", "")
        out.append(d)
    return out


# ---- 絵 ----

def paper(pic: Image.Image, size: tuple[int, int]) -> Image.Image:
    """透明の絵を、明るい紙の色の板に載せる（線が細い墨色なので、暗い画の上では読めない）。

    余白を切り、板いっぱいに大きくする。"""
    out = Image.new("RGB", size, PAPER)
    box = pic.getchannel("A").getbbox()
    if not box:
        raise DiagramError("何も描かれていない絵です")
    pic = pic.crop(box)
    k = min((size[0] - 2 * PAD) / pic.width, (size[1] - 2 * PAD) / pic.height)
    pic = pic.resize((max(1, round(pic.width * k)), max(1, round(pic.height * k))), Image.LANCZOS)
    out.paste(pic, ((size[0] - pic.width) // 2, (size[1] - pic.height) // 2), pic)
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="説明の絵の一覧")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("import", help="絵の表（CSV で書き出した物）から一覧を作り直す")
    s.add_argument("table")
    s.add_argument("--png", required=True)
    sub.add_parser("list")
    a = p.parse_args(argv)
    try:
        if a.cmd == "import":
            with open(a.table, encoding="utf-8-sig", newline="") as f:
                got = list(csv.reader(f))
            old = json.loads(CATALOG.read_text(encoding="utf-8"))["diagrams"] if CATALOG.exists() else []
            rows = from_table(got, Path(a.png), old)
            CATALOG.write_text(json.dumps({"diagrams": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        rows = load()
    except (DiagramError, OSError, KeyError, ValueError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    ok = [d for d in rows if not unusable(d)]
    print(f"説明の絵 {len(rows)} 枚（候補に出せる {len(ok)} 枚・確認待ち {len(rows) - len(ok)} 枚）")
    for d in rows:
        print(f"  {d['id']} {d['title']}  {unusable(d) or '使える'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
