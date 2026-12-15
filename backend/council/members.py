"""評議会の係。どの係も 0〜10 点と短い日本語の理由を返す（材料が無ければ 5 点の中立）。

係を増やすときは ``Member`` を継いで ``name``・``role``・``score`` を書き、``rank(members=[...])`` に足す。
"""
from __future__ import annotations

import re
from pathlib import Path
from statistics import mean
from typing import ClassVar

from .core import NEUTRAL, Candidate, Member, Score

try:  # python -m backend.council でも、PYTHONPATH=./backend でも読めるように
    from program_package.shorts_kit import MAX_SECONDS, TITLE_MAX
except ImportError:  # pragma: no cover
    from backend.program_package.shorts_kit import MAX_SECONDS, TITLE_MAX

# スマホの一覧でタイトルの頭として目に入る字数の目安（二次情報・実測ではない）
HEAD_CHARS = 20
GOOD_TITLE = (20, 45)
LONG_TITLE = 60
GOOD_SHORT = (15, 45)
HOOKS = ("実績", "失敗談", "格言", "意外な事実")  # shorts-cut の「ひと言で言える山」
_QUOTED = re.compile(r"「([^」]+)」")
_NUMBER = re.compile(r"[0-9０-９]|[一二三四五六七八九十百千万]+(?:年|回|歳|人|本|枚|つ)")


def _hits(words: list, text: str) -> list[str]:
    out = []
    for w in words:
        word = str(w.get("word") or w.get("text") or "") if isinstance(w, dict) else str(w)
        if word and word in text and word not in out:
            out.append(word)
    return out


# ---- 番組の決まり係 ----

class RulesMember(Member):
    """番組の決まり（program-package・shorts-cut・edit_standards）を守っているか。

    決まりに合わない（タイトル100字超・60秒超・決めた名前と違う など）は ``block`` を付け、残す側に入れない。
    """

    name = "rules"
    role = "番組の決まり係"

    def score(self, cand: Candidate, context: dict) -> Score:
        if cand.kind == "title":
            return self._title(cand, context)
        if cand.kind == "thumbnail":
            return self._thumbnail(cand, context)
        if cand.kind == "short":
            return self._short(cand, context)
        return self.neutral("この種類の決まりはまだ無いので中立")

    def _title(self, cand: Candidate, context: dict) -> Score:
        t = cand.text.strip()
        if not t:
            return self.made(0, ["タイトルの文がありません"], block="タイトルが空")
        if len(t) > TITLE_MAX:
            return self.made(0, [f"{len(t)}字"], block=f"タイトルが {len(t)} 字（{TITLE_MAX} 字まで）")
        if "<" in t or ">" in t:
            return self.made(0, ["< か > が入っている"], block="YouTube が受け付けない字（< >）")
        pts, why = 7.0, [f"{len(t)}字で決まりの内"]
        head = [str(w) for w in context.get("headline") or []]
        if head:  # program-package: タイトルは「ゲストの一番強い実績」を頭に置く
            first = [w for w in head if w in t[:HEAD_CHARS]]
            later = [w for w in head if w in t and w not in first]
            if first:
                pts += 2
                why.append(f"頭にゲストの実績「{first[0]}」")
            elif later:
                pts += 0.5
                why.append(f"実績「{later[0]}」が後ろのほう")
            else:
                pts -= 2
                why.append("ゲストの実績が入っていない")
        said = context.get("transcript")
        if said:  # 本編で言っていないことは書かない（かぎかっこの言葉だけ確かめる）
            flat = re.sub(r"[\s　]", "", str(said))
            missing = [q for q in _QUOTED.findall(t) if re.sub(r"[\s　]", "", q) not in flat]
            if missing:
                pts -= 3
                why.append(f"「{missing[0]}」は本編の字幕に無い")
        return self.made(pts, why)

    def _thumbnail(self, cand: Candidate, context: dict) -> Score:
        pts, why = 7.0, []
        decided = [str(n) for n in context.get("names") or []]
        names = [str(n) for n in cand.meta.get("names") or []]
        if decided and names and any(n not in decided for n in names):
            odd = [n for n in names if n not in decided]
            return self.made(0, [f"名前「{odd[0]}」"], block="名前が北原さんの決めた表記と違う")
        if cand.path:
            p = Path(cand.path)
            if not p.is_file():
                return self.made(0, ["絵のファイルが無い"], block="絵のファイルが無い")
            if cand.meta.get("finished"):  # 仕上げたサムネは投稿の線（program_quality.json）で測る
                bad = self._measure(p)
                if bad is None:
                    return self.made(0, ["画像として開けない"], block="画像として開けない")
                for label in bad:
                    pts -= 2
                    why.append(f"{label}が投稿の線に合わない")
                if not bad:
                    why.append("大きさ・形式・重さは投稿の線の内")
        if cand.meta.get("covers_bottom_right"):  # 右下は再生時間の表示に隠れる
            pts -= 2
            why.append("右下に大事な字がある（再生時間に隠れる）")
        return self.made(pts, why or ["決まりに合わない所は見つからない"])

    @staticmethod
    def _measure(path: Path) -> list[str] | None:
        try:
            from revenue import program_quality as pq
        except ImportError:  # pragma: no cover
            from backend.revenue import program_quality as pq
        rows = pq.measure_thumbnail(path, pq.load_config())
        if any(not r["measured"] for r in rows):
            return None
        return [r["label"] for r in rows if not r["ok"]]

    def _short(self, cand: Candidate, context: dict) -> Score:
        pts, why = 7.0, []
        sec = cand.meta.get("seconds")
        if sec is not None:
            if float(sec) > MAX_SECONDS:
                return self.made(0, [f"{float(sec):.1f}秒"], block=f"{MAX_SECONDS}秒を超えている")
            why.append(f"{float(sec):.0f}秒で決まりの内")
        else:
            why.append("長さが分からない")
            pts -= 1
        for k, label in (("starts_on_caption", "字幕の出だしで始まらない"), ("ends_on_caption", "字幕の終わりで終わらない")):
            if cand.meta.get(k) is False:
                pts -= 2
                why.append(label)
        catch = cand.meta.get("catch")
        if catch is not None and len(catch) != 2:
            pts -= 1
            why.append(f"キャッチが{len(catch)}行（決まりは2行）")
        side = cand.meta.get("subtitles")
        if side:
            failed = self._standards(side)
            if failed:
                pts -= min(4, len(failed))
                why.append("字幕の決まり " + "・".join(failed) + " を守れていない")
            else:
                why.append("字幕の決まり（edit_standards）を守っている")
        return self.made(pts, why)

    @staticmethod
    def _standards(side) -> list[str]:
        try:
            import edit_standards as es
        except ImportError:  # pragma: no cover
            from backend import edit_standards as es
        if not isinstance(side, dict):
            import json
            side = json.loads(Path(side).read_text(encoding="utf-8"))
        return [r["id"] for r in es.failed(es.check(side, es.load()))]


