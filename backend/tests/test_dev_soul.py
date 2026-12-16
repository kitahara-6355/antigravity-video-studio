"""開発者ソウルの「ズレを見つける点検」（段取り3）。

作り物のリポジトリ（tmp_path）に文書を置き、各点検がズレを見つける・見つけないことと、
原則の索引（principles.json）の形の確かめを見る。外には接続しない。文書はすべて合成。
"""
import json
from datetime import date
from pathlib import Path

import pytest
from soul import dev_soul as ds

REPO = Path(__file__).resolve().parents[2]

CLAUDE_OK = "## 憲法\n7. クラウド優先。Apps Script は `python -m backend.gas_deploy push|deploy <名前>`。PC の clasp は予備\n"

CONSTITUTION_OLD = """# 憲法

## 5. 開発

### 5.2 魂の継承
*   記憶: 消さずに足す。
*   哲学の深化: 演出哲学は Gemini によって抽出される。

## 7. 二人三脚

### 7.1 役割分担定義

| 役割 | 担当者 | 責務 |
| :--- | :--- | :--- |
| 管理者 | あなた | 最終的な「決定権」を持つ。 |
| チャンネル主 | 配信者 | 「好き・嫌い」でAIの提案を評価する。 |

### 7.2 階層型意思決定管理
*   最終的な公開承認は管理者が行う。

### 7.3 最低保証

#### 7.3.3 遵守義務

*   後退禁止: 必達の項目を下回らない。
*   後送項目の保全: 後送とした項目（O-4・O-5、A-1）は、いまは作らない。再判定は G2 のゲート。

## 8. 次の章
"""

CONSTITUTION_NEW = """# 憲法

### 5.2 魂の継承
*   記憶: 消さずに足す。手段は定額の範囲の道具。

### 7.1 役割分担定義

| 役割 | 担当者 | 責務 |
| :--- | :--- | :--- |
| 編集する人 | 美麗さん | 部分の編集・サムネ・曲を決めて仕上げる。 |

#### 7.3.3 遵守義務

*   後送項目の保全: 後送とした項目 O-4 は、選ぶ画面を3回使ったら再開する。
"""

BACKLOG = {"roadmap": {"gates": [{"id": "G1"}, {"id": "G2"}]}}

MANUAL_OLD = """# マニュアル

> **バージョン**: 2.2.0
> **最終更新**: 2026-05-21

## 使い方
素材を選ぶ。

## 🔄 更新履歴
| 日付 | 版 | 内容 |
|---|---|---|
| 2026-04-22 | 2.3.0 | 品質 |
| 2026-04-15 | 2.2.0 | DAG |
"""

JOURNAL_DUP = """# Journal

## 🚀 Entry 10: The Manual (知恵の伝承)
本文
## 🚀 Entry 11: The Two Stories
本文
## 🚀 Entry 10: The Manual (知恵の伝承)
写し
## 🌟 Prologue
## 🌟 Prologue
"""

JOURNAL_OK = "# Journal\n\n## 🚀 Entry 10: The Manual\n本文\n## 🚀 Entry 11: Two\n本文\n"


