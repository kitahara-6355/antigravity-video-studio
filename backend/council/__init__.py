"""案を絞る仕組み（評議会）。段取り7（2026-12-16 北原さん「予定は全て前倒し」）。

タイトル・サムネ・ショートの場面の候補がたくさん出たとき、いくつかの見方（係）で点を付けて、
美麗さんに見せる数を3つほどに絞る。どの係がなぜその点を付けたかを短い日本語で残す。

旧版の憲法 §4「思考の評議会」の考え（専門家の見方を合わせ、議長が最後に決める）を、
AI の API を使わずに今の仕組みで実現する。旧版の Strategist（ブランドの守り手）・Director（感性）・
Analyst（数字と過去の声）の役は、ここでは次の係にあたる:

- 番組の決まり係（``RulesMember``）: 番組の決まり（タイトルの字数・60秒・edit_standards）を守っているか
- 視聴者に届くか係（``ReachMember``）: スマホの一覧で目に入るか・山があるか（目安）
- 美麗さんの好み係（``TasteMember``）: 好みカルテ（段取り4）を外から渡す。無いときは中立
- 数字を見る係（``NumbersMember``）: 過去の回の実績（CTR・再生数）。少ないときは中立

議長は人（美麗さん・北原さん）。評議会は絞るだけで、捨てた候補も理由ごと記録に残す。
費用は0円（AI を呼ばない）。

使い方（リポジトリ直下で）::

    python -m backend.council rank candidates.json [--karte karte.json] [--metrics past.json]
        [--keep 3] [--record DIR] [--spec choices_spec.json --qid thumb --question "サムネはどれにしますか"]
"""
from .core import (
    DEFAULT_KEEP,
    NEUTRAL,
    Candidate,
    Member,
    Score,
    format_result,
    load_candidates,
    merge_question,
    rank,
    record,
    to_question,
)
from .members import (
    NumbersMember,
    ReachMember,
    RulesMember,
    TasteMember,
    default_members,
)

__all__ = [
    "DEFAULT_KEEP",
    "NEUTRAL",
    "Candidate",
    "Member",
    "NumbersMember",
    "ReachMember",
    "RulesMember",
    "Score",
    "TasteMember",
    "default_members",
    "format_result",
    "load_candidates",
    "merge_question",
    "rank",
    "record",
    "to_question",
]
