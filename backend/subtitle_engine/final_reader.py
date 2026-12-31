"""仕上げの読み手 — 人に見せる前に、字幕の案を音と3つの聞き取りで通しで読み直す（無料枠・0円）。

第1回・第2回で人が直した字幕は 100枚あたり 56枚・45枚だった。多くは聞き違い・落ちた助詞・残った言い直しで、
字幕だけを読む校閲では決まらない。ここでは話のまとまり（``BLOCK`` 枚）ごとに、その部分の**音**と、

- 案（Gemini の書き起こしを校閲した字幕）
- 聞B: 文字起こし専用のモデル（``EAR_MODEL``）の聞き取り。単独では案に勝たないが、案の誤りの2〜3割を正しく聞く
- 聞C: 手元の音声認識（ReazonSpeech）の聞き取り
- 手本: ほかの回で人が直した例（案 → 承認した字幕）。リポジトリの外に置く（字幕の文が入るため）

を1度に渡し、直した行だけを返させる（2026-12-24）。

- 工程は ``caption_reader``。モデルは ``model_config.json`` の ``task_mapping``（``model_policy`` が見せる）。混んでいて
  呼べないときは ``READERS`` の次のモデルに替える。軽いモデルには落とさない（案より悪くなる物があった。同日の実測）
- どのモデルも呼べなかったまとまりは、案のまま残して ``pending`` に載せる。もう一度回すと、残りだけを読む
- 無料枠は1モデル1日 20 回で、混んでいて断られた呼び出し（503）も数に入る（2026-12-25、断られた 18 回と読めた 2 回で尽きた）。だから
  聞き直しは少なく、待ちは長くする。第2回（22分）は4つ、第1回（44分）は9つのまとまりになる
- 第2回の手本で第1回を読んだ実測（2026-12-25）: 直しの要る字幕は 100枚あたり 55.9 → 53.7。つなぎ言葉とくり返しだけの違いを
  除くと 43.7 → 38.9。第1回の人の版はつなぎ言葉を多く残しているので、消した分は「直し」に数えられる
- 答えはまとまりごとに ``cache`` に残す（どのモデルが読んだかも残る）
- 字幕の辞書（``caption_dictionary``・リポジトリの外の CSV）は、案の行に掛かる言葉だけを「候補」として足す。控えの名前には
  入れないので、辞書を足しても読み終わったまとまりは呼び直さない（2026-12-31）
- くり返しを機械で消す決まりは入れない。第2回では 17 か所直って 5 か所崩れたが、第1回では 8 か所直って 19 か所
  崩れた（わざとくり返して話している所）。音を聞いた読み手に任せる
- 直しは ``check_edit`` を通った物だけを入れる（行をまたいだ文の移し替え・長すぎる書き足しを弾く）

使い方（リポジトリ直下で）::

    python -m backend.subtitle_engine.final_reader examples --draft 案.json --approved 固定.json --out 第2回.json
    python -m backend.subtitle_engine.final_reader read --sidecar ゼロ.subtitles.json --material raw.mp4 \\
        --asr _align_rz_xxxx.json --examples 手本のフォルダ --about "番組と出る人" --cache 読み手 --out 読んだ.subtitles.json
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import logging
import random
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from subtitle_engine import caption_dictionary

logger = logging.getLogger(__name__)

TASK = "caption_reader"
EAR_MODEL = "gemini-transcribe-1"  # 工程 caption_ear（model_config.json と同じ物）
EAR_CACHE = "聞B.json"
EAR_PER_MINUTE = 25       # 無料枠は1分 30 回（2026-12-24 に 429 の応答で確かめた）
# 案より良くなったモデル（第2回の頭 80 枚で字の違いが 198 → 88 / 126。同じ日に試した 3.6 Flash・3.5 Flash・
# 3.5 Flash-Lite は、直した字幕の数か抜けが案より増えるか、ほとんど変わらなかった）
READERS = ("gemini-4-hydrogen", "gemini-helium")
BLOCK = 80
AROUND = 8                # 前後の流れとして見せる枚数
EXAMPLES = 60             # 直した例の数（直さなかった例はこの 1/3）
MAX_GROW = 12             # 1枚に足してよい字数
MIN_KEEP = 8              # これ以上の字数の行は、隣の行に同じ文が無いかぎり消さない（声があるのに字幕が無い所になる）
VERSION = 2

PROMPT = """あなたは対談番組の字幕の仕上げ係です。機械が作った字幕の案を、公開できる字幕に直します。直した後に人が直す所を1つでも減らすのが目標です。
{about}

