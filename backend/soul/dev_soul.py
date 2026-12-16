"""開発者ソウルの「ズレを見つける点検」（段取り3の一部）。

北原さんが現認した文書（憲法・VISION_JOURNAL・白書・ユーザーマニュアル・CLAUDE.md・決定記録など）を
「開発者ソウル」として扱い、いま生きている文書やスキルがそれと食い違っていないかを機械で突き合わせる。
食い違いは直さずに一覧にして、改訂レビュー（北原さんとの読み合わせ）に出す。どちらに合わせるかは人が決める。

- 原則の索引: ``docs/dev_soul/principles.json``。1件 = 原則の短い言い換え（自分の言葉）と出どころの場所だけ。
  北原さんの生の言葉はリポジトリに入れない（公開のため）。原文はリポジトリの外
  （``/mnt/project-files/soul/developer/``・非公開の dev-records）に置き、ここには場所の名前だけを書く
- 点検: ``CHECKS`` に登録した関数。どれもリポジトリのファイルを読むだけで、外に接続しない。AI も呼ばない（0円）
- 憲法 ``backend/branding/PROJECT_CONSTITUTION.md`` は読むだけ。この道具は文書を書き換えない。
  第6版（2026-12-16）の「第N条」を先に探し、無ければ旧版（v5.0）の節の番号を探す。旧版は
  ``backend/branding/archives/PROJECT_CONSTITUTION_v5.0.md`` に保管

使い方（リポジトリ直下で）::

    python -m backend.soul.dev_soul check                    # 改訂レビューに出すものの表
    python -m backend.soul.dev_soul check --json             # 機械が読む形
    python -m backend.soul.dev_soul check --md <出力先.md>   # 表を Markdown のファイルに書く
    python -m backend.soul.dev_soul check --only cloud_vs_clasp --strict   # ズレがあれば終了コード 1
    python -m backend.soul.dev_soul validate                 # principles.json の形を確かめる
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

PRINCIPLES_PATH = "docs/dev_soul/principles.json"
CONSTITUTION = "backend/branding/PROJECT_CONSTITUTION.md"
JOURNAL = "backend/branding/VISION_JOURNAL.md"
CLAUDE_MD = "CLAUDE.md"
SKILLS_DIR = ".claude/skills"
GAS_PROJECTS = "backend/config/gas_projects.json"
VISION_BACKLOG = "backend/branding/vision_backlog.json"

# 原則の種類（北原さんの言い方に合わせた3つ）
KINDS = ("問題意識", "理想の形", "守ること")
# 中身が確定したか。draft = 北原さんとの読み合わせ前
STATUSES = ("draft", "agreed", "retired")
# リポジトリの外の記録（名前だけを書く。中身は写さない）
EXTERNAL_PREFIXES = ("dev-records:", "soul-developer:", "drive:")
PRINCIPLE_KEYS = {"id", "summary", "kind", "sources", "checks", "status", "note"}
REQUIRED_KEYS = {"id", "summary", "kind", "sources", "checks", "status"}

# 点検の結果の重さ。ズレ = 文書どうしがはっきり食い違う。要確認 = 人が読んで決める必要がある
LEVELS = ("ズレ", "要確認")

_SKIP_DIRS = {".git", "node_modules", "archives", "_deprecated", "__pycache__", ".venv", "venv",
              "antigravity_phase18_stable_v1", "antigravity_phase19_experimental_v1"}


@dataclass
class Finding:
    """1件の食い違い。``principles`` は check の結果を索引と結び付けたときに入る。"""

    check: str
    doc: str
    where: str
    what: str
    level: str = "ズレ"
    evidence: list[str] = field(default_factory=list)
    fix: str = ""
    principles: list[str] = field(default_factory=list)


@dataclass
class Check:
    id: str
    title: str
    func: Callable[[Path], list[Finding]]


CHECKS: dict[str, Check] = {}


def check(check_id: str, title: str):
    """点検を登録する。関数はリポジトリの根（Path）を受け取り、Finding のリストを返す。"""

    def deco(func: Callable[[Path], list[Finding]]):
        if check_id in CHECKS:
            raise ValueError(f"点検の id が重なっています: {check_id}")
        CHECKS[check_id] = Check(check_id, title, func)
        return func

    return deco


# ---------------------------------------------------------------- 読むための小道具


def _read(root: Path, rel: str) -> str | None:
    p = root / rel
    try:
        return p.read_text(encoding="utf-8")
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
        return None


def _short(line: str, n: int = 140) -> str:
    s = re.sub(r"\s+", " ", line.replace("**", "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def section(text: str, number: str) -> tuple[int, list[str]] | None:
    """Markdown の ``## 7`` や ``### 7.1`` の節を探す。(見出しの行番号, 節の中の行) を返す。

    節は、同じ深さかもっと浅い次の見出しの手前まで。見つからなければ None。
    """
    lines = text.splitlines()
    head = re.compile(r"^(#{1,6})\s*" + re.escape(number) + r"(?![\d.])")
    for i, line in enumerate(lines):
        m = head.match(line)
        if not m:
            continue
        depth = len(m.group(1))
        body = []
        for line2 in lines[i + 1:]:
            m2 = re.match(r"^(#{1,6})\s", line2)
            if m2 and len(m2.group(1)) <= depth:
                break
            body.append(line2)
        return i + 1, body
    return None


# 憲法の節の目印。第6版の条を先に、旧版（v5.0）の番号を後に探す
ROLE_SECTIONS = ("第3条", "7.1")
SOUL_SECTIONS = ("第5条", "5.2")
DEFER_SECTIONS = ("第4条", "7.3.3")


def find_section(text: str, names: tuple[str, ...]) -> tuple[str, int, list[str]] | None:
    """``names`` の順に節を探し、最初に見つかった (目印, 見出しの行番号, 節の中の行) を返す。"""
    for name in names:
        sec = section(text, name)
        if sec is not None:
            return name, sec[0], sec[1]
    return None


def _label(name: str) -> str:
    return name if name.startswith("第") else f"§{name}"


def _missing_marker(check_id: str, doc: str, what: str) -> Finding:
    """点検の目印が見つからない。黙って通さず、人が見る項目として出す。"""
    return Finding(check_id, doc, "（見つからない）", what, level="要確認",
                   fix="文書の形が変わったなら、点検の目印（dev_soul.py）を新しい形に合わせる")


# ---------------------------------------------------------------- a. クラウドで反映 と PC の clasp


@check("cloud_vs_clasp", "クラウドで反映する決まりと、スキル文書に残る PC の clasp 手順")
def check_cloud_vs_clasp(root: Path) -> list[Finding]:
    claude = _read(root, CLAUDE_MD) or ""
    if "gas_deploy" not in claude:
        return [_missing_marker("cloud_vs_clasp", CLAUDE_MD,
                                "CLAUDE.md に Apps Script をクラウドから送る手順（gas_deploy）が見つからない")]
    gas = _gas_projects(root)
    out = []
    skills = root / SKILLS_DIR
    for md in sorted(skills.glob("*/SKILL.md")) if skills.is_dir() else []:
        hits = []
        for no, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\bclasp\b", line) and "予備" not in line:
                hits.append(f"{no}行目: {_short(line)}")
        if not hits:
            continue
        skill = md.parent.name
        rel = md.relative_to(root).as_posix()
        names = [g["name"] for g in gas if str(g.get("source", "")).startswith(f"{SKILLS_DIR}/{skill}")]
        fix = ("手順を `python -m backend.gas_deploy push|deploy " + (names[0] if names else "<名前>")
               + "` に置き換え、clasp は「予備」と書く")
        if not names:
            fix += "（台帳 gas_projects.json にまだ無いので、先に登録する）"
        out.append(Finding(
            "cloud_vs_clasp", rel, f"{len(hits)} か所",
            "Apps Script はクラウドから送る（PC の clasp は予備）決まりなのに、手順として北原さんの PC の clasp を書いている",
            evidence=hits, fix=fix))
    return out


def _gas_projects(root: Path) -> list[dict]:
    raw = _read(root, GAS_PROJECTS)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    projects = data.get("projects", []) if isinstance(data, dict) else []
    return [p for p in projects if isinstance(p, dict) and p.get("name")]


# ---------------------------------------------------------------- b. 美麗さんが1人で編集できる と 憲法 第3条（旧版 §7.1）


@check("owner_role", "編集する人が1人で決められることと、憲法の役割（第3条、旧版 §7.1）")
def check_owner_role(root: Path) -> list[Finding]:
    text = _read(root, CONSTITUTION)
    if text is None:
        return [_missing_marker("owner_role", CONSTITUTION, "憲法のファイルが見つからない")]
    found = find_section(text, ROLE_SECTIONS)
    if found is None:
        return [_missing_marker("owner_role", CONSTITUTION, "憲法に 第3条（役割）も §7.1（役割分担）も見つからない")]
    name, start, body = found
    admin = [(start + i, ln) for i, ln in enumerate(body, 1) if "決定権" in ln]
    owner = [(start + i, ln) for i, ln in enumerate(body, 1) if "好き" in ln and "嫌い" in ln]
    if not (admin and owner):
        return []
    ev = [f"{no}行目: {_short(ln)}" for no, ln in admin + owner]
    sec2 = section(text, "7.2") if name == "7.1" else None
    if sec2:
        s2, b2 = sec2
        ev += [f"{s2 + i}行目: {_short(ln)}" for i, ln in enumerate(b2, 1) if "管理者が行う" in ln]
    return [Finding(
        "owner_role", CONSTITUTION, "§7.1 役割分担（と §7.2）" if name == "7.1" else f"{_label(name)} 役割",
        "編集する人（チャンネル主）は好き嫌いを評価するだけで、決めるのは管理者、という書き方のまま。"
        "部分の編集・サムネ・曲は編集する人が担当し、1人で編集できる形をめざす方針と食い違う",
        evidence=ev,
        fix=f"読み合わせで、{_label(name)} の役割の書き方を今の担当に合わせるか、方針のほうを見直すかを決める（憲法は北原さんと協働）")]


# ---------------------------------------------------------------- c. 課金の API を使わない と 本番の経路


_METERED_IMPORT = re.compile(
    r"^\s*(from\s+google\s+import\s+(genai|generativeai)\b|import\s+google\.(genai|generativeai)\b"
    r"|from\s+google\.(genai|generativeai)\b|import\s+vertexai\b|from\s+vertexai\b"
    r"|from\s+google\.cloud\s+import\s+aiplatform\b|from\s+google\.cloud\.aiplatform\b|import\s+google\.cloud\.aiplatform\b)")


def _is_production_py(rel: Path) -> bool:
    if any(part in _SKIP_DIRS or part == "tests" for part in rel.parts[:-1]):
        return False
    name = rel.name
    return not (name.startswith("test_") or name.endswith("_test.py") or "deprecated" in name)


def metered_imports(root: Path) -> list[str]:
    """backend の本番のコード（テスト・過去版・廃止予定を除く）で、従量課金の AI を読み込む所。"""
    base = root / "backend"
    found = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and d != "tests")
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            p = Path(dirpath) / fn
            rel = p.relative_to(root)
            if not _is_production_py(rel):
                continue
            try:
                lines = p.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for no, line in enumerate(lines, 1):
                if _METERED_IMPORT.match(line):
                    found.append(f"{rel.as_posix()}:{no}")
                    break
    return found


@check("metered_api", "課金の API を使わない決まりと、本番の経路の Gemini などの呼び出し")
def check_metered_api(root: Path) -> list[Finding]:
    out = []
    text = _read(root, CONSTITUTION)
    found = find_section(text, SOUL_SECTIONS) if text else None
    if found is None:
        out.append(_missing_marker("metered_api", CONSTITUTION, "憲法に 第5条（記録と学び）も §5.2（魂の継承）も見つからない"))
    else:
        name, start, body = found
        hits = [f"{start + i}行目: {_short(ln)}" for i, ln in enumerate(body, 1)
                if re.search(r"Gemini|Vertex|google\.genai", ln)]
        if hits:
            out.append(Finding(
                "metered_api", CONSTITUTION,
                "§5.2 魂の継承（Soul Narrative）" if name == "5.2" else f"{_label(name)} 記録と学び",
                "魂の継承（哲学の抽出と統合）を Gemini で行う書き方のまま。定額と無料の範囲だけで作る決まりでは、"
                "新しい仕組みに Gemini API を前提にしない。消さずに足す・哲学を継ぐという考えは残し、手段を置き換える必要がある",
                evidence=hits,
                fix=f"読み合わせで {_label(name)} の手段の書き方を決める（生の声の記録・好みカルテ・月1の分析は AI の API を呼ばない）"))
    imports = metered_imports(root)
    if imports:
        out.append(Finding(
            "metered_api", "backend/（本番のコード）", f"{len(imports)} ファイル",
            "本番のコードに google.genai / Vertex AI を読み込む所がある。前から無料枠で作ってきた物は使えなくなるまで使ってよいが、"
            "課金が起きる使い方は不可。1つずつ、無料枠の範囲か、置き換えるか、後送にするかを決める必要がある",
            level="要確認", evidence=imports,
            fix="ファイルごとに「無料枠のまま／置き換える／後送（再開のきっかけつき）」を表にして読み合わせに出す"))
    return out


# ---------------------------------------------------------------- d. 後送にしても捨てない と 憲法 第4条（旧版 §7.3.3）


_TRIGGER = re.compile(r"再開|再判定|きっかけ|resume", re.IGNORECASE)


@check("defer_trigger", "後送にしても捨てない決まりと、憲法の後送の項目の再開のきっかけ（第4条、旧版 §7.3.3）")
def check_defer_trigger(root: Path) -> list[Finding]:
    text = _read(root, CONSTITUTION)
    found = find_section(text, DEFER_SECTIONS) if text else None
    if found is None:
        return [_missing_marker("defer_trigger", CONSTITUTION, "憲法に 第4条（使う人への約束）も §7.3.3（遵守義務）も見つからない")]
    name, start, body = found
    where = "§7.3.3 遵守義務" if name == "7.3.3" else f"{_label(name)} 使う人への約束"
    out = []
    gates = _gate_ids(root)
    for i, ln in enumerate(body, 1):
        if "後送" not in ln:
            continue
        no = start + i
        ids = sorted(set(re.findall(r"\b[OA]-\d+\b", ln)), key=lambda s: (s[0] != "O", int(s[2:])))
        ev = [f"{no}行目: {_short(ln, 200)}"]
        problems = []
        level = "要確認"
        if not _TRIGGER.search(ln):
            problems.append("再開のきっかけが書いていない")
            level = "ズレ"
        elif len(ids) > 1:
            problems.append(f"{len(ids)} 件（{'・'.join(ids)}）の再開のきっかけが1つの文にまとめてあり、項目ごとに何が起きたら再開するかが書いていない")
        for g in re.findall(r"\bG\d+\b", ln):
            if gates is not None and g not in gates:
                problems.append(f"きっかけのゲート {g} が正典（vision_backlog.json）のゲートに無い")
                level = "ズレ"
        if "いまは作らない" in ln:
            problems.append("「いまは作らない」とあり、後送の機能も含めて前倒しで作る今の方針と合っているか確かめる必要がある")
        if problems:
            out.append(Finding(
                "defer_trigger", CONSTITUTION, f"{where}（{no}行目）", "。".join(problems),
                level=level, evidence=ev,
                fix="項目ごとに「何が起きたら再開するか」を1行ずつ書く案を作り、読み合わせに出す"))
    return out


def _gate_ids(root: Path) -> set[str] | None:
    raw = _read(root, VISION_BACKLOG)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    found: set[str] = set()

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("gates"), list):
                found.update(g["id"] for g in x["gates"] if isinstance(g, dict) and isinstance(g.get("id"), str))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(data)
    return found or None


# ---------------------------------------------------------------- e. 文書の体系 と ユーザーマニュアル


# あとから入った機能と、マニュアルに載っていれば出てくるはずの言葉。
# skill のフォルダがあり、marker（あれば）が SKILL.md に書いてあるときだけ「入った機能」として数える
FEATURES: list[dict] = [
    {"label": "字幕の朱入れ（スマホで字幕を確かめて直す画面）", "skill": "caption-review", "keywords": ["朱入れ"]},
    {"label": "美麗さんが選ぶ画面（サムネ・曲・直したい場面）", "skill": "caption-review", "marker": "選ぶ画面",
     "keywords": ["選ぶ画面"]},
    {"label": "スマホでの確認の手順", "skill": "caption-review", "marker": "スマホ", "keywords": ["スマホ", "iPhone"]},
    {"label": "対談の raw から字幕つきの完成版を作る", "skill": "interview-edit", "keywords": ["対談の raw", "interview-edit"]},
    {"label": "番組の飾り（OP・章の見出し・名前のポップ）", "skill": "episode-finish", "keywords": ["名前のポップ", "章の見出し"]},
    {"label": "話に合った絵の差し込み", "skill": "b-roll-insert", "keywords": ["差し込"]},
    {"label": "投稿の準備（タイトル案・概要欄・チャプター）", "skill": "program-package", "keywords": ["概要欄"]},
    {"label": "完成版からのショートの切り出し", "skill": "shorts-cut", "keywords": ["shorts-cut", "ショートの切り出し"]},
    {"label": "候補を4つの係で比べる評議会", "skill": "council", "keywords": ["4つの係"]},
    {"label": "好みカルテ", "skill": "taste-karte", "keywords": ["好みカルテ"]},
    {"label": "月1回の分析と成長の見える化", "skill": "monthly-soul", "keywords": ["月1回", "月に1回"]},
    {"label": "Google Drive の置き場の決まり", "skill": "drive-layout", "keywords": ["Drive"]},
    {"label": "Google Vids との併用", "skill": "vids-assist", "keywords": ["Vids"]},
]


def find_user_manual(root: Path) -> str | None:
    for cand in ("docs/USER_MANUAL.md", "USER_MANUAL.md"):
        if (root / cand).is_file():
            return cand
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        if "USER_MANUAL.md" in filenames:
            return (Path(dirpath) / "USER_MANUAL.md").relative_to(root).as_posix()
    return None


def _version_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def _git_commits_since(root: Path, since: str, path: str) -> int | None:
    try:
        r = subprocess.run(["git", "-C", str(root), "log", f"--since={since}", "--format=%h", "--", path],
                           capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return len([x for x in r.stdout.splitlines() if x.strip()])


@check("manual_stale", "文書の体系（憲法 第7条、旧版 §24）と、ユーザーマニュアルの古さ")
def check_manual_stale(root: Path) -> list[Finding]:
    rel = find_user_manual(root)
    if rel is None:
        return [_missing_marker("manual_stale", "USER_MANUAL.md", "ユーザーマニュアルが見つからない")]
    text = _read(root, rel) or ""
    out = []
    m = re.search(r"最終更新\**\s*[:：]\s*\**\s*(\d{4}-\d{2}-\d{2})", text)
    updated = m.group(1) if m else None
    missing = []
    for f in FEATURES:
        skill_md = _read(root, f"{SKILLS_DIR}/{f['skill']}/SKILL.md")
        if skill_md is None or (f.get("marker") and f["marker"] not in skill_md):
            continue
        if not any(k in text for k in f["keywords"]):
            missing.append(f"{f['label']}（{SKILLS_DIR}/{f['skill']}）")
    if missing:
        ev = list(missing)
        if updated:
            n = _git_commits_since(root, updated, SKILLS_DIR)
            if n:
                ev.append(f"最終更新（{updated}）のあとに、スキルの手順を変えた commit が {n} 件ある")
        out.append(Finding(
            "manual_stale", rel, f"最終更新 {updated or '（書いていない）'}",
            f"新しい機能を入れたら必ずマニュアルを直す決まりなのに、後から入った {len(missing)} 件の機能が載っていない。"
            "使う人（美麗さん・北原さん）がマニュアルを見ても今の手順が分からない",
            evidence=ev,
            fix="今の手順（スマホで開く画面・選ぶ・仕上げ）を中心に、マニュアルの改訂案を作って読み合わせに出す"))
    head = re.search(r"バージョン\**\s*[:：]\s*\**\s*(\d+\.\d+\.\d+)", text)
    rows = re.findall(r"^\|\s*\d{4}-\d{2}-\d{2}\s*\|\s*(\d+\.\d+\.\d+)\s*\|", text, flags=re.MULTILINE)
    if head and rows:
        top = max(rows, key=_version_tuple)
        if _version_tuple(top) > _version_tuple(head.group(1)):
            out.append(Finding(
                "manual_stale", rel, "先頭の版と更新履歴",
                f"先頭の版は {head.group(1)} なのに、更新履歴には {top} がある。どちらが今の版か分からない",
                level="要確認", evidence=[f"先頭: {head.group(1)}", f"更新履歴の最新: {top}"],
                fix="マニュアルを改訂するときに版の番号をそろえる"))
    return out


# ---------------------------------------------------------------- f. VISION_JOURNAL の Entry の重複


@check("journal_duplicates", "思想の記録（VISION_JOURNAL）の Entry の重複")
def check_journal_duplicates(root: Path) -> list[Finding]:
    text = _read(root, JOURNAL)
    if text is None:
        return [_missing_marker("journal_duplicates", JOURNAL, "VISION_JOURNAL.md が見つからない")]
    by_num: dict[str, list[int]] = {}
    by_head: dict[str, list[int]] = {}
    for no, line in enumerate(text.splitlines(), 1):
        if not line.startswith("## "):
            continue
        head = line[3:].strip()
        by_head.setdefault(head, []).append(no)
        m = re.search(r"\bEntry\s+(\d+)\b", head)
        if m:
            by_num.setdefault(m.group(1), []).append(no)
    ev = []
    for num, nos in sorted(by_num.items(), key=lambda kv: int(kv[0])):
        if len(nos) > 1:
            ev.append(f"Entry {num}: {'行・'.join(map(str, nos))}行")
    for head, nos in by_head.items():
        if len(nos) > 1 and not re.search(r"\bEntry\s+\d+\b", head):
            ev.append(f"見出し「{_short(head, 60)}」: {'行・'.join(map(str, nos))}行")
    if not ev:
        return []
    return [Finding(
        "journal_duplicates", JOURNAL, f"{len(ev)} 件の見出し",
        "同じ番号や同じ見出しの Entry が2回以上入っている。写し間違いと思われ、思想の流れが1本の筋で読めない",
        evidence=ev,
        fix="どちらが正しい版かを北原さんと確かめ、重複を1つにする案を出す（VISION_JOURNAL は管理者が手で更新する）")]


# ---------------------------------------------------------------- 原則の索引


def load_principles(root: Path, rel: str = PRINCIPLES_PATH) -> dict:
    return json.loads((root / rel).read_text(encoding="utf-8"))


def validate(data, root: Path | None = None) -> list[str]:
    """principles.json の形を確かめる。問題の文のリスト（空なら合格）。

    root を渡すと、出どころのリポジトリ内のファイルが実在するかも確かめる。
    """
    errs: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("principles"), list):
        return ["一番外は {\"principles\": [...]} の形にする"]
    seen: set[str] = set()
    used_checks: set[str] = set()
    for n, p in enumerate(data["principles"], 1):
        tag = f"{n}件目"
        if not isinstance(p, dict):
            errs.append(f"{tag}: 1件は dict にする")
            continue
        pid = p.get("id")
        if isinstance(pid, str) and pid:
            tag = f"{pid}"
        for k in sorted(REQUIRED_KEYS - p.keys()):
            errs.append(f"{tag}: {k} が無い")
        for k in sorted(p.keys() - PRINCIPLE_KEYS):
            errs.append(f"{tag}: 知らない項目 {k}（生の言葉や本文を入れる欄は無い）")
        if not (isinstance(pid, str) and re.fullmatch(r"P\d{2}-[a-z0-9-]+", pid)):
            errs.append(f"{tag}: id は P01-cloud-first のような形にする")
        elif pid in seen:
            errs.append(f"{tag}: id が重なっている")
        else:
            seen.add(pid)
        summary = p.get("summary")
        if not (isinstance(summary, str) and summary.strip()):
            errs.append(f"{tag}: summary（短い言い換え）が空")
        else:
            body = summary.strip().rstrip("。")
            if "。" in body:
                errs.append(f"{tag}: summary は1文にする")
            if len(summary) > 80:
                errs.append(f"{tag}: summary は80字以内にする（いま {len(summary)} 字）")
            if re.search(r"[「」『』\"“”]", summary):
                errs.append(f"{tag}: summary にかぎかっこを使わない（生の言葉を写さず、自分の言葉で言い換える）")
        if p.get("kind") not in KINDS:
            errs.append(f"{tag}: kind は {'・'.join(KINDS)} のどれか")
        if p.get("status") not in STATUSES:
            errs.append(f"{tag}: status は {'・'.join(STATUSES)} のどれか")
        sources = p.get("sources")
        if not (isinstance(sources, list) and sources and all(isinstance(s, str) and s for s in sources)):
            errs.append(f"{tag}: sources は1つ以上の文字列のリスト")
        else:
            for s in sources:
                if s.startswith(EXTERNAL_PREFIXES):
                    continue
                if ":" in s.split("#", 1)[0]:
                    errs.append(f"{tag}: 出どころ {s} の外の記録の名前は {'・'.join(EXTERNAL_PREFIXES)} のどれかにする")
                    continue
                path = s.split("#", 1)[0]
                if root is not None and not (root / path).exists():
                    errs.append(f"{tag}: 出どころ {path} がリポジトリに無い")
        checks = p.get("checks")
        if not (isinstance(checks, list) and all(isinstance(c, str) for c in checks)):
            errs.append(f"{tag}: checks は点検の id のリスト")
        else:
            for c in checks:
                if c not in CHECKS:
                    errs.append(f"{tag}: 点検 {c} は登録されていない")
                used_checks.add(c)
    for c in sorted(set(CHECKS) - used_checks):
        errs.append(f"点検 {c} を使う原則が無い（どの原則のための点検かを書く）")
    return errs


# ---------------------------------------------------------------- 点検を回す


def run_checks(root: Path = REPO, principles: dict | None = None, only: list[str] | None = None) -> list[Finding]:
    """登録した点検を回し、原則の索引と結び付けた Finding のリストを返す。"""
    if principles is None:
        try:
            principles = load_principles(root)
        except (FileNotFoundError, json.JSONDecodeError):
            principles = {"principles": []}
    owners: dict[str, list[str]] = {}
    for p in principles.get("principles", []):
        if isinstance(p, dict):
            for c in p.get("checks") or []:
                owners.setdefault(c, []).append(p.get("id", "?"))
    ids = only or list(CHECKS)
    unknown = [c for c in ids if c not in CHECKS]
    if unknown:
        raise KeyError(f"登録されていない点検: {', '.join(unknown)}")
    out = []
    for cid in ids:
        for f in CHECKS[cid].func(root):
            f.principles = owners.get(cid, [])
            out.append(f)
    return out


def _cell(s: str) -> str:
    return s.replace("|", "／").replace("\n", " ")


def to_markdown(findings: list[Finding], principles: dict | None = None, today: date | None = None) -> str:
    today = today or datetime.now(timezone(timedelta(hours=9))).date()
    summ = {p.get("id"): p.get("summary", "") for p in (principles or {}).get("principles", []) if isinstance(p, dict)}
    n_drift = sum(1 for f in findings if f.level == "ズレ")
    lines = [f"# 改訂レビューに出すもの（{today.isoformat()} の点検）", "",
             (f"開発者ソウル（北原さんが現認した原則）と、いま生きている文書の食い違いです。"
              f"全部で {len(findings)} 件（ズレ {n_drift} 件・要確認 {len(findings) - n_drift} 件）。"),
             "どちらに合わせるかは読み合わせで決めます。この表は文書を書き換えていません。", ""]
    if not findings:
        lines.append("食い違いは見つかりませんでした。")
        return "\n".join(lines) + "\n"
    lines += ["| # | 重さ | 原則 | 文書のどこ | どう食い違うか |", "|---|---|---|---|---|"]
    for n, f in enumerate(findings, 1):
        pr = "<br>".join(f"{pid} {summ.get(pid, '')}".strip() for pid in f.principles) or "（原則なし）"
        lines.append(f"| {n} | {f.level} | {_cell(pr)} | {_cell(f.doc)} {_cell(f.where)} | {_cell(f.what)} |")
    lines += ["", "## くわしく", ""]
    for n, f in enumerate(findings, 1):
        lines.append(f"### {n}. {f.doc}（{f.where}）")
        lines.append("")
        lines.append(f"- 点検: `{f.check}`")
        if f.fix:
            lines.append(f"- 直し方の案: {f.fix}")
        if f.evidence:
            lines.append("- 見つけた所:")
            shown = f.evidence[:30]
            lines += [f"  - {e}" for e in shown]
            if len(f.evidence) > len(shown):
                lines.append(f"  - ほか {len(f.evidence) - len(shown)} か所（--json で全部）")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.soul.dev_soul", description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(REPO), help="リポジトリの根（既定はこのリポジトリ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="点検を回して、改訂レビューに出すものの表を出す")
    c.add_argument("--json", action="store_true", help="機械が読む形で出す")
    c.add_argument("--md", help="表を Markdown のファイルに書く")
    c.add_argument("--only", nargs="*", help="この点検だけ回す（id）")
    c.add_argument("--strict", action="store_true", help="ズレか要確認が1件でもあれば終了コード 1")
    v = sub.add_parser("validate", help="principles.json の形を確かめる")
    v.add_argument("--file", default=PRINCIPLES_PATH, help="原則の索引（リポジトリの根からの場所）")
    sub.add_parser("list", help="登録している点検の一覧")
    args = ap.parse_args(argv)
    root = Path(args.root)

    if args.cmd == "list":
        for ch in CHECKS.values():
            print(f"{ch.id}: {ch.title}")
        return 0
    if args.cmd == "validate":
        try:
            data = load_principles(root, args.file)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            print(f"読めません: {e}", file=sys.stderr)
            return 1
        errs = validate(data, root)
        for e in errs:
            print(f"NG {e}")
        if errs:
            return 1
        print(f"OK {len(data['principles'])} 件の原則（点検 {len(CHECKS)} 個）")
        return 0

    try:
        principles = load_principles(root)
    except (FileNotFoundError, json.JSONDecodeError):
        principles = {"principles": []}
    try:
        findings = run_checks(root, principles, args.only)
    except KeyError as e:
        print(e.args[0], file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([asdict(f) for f in findings], ensure_ascii=False, indent=1))
    md = to_markdown(findings, principles)
    if args.md:
        Path(args.md).write_text(md, encoding="utf-8")
        if not args.json:
            print(f"{len(findings)} 件 → {args.md}")
    elif not args.json:
        print(md)
    return 1 if (args.strict and findings) else 0


if __name__ == "__main__":
    sys.exit(main())