# ---- 視聴者に届くか係 ----

class ReachMember(Member):
    """スマホの一覧で目に入るか・山があるか。AI を呼ばない目安なので、理由に「目安」と書く。"""

    name = "reach"
    role = "視聴者に届くか係"

    def score(self, cand: Candidate, context: dict) -> Score:
        if cand.kind == "title":
            return self._title(cand, context)
        if cand.kind == "thumbnail":
            smile = cand.meta.get("smile")
            if smile is None:
                return self.neutral("表情の数値が無いので中立")
            pts = 3 + 6 * max(0.0, min(1.0, float(smile)))
            why = [f"笑顔の数値 {float(smile):.2f}"]
            if cand.meta.get("both_smiling"):
                pts += 1
                why.append("二人とも笑っている")
            return self.made(pts, why)
        if cand.kind == "short":
            return self._short(cand)
        return self.neutral("この種類の見方はまだ無いので中立")

    def _title(self, cand: Candidate, context: dict) -> Score:
        t = cand.text.strip()
        if not t:
            return self.neutral("タイトルの文が無いので中立")
        pts, why = NEUTRAL, []
        if GOOD_TITLE[0] <= len(t) <= GOOD_TITLE[1]:
            pts += 1
            why.append(f"{len(t)}字でスマホで読みきれる（目安）")
        elif len(t) > LONG_TITLE:
            pts -= 2
            why.append(f"{len(t)}字で後ろがスマホでは切れる（目安）")
        head = t[:HEAD_CHARS]
        strong = [str(w) for w in context.get("headline") or [] if str(w) in head]
        if strong or _NUMBER.search(head) or "「" in head:
            pts += 1.5
            why.append("頭の20字に目を引く言葉がある")
        if _NUMBER.search(t):
            pts += 1
            why.append("数がある")
        if "？" in t or "?" in t or _QUOTED.search(t):
            pts += 1
            why.append("続きが気になる形（問い・かぎかっこ）")
        return self.made(pts, why or ["目を引く所が見つからない"])

    def _short(self, cand: Candidate) -> Score:
        hook = str(cand.meta.get("hook") or "")
        sec = cand.meta.get("seconds")
        if not hook and sec is None:
            return self.neutral("山の種類も長さも分からないので中立")
        pts, why = NEUTRAL, []
        if hook in HOOKS:
            pts += 2
            why.append(f"ひと言で言える山（{hook}）")
        elif hook:
            why.append(f"山「{hook}」")
        if sec is not None:
            s = float(sec)
            if GOOD_SHORT[0] <= s <= GOOD_SHORT[1]:
                pts += 1
                why.append(f"{s:.0f}秒で見きりやすい（目安）")
            elif s < 10:
                pts -= 1
                why.append(f"{s:.0f}秒で短すぎるかもしれない")
        return self.made(pts, why)


# ---- 美麗さんの好み係 ----

