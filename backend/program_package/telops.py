"""テロップ（知らないと分かりにくい言葉）の候補を字幕から出す（D15・AI なし・0円）。

第1回（v72）はテロップ6つ（はごろもフーズ「シーチキン」・Be Original・剣閃・文房四宝・『墨』・イタチの毛）。
第2回 v1〜v3 は0だった（12-11 の指定には「神経」「ドクターヘリ」があった）。言葉の説明は人が確かめる所
なので、道具は「どの言葉を・何秒に」を候補として出し、説明の書き出し（字幕の「〜という○○」）を添える。
回の指定の ``telops`` に移すのは人（または人が OK した Claude）。仕上げの門は、テロップを決めたか
（``telops`` があるか、``telops_none`` に要らない理由があるか）を確かめる。

説明が決まっている言葉（用語集 backend/config/telop_glossary.json と、通し読みの telops の下書き）は ``ready`` が
字幕の所に自動で置く。kai はそれを回の指定に入れ、投稿の表に「AI が入れた物」として出す（2026-12-24）。

言葉の見つけ方（強い順）:
- 「〜っていう／という ○○」で説明している言葉（例: 剣閃っていうフォント → 頭「剣閃」・説明の書き出し「フォント」）
- かぎかっこ・二重かぎかっこの言葉（「鬼滅の刃」『墨』）
- 英字の言葉（Be Original）
- 長いカタカナの言葉（4 文字以上・よく使う言葉は除く）
- 回の辞書（台本から作る言葉の一覧）にある言葉

秒は本編の秒（その字幕の出だしの少し前）。使い方（リポジトリ直下で）::

    python -m backend.program_package.telops 固定.lock.json [--words 言葉1 言葉2 ...] [--n 8]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

GLOSSARY = Path(__file__).resolve().parents[1] / "config" / "telop_glossary.json"
MOST = 8            # 1つの回に出す数の上限（第1回は6つ・第2回は3つ）
LEAD = 0.2          # 字幕の出だしの何秒前に出すか（第1回: 902.24 の字幕に 902.0）
APART = 30.0        # 候補どうしをこれ以上離す（同じ話の中で続けて出さない）
INTRO = 60.0        # 冒頭の名乗りの間は出さない
NOUN = r"[一-龥々ァ-ヴーA-Za-z0-9]"
EXPLAINED = re.compile(rf"({NOUN}{{1,12}})(?:って|と)(?:いう|言う|言って)[\s　]*({NOUN}+(?:の{NOUN}+)?)")
QUOTED = re.compile(r"[「『]([^」』]{2,16})[」』]")
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9'\- ]{2,24}[A-Za-z0-9]")
KATAKANA = re.compile(r"[ァ-ヴー]{4,}")
COMMON = {"テレビ", "ネット", "ニュース", "イメージ", "メッセージ", "アドバイス", "スタッフ", "ポイント", "タイミング",
          "パソコン", "スマホ", "インタビュー", "チャンネル", "コメント", "プレゼント", "グループ", "ボランティア",
          "コミュニケーション", "スタート", "チャレンジ", "ストレス", "スケジュール", "サポート", "システム", "レベル",
          "パターン", "スタイル", "テーマ", "ブランド", "イベント", "プロジェクト", "ドクター", "スポーツ", "ナンバー"}
SPOKEN = re.compile(r"[　\s！!？?]|(ね|よ|た|す|な)$")
TOPIC = 5           # これより多く出るカタカナの言葉は、話の中心の言葉（説明は要らない）
VAGUE = {"やつ", "もの", "感じ", "こと", "ところ", "話", "方", "人"}


def _text(s: dict) -> str:
    return str(s.get("text", "")).replace("\\n", " ").replace("\n", " ").strip()


def terms(text: str, words: list[str] | None = None) -> list[tuple[str, str, int, str]]:
    """1つの字幕の言葉の候補。(頭, 説明の書き出し, 強さ, 理由)。"""
    out = []
    for m in EXPLAINED.finditer(text):
        head, what = m.group(1), m.group(2)
        if what not in VAGUE and head not in COMMON:
            out.append((head, what, 4, f"「{what}」と説明している"))
    for m in QUOTED.finditer(text):
        q = m.group(1)
        if SPOKEN.search(q) or len(re.findall(r"[ぁ-ん]", q)) * 2 > len(q):
            continue  # 「あ　分かりました」のような言ったことの引用は言葉ではない
        out.append((q, "", 3, "かぎかっこの言葉"))
    for m in LATIN.finditer(text):
        out.append((m.group(0).strip(), "", 3, "英字の言葉"))
    for m in KATAKANA.finditer(text):
        if m.group(0) not in COMMON:
            out.append((m.group(0), "", 1, "長いカタカナの言葉"))
    for w in words or []:
        if w and w in text:
            out.append((w, "", 3, "回の辞書の言葉"))
    seen, uniq = set(), []
    for t in sorted(out, key=lambda x: -x[2]):
        key = t[0]
        if key in seen or any(key in s and key != s for s in seen):
            continue
        seen.add(key)
        uniq.append(t)
    return uniq


def propose(lock: dict, words: list[str] | None = None, n: int = 8, known: list[str] | None = None) -> list[dict]:
    """テロップの候補（強い順・n 個まで・離して）。known（番組名・ゲストの名前など）は出さない。"""
    segs = sorted(lock.get("segments") or [], key=lambda s: float(s["start"]))
    end = float(segs[-1]["end"]) if segs else 0.0
    found: dict[str, dict] = {}
    for s in segs:
        a = float(s["start"])
        if a < INTRO or a > end - 60:
            continue
        for head, body, power, why in terms(_text(s), words):
            if any(k and k in head for k in (known or [])):
                continue
            c = found.get(head)
            if c is None:  # 最初に出た所（初めて聞く所で説明する）
                found[head] = {"at": round(max(0.0, a - LEAD), 2), "head": head, "body": body, "power": power,
                               "why": why, "heard": _text(s), "times": 1}
            else:
                c["times"] += 1
                c["power"] = max(c["power"], power)
                if body and not c["body"]:
                    c["body"] = body
    found = {k: c for k, c in found.items() if not (c["power"] <= 1 and c["times"] > TOPIC)}
    ranked = sorted(found.values(), key=lambda c: (-c["power"], -c["times"], c["at"]))
    picked: list[dict] = []
    for c in ranked:
        if all(abs(c["at"] - p["at"]) >= APART for p in picked):
            picked.append(c)
        if len(picked) >= n:
            break
    return sorted(picked, key=lambda c: c["at"])


def glossary(path: Path = GLOSSARY) -> list[dict]:
    """用語集: 公開した回で人が OK した説明。次の回からは書き直さない。"""
    return json.loads(path.read_text(encoding="utf-8"))["terms"] if path.is_file() else []


def ready(lock: dict, drafts: list[dict] | None = None, terms_: list[dict] | None = None,
          n: int = MOST) -> tuple[list[dict], list[str]]:
    """説明が決まっている言葉を、字幕で最初に出る所に置いたテロップにする。返り値は（テロップ, 使えなかった物と理由）。

    説明の出どころは2つ: 用語集（人が OK した説明）と、通し読みで Claude が書いた下書き ``drafts``。
    下書きには ``source``（確かめた先の URL か、本人の言葉の秒）が要る。無い物は使わない（説明を作らない）。"""
    segs = sorted(lock.get("segments") or [], key=lambda s: float(s["start"]))
    end = float(segs[-1]["end"]) if segs else 0.0
    left, found = [], []
    rows = [(d, 1) for d in drafts or []] + [(t, 0) for t in (glossary() if terms_ is None else terms_)]
    for t, drafted in rows:
        head, body = str(t.get("head") or "").strip(), str(t.get("body") or "").strip()
        if not head or not body:
            left.append(f"{head or '（頭が無い）'}: 説明が無い")
            continue
        if drafted and not t.get("source"):
            left.append(f"{head}: 確かめた先（source）が無い")
            continue
        words = t.get("heard") or [head]
        hit = next((s for s in segs if INTRO <= float(s["start"]) <= end - 60 and any(w in _text(s) for w in words)), None)
        if hit is None:
            if drafted:
                left.append(f"{head}: 字幕に出てこない（冒頭と終わりの1分は除く）")
            continue
        found.append({"at": round(max(0.0, float(hit["start"]) - LEAD), 2), "head": head, "body": body,
                      **({"seconds": t["seconds"]} if t.get("seconds") else {}), "_drafted": drafted})
    picked: list[dict] = []
    for c in sorted(found, key=lambda c: (c["_drafted"], c["at"])):  # 人が OK した説明が先
        if any(c["head"] == p["head"] for p in picked):
            continue
        if len(picked) >= n or any(abs(c["at"] - p["at"]) < APART for p in picked):
            left.append(f"{c['head']}: 近くに別のテロップがあるか、{n} つを超える")
            continue
        picked.append(c)
    for c in picked:
        del c["_drafted"]
    return sorted(picked, key=lambda c: c["at"]), left


def decided(spec: dict) -> dict:
    """仕上げの門: テロップを決めたか。"""
    label = "テロップ（知らないと分かりにくい言葉）を決めた"
    if spec.get("telops"):
        return {"id": "telops", "label": label, "ok": True, "detail": f"{len(spec['telops'])} つ"}
    if spec.get("telops_none"):
        return {"id": "telops", "label": label, "ok": True, "detail": f"無し（{spec['telops_none']}）"}
    n = len(spec.get("telop_candidates") or [])
    return {"id": "telops", "label": label, "ok": False,
            "detail": f"まだ決めていない（候補 {n} 個。説明を確かめて telops に移すか、telops_none に要らない理由を書く）"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="テロップの候補を字幕から出す")
    ap.add_argument("lock")
    ap.add_argument("--words", nargs="*", default=[], help="回の辞書の言葉")
    ap.add_argument("--known", nargs="*", default=[], help="出さない言葉（番組名・名前）")
    ap.add_argument("--n", type=int, default=8)
    a = ap.parse_args(argv)
    r = propose(json.loads(Path(a.lock).read_text(encoding="utf-8")), a.words, a.n, a.known)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
