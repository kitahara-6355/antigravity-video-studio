#!/usr/bin/env python3
"""リポジトリに Windows では作れない名前のファイルが入っていないかを確かめる。

## なぜ必要か

点検は Linux で流れるので、`C:/invalid_dir_?:*` のような「Windows では作れない
名前」を出力先にしたテストが、リポジトリの直下に本物のフォルダを作ってしまう。
2026-11-11 にそれが4つ取り込まれ、北原さんの Windows の PC で `git pull` が
`error: invalid path` で止まった（2026-12-16）。

## 使い方

    python scripts/check_windows_paths.py

終了コード: 0 = 問題なし / 1 = Windows で作れない名前あり
"""

from __future__ import annotations

import re
import subprocess
import sys

BAD_CHARS = re.compile(r'[<>:"|?*\\\x00-\x1f]')
RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)


def problems(path: str) -> list[str]:
    """1つのパスについて、Windows で作れない理由を返す（無ければ空）。"""
    found = []
    for part in path.split("/"):
        if BAD_CHARS.search(part):
            found.append(f"使えない文字: {part!r}")
        elif part.endswith((".", " ")):
            found.append(f"末尾が点か空白: {part!r}")
        elif RESERVED.match(part):
            found.append(f"予約された名前: {part!r}")
    return found


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True).stdout
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def main() -> int:
    bad = {p: problems(p) for p in tracked_files()}
    bad = {p: why for p, why in bad.items() if why}
    for path, why in sorted(bad.items()):
        print(f"{path}: {'・'.join(why)}")
    if bad:
        print(f"\nWindows では作れない名前が {len(bad)} 件あります。git rm で外してください。")
        return 1
    print("Windows で作れない名前はありません")
    return 0


if __name__ == "__main__":
    sys.exit(main())
