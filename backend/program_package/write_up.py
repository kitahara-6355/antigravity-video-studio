"""固定した字幕を読んで、話題の章・要約・サムネの言葉と、ショートの場面の案を書く（無料枠の文字だけの呼び出し2回）。

第2回までは、章（13個）も要約もサムネの言葉も Claude が字幕を全文読んで書いた。ここで案まで作っておけば、
見せる前の通し見で直すだけになる。番組の型の章（オープニング・揮毫・エンディングなど）は ``chapters.skeleton`` の
ままにして、間の話題の章だけを足す。

書いた物は、そのまま使わず機械で確かめる。**話していない言葉が入った案は落とす**:
- 章: 字幕の番号が合う・前後の章と 45 秒以上離れる・22 字以内・題の漢字の半分以上がその章で、カタカナと数字は全部がどこかで話されている
- 要約: 1行ごとに、漢字の 3/4・カタカナと数字は全部、字幕か台本にある
- サムネの言葉: 合わせて 20 字以内・漢字も全部、字幕か台本にある
- ショートの場面: 15〜60 秒・キャッチの2行がその場面で話した言葉・ほかの場面と半分以上重ならない

モデルが混んでいるときは空で返す（番組の型の章だけで進める）。
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

logger = logging.getLogger(__name__)

TASK = "youtube_optimization"
APART = 45.0
TITLE = 22
EVERY = 90.0      # 話題の章はこの秒に1つまで（第1回 43分に19個・第2回 18分に13個）
CATCH = 20
CACHE = "書き起こし案.json"
PROMPT = """あなたは対談番組の編集者です。字幕を全部読んで、YouTube に載せる文の案を書きます。

番組: 書家・北原美麗の対談番組「美麗の書道対談」
台本: {plan}
もうある章（番号, 題）: {have}

決まり:
- 字幕で話していることだけを書く。推測・言い換えによる誇張・話していない地名や数字は書かない
- 人の名前・肩書きは台本の字を使う。字幕は機械の聞き取りなので、意味の通らない言葉は使わない
- chapters: 話題が変わる所を最大 {most} 個。i は話題の頭の字幕の番号（質問で変わるなら質問の字幕）。
  title は 8〜22 字。中身が分かる具体的な言葉（本人の言葉や固有の名前）を入れる。「〜について」は使わない。もうある章と同じ話は書かない
- summary: 話の中身の要約を2〜3行（1行 60 字以内）。「です・ます」か体言止め
- line1, line2: サムネの大きい文字。2行合わせて 8〜16 字。見た人が続きを聞きたくなる、本人が言った言葉

JSON だけを返す: {{"chapters": [{{"i": 番号, "title": "題"}}], "summary": ["行", "行"], "line1": "", "line2": ""}}