def _w(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture
def repo(tmp_path):
    """ズレの入った作り物のリポジトリ。"""
    _w(tmp_path, ds.CLAUDE_MD, CLAUDE_OK)
    _w(tmp_path, ds.CONSTITUTION, CONSTITUTION_OLD)
    _w(tmp_path, ds.VISION_BACKLOG, json.dumps(BACKLOG))
    _w(tmp_path, ds.JOURNAL, JOURNAL_DUP)
    _w(tmp_path, "docs/USER_MANUAL.md", MANUAL_OLD)
    _w(tmp_path, ".claude/skills/caption-review/SKILL.md",
       "# 朱入れ\n## 美麗さんが選ぶ画面\nスマホで開く。\n画面を直したら北原さんの PC で `clasp push`\n"
       "clasp は予備（ふだんは gas_deploy）\n")
    _w(tmp_path, ".claude/skills/taste-karte/SKILL.md", "# 好みカルテ\n")
    _w(tmp_path, ds.GAS_PROJECTS, json.dumps(
        {"projects": [{"name": "caption-review", "source": ".claude/skills/caption-review/webapp"}]}))
    _w(tmp_path, "backend/gemini_user.py", "import os\nfrom google import genai\n")
    _w(tmp_path, "backend/agents/vertex_user.py", "def f():\n    import vertexai\n")
    _w(tmp_path, "backend/clean.py", "import json\n")
    _w(tmp_path, "backend/tests/test_x.py", "from google import genai\n")
    _w(tmp_path, "backend/test_top.py", "from google import genai\n")
    _w(tmp_path, "backend/archives/old/x.py", "from google import genai\n")
    _w(tmp_path, "backend/agents/_deprecated/y.py", "import google.generativeai\n")
    _w(tmp_path, "backend/old_deprecated.py", "from google import genai\n")
    return tmp_path


@pytest.fixture
def clean_repo(tmp_path):
    """ズレの無い作り物のリポジトリ。"""
    _w(tmp_path, ds.CLAUDE_MD, CLAUDE_OK)
    _w(tmp_path, ds.CONSTITUTION, CONSTITUTION_NEW)
    _w(tmp_path, ds.VISION_BACKLOG, json.dumps(BACKLOG))
    _w(tmp_path, ds.JOURNAL, JOURNAL_OK)
    _w(tmp_path, "docs/USER_MANUAL.md",
       "# マニュアル\n> **バージョン**: 2.3.0\n> **最終更新**: 2026-12-16\n\n"
       "## 字幕の朱入れ\nスマホで開く。\n## 選ぶ画面\n## 好みカルテ\n\n| 2026-12-16 | 2.3.0 | 改訂 |\n")
    _w(tmp_path, ".claude/skills/caption-review/SKILL.md",
       "# 朱入れ\n## 美麗さんが選ぶ画面\nスマホで開く。\n`python -m backend.gas_deploy deploy caption-review`\n")
    _w(tmp_path, ".claude/skills/taste-karte/SKILL.md", "# 好みカルテ\n")
    _w(tmp_path, "backend/clean.py", "import json\n")
    return tmp_path


def _run(root, cid):
    return ds.CHECKS[cid].func(root)


# ---------------------------------------------------------------- a. clasp


def test_clasp_finds_pc_steps_and_skips_backup_lines(repo):
    fs = _run(repo, "cloud_vs_clasp")
    assert len(fs) == 1
    f = fs[0]
    assert f.doc == ".claude/skills/caption-review/SKILL.md"
    assert f.level == "ズレ"
    assert len(f.evidence) == 1 and f.evidence[0].startswith("4行目")
    assert "gas_deploy push|deploy caption-review" in f.fix


def test_clasp_suggests_registering_when_not_in_gas_ledger(repo):
    _w(repo, ".claude/skills/other/SKILL.md", "clasp push\n")
    f = next(x for x in _run(repo, "cloud_vs_clasp") if "other" in x.doc)
    assert "台帳" in f.fix and "<名前>" in f.fix


def test_clasp_clean(clean_repo):
    assert _run(clean_repo, "cloud_vs_clasp") == []


def test_clasp_flags_when_cloud_rule_is_missing(repo):
    _w(repo, ds.CLAUDE_MD, "# 何も書いていない\n")
    fs = _run(repo, "cloud_vs_clasp")
    assert [f.level for f in fs] == ["要確認"]


# ---------------------------------------------------------------- b. 役割分担


def test_owner_role_points_at_constitution_lines(repo):
    fs = _run(repo, "owner_role")
    assert len(fs) == 1
    ev = " ".join(fs[0].evidence)
    assert "決定権" in ev and "好き・嫌い" in ev and "管理者が行う" in ev
    assert all("行目" in e for e in fs[0].evidence)


def test_owner_role_clean_after_revision(clean_repo):
    assert _run(clean_repo, "owner_role") == []


def test_owner_role_missing_section_is_not_silent(repo):
    _w(repo, ds.CONSTITUTION, "# 憲法\n## 1. 哲学\n")
    assert [f.level for f in _run(repo, "owner_role")] == ["要確認"]


def test_section_stops_at_same_or_shallower_heading():
    text = "### 7.1 a\nx\n#### 7.1.1 b\ny\n### 7.2 c\nz\n"
    start, body = ds.section(text, "7.1")
    assert start == 1 and body == ["x", "#### 7.1.1 b", "y"]
    assert ds.section(text, "7.1.1")[1] == ["y"]
    assert ds.section(text, "7.3") is None


# ---------------------------------------------------------------- c. 課金の API


def test_metered_finds_constitution_and_production_imports_only(repo):
    fs = _run(repo, "metered_api")
    assert [f.level for f in fs] == ["ズレ", "要確認"]
    assert "Gemini" in fs[0].evidence[0]
    assert fs[1].evidence == ["backend/gemini_user.py:2", "backend/agents/vertex_user.py:2"]


def test_metered_clean(clean_repo):
    assert _run(clean_repo, "metered_api") == []


# ---------------------------------------------------------------- d. 後送の再開のきっかけ


def test_defer_shared_trigger_and_not_now(repo):
    fs = _run(repo, "defer_trigger")
    assert len(fs) == 1
    f = fs[0]
    assert f.level == "要確認"
    assert "O-4・O-5・A-1" in f.what and "いまは作らない" in f.what


def test_defer_missing_trigger_is_drift(repo):
    _w(repo, ds.CONSTITUTION, "#### 7.3.3 遵守義務\n* 後送とした項目（O-4）は壊さない。\n")
    fs = _run(repo, "defer_trigger")
    assert fs[0].level == "ズレ" and "再開のきっかけが書いていない" in fs[0].what


def test_defer_unknown_gate_is_drift(repo):
    _w(repo, ds.CONSTITUTION, "#### 7.3.3 遵守義務\n* 後送とした項目 O-4 は G9 のゲートで再判定。\n")
    fs = _run(repo, "defer_trigger")
    assert fs[0].level == "ズレ" and "G9" in fs[0].what


def test_defer_clean(clean_repo):
    assert _run(clean_repo, "defer_trigger") == []


# ---------------------------------------------------------------- e. ユーザーマニュアル


def test_manual_lists_missing_features_and_version_mismatch(repo):
    fs = _run(repo, "manual_stale")
    assert [f.level for f in fs] == ["ズレ", "要確認"]
    ev = " ".join(fs[0].evidence)
    assert "朱入れ" in ev and "選ぶ画面" in ev and "スマホ" in ev and "好みカルテ" in ev
    assert "評議会" not in ev  # council のスキルが無い作り物なので数えない
    assert "2026-05-21" in fs[0].where
    assert "2.3.0" in fs[1].what


def test_manual_feature_needs_marker_in_skill(repo):
    _w(repo, ".claude/skills/caption-review/SKILL.md", "# 朱入れ\n")
    ev = " ".join(_run(repo, "manual_stale")[0].evidence)
    assert "朱入れ" in ev and "選ぶ画面" not in ev and "スマホでの確認" not in ev


def test_manual_found_elsewhere(repo):
    (repo / "docs/USER_MANUAL.md").unlink()
    _w(repo, "guide/USER_MANUAL.md", MANUAL_OLD)
    assert ds.find_user_manual(repo) == "guide/USER_MANUAL.md"
    assert _run(repo, "manual_stale")[0].doc == "guide/USER_MANUAL.md"


def test_manual_clean(clean_repo):
    assert _run(clean_repo, "manual_stale") == []


# ---------------------------------------------------------------- f. VISION_JOURNAL


def test_journal_duplicates(repo):
    fs = _run(repo, "journal_duplicates")
    assert len(fs) == 1
    ev = fs[0].evidence
    assert "Entry 10: 3行・7行" in ev
    assert any("Prologue" in e for e in ev)
    assert not any("Entry 11" in e for e in ev)


def test_journal_clean(clean_repo):
    assert _run(clean_repo, "journal_duplicates") == []


# ---------------------------------------------------------------- 原則の索引


def _p(**kw):
    p = {"id": "P01-cloud-first", "summary": "作業はクラウドで回す。", "kind": "守ること",
         "sources": ["CLAUDE.md#第7条", "dev-records:decisions/0012"], "checks": list(ds.CHECKS), "status": "draft"}
    p.update(kw)
    return p


def test_validate_repository_principles():
    data = ds.load_principles(REPO)
    assert ds.validate(data, REPO) == []
    assert all(p["status"] == "draft" for p in data["principles"])
    assert {c for p in data["principles"] for c in p["checks"]} == set(ds.CHECKS)


def test_validate_ok(clean_repo):
    assert ds.validate({"principles": [_p()]}, clean_repo) == []


@pytest.mark.parametrize("change, word", [
    ({"kind": "願い"}, "kind"),
    ({"status": "done"}, "status"),
    ({"summary": "北原さんは「全部クラウドで」と言った。"}, "かぎかっこ"),
    ({"summary": "クラウドで回す。PC を使わない。"}, "1文"),
    ({"summary": "あ" * 81}, "80字"),
    ({"raw": "生の言葉"}, "知らない項目"),
    ({"id": "cloud"}, "id は"),
    ({"sources": []}, "sources"),
    ({"sources": ["docs/none.md#1"]}, "リポジトリに無い"),
    ({"sources": ["slack:general"]}, "外の記録の名前"),
    ({"checks": ["no_such_check"] + list(ds.CHECKS)}, "登録されていない"),
])
def test_validate_catches(clean_repo, change, word):
    errs = ds.validate({"principles": [_p(**change)]}, clean_repo)
    assert any(word in e for e in errs), errs


def test_validate_duplicate_id_and_unused_check(clean_repo):
    errs = ds.validate({"principles": [_p(checks=["owner_role"]), _p(checks=["owner_role"])]}, clean_repo)
    assert any("重なっている" in e for e in errs)
    assert any("cloud_vs_clasp を使う原則が無い" in e for e in errs)
    assert ds.validate([], None)


# ---------------------------------------------------------------- 回す・出す


def test_run_checks_links_principles_and_markdown(repo):
    principles = {"principles": [_p()]}
    fs = ds.run_checks(repo, principles)
    assert {f.check for f in fs} == set(ds.CHECKS)
    assert all(f.principles == ["P01-cloud-first"] for f in fs)
    md = ds.to_markdown(fs, principles, today=date(2026, 12, 16))
    assert md.startswith("# 改訂レビューに出すもの（2026-12-16 の点検）")
    assert "| # | 重さ | 原則 | 文書のどこ | どう食い違うか |" in md
    assert "P01-cloud-first 作業はクラウドで回す。" in md


def test_run_checks_clean_and_only(clean_repo):
    assert ds.run_checks(clean_repo, {"principles": []}) == []
    assert "見つかりませんでした" in ds.to_markdown([], None, today=date(2026, 12, 16))
    with pytest.raises(KeyError):
        ds.run_checks(clean_repo, {"principles": []}, only=["nope"])


def test_cli_check_json_md_and_strict(repo, tmp_path, capsys):
    _w(repo, ds.PRINCIPLES_PATH, json.dumps({"principles": [_p()]}, ensure_ascii=False))
    out_md = tmp_path / "out" / "review.md"
    out_md.parent.mkdir()
    assert ds.main(["--root", str(repo), "check", "--json", "--md", str(out_md), "--only", "journal_duplicates"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[0]["check"] == "journal_duplicates" and data[0]["principles"] == ["P01-cloud-first"]
    assert "改訂レビュー" in out_md.read_text(encoding="utf-8")
    assert ds.main(["--root", str(repo), "check", "--only", "journal_duplicates", "--strict"]) == 1
    assert ds.main(["--root", str(repo), "check", "--only", "nope"]) == 2


def test_cli_validate(clean_repo, capsys):
    _w(clean_repo, ds.PRINCIPLES_PATH, json.dumps({"principles": [_p()]}, ensure_ascii=False))
    assert ds.main(["--root", str(clean_repo), "validate"]) == 0
    _w(clean_repo, ds.PRINCIPLES_PATH, json.dumps({"principles": [_p(kind="x")]}, ensure_ascii=False))
    assert ds.main(["--root", str(clean_repo), "validate"]) == 1
    assert "NG" in capsys.readouterr().out


# ---------------------------------------------------------------- 第6版（第N条）の形


CONSTITUTION_V6 = """# 憲法（第6版）

## 第3条 役割（旧 §7.1・§7.2）

| 役割 | 人 | 受け持つこと |
| --- | --- | --- |
| 編集する人 | 美麗さん | 部分の直し、サムネ、曲を自分で決めて仕上げる |

編集する人の「好き・嫌い」を先に学ぶ。

## 第4条 使う人への約束（旧 §7.3・§15）

| 状態 | 項目 |
| --- | --- |
| 後送 | O-12 外の基準との比べ（再開: 月1の分析が3回分たまったら） |
| 後送 | A-1 起動の速さ（再開: 形B で問題になったら） |

## 第5条 記録と学び（旧 §5.2）

1. 消さずに足す。手段は生の声の記録、好みカルテ、月1の分析。

## 第30条 ほか
"""


def test_v6_articles_are_found_and_clean(clean_repo):
    _w(clean_repo, ds.CONSTITUTION, CONSTITUTION_V6)
    for cid in ("owner_role", "metered_api", "defer_trigger"):
        assert _run(clean_repo, cid) == [], cid


def test_v6_finds_drift_under_article_names(clean_repo):
    text = (CONSTITUTION_V6
            .replace("手段は生の声の記録", "手段は Gemini による抽出")
            .replace("| 後送 | A-1 起動の速さ（再開: 形B で問題になったら） |", "| 後送 | A-1 起動の速さ、A-5 の版 |"))
    _w(clean_repo, ds.CONSTITUTION, text)
    meter = _run(clean_repo, "metered_api")
    assert [f.where for f in meter] == ["第5条 記録と学び"]
    defer = _run(clean_repo, "defer_trigger")
    assert len(defer) == 1 and defer[0].level == "ズレ" and defer[0].where.startswith("第4条 使う人への約束")


def test_find_section_prefers_article_then_old_number():
    assert ds.find_section("## 第3条 役割\nx\n### 7.1 旧\ny\n", ds.ROLE_SECTIONS)[0] == "第3条"
    assert ds.find_section("### 7.1 旧\ny\n", ds.ROLE_SECTIONS)[0] == "7.1"
    assert ds.find_section("## 第30条 ほか\n", ("第3条",)) is None
