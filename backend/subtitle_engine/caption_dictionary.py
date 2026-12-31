"""字幕の辞書（聞き違い）を、仕上げの読み手に「候補」として渡す（2026-12-31）。

辞書は表の CSV で、リポジトリの外に置く（会社の人名・地名が入り、このリポジトリは公開）。
置き場は ``AVS_CAPTION_DICT`` か ``DICT_DIR``。フォルダの中の CSV を全部読むので、表を足すだけで増やせる。
使う列は「正しい表記」（方言の表は「話した形」）と「聞き違い・変換違いの例」（｜区切り）。

字を機械で置きかえない。例には「大事」「印象」のようにそれ自体が正しい言葉が多いので、
案の行に例の言葉があるときだけ「候補」として読み手に見せ、音と前後の文で決めさせる。さらに次は出さない。

- 1文字の例（「色」「円」など。どの行にも当たる）
- ほかの回の承認した字幕に残っている言葉（人が直さなかった＝この番組では正しい言葉）

第1回・第2回の手本で、片方の回の承認した字幕で絞って、もう片方の案に当てた数（2026-12-31、AI は呼んでいない）:
第2回は候補が当たった 30 件のうち、承認した字幕で辞書の字に直っていたのが 8 件。第1回は 34 件のうち 1 件。
読み手が実際に良くなるかは測っていない。
"""
from __future__ import annotations

import csv
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

ENV = "AVS_CAPTION_DICT"
DICT_DIR = Path("/mnt/project-files/outputs/caption_dictionary")
RIGHT_COLUMNS = ("正しい表記", "話した形")
WRONG_COLUMN = "聞き違い・変換違いの例"
MAX_WORDS = 40   # 1まとまりの指示に足す行の上限


def folder() -> Path:
    return Path(os.environ.get(ENV) or DICT_DIR)


def load(where: Path | None, clean=str.strip) -> list[tuple[str, str]]:
    """(聞き違いの例, 正しい表記) の組。置き場が無ければ空。読めない表は飛ばす。"""
    pairs: dict[tuple[str, str], None] = {}
    for path in sorted(Path(where).glob("*.csv")) if where and Path(where).is_dir() else []:
        try:
            with path.open(encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                column = next((c for c in RIGHT_COLUMNS if c in (reader.fieldnames or [])), None)
                if column is None or WRONG_COLUMN not in reader.fieldnames:
                    logger.warning(f"字幕の辞書 {path.name}: 列が足りないので使いません")
                    continue
                for row in reader:
                    right = clean(row.get(column) or "")
                    for wrong in (row.get(WRONG_COLUMN) or "").split("｜"):
                        wrong = clean(wrong)
                        if right and len(wrong) >= 2 and wrong != right:
                            pairs[(wrong, right)] = None
        except (OSError, UnicodeDecodeError, csv.Error) as e:
            logger.warning(f"字幕の辞書 {path.name} を読めません: {type(e).__name__} {e}")
    return list(pairs)


def usable(pairs: list, approved: list[str]) -> list[tuple[str, str]]:
    """承認した字幕に残っている言葉は、聞き違いの候補にしない。"""
    text = "\n".join(approved)
    return [(w, r) for w, r in pairs if w not in text]


def candidates(pairs: list, lines: list[str]) -> dict[str, list[str]]:
    """この行たちに掛かる候補（聞き違いの例 → 正しい表記の候補）。その行がもう正しい字なら出さない。"""
    out: dict[str, list[str]] = {}
    for wrong, right in pairs:
        if any(wrong in t and right not in t for t in lines):
            out.setdefault(wrong, []).append(right)
    return dict(list(out.items())[:MAX_WORDS])


def section(found: dict) -> str:
    """指示に足す節。候補が無ければ空（指示は変わらない）。"""
    if not found:
        return ""
    return ("\n辞書の候補（聞き違いかもしれない所。案の言葉のままで文が通るなら直さない。音と前後の文が合うときだけ直す）:\n"
            + "\n".join(f"「{w}」→ {'・'.join(r)}" for w, r in found.items()) + "\n")
