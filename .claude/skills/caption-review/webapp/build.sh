#!/usr/bin/env bash
# 送る前に、画面の本体を写す。字幕の画面（../caption_review.html → Index.html）は Artifact でもウェブアプリでも同じ 1 つの正本。
# 選ぶ画面（../pick.html → Pick.html）はウェブアプリだけ（?ui=pick で開く）
set -euo pipefail
cd "$(dirname "$0")"
cp ../caption_review.html Index.html
cp ../pick.html Pick.html
# 本番へは、main に入れると gws-apps の自動実行が送る（このファイルは使わない）。gas_deploy で送るときは prebuild として先に流れる。PC の clasp は予備
echo "Index.html と Pick.html を作りました。main に入れると GitHub の自動実行が同じ URL に出します"
