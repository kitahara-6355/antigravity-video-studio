#!/usr/bin/env bash
# 送る前に、画面の本体を写す。字幕の画面（../caption_review.html → Index.html）は Artifact でもウェブアプリでも同じ 1 つの正本。
# 選ぶ画面（../pick.html → Pick.html）はウェブアプリだけ（?ui=pick で開く）
set -euo pipefail
cd "$(dirname "$0")"
cp ../caption_review.html Index.html
cp ../pick.html Pick.html
echo "Index.html と Pick.html を作りました。clasp push → clasp update-deployment <id> で同じ URL に出ます"