各行に、案と、別の聞き取り2つ（聞B・聞C。相づちや言いよどみもそのまま書いてある）を付けます。この部分の音声も付けます。音を聞いて決めてください。
直し方:
- 案が聞き違えている所（意味の通らない語・人名・専門用語・同じ音の別の字）を、音と聞き取りと話の流れから直す
- 案が落としている、意味のある言葉（主語・助詞・語尾・短い受け答え）を足す
- 話の間にはさまる短い相づち・つなぎ（はい・うん・ああ・ええ・いや・あの・まあ・そうですね・そうなんですか・ね、など）は消す。相手の質問への答えになっているときと、文の終わりの「ね」「よ」は残す
- 言い直し・くり返しは1つにする。言いかけて止めた切れ端も消す
- 話した人の言い方（方言・語尾）は変えない。要約しない。きれいな書き言葉に直さない
- 案のままで正しい行は直さない。迷ったら案のまま
- 行をまたいで言葉を移さない。句読点は付けない。「ー」「？」「「」」は案のとおりに残す
{examples}{words}
前の流れ: {before}
後の流れ: {after}

直す行:
{lines}

直した行だけを JSON の配列で返す: [{{"i": 行の番号, "text": "直した字幕"}}]。行ごと消すときは text を空にする。"""


class NoClient(RuntimeError):
    """Gemini を呼ぶ鍵が無い。"""


def bare(text: str) -> str:
    """比べる字（空白・改行・句読点を除く）。"""
    from subtitle_engine import review_flags
    return review_flags._IGNORE.sub("", str(text or ""))


def clean(text: str) -> str:
    """読み手に見せる・受け取る字。句読点と空白だけを除く。

    ``bare`` で渡していたので、直した行から「ー」「？」「「」」が落ち、「センター」が「センタ」になっていた。"""
    return re.sub(r"[、。…\s　]|\.{2,}", "", str(text or "")).replace("?", "？").replace("!", "！")


def keep_long(before: str, after: str) -> str:
    """片仮名の後ろの「ー」だけが落ちた所を戻す。"""
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        lost = before[i1:i2]
        out.append(lost if op == "delete" and lost == "ー" and i1 and "ァ" <= before[i1 - 1] <= "ヺ" else after[j1:j2])
    return "".join(out)


class Along:
    """文 ``a`` の字の位置を、並べて聞いた文 ``b`` の位置に直す。"""

    def __init__(self, a: str, b: str):
        self.a, self.b = a, b
        self.ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()

    def at(self, i: int) -> int:
        for _, i1, i2, j1, j2 in self.ops:
            if i1 <= i < i2:
                return j1 + min(i - i1, j2 - j1)
        return len(self.b)


def between(before: str, after: str, heard: str) -> str:
    """聞き取り ``heard`` のうち、前の文と後の文にはさまれた所。前か後ろが見つからなければ空。"""
    blocks = difflib.SequenceMatcher(None, before + after, heard, autojunk=False).get_matching_blocks()
    n = len(before)
    left = [b.b + min(b.size, n - b.a) for b in blocks if b.size >= 2 and b.a < n]
    right = [b.b + max(0, n - b.a) for b in blocks if b.size >= 2 and b.a + b.size > n]
    return heard[left[-1]:right[0]] if left and right and left[-1] < right[0] else ""


def spread(lines: list[str], heard: str) -> list[str]:
    """通しの聞き取り ``heard`` を、案の行ごとに分ける。"""
    along = Along("".join(lines), heard)
    out, k = [], 0
    for line in lines:
        out.append(along.b[along.at(k):along.at(k + len(line))])
        k += len(line)
    return out


# ---- 手本 --------------------------------------------------------------------

def make_examples(draft: dict, approved: dict) -> list[dict]:
    """案と承認した字幕から、行ごとの (案, 承認) の対を作る。承認した版で切った場面は入れない。"""
    from revenue import caption_effort as effort
    kept = [(float(a) - effort.SLACK, float(b) + effort.SLACK) for a, b in approved.get("ranges") or []]
    lines = [clean(r["shown"]) for r in effort.rows(draft) if not kept or any(a <= r["src"] <= b for a, b in kept)]
    good = "".join(clean(r["shown"]) for r in effort.rows(approved))
    return [{"draft": a, "approved": b.lstrip("」』？！").rstrip("「『")} for a, b in zip(lines, spread(lines, good))]


def load_examples(folder: Path | None, skip: str = "") -> list[dict]:
    """置き場の手本を全部読む。``skip``（収録ID）の回の手本は使わない（作り直しのとき、自分の答えを見せない）。"""
    if not folder or not Path(folder).is_dir():
        return []
    return [p for f in sorted(Path(folder).glob("*.json")) if f.stem != skip
            for p in json.loads(f.read_text(encoding="utf-8"))]


def pick_examples(pairs: list[dict], n: int = EXAMPLES) -> str:
    """指示に載せる例。毎回同じ物を選ぶ（控えが効くように）。"""
    rnd = random.Random(VERSION)
    changed = [p for p in pairs if p["draft"] != p["approved"] and p["approved"] and len(p["draft"]) < 40]
    same = [p for p in pairs if p["draft"] == p["approved"]]
    chosen = rnd.sample(changed, min(n, len(changed))) + rnd.sample(same, min(n // 3, len(same)))
    rnd.shuffle(chosen)
    if not chosen:
        return ""
    return ("\n前の回で、人が直した例（案 → 直した字幕。同じ行は直さなかった例）:\n"
            + "\n".join(f"{p['draft']} → {p['approved']}" for p in chosen) + "\n")


# ---- 3つ目の耳 ----------------------------------------------------------------

def _client(caller: str):
    from model_governance import get_governed_client
    client = get_governed_client(caller)
    if client is None:
        raise NoClient("Gemini のクライアントを作れません（GOOGLE_API_KEY が未設定）")
    return client


def _sound(material: str | Path, start: float, seconds: float, rate: str = "48k") -> bytes:
    from media_timeline import TIMELINE_FILTER
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, start):.3f}", "-t", f"{seconds:.3f}", "-i", str(material),
         "-vn", "-af", TIMELINE_FILTER, "-ac", "1", "-ar", "16000", "-b:a", rate, "-f", "mp3", "-"],
        check=True, capture_output=True, timeout=300).stdout


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _daily(error: Exception) -> bool:
    return "PerDay" in str(error)


def listen(material: str | Path, cache: Path, *, client=None, plan=None, sound=_sound, tries: int = 4,
           wait: float = 60.0 / EAR_PER_MINUTE, sleep=time.sleep) -> list[dict]:
    """文字起こし専用のモデルで素材を起こす。静かな所で 30 秒ずつに区切る（長いと同じ字をくり返すことがある）。

    聞けなかった区切りは空のまま残し、次に回したときに聞き直す。返り値は ``{"start", "end", "text"}``。
    """
    from google.genai import types
    from subtitle_engine import gemini_transcriber as gt
    if plan is None:
        plan = gt.plan_chunks(gt._probe_duration(material), gt.CHUNK_SEC, gt.QuietMap.from_media(material))
    done = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else {}
    todo = [p for p in plan if f"{p[0]:.2f}+{p[1]:.2f}" not in done]
    if todo:
        client = client or _client("caption_ear")
    config = types.GenerateContentConfig(
        temperature=0, max_output_tokens=2000, http_options=types.HttpOptions(api_version="v1alpha", timeout=90_000),
        audio_transcription_config=types.AudioTranscriptionConfig(language_codes=["ja-JP"]))
    stop = False
    for start, seconds in todo:
        audio = types.Part.from_bytes(data=sound(material, start, seconds, "64k"), mime_type="audio/mp3")
        for k in range(tries):
            sleep(wait)
            try:
                r = client.models.generate_content(model=EAR_MODEL, contents=[audio], config=config)
                done[f"{start:.2f}+{seconds:.2f}"] = _ear_text(r)
                _save(cache, done)
                break
            except Exception as e:  # noqa: BLE001 — 1か所聞けなくても続ける。残りは次に回したとき
                logger.warning(f"3つ目の耳 {start:.0f} 秒: {type(e).__name__} {str(e)[:160]}")
                if _daily(e):
                    stop = True
                    break
                sleep(10 * (k + 1))
        if stop:
            break
    return [{"start": a, "end": a + d, "text": done.get(f"{a:.2f}+{d:.2f}", "")} for a, d in plan]


def _ear_text(response) -> str:
    """答えの字。声の無い区切りは中身が空で返る（``parts`` が無い）。"""
    text = []
    for c in getattr(response, "candidates", None) or []:
        for p in getattr(getattr(c, "content", None), "parts", None) or []:
            text.append(getattr(p, "text", None) or "")
    return "".join(text)


# ---- 読む --------------------------------------------------------------------

def readable(sidecar: dict) -> list[dict]:
    """読む行。``i`` は字幕の番号、``a``・``b`` は素材の秒。画面に出さない相づちだけの字幕は入れない。"""
    from revenue import caption_effort as effort
    from subtitle_engine import review_sheet
    ranges = sidecar.get("ranges") or []
    out = []
    for i, s in enumerate(sidecar["segments"]):
        row = effort.rows({"segments": [s], "ranges": ranges})
        if row:
            a, b = (review_sheet.source_time(float(s[k]), ranges) for k in ("start", "end"))
            out.append({"i": i, "text": clean(row[0]["shown"]), "a": a, "b": max(b, a)})
    return out


def check_edit(before: str, after: str, neighbours: list[str]) -> str:
    """直しを入れてよいか。だめなら理由を返す。"""
    if after == before:
        return "同じ"
    if not after and len(bare(before)) >= MIN_KEEP and not any(bare(before) in bare(n) for n in neighbours):
        return "消しすぎ"
    if len(after) > len(before) + MAX_GROW:
        return "足しすぎ"
    grown = "".join(after[j1:j2] for op, _, _, j1, j2 in
                    difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes() if op in ("insert", "replace"))
    if len(grown) >= 6 and any(grown in n for n in neighbours):
        return "隣の行の文"
    return ""


def _answers(text: str) -> list[tuple[int, str]]:
    rows = json.loads(text or "")
    if not isinstance(rows, list):
        raise ValueError("答えが配列ではありません")  # noqa: TRY004 — 読めない答えは呼び直しの対象
    return [(int(r["i"]), clean(r.get("text"))) for r in rows if isinstance(r, dict) and "i" in r]


def _prompt(lines, ears, block, about: str, examples: str, words: str = "") -> str:
    lo, hi = block[0], block[-1]
    body = "\n".join(f"[{lines[k]['i']}] {lines[k]['text']}\n" + "\n".join(f"   聞{n}: {e[k]}" for n, e in zip("BC", ears))
                     for k in block)
    return PROMPT.format(about=about, examples=examples, words=words, lines=body,
                         before=" / ".join(x["text"] for x in lines[max(0, lo - AROUND):lo]) or "（頭）",
                         after=" / ".join(x["text"] for x in lines[hi + 1:hi + 1 + AROUND]) or "（終わり）")


def models() -> list[str]:
    """読む順。宣言した段（``model_policy``）が先で、混んでいるときの控えが後。"""
    try:
        from backend import model_policy
    except ImportError:
        import model_policy  # type: ignore[no-redef]
    first = model_policy.resolve(TASK).model
    return [first, *[m for m in READERS if m != first]]


def read(sidecar: dict, material: str | Path, ears: list[str], cache: Path, *, about: str = "", examples: str = "",
         client=None, sound=_sound, size: int = BLOCK, tries: int = 4, workers: int = 2, wait: float = 40.0,
         sleep=time.sleep, order: list[str] | None = None, words: list | None = None) -> dict:
    """まとまりごとに読んで、直しを集める。返り値は ``edits``（番号 → 字）・``dropped``・``pending``・``models``。"""
    from google.genai import types
    lines = readable(sidecar)
    texts = [x["text"] for x in lines]
    heard = [spread(texts, clean(e)) for e in ears]
    order = order or models()
    blocks = [list(range(k, min(k + size, len(lines)))) for k in range(0, len(lines), size)]
    out: dict = {"edits": {}, "dropped": [], "pending": [], "models": [], "lines": len(lines)}
    gone: set[str] = set()   # 今日の枠が尽きたモデル
    box: dict = {"client": client}

    def one(block):
        found = caption_dictionary.candidates(words or [], [texts[k] for k in block])
        prompt = _prompt(lines, heard, block, about, examples, caption_dictionary.section(found))
        # 控えの名前に聞き取りを入れない。耳の聞き残しを後で聞き直しても、読み終わったまとまりに1日の枠を使い直さない
        key = f"{VERSION}|{_prompt(lines, [], block, about, examples)}"
        path = cache / f"{lines[block[0]]['i']:04d}_{hashlib.sha256(key.encode()).hexdigest()[:12]}.json"
        if path.is_file():
            return block, json.loads(path.read_text(encoding="utf-8"))
        if box["client"] is None:
            box["client"] = _client("caption_reader")
        a, b = lines[block[0]]["a"] - 1, lines[block[-1]]["b"] + 1
        audio = types.Part.from_bytes(data=sound(material, a, b - max(0.0, a)), mime_type="audio/mp3")
        for k in range(tries):
            left = [m for m in order if m not in gone]
            if not left:
                break
            model = left[k // 2 % len(left)]   # 先のモデルのほうが良く直すので、混んでいたら待ってもう1回だけ頼む
            try:
                r = box["client"].models.generate_content(
                    model=model, contents=[audio, prompt],
                    config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0, seed=7,
                                                       http_options=types.HttpOptions(timeout=400_000)))
                got = {"model": getattr(r, "model_version", None) or model, "answers": _answers(r.text), "words": found}
                _save(path, got)
                return block, got
            except Exception as e:  # noqa: BLE001 — このまとまりは案のまま残し、次に回したときに読む
                logger.warning(f"読み手 {lines[block[0]]['i']}〜 {model}: {type(e).__name__} {str(e)[:160]}")
                if _daily(e):
                    gone.add(model)
                elif k + 1 < tries:
                    sleep(wait)
        return block, None

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = list(pool.map(one, blocks))
    for block, got in results:
        here = {lines[k]["i"]: k for k in block}
        if got is None:
            out["pending"].append([lines[block[0]]["i"], lines[block[-1]]["i"]])
            continue
        out["models"].append(got["model"])
        for wrong, rights in got.get("words", {}).items():   # そのまとまりを読んだときに見せた候補
            out.setdefault("words", {})[wrong] = rights
        for i, text in got["answers"]:
            if i not in here:
                continue
            k = here[i]
            text = keep_long(texts[k], text)
            why = check_edit(texts[k], text, [texts[j] for j in (k - 1, k + 1) if 0 <= j < len(texts)])
            if not why:
                out["edits"][i] = text
            elif why != "同じ":
                out["dropped"].append({"i": i, "text": text, "why": why})
    return out


def lay(old: str, new: str) -> list[str]:
    """直した字を画面の形（1枚2行まで・行は決まりの字数まで）にする。1枚に入らなければ2枚以上に分ける。

    元の空白は、同じ字の並びの所が文節の境目なら残す。改行は元の位置を写さず、文節から選び直す。写すと、字が
    変わった所で語の途中に入る（第2回で 37 枚が3行以上や「作　業療｜法士」になり、決まりの点検で止まった）。"""
    from subtitle_engine import text_formatter as tf
    flat = [(c, clean(c) != "") for c in old]
    along = Along("".join(c for c, real in flat if real), new)
    parser = tf._phrase_parser()
    ends = set(tf._phrase_ends(parser, new)) if parser else set(range(len(new)))
    spaces, k = set(), 0
    for c, real in flat:
        if real:
            k += 1
        elif c in " 　" and 0 < k:
            j = along.at(k)
            if 0 < j < len(new) and j in ends:
                spaces.add(j)
    text = "".join(("　" if j in spaces else "") + c for j, c in enumerate(new))
    caps = tf.split_into_captions(text, tf.get_max_chars_from_template(), tf.get_max_lines_from_template())
    caps = ["\n".join(x.strip(" 　") for x in c.split("\n")).strip("\n") for c in caps]
    return [c for c in caps if c] or [text]


def apply(sidecar: dict, edits: dict) -> dict:
    """直しを字幕に当てる。字が空になった行は字幕ごと消す（絵と音は残る）。長くなった行は、時間を字数で割って分ける。"""
    out = []
    for i, s in enumerate(sidecar["segments"]):
        if i in edits:
            if not edits[i]:
                continue
            parts = lay(s["text"], edits[i])
            whole, t, span = sum(len(bare(x)) for x in parts) or 1, float(s["start"]), float(s["end"]) - float(s["start"])
            for n, x in enumerate(parts):
                end = float(s["end"]) if n == len(parts) - 1 else round(t + span * len(bare(x)) / whole, 3)
                out.append(dict(s, text=x, start=t, end=end))
                t = end
            continue
        out.append(s)
    return dict(sidecar, segments=out)


def run(sidecar: dict, material: str | Path, tokens: list, cache: Path, *, about: str = "",
        examples: Path | None = None, skip: str = "", client=None, dictionary: Path | None = None) -> tuple[dict, dict]:
    """聞いて、読んで、当てる。返り値は (新しい字幕, 記録)。"""
    ear = listen(material, cache / EAR_CACHE, client=client)
    a, b = "".join(x["text"] for x in ear), "".join(str(t[0]) for t in tokens or [])
    pairs = load_examples(examples, skip)
    words = caption_dictionary.usable(caption_dictionary.load(dictionary, clean), [p["approved"] for p in pairs])
    got = read(sidecar, material, [a, b], cache, about=about, examples=pick_examples(pairs), client=client, words=words)
    got["ear_missing"] = sum(1 for x in ear if not x["text"])
    got["ear"] = [x for x in ear if x["text"]]   # 要確認の印に使う（review_flags.flag_two_ears）
    return apply(sidecar, got["edits"]), got


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="人に見せる前に、字幕を音と3つの聞き取りで通しで読み直す")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("examples", help="承認した回から、直し方の手本を作る（リポジトリの外に置く）")
    e.add_argument("--draft", type=Path, required=True)
    e.add_argument("--approved", type=Path, required=True)
    e.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("read", help="読んで、直した字幕を書く")
    r.add_argument("--sidecar", type=Path, required=True)
    r.add_argument("--material", type=Path, required=True)
    r.add_argument("--asr", default="", help="手元の音声認識の控え（_align_rz_）")
    r.add_argument("--examples", type=Path, default=None)
    r.add_argument("--dictionary", type=Path, default=None, help="字幕の辞書の CSV を置いたフォルダ")
    r.add_argument("--skip", default="", help="手本に使わない回の収録ID（作り直しのとき、その回自身）")
    r.add_argument("--about", default="")
    r.add_argument("--cache", type=Path, required=True)
    r.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    if a.cmd == "examples":
        pairs = make_examples(*(json.loads(f.read_text(encoding="utf-8")) for f in (a.draft, a.approved)))
        _save(a.out, pairs)
        print(f"手本 {len(pairs)} 行（直した行 {sum(x['draft'] != x['approved'] for x in pairs)}）: {a.out}")
        return 0
    from subtitle_engine import aligner
    tokens = aligner.cached_tokens(a.asr) if a.asr else []
    side, log = run(json.loads(a.sidecar.read_text(encoding="utf-8")), a.material, tokens, a.cache, about=a.about,
                    examples=a.examples, skip=a.skip, dictionary=a.dictionary or caption_dictionary.folder())
    _save(a.out, side)
    print(f"直した行 {len(log['edits'])} / {log['lines']}・弾いた直し {len(log['dropped'])}・まだ読んでいないまとまり "
          f"{len(log['pending'])}・読んだモデル {'・'.join(sorted(set(log['models']))) or 'なし'}")
    return 3 if log["pending"] else 0


if __name__ == "__main__":
    ROOT = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
    sys.exit(main())
