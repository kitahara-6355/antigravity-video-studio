---
name: taste-karte
description: 生の声の台帳（voice_ledger）から、編集した人ごとの好みカルテ（字幕の直し方・カットの切る／残す・サムネや曲の選び方の傾向）を作り、次の回の候補の並び順と既定の答えに効かせる。回の確認用を出す前、美麗さんの答えが台帳に足された後、選ぶ画面の問いを作るときに使う。
---

# 好みカルテ（記録から作る分）

段取り4（2026-12-16〜）。編集した人（いまは北原さん・美麗さん、将来はお客様）が画面で選んだことから、
その人がよく選ぶ型を数えて、次の回の候補に効かせる。部品は `backend/soul/taste_karte.py`。

## 守ること

- **消さずに足す。** カルテは台帳（`<root>/<お客様>/<人>.jsonl`）から毎回作り直す派生物。台帳は読むだけで書き換えない。
  カルテの傾向にはどれも、もとの記録（id・日時・回・種類）が付く。1回学習したら記録が消えた失敗（D-44）を繰り返さない
- **決めるのは人。** カルテが変えるのは候補の並び順と、要確認・カットの候補に付く既定の答え（`default`）だけ。
  カルテが無いとき・記録が少ないときは、今までと同じ並びで既定も付かない（少ない記録では言い切らない）
- **人を混ぜない。** カルテは1人分（お客様 × 人）ずつ。全員をまとめる分析は月1回の分析（段取り9）
- **AI を呼ばない**（数えるだけ・0円）。新しい記録ほど重い（半減期は `backend/config/taste_karte.json`、既定 90 日）
- **置き場はリポジトリの外。** 台帳と同じ共有フォルダか Drive（`--out` がリポジトリの中なら止まる）

`backend/config/taste/<人>.json`（本人が「そう」と押した言葉の好み）とは別物。カルテで「はっきり」と出た傾向を
言葉の決まりにするかは、本人に聞いてから。

## 使い方（リポジトリ直下で）

```
# 作る（--choices は選ぶ画面の問い。候補の features・tags から、サムネ・曲の選び方を数える）
python -m backend.soul.taste_karte build /mnt/project-files/soul/voice --who 美麗 \
    --out /mnt/project-files/soul/karte/美麗.json [--customer 美麗書院] [--choices spec.json ...]
# 読む（日本語で短く）
python -m backend.soul.taste_karte show /mnt/project-files/soul/karte/美麗.json
# 字幕の確認の控えに当てる（要確認の候補の並びと既定の答え・カットの既定）
PYTHONPATH=./backend:. python -m backend.subtitle_engine.prereview ... --karte /mnt/project-files/soul/karte/美麗.json
# 選ぶ画面の問い（choice_pack の spec）の候補を、この人が選びそうな順に並べる
python -m backend.soul.taste_karte apply 美麗.json spec.json --out spec.json
```

- 字幕: 最後の答え（字幕ごとに最後の1件・取り消しで終わった字幕は数えない）から、直し方の型
  （句読点 S01・つなぎ言葉 S02・言いよどみ S04・かな／漢字 S05・話し言葉 S07・意訳 S33・短く S08・区切り S09・聞き違い S06）を数える
- カット: 印の note（「カット候補: <理由>」「カット候補を残す: <理由>」）から理由（撮り直す前・OK の後 S32、段取り S21、無言 S20、脱線など）ごとに切る／残すを数える
- サムネ・曲: 問いごとの最後の答えと、問いの控えの候補の特徴（`features` の数・文字・真偽、`tags`）から、選んだ候補がどちらに寄っていたかを数える。
  控えが無いときは選んだ言葉（label）だけを手がかりにする
- 信頼度は「まだ言い切れない」「傾向」「はっきり」。並び順は答えが2回以上、既定の答えは信頼度 0.5 以上で直しの 7 割以上（カットは 75% 以上）のときだけ
- 画面（caption_review.html）はまだ `default` を表示しない。並べ替えた候補の順は、そのまま画面に出る

## 曲の好み（#119 とつないだ・2026-12-19）

曲は二択の答えから学ぶ推定（`backend/program_package/taste_model.py`・taste-picker）が別にある。
選ぶ画面の問い `music` に当てるときは、棚と答えも渡す。カルテの点に推定の点が足される（どちらかが無くても動く）。

```
python -m backend.soul.taste_karte apply 美麗.json spec.json --out spec.json \
    --music-shelf <見本の控え taste_pack.json> --music-answers <二択の答え.json> [--music-topic op|ed|short]
```

- 聞いた曲は答えからの強さ、まだ聞いていない曲・棚に無い曲は特徴（速さ・明るさ・音の密度・拍の安定・盛り上がり・楽器の印）の好みから見込む
- 答えが無い・特徴の無い候補は 0 点で、元の並びのまま
- 週ショートの曲は、棚の曲の roles に `short` を付けて `--music-topic short` で並べる
- 本編の OP・ED は第1回と同じ2曲に決まっている（2026-12-18 北原さん）。聞き比べは、選び直すと決めたときだけ