字幕（番号 [分:秒] 字）:
{lines}
"""


def _flat(text: str) -> str:
    return "".join(str(text).split())


def grounded(text: str, said: str, share: float = 0.75, near: str = "") -> bool:
    """話した言葉か台本に基づいているか。カタカナの言葉・英字・数字は全部（ほぼ）、漢字は ``share`` 以上が要る。

    「経緯」「語る」のような、まとめるための言葉は字幕に無くてよいので、漢字は1字ずつの割合で見る。
    ``near`` を渡すと、漢字はその範囲（その章）の字幕と比べる。"""
    names = re.findall(r"[A-Za-z]{3,}|[0-9]+", text)
    # 「シャツコラボ」のようにつないだ言葉もあるので、カタカナは2字ずつの7割で見る
    kana = [w for w in re.findall(r"[ァ-ヴー]{3,}", text)
            if sum(w[k:k + 2] in said for k in range(len(w) - 1)) < 0.7 * (len(w) - 1)]
    kanji = re.findall(r"[一-龥々]", text)
    return not kana and all(w in said for w in names) and sum(c in (near or said) for c in kanji) >= share * len(kanji)


def pick_chapters(rows: list, segments: list[dict], have: list[tuple[float, str]]) -> tuple[list[tuple[float, str]], list[str]]:
    """使える章を時刻の順に返す。落とした章は理由つきで返す。"""
    out, dropped = list(have), []
    said = _flat("".join(s["text"] for s in segments))
    total = float(segments[-1]["end"])
    asked = sorted((r for r in rows if isinstance(r, dict) and str(r.get("i", "")).isdigit() and int(r["i"]) < len(segments)),
                   key=lambda r: int(r["i"]))
    for n, r in enumerate(asked):
        t, title = float(segments[int(r["i"])]["start"]), str(r.get("title") or "").strip()
        after = [float(segments[int(x["i"])]["start"]) for x in asked[n + 1:]] + [h[0] for h in have if h[0] > t] + [total]
        near = _flat("".join(s["text"] for s in segments if t - 5 <= s["start"] < min(after)))
        if not 4 <= len(title) <= TITLE:
            dropped.append(f"{title}（長さ {len(title)} 字）")
        elif any(abs(t - x) < APART for x, _ in out) or total - t < APART:
            dropped.append(f"{title}（前後の章に近い）")
        elif not grounded(title, said, 0.5, near):
            dropped.append(f"{title}（その章で話していない言葉）")
        else:
            out.append((t, title))
    return sorted(out), dropped


def _call(prompt: str, key: str, client, tries: int = 4, sleep=time.sleep) -> dict | None:
    """無料枠のモデルに1回聞く。``key`` の配列を持つ答えだけを返す。混んでいて聞けなければ None。"""
    from backend import model_policy
    if client is None:
        from model_governance import get_governed_client
        client = get_governed_client("write_up")
        if client is None:
            return None
    from google.genai import types
    order = list(dict.fromkeys([model_policy.resolve(TASK).model, model_policy.model_of_tier("batch")]))
    for k in range(tries):
        model = order[min(k // 2, len(order) - 1)]
        try:
            r = client.models.generate_content(
                model=model, contents=[prompt],
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0, seed=7,
                                                   http_options=types.HttpOptions(timeout=180_000)))
            got = json.loads(r.text or "")
            if isinstance(got, dict) and isinstance(got.get(key), list):
                return {**got, "model": getattr(r, "model_version", None) or model}
        except Exception as e:  # noqa: BLE001 — 案が無くても、番組の型だけで先へ進める
            logger.warning(f"章や場面の案 {model}: {type(e).__name__} {str(e)[:160]}")
            sleep(15)
    return None


def _plan(plan: dict) -> str:
    return json.dumps({k: plan.get(k) for k in ("guest", "titles", "theme", "word", "flow") if plan.get(k)}, ensure_ascii=False)


def _lines(segments: list[dict]) -> str:
    from backend.program_package.chapters import stamp
    return "\n".join(f"{i} [{stamp(s['start'])}] {_flat(s['text'])}" for i, s in enumerate(segments))


def ask(segments: list[dict], have: list[tuple[float, str]], plan: dict, *, client=None, **kw) -> dict | None:
    index = [(next((i for i, s in enumerate(segments) if s["start"] >= t - 0.01), 0), x) for t, x in have]
    return _call(PROMPT.format(plan=_plan(plan), have=index, most=max(3, int(float(segments[-1]["end"]) / EVERY)),
                               lines=_lines(segments)), "chapters", client, **kw)


def draft(segments: list[dict], have: list[tuple[float, str]], plan: dict, cache: Path, *, client=None) -> dict:
    """返り値 ``{"chapters", "summary", "line1", "line2", "dropped", "model"}``。案が無ければ章は番組の型のまま。"""
    got = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else ask(segments, have, plan, client=client)
    if got is None:
        return {"chapters": list(have), "summary": "", "line1": "", "line2": "", "dropped": [], "model": ""}
    cache.write_text(json.dumps(got, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    said = _flat("".join(s["text"] for s in segments)) + _flat(json.dumps(plan, ensure_ascii=False))
    chapters, dropped = pick_chapters(got["chapters"], segments, have)
    rows = [str(x).strip() for x in got.get("summary") or [] if str(x).strip()]
    lines = [str(got.get(k) or "").strip() for k in ("line1", "line2")]
    good = [x for x in rows if grounded(x, said)]
    dropped += [f"{x}（話していない言葉）" for x in rows if x not in good]
    if not all(lines) or len(_flat("".join(lines))) > CATCH or not all(grounded(x, said, 1.0) for x in lines):
        dropped.append(f"サムネの言葉「{'／'.join(lines)}」")
        lines = ["", ""]
    return {"chapters": chapters, "summary": "\n".join(good), "line1": lines[0], "line2": lines[1], "dropped": dropped,
            "model": got.get("model", "")}


# ---- ショートの場面 ----

SCENE_SEC = (15.0, 60.0)
SCENES_EACH = 3       # 1本につき並べる候補。選ぶ画面は2つから出せる
CATCH_LINE = 14
HOOKS = ("実績", "失敗談", "格言", "意外な事実", "名場面")
SCENE_CACHE = "ショートの案.json"
SCENE_PROMPT = """あなたは対談番組の編集者です。字幕を全部読んで、YouTube ショートにする場面を選びます。

