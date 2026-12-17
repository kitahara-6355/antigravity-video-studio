"""当日手持ち台本から、回の言葉（ゲスト・肩書き・座右の銘・揮毫の言葉・番組の流れ）を取り出す（D13・2026-12-18）。

第2回は、ゲストの名前・肩書き・揮毫の言葉を人が台本から写し、字幕の聞き違い（揮毫→手帳）は確認の途中で
見つけた（12-16 北原さん）。ここでは台本を読んで、

- ``parse``: 台本の決まった書き方（「ゲスト：」「座右の銘『…』」「揮毫『…』」「＜番組の流れ＞ A → B」と、
  ゲストの名前の前後の肩書きの行）から回の言葉を出す。PDF の折り返しで切れた行もつないで読む
- ``seed``: 回の指定（kai init の形）の空いている所に入れる（ゲストの名前・肩書き・概要欄の言葉）。人が書いた所は変えない
- ``check``: 台本の言葉が字幕に出てこなければ、聞き違いの見込みとして知らせる（似た字の並びがあれば添える）。
  辞書（prereview の glossary）の下書き ``glossary`` も作る

AI は呼ばない・0円。台本は回の材料なので、リポジトリには置かない（回のフォルダに 台本.txt / 台本.pdf）。

    python -m backend.program_package.script 台本.pdf [--lock lock.json]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

NAMES = ("台本.txt", "台本.md", "台本.pdf", "当日手持ち台本.txt", "当日手持ち台本.pdf")
QUOTE = re.compile(r"[『「]([^』」]{1,20})[』」]")
LABEL = r"\s*[：:]\s*"
ROLE = re.compile(r"(院長|副学長|学長|教授|准教授|代表|社長|会長|理事長|理事|部長|医師|先生|名誉教授|館長|校長|"
                  r"主宰|師範|顧問|所長|センター長|専務|常務|取締役)$")
SIMILAR = 0.5
WRAP = 20      # この字数より長い行が句点なしで終わっていれば、PDF の折り返しと見て次の行とつなぐ


class ScriptError(RuntimeError):
    pass


def find(folder: Path) -> Path | None:
    for name in NAMES:
        p = Path(folder) / name
        if p.is_file():
            return p
    return None


def read(path: str | Path) -> str:
    """台本の文字。PDF は pdftotext（無ければ pypdf）で読む。"""
    path = Path(path)
    if path.suffix.lower() != ".pdf":
        return path.read_text(encoding="utf-8")
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, check=False)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise ScriptError(f"{path.name} を読めません（pdftotext も pypdf も無い）。台本.txt にして置いてください") from e
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def _lines(text: str) -> list[str]:
    """空でない行。PDF の折り返し（行の途中で切れて次の行に続く）は、見出しの形でない次の行とつなぐ。"""
    raw = [ln.strip().replace("\u3000", " ") for ln in text.splitlines()]
    raw = [ln for ln in raw if ln]
    out: list[str] = []
    for ln in raw:
        head = re.match(r"^([＜<【・●①-⑳\d]|[^\s：:]{1,8}[：:])", ln)
        cut = len(re.sub(r"\s", "", out[-1])) >= WRAP if out else False
        if cut and not head and not re.search(r"[。？?！!）)』」＞>]$", out[-1]) and not _labeled(out[-1]):
            out[-1] += ln
        else:
            out.append(ln)
    return out


def _labeled(line: str) -> bool:
    return bool(re.match(r"^[^\s：:]{1,8}[：:]", line))


def _field(lines: list[str], *labels: str) -> str:
    for ln in lines:
        for lab in labels:
            m = re.match(rf"^{lab}{LABEL}(.+)$", ln)
            if m:
                return m.group(1).strip()
    return ""


def _guest(value: str) -> tuple[str, str]:
    """「上野 雅巳先生」→ (上野雅巳, 上野)。敬称は外す。名字は空白の前（無ければ空）。"""
    value = re.sub(r"(先生|さん|様|氏)$", "", value.strip())
    parts = value.split()
    return "".join(parts), (parts[0] if len(parts) > 1 else "")


def _titles(lines: list[str], guest_at: int) -> list[str]:
    """ゲストの行のすぐ前（無ければすぐ後）の、役職で終わる行を肩書きにする。「／」で分けて1行ずつ。"""
    picks = []
    for k in (guest_at - 1, guest_at + 1):
        if 0 <= k < len(lines) and not _labeled(lines[k]) and not lines[k].startswith(("＜", "<")):
            parts = [p.strip() for p in re.split(r"[／/]", lines[k]) if p.strip()]
            if parts and all(ROLE.search(p) for p in parts):
                picks = parts
                break
    return [_title(p) for p in picks]


def _title(part: str) -> str:
    """「前•和歌山県立医科大学 副学長」→「和歌山県立医科大学 前副学長」、「現・堀口記念病院 院長」→「堀口記念病院 院長」
    （第2回の名前のポップで人が書いた形）。"""
    m = re.match(r"^(前|元|現)\s*[•・･.]?\s*(.+)$", part)
    if not m:
        return part
    when, rest = m.groups()
    if when == "現":
        return rest
    head, _, role = rest.rpartition(" ")
    return f"{head} {when}{role}" if head else f"{when}{rest}"


def _flow(lines: list[str]) -> list[str]:
    for k, ln in enumerate(lines):
        if "番組の流れ" in ln:
            body = "".join(lines[k + 1:k + 4]) if k + 1 < len(lines) else ""
            body = body.split("＜")[0]
            items = [re.sub(r"\s+", "", s) for s in re.split(r"→|->", body)]
            return [s for s in items if s]
    return []


def parse(text: str) -> dict:
    lines = _lines(text)
    guest_raw = _field(lines, "ゲスト", "出演")
    guest, call = _guest(guest_raw) if guest_raw else ("", "")
    guest_at = next((k for k, ln in enumerate(lines) if re.match(rf"^(ゲスト|出演){LABEL}", ln)), -1)
    flat = "".join(lines)
    motto = next((m.group(1) for m in re.finditer(r"座右の銘\s*" + QUOTE.pattern, flat)), "")
    word = next((m.group(1) for m in re.finditer(r"揮毫\s*" + QUOTE.pattern, flat)), "") or motto
    titles = _titles(lines, guest_at) if guest_at >= 0 else []
    terms: list[str] = []
    for t in [guest, *(x.split(" ")[0] for x in titles if " " in x), word, motto]:
        if len(t) >= 2 and t not in terms:
            terms.append(t)
    if "揮毫" in flat and "揮毫" not in terms:
        terms.append("揮毫")
    return {"guest": guest, "call": call, "titles": titles, "theme": _field(lines, "テーマ"),
            "motto": motto, "word": word, "word_kind": "座右の銘" if word and word == motto else "",
            "flow": _flow(lines), "terms": terms}


def seed(spec: dict, s: dict) -> list[str]:
    """回の指定の空いている所に台本の言葉を入れる。入れた所を返す（人が書いた所は変えない）。"""
    done = []
    pops = spec.get("name_pops") or []
    guest_pop = pops[1] if len(pops) > 1 else None
    if s["guest"]:
        if guest_pop is not None and not guest_pop.get("name"):
            guest_pop["name"] = s["guest"]
            done.append(f"ゲストの名前 {s['guest']}")
        title = spec.setdefault("title", {})
        if not title.get("guest"):
            title["guest"] = s["guest"]
    if guest_pop is not None and not guest_pop.get("lines") and s["titles"]:
        guest_pop["lines"] = list(s["titles"])
        done.append("肩書き " + "／".join(s["titles"]))
    post = spec.setdefault("post", {})
    for key, label in (("word", "揮毫の言葉"), ("word_kind", "言葉の種類"), ("call", "呼び名")):
        if s.get(key) and not post.get(key):
            post[key] = s[key]
            done.append(f"{label} {s[key]}")
    tags = [t for t in post.get("tags") or [] if t]
    if s["guest"] and s["guest"] not in tags:
        tags.append(s["guest"])
    post["tags"] = tags
    return done


def _plain(text: str) -> str:
    return re.sub(r"[\s　、。！？!?「」『』]", "", text)


def _near(term: str, said: str) -> list[str]:
    """字幕の中の、term と同じ長さ（±1）で字の半分以上が同じ並び。似ている順に3つまで（同じ似方なら同じ長さを先に）。"""
    chars = set(term)
    scored: dict[str, tuple[float, int]] = {}
    for size in {len(term) - 1, len(term), len(term) + 1}:
        if size < 2:
            continue
        for k in range(len(said) - size + 1):
            piece = said[k:k + size]
            common = sum(1 for c in chars if c in piece) / len(chars)
            if common >= SIMILAR and piece != term:
                scored[piece] = (common, -abs(size - len(term)))
    return sorted(scored, key=lambda x: scored[x], reverse=True)[:3]


def check(lock: dict, s: dict) -> dict:
    """台本の言葉のうち、字幕に出てこない物（聞き違いの見込み）と、辞書の下書き。"""
    segs = lock.get("segments") or []
    said = _plain("".join(str(x.get("text", "")) for x in segs))
    missing, glossary = [], []
    for term in s["terms"]:
        key = _plain(term)
        if not key or key in said:
            continue
        near = _near(key, said)
        missing.append({"term": term, "near": near})
        glossary.append({"term": term, "wrong": near, "note": "台本の言葉。wrong は似た並びの見込み（確かめて足す）"})
    return {"missing": missing, "glossary": glossary}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="台本から回の言葉を出し、字幕に無い言葉を知らせる")
    p.add_argument("script", type=Path)
    p.add_argument("--lock", type=Path)
    a = p.parse_args(argv)
    try:
        s = parse(read(a.script))
    except ScriptError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    out = {"script": s}
    if a.lock:
        out["check"] = check(json.loads(a.lock.read_text(encoding="utf-8")), s)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