class TasteMember(Member):
    """好みカルテ（段取り4・``backend/soul/taste_karte.py``）を外から渡す口。無いときは中立。

    渡せる形（どれでもよい）:

    - ``score(candidate_dict) -> (点, 理由) | None`` を持つ物、または同じ形の関数
    - 辞書 ``{"likes": [言葉…], "dislikes": [言葉…]}``（言葉は文字か ``{"word": …}``）。
      種類ごとに分けるなら ``{"by_kind": {"title": {...}, "thumbnail": {...}}}``
    """

    name = "taste"
    role = "美麗さんの好み係"

    def __init__(self, karte=None, person: str = "美麗"):
        self.karte = karte
        self.person = person

    def score(self, cand: Candidate, context: dict) -> Score:
        k = self.karte
        if k is None:
            return self.neutral(f"{self.person}さんの好みカルテがまだ無いので中立")
        fn = None if isinstance(k, dict) else (getattr(k, "score", None) or (k if callable(k) else None))
        if fn is not None:
            got = fn({"key": cand.key, "kind": cand.kind, "label": cand.label, "text": cand.text,
                      "path": cand.path, "meta": cand.meta})
            if not got:
                return self.neutral("カルテに当てはまる好みが無いので中立")
            pts, reason = got
            return self.made(float(pts), [str(reason)])
        if not isinstance(k, dict):
            return self.neutral("カルテの形が読めないので中立")
        part = (k.get("by_kind") or {}).get(cand.kind) or k
        likes, dislikes = _hits(part.get("likes") or [], cand.words), _hits(part.get("dislikes") or [], cand.words)
        if not likes and not dislikes:
            return self.neutral("カルテに当てはまる言葉が無いので中立")
        why = [f"好き「{w}」" for w in likes] + [f"苦手「{w}」" for w in dislikes]
        return self.made(NEUTRAL + 2 * len(likes) - 2 * len(dislikes), why)


# ---- 数字を見る係 ----

def features(text: str, kind: str, tags: list | None = None, headline: list | None = None) -> set[str]:
    """数字係が比べる目印。過去の回と今の候補に同じ物差しを当てる。"""
    f = {f"目印:{t}" for t in tags or []}
    if kind == "title" and text:
        t = text.strip()
        if _NUMBER.search(t):
            f.add("数入り")
        if _QUOTED.search(t):
            f.add("かぎかっこ入り")
        if "？" in t or "?" in t:
            f.add("問いの形")
        if any(str(w) in t[:HEAD_CHARS] for w in headline or []):
            f.add("頭に実績")
        f.add("短め" if len(t) <= GOOD_TITLE[1] else "長め")
    return f


class NumbersMember(Member):
    """過去の回の実績で、同じ目印の候補が数字を取れていたかを見る。

    ``metrics`` は過去の候補の実績の配列: ``{"kind": "title", "text": …, "tags": […], "ctr": 5.2}``
    （ショートは ``views``）。数字は YouTube Studio の実測を写した物だけを入れる（推測で埋めない）。
    同じ種類で ``min_records`` 本に満たないときは中立。
    """

    name = "numbers"
    role = "数字を見る係"
    METRIC: ClassVar[dict] = {"title": ("ctr", "CTR", "%"), "thumbnail": ("ctr", "CTR", "%"), "short": ("views", "再生", "回")}

    def __init__(self, metrics: list | None = None, min_records: int = 3, min_same: int = 2):
        self.metrics = list(metrics or [])
        self.min_records = min_records
        self.min_same = min_same

    def score(self, cand: Candidate, context: dict) -> Score:
        if cand.kind not in self.METRIC:
            return self.neutral("この種類の数字はまだ無いので中立")
        key, label, unit = self.METRIC[cand.kind]
        head = context.get("headline") or []
        past = [(features(str(m.get("text") or ""), cand.kind, m.get("tags"), head), float(m[key]))
                for m in self.metrics if m.get("kind") == cand.kind and m.get(key) not in (None, "")]
        if not past:
            return self.neutral("過去の実績がまだ無いので中立")
        if len(past) < self.min_records:
            return self.neutral(f"過去の実績が {len(past)} 本で少ないので中立（{self.min_records} 本から見る）")
        overall = mean(v for _, v in past)
        if overall <= 0:
            return self.neutral(f"過去の{label}が 0 なので中立")
        mine = features(cand.text, cand.kind, cand.meta.get("tags"), head)
        notes, moves = [], []
        for feat in sorted(mine):
            same = [v for f, v in past if feat in f]
            if len(same) < self.min_same:
                continue
            avg = mean(same)
            moves.append(max(-3.0, min(3.0, (avg / overall - 1) * 10)))
            notes.append(f"{feat.replace('目印:', '')}は過去{len(same)}本で平均{label} {avg:.1f}{unit}（全体 {overall:.1f}{unit}）")
        if not moves:
            return self.neutral(f"同じ目印の実績が無いので中立（過去 {len(past)} 本）")
        return self.made(NEUTRAL + mean(moves), notes[:2])


def default_members(karte=None, metrics: list | None = None) -> list[Member]:
    """いつもの4つの係。重みはどれも 1（変えるなら ``weight`` を書き換えた係を渡す）。"""
    return [RulesMember(), ReachMember(), TasteMember(karte), NumbersMember(metrics)]