台本: {plan}

決まり:
- それだけ見ても面白く、ひと言で言える山がある場面を、面白い順に {most} 個。同じ場面を2回選ばない
- from・to は字幕の番号。from は話の出だし（質問か話し始め）、to は話し終わりの字幕。from の頭から to の終わりまでが 20〜55 秒
- hook は {hooks} のどれか
- catch は画面の上に出す2行。1行目は引き、2行目は答え。1行 5〜14 字。その場面で本人が言った言葉だけを使う
- title は 15〜30 字。body は場面の説明を1文。話していないことは書かない
- 字幕は機械の聞き取りなので、意味の通らない言葉は使わない

JSON だけを返す: {{"scenes": [{{"from": 番号, "to": 番号, "hook": "", "catch": ["", ""], "title": "", "body": ""}}]}}

字幕（番号 [分:秒] 字）:
{lines}
"""


def pick_scenes(rows: list, segments: list[dict]) -> tuple[list[dict], list[str]]:
    """使える場面を、案の順のまま返す。落とした場面は理由つきで返す。"""
    out, dropped = [], []
    whole = _flat("".join(s["text"] for s in segments))
    for r in rows:
        try:
            i, j = int(r["from"]), int(r["to"])
            catch = [str(x).strip() for x in r["catch"]][:2]
        except (KeyError, TypeError, ValueError):
            continue
        name = "／".join(catch)
        if not 0 <= i <= j < len(segments) or len(catch) != 2:
            continue
        a, b = float(segments[i]["start"]), float(segments[j]["end"])
        near = _flat("".join(s["text"] for s in segments[i:j + 1]))
        if not SCENE_SEC[0] <= b - a <= SCENE_SEC[1]:
            dropped.append(f"{name}（{b - a:.0f} 秒）")
        elif not all(0 < len(x) <= CATCH_LINE for x in catch):
            dropped.append(f"{name}（キャッチが長い）")
        elif not all(grounded(x, near, 0.8) for x in catch):
            dropped.append(f"{name}（その場面で話していない言葉）")
        elif any(min(b, y) - max(a, x) > 0.5 * min(b - a, y - x) for s in out for x, y in s["parts"]):
            dropped.append(f"{name}（ほかの場面と重なる）")
        else:
            row = {"parts": [[a, b]], "hook": r.get("hook") if r.get("hook") in HOOKS else "名場面", "catch": catch}
            title, body = str(r.get("title") or "").strip(), str(r.get("body") or "").strip()
            if title and grounded(title, whole):
                row["titles"] = [title]
            if body and grounded(body, whole):
                row["body"] = [body]
            out.append(row)
    return out, dropped


def scenes(segments: list[dict], plan: dict, cache: Path, *, client=None, **kw) -> tuple[dict | None, list[str]]:
    """``shorts_candidates.json`` の中身と、落とした場面。使える場面が1本分に足りなければ None。

    面白い順の案を、S1 の1つ目・S2 の1つ目…と配り、どのショートにも強い場面が1つ入るようにする。"""
    got = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else _call(
        SCENE_PROMPT.format(plan=_plan(plan), hooks="・".join(HOOKS), lines=_lines(segments),
                            most=min(18, max(6, int(float(segments[-1]["end"]) / 90)))), "scenes", client, **kw)
    if got is None:
        return None, []
    cache.write_text(json.dumps(got, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    good, dropped = pick_scenes(got["scenes"], segments)
    n = min(6, max(1, len(good) // SCENES_EACH))
    if len(good) < 2:
        return None, dropped
    shorts = [{"key": f"S{k + 1}", "candidates": [{"key": chr(97 + m), **c} for m, c in enumerate(good[k::n])]} for k in range(n)]
    return {"by": f"auto（{got.get('model', '')}）", "shorts": shorts}, dropped
