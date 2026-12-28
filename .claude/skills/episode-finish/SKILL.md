---
name: episode-finish
description: 目視OKの対談の完成版に、番組の飾り（番組 OP・今回の OP・章の見出し・名前のポップ・補足のテロップ・ED）を AI なし・0円で足して、投稿用の版（例 v63）を書き出す。チャプターも OP の分ずらして YouTube の決まりを確かめる。長尺の投稿パッケージ（program-package）の後、投稿の前に使う。
---

# 本編の仕上げ（番組化の3段目）

2026-10-23 に「20250922_久木田ヒロノブ」の v62 から v63 を作った手順。北原さんが見本から形を選んだ。
手順は**ファイルとコマンドだけ**で書いてある。どの AI が動かしても同じ mp4 が出る。

- 費用は0円。Gemini API も AI の画像・音声の生成も使わない（絵は収録のコマ、文字は Google Fonts）
- 本編の絵と字幕は1コマも変えない（完成版の上に重ねるだけ）
- テロップの文言だけは AI が字幕を読んで書く。**本編で言っていることだけ**を書く

## 既定の使い方（2026-12-18〜・1人でカンタン自動編集）

**素材が着いたら、まず1つの命令で公開の手前（投稿の表）まで通す**（2026-12-24〜・`backend/program_package/auto.py`）:

```
export GOOGLE_API_KEY=proxy-injected   # クラウドでは本物の鍵は接続の側が入れる。dummy で始まる値だと費用の台帳に載らない
python -m backend.program_package.kai init 回のフォルダ --recording <収録ID> --episode 第3回 --tag 見出し   # 台本.pdf も置く
python -m backend.program_package.auto 回のフォルダ --out 確認用の置き場 --music-dir 曲の置き場
```

話題の章・要約・サムネの言葉は、字幕から案を書いて機械で確かめて入れる（`write_up.py`・無料枠）。名前の聞き違い・速すぎる字幕・
一瞬だけ残った映像・揮毫の途中のカット・ほかより黒い縁の広い場面（`scene_frame.py`）は自分で直す。
ショートは場面の候補（`shorts_candidates.json`）まで書く。選ぶのは `solo_finish plan` の画面で人。言葉の聞き直しが要る警告は `見直す所` に並べて進む。
人が読んで決める所も、決まりの範囲で1つ入れて止まらずに進む。入れた物は `自動で決めた所.json` に残る。
止まったら、足りない物を1つ直して同じ命令をもう一度打つ（続きから進む）。字幕の読み手が
無料枠切れで読めなかった所が残ると、書き出す前に止まる。17:00（日本時間）の後に同じ命令を打つと、残りだけ読んで続きへ進む
（読まずに進めるのは `--unread-ok`。直しの要る字幕が 100枚あたり 44 → 53 枚に増える）。通った版は Claude が通しで見て直してから北原さんに見せる。
予約と公開はしない。

1段ずつ進めるときは、回のフォルダ1つと2つのコマンドで通す（`backend/program_package/kai.py`）。下の「入力」「手順」は、
道具の中でしていることの記録（第1回の手作業）として残す。手で指定を書くのは、道具が止めたときだけ。

```
python -m backend.program_package.kai next 回のフォルダ    # 迷ったらこれ: どこまで済んだかを見て、次に打つ1行を出す（何も動かさない）
python -m backend.program_package.kai init 回のフォルダ --recording <収録ID> --episode 第3回 --tag 見出し
python -m backend.program_package.kai run 回のフォルダ --music-dir 曲の置き場
# ↑ ED の終了画面も作る: プレゼントが無い回は「今回の言葉」（episode.json の post.word・word_kind、ending.word_how）、ある回は ending.gift_title・gift_lines・publish_date。out/ED_置き方の見本.png で YouTube の要素を置く
python -m backend.program_package.kai job 回のフォルダ --out 確認用の置き場   # raw を取ってつなぐ job（raw はフォルダの動画を全部・mkv と mp4 は mp4）→ edit_job run
python -m backend.program_package.kai pre 回のフォルダ    # job の出力を 字幕/ に写す → Claude が 字幕/通し読み.json を書く → もう一度 pre で仕上げ（決まりの点検 0 件まで）
python -m backend.program_package.kai pack 回のフォルダ --parent <40_完成/回 の id>   # 字幕を焼かない 360p の小分けと控えを作って Drive に（確認の画面は ?pack=<出たフォルダの id>）
python -m backend.program_package.kai lock 回のフォルダ    # 確認の画面の印（字幕/確認の印.json）を 字幕/仕上げた.subtitles.json に当てて固定（書き出し直しなし）
python -m backend.program_package.kai chapters 回のフォルダ   # チャプター案（大切にしている言葉・座右の銘・揮毫の秒は字幕から。話題の章を足して chapters.txt に）
python -m backend.program_package.kai telops 回のフォルダ --take "剣閃=映画の題字に使われた\n筆文字のフォント"   # テロップを候補から決める（要らなければ --none "理由"）
# ↑ 用語集（backend/config/telop_glossary.json・人が OK した説明）の言葉と、字幕/通し読み.json の telops（[{head, body, source}]。source は確かめた先）は run が自動で置く
python -m backend.program_package.kai fix 回のフォルダ --at 792 --from 手帳 --to 揮毫 --by 北原 --evidence "12-17 チャット"   # 字幕の直し（次の run が焼き直す）
python -m backend.program_package.kai peek 回のフォルダ      # 直した所の前後だけを 360p で作る（左が前の版・右が今。全編は作らない。--list なら一覧だけ・数秒）
python -m backend.program_package.kai thumbs 回のフォルダ    # サムネの候補（枠とコマは地図から。選んだ1枚を サムネ.png に）
python -m backend.program_package.kai shorts 回のフォルダ   # ショートの控え solo_episode.json（額縁・3本に1本縦・2日おき）→ 場面の候補を書いて solo_finish plan。作らない回は --none "理由"
python -m backend.program_package.kai package 回のフォルダ --main-at 2027-02-20T20:00   # 門を通った版から 公開用/ と投稿の表（上げない）
```

| 人が置く物 | 道具が決める物 |
|---|---|
| `raw.mp4`（edit_job の join が同じ中身の素材を音で除いてつなぐ）・`lock.json`・`chapters.txt` | 名前のポップの秒（名前を呼び終えた後の二人の画）・置き場（頭を避ける）・黒い縁と章の見出しの左右・色紙の切り出し |
| `台本.txt`（あれば。ゲストの名前・肩書き・揮毫の言葉を写す。字幕に無い台本の言葉を知らせる） | OP の名場面3つ（つかみ→書いている所→見せる所） |
| `直した/`（美麗さんが直した部分。あれば） | テロップ（用語集と通し読みの下書きは自動。どちらにも無ければ、候補を人が `telops` に移すか `telops_none` に理由を書くまで確認用を作らない） |
| `episode.json` の `thumb_text`（サムネの字 tag・line1・line2） | サムネの左右のコマと切り抜き枠（頭が全部入り、相手の側と黒い縁に入らない）・候補の一覧と組んだ3枚（`サムネ候補/`） |
| `サムネ.png`（決めたサムネ）・`solo/render/投稿用/`（ショートの一式。あれば） | 公開用/ の一式（`<収録ID>_<版>_投稿用.mp4`・貼り付け用・ショート・サムネ）と `投稿の表.md`（ショートは公開の 14 日後までに出し切る並び） |
| `episode.json` の `post`（題・要約・紹介。概要欄の回の所） | 概要欄の貼り付け用 `out/本編_貼り付け用.txt`（番組の型・チャプター・曲のクレジット・プレゼント） |

直した後の書き出しは、変わった所だけを作り直す（`backend/render_parts.py`・2026-12-24）。本編は素材の 20 秒ごとの小分け
（`body.parts/`・`out/_飾りまで/parts/`）で残り、字幕やテロップを直すと掛かる小分けだけを作ってつなぐ。小分けは消さない
（消しても作り直せるが、また全編の時間がかかる）。同じ回の `run` は1つだけ。途中で止めても次は続きから。

書き出す前に止める物: 声の大きさが品質の表の線（program_quality.json の loudness_lufs）の外、色紙の切り出しの端に背景・縁の線・指（線は内へ詰めて直す。直らなければ人に返す）、置き場や秒を決められない飾り。
道具を直したら、公開済みの第1回を作り直して公開版と全編で比べる（AI なし・0円。入力は Drive から自分で取る。0 = 合格、1 = 違いあり、2 = 入力か鍵が足りない）:
`AVS_REMAKE_INPUTS_FOLDER_ID=<「作り直しの入力」の id> python -m backend.program_package.remake 回のフォルダ 結果の置き場`

門（頭・黒い縁・名前の秒・揮毫・字幕のずれ・色紙の端・第1回と照らす・テロップ・直した部分・品質）を全部通ったときだけ、確認用を作る。
終了コード 0 = 確認用あり、2 = 門で止めた（❌ の所を直してもう一度 run）、1 = 作れなかった。

## 入力

| もの | 場所 |
|---|---|
| 完成版（目視OK・字幕焼き込み済み） | Drive `40_完成/<収録ID>/`（例 `_v62_ロゴなし.mp4`） |
| 承認済みの字幕 | 同じ所の `.subtitles.json`（テロップの時刻を探す） |
| 投稿パッケージ | `program-package` の出力（チャプターをここから読む） |
| サムネの指定ファイル | `backend/config/thumbnails/<収録ID>.json`（色紙の所と背景の色を使い回す） |
| つないだ raw と lock | 色紙のコマを字幕なしで取るため |

## 手順

### 1. 指定ファイルを書く

`backend/config/episode/<収録ID>.json`（見本 `examples/20250922_久木田ヒロノブ.json`）。時刻はすべて**完成版の時刻**。

| 欄 | 中身 | 決め方 |
|---|---|---|
| `program`・`program_asset` | 番組共通 OP（どの回でも同じ）。`program` は番組の指定（`backend/config/program/<番組名>.json`）、`program_asset` は書き出し済みの OP 資産（横の mp4）。作り方・雰囲気の選び方はスキル `program-style` | **収録の絵は使わない文字だけの映像**（カット集は今回のハイライトと役割が重なるため）。言葉は聞き手のあいさつから取る。音楽は出所のはっきりした曲だけ（`music.path`・`start`＝曲のどこから・`volume`）。曲の盛り上がりを番組名の出る所に合わせる。**市販の音源は原盤権の許可が要る**。仮の曲は `provisional: true` にすると、出力の名前に「_仮曲入り」が付く（公開に使わない印）。無いうちは `null` |
| `title` | 番組名・回・肩書き・ゲスト名・聞き手 | 名前は北原さんが決めた表記のまま |
| `opening.cuts` | OP の名場面（2〜3か所・合わせて15秒前後） | 一番強い実績の発言 → 絵で引く場面（揮毫の書き終わり）→ 決めの一言。字幕の出だしと終わりで切る |
| `opening.title_seconds` | OP の最後のタイトルの秒数（3.5） | |
| `chapters_skip` | 見出しを出さない章（エンディング） | **第1章も出す**（本編の頭から） |
| `chapters_right` | 右上に寄せる章（番号） | 聞き手一人の場面は頭が左上に来るので、第1章は右上 |
| `chapter_seconds` | 章の見出しを出す秒数 | **8秒**（4秒は短すぎると言われた） |
| `name_pops` | `at`・`seconds`・`y`・`right`（右端の x）・`lines`（肩書き）・`name`・`pitch`（肩書きの行間）・`size`（名前の大きさ）・`avoid`（頭の来る所の四角） | 聞き手のあいさつ・ゲストの紹介の所。肩書きは**本編で紹介した言葉どおり**。**頭の来る所（`avoid`）は映像から自動で測る**（下の「頭の来る所を自動で測る」。2026-11-10 までは、出している秒の間のコマを1秒ごとに並べて人が測っていた）。ポップが1画素でも掛かるとテストが落ちる（`pop_hits`）。壁が狭ければ `pitch`・`size` で詰める |
| `telops` | `at`（秒）・`head`（言葉）・`body`（説明。改行可） | 知らないと分かりにくい固有名詞・専門語。字幕の言い方から外れない。**他社の画像・ロゴは使わない** |
| `ending` | 秒数（20）・プレゼントの告知（`{deadline}` に締切が入る）・`publish_date`（公開日）・`deadline_days`（14）・登録の呼びかけ | **締切は公開日の2週間後**。公開日が決まったら `publish_date` を入れて書き出し直す。未定のうちは `【未定】` と出る（投稿用には書き出さない） |

### 2. 静止画で確かめる

```
python -m backend.program_package.episode SPEC.json --out OUT --cards
```

`OUT` に OP のタイトル・章の見出し・テロップ・ED の png が出る。完成版のコマに重ねて、
人の頭・字幕・絵の外（黒い縁）に掛かっていないかを見る。

### 3. 書き出す

```
python -m backend.program_package.episode SPEC.json --out OUT
```

- 並び: 番組 OP（言葉が順に出て番組名で締める）→ 今回の名場面 → タイトル → 本編 → ED
- 出るもの: `<収録ID>_<version>.mp4` と `<収録ID>_<version>_チャプター.txt`（OP の分ずらした時刻）
- チャプターが YouTube の決まり（0:00・3つ以上・各10秒以上）に合わなければ止まる
- 42分の本編で約15〜25分（CPU）。**名場面は本編と別の入力として読む**（同じ入力から切ると、
  そこまでの本編のコマを全部メモリに溜めて落ちる。2026-10-23 に一度 SIGKILL になった）

### 4. 確かめて北原さんに渡す

- 長さ = OP + 完成版 + ED になっているか（`ffprobe`）
- OP・章の見出し・テロップ・ED のコマを1枚ずつ出して見る
- 確認用は Drive `40_完成/<収録ID>/` へ（スキル `drive-layout` の `put finished`）。返信にはリンクを貼る
- 概要欄のチャプターは `_チャプター.txt` に差し替える（OP の分ずれる）
- 目視OK のラベルは北原さんが付ける（AI は付けない）
- **承認の流れ（2026-11-10・V2）**: 名前に「確認用」が入った版は見てもらう物なので置ける。
  投稿する版（「確認用」の付かない名前）は、提案 → 北原さんの承認 の後でないと 40_完成 に置けない:

  ```
  python -m backend.revenue.program_gate propose --recording <収録ID> --kind episode --key v67 \
      --publish OUT/<収録ID>_v67.mp4 --review OUT/<収録ID>_v67_確認用360p.mp4 --spec SPEC.json
  （北原さんが確認用にラベル「品質確認」= 目視OK を付けたら）
  python -m backend.drive_layout qc-sync
  python -m backend.revenue.program_gate approve --recording <収録ID> --key v67 --from-qc --synthetic no
  ```

  提案のときに実測の品質ゲートが走る（1920x1080・yuv420p・音の大きさとピーク・黒い画面・無音・壊れ）。
  チャットで承認をもらったときは `--from-qc` の代わりに `--by 北原 --evidence "<日時と言葉>"`。
  確認用は**その版の書き出しの縮小版**を付ける（長さが 1 秒より違うと提案を断る。前の版の確認用の目視OK は使えない）。
  「確認用」の名前を外す・投稿用の場所へ移す（`drive_organize`）のも、承認の後でないと止まる

### 4.5 音だけ差し替える（OP の曲・インタビュー中の BGM・音割れ止め）— 映像は作り直さない

`backend/program_package/remix.py`（2026-11-12）。仕上げ版（手順3の出力）の映像を写したまま、音だけ作り直す。
42分で約2分（4コア）。打ち合わせの場で曲や音量を何度でも試せる。

```
python -m backend.program_package.remix SPEC.json OUT/<収録ID>_v66_仮曲入り.mp4 --audio AUDIO.json \
    --version v67 --out OUT --clip -1 30 --clip 454 30 [--review]
```

- `AUDIO.json`: `op_music`（番組 OP の頭 `program_length` 秒を入れ替え・`start`・`volume`・`fade_out`）、
  `bgm`（本編の時刻の `ranges`・`volume_db` 既定 -22・`duck` 既定 true＝話している間は下げる・`fade`）、
  `ed_music`（最後の ED `ending.seconds` 秒に敷く・`fade_in` 既定 1・`fade_out` 既定 3。あると BGM の既定の範囲は ED の手前まで）、
  `peak_db`（既定 -1.5。4 倍に上げて上限を掛ける）。どの曲も `null` でよい（音割れ止めだけ）
- BGM が短い曲なら、終わりと頭を `loop_crossfade`（既定 4 秒）重ねてつなぐ。`duck_ratio`（既定 3）を上げると話している間に深く下がる
- v62 は 7:34 付近で +6.3 dBFS まで出ていて、品質ゲートの「音のピーク」で落ちる。remix を通すと +0.5 で通る（2026-11-12 実測）
- `--clip 本編の秒 長さ` で聞き比べ用の短い切り出し（`-1` は番組 OP）。`--review` で承認の門に渡す確認用 360p
- 仮の曲（`provisional: true`）を使うと名前に「_仮曲入り」が付く

### 4.6 承認の後の字幕の直し

字幕は焼き込みなので、直すには raw から作り直す。直しは固定（lock）に足す（区間は変えない・記録が残る）:

```
python -m backend.subtitle_engine.edit_lock amend r61.lock.json --fixes fixes.json --by 北原 \
    --evidence "<日時と言葉>" --out r61a.lock.json
PYTHONPATH=./backend:. python -m backend.subtitle_engine.edit_lock render r61a.lock.json --material raw4_concat.mp4 --out v62a.mp4
```

`fixes.json` は `[{"at": 完成版 v62 の秒, "from": "違う字", "to": "正しい字"}]`。当たらない直しがあれば何も変えずに止まる。
作り直した本編を `SPEC.json` の `source` にして手順3 → 4.5。

### 5. 公開日が決まったら最終版を書き出す

- 指定の `ending.publish_date` に公開日（YYYY-MM-DD）を入れ、`version` を上げて手順3をやり直す（締切は2週間後が自動で入る）
- 仮の曲のままなら出力名に「_仮曲入り」が付く。**公開に使うのは、曲を差し替えて `provisional` を外した版だけ**

### 差し替えの予定（北原さん）

- 曲: 北原さんが作る YouTube・商用可のオリジナル曲 → `program_opening.music` を差し替え、曲の盛り上がりが番組名の出る所（言葉の枚数×`slide_seconds`）に来るよう `start` を合わせる
- 番組 OP の文字: **美麗さんの手書きの映像**に差し替えて唯一無二の OP にする。今の OP（見本 `examples/番組OP_書き足し.jpg`）の流れ（1枚3.5秒・左から右へ書き進める・最後に番組名）に合わせて撮ると、そのまま置き換えられる


## 頭の来る所を自動で測る（映像を見る目・0円）

`backend/program_package/vision.py`。顔の検出（OpenCV の YuNet・CPU）で、完成版の全コマの頭の位置を
「地図」に残し、そこから飾りの置き場を決める。AI は呼ばない。

```
python -m backend.program_package.vision scan 完成版.mp4 --out map.json     # 42分で1〜2分
python -m backend.program_package.vision check SPEC.json --map map.json      # 頭に掛かる飾りの一覧（無ければ 0）
python -m backend.program_package.vision place SPEC.json --map map.json      # 置き直しの案（--write で書き換え）
python -m backend.program_package.vision sheet 完成版.mp4 --map map.json --at 45 --seconds 8 --out a.jpg
python -m backend.program_package.vision thumbs --map map.json               # サムネの人物コマの候補（左右）
python -m backend.program_package.vision scan 完成版.mp4 --out map.json --expr  # 表情も測る（サムネの候補を笑顔の山から選ぶ）
python -m backend.program_package.vision thumbs --map map.json --spec opts.json  # 候補を thumbnail.py --options の形で書き出す
```

- `place` は、名前のポップの `avoid` を測った値に入れ替え、掛かるなら頭の近くの壁へ置き直す
  （文字は大きいまま置ける所が先。無ければ `pitch`・`size` を詰める）。章の見出しは左上で頭に掛かれば右上へ
- `check` は「掛かる」（測った頭に文字が重なる。終了コード 1）と「近い」（重ならないが 12px 以内）を分けて出す。
  頭は丸いので、矩形ではなく楕円で見る
- 置けなかったものは「未決」と出る。**無理に置かない。** `sheet` の一覧を見て人が決める
- `sheet` は測った頭（緑）と頭の来る所（赤）をコマに重ねる。北原さんに見せる確認用
- 確認用の 360p でも測れる（座標は 1280x720 に直る）

## 見本の絵

| ファイル | 中身 |
|---|---|
| `examples/番組OP_書き足し.jpg` | v66 の番組 OP（言葉が書き足されていく途中と番組名） |
| `examples/名前のポップと頭の来る所.jpg` | 久木田さんのポップと avoid の四角（緑）。引きの画・寄りの画・身を乗り出した画 |
| `examples/本編の部品.jpg` | v66 の第1章（右上）と美麗さんのポップ・本編の途中・ED（締切が未定の版） |

## 冒頭の顔まわりの直し（2026-12-26 北原さん「標準化してほしい」）

美麗さんが1人で話す冒頭の場面だけ。回の指定の `face`（`kai init` が番組の型から入れる）で決め、`kai run` / `auto` が進める
（`backend/program_package/face.py`・AI なし・0円）。

- **光と影・肌は道具**: `"light"` を `なし`・`弱め`・`強め`・`とても強め` から選ぶ。画素の位置は動かさない
- **顔の形（スリム補正など）は人**: 道具では作らない。`"hand": true` の回は `顔の直し/元.mp4`（字幕なし・1080p）と `手順.md` ができる
  1. 2つを補正を掛ける人に渡す（第2回は美麗さん）。手順には、前の回で使った補正の場所と、顔の幅の目安が入る。強さは掛ける人が見て決める
  2. 戻った動画を `顔の直し/直した.mp4` に置いて、もう一度 `kai run`（または `auto`）。字幕を焼く前の絵に入る
  3. 点検で止まったら（長さが違う・途中でコマがずれる・**顔の幅が急に変わる**・効きが抜けた所がある）、出た秒を伝えて掛け直してもらう
  4. 使った補正と、測った顔の幅を控える（強さの数字は聞かなくてよい）: `python -m backend.program_package.face record 回のフォルダ --effect リシェイプ --by 美麗さん`
     （`backend/config/face_fix_records.json` に1行足して PR に入れる。次の回の手順に出る）
- 戻る前でも確認用は作れる（光だけ入る）。戻ったら、掛かる小分けだけを焼き直す
- 第1回の公開版は、頭の 2.2 秒と最後の 1 秒に補正が無く、そこで顔が急に変わる（この点検で分かる）

## 本人が直した部分を差し込む（2026-11-28 v72）

字幕の入った完成版を直して戻してきたときだけ、こちらを使う。冒頭の顔の補正は上の流れで。

**道具（2026-12-18〜）**: 直した部分を回のフォルダの `直した/` に置けば、`kai run`（仕上げ）が音で場所を測り、
コマに合わせて重ね、確かめまでする（`backend/program_package/patch.py`）。確かめを通らなければ確認用を作らない。
手で回すときは `python -m backend.program_package.patch apply 投稿用.mp4 直した部分.mp4 --out 新しい版.mp4`。
下は道具の中でしていること（第1回 v72 の記録）。

美麗さんが PowerDirector などで一部（例: 冒頭の顔の補正）を直したときは、**全編を美麗さんの書き出しに置き換えない**
（第1回は 720p になった）。直した部分だけをもらい、投稿用の版の映像の同じ所に重ねる。音は投稿用の版のまま。

1. 直した部分だけを、PowerDirector の最高画質（1080p）で書き出してもらう。Drive の 00_受付 か info@ のマイドライブに置いてもらう
2. 投稿用の版のどこに当たるかを音で測る（8kHz・相互相関。ずれはコマ単位で確かめる）

   ```
   ffmpeg -t 180 -i 投稿用.mp4 -ac 1 -ar 8000 -f f32le v.raw
   ffmpeg -i 直した部分.mp4 -ac 1 -ar 8000 -f f32le c.raw
   # numpy で FFT の相互相関 → 一番高い所の秒（v72 は 33.448秒、相関 0.97）。前後±2コマの画の差で 33.4333（1003コマ目）に決めた
   ```

3. 重ねて書き出す（1080p・音はコピー・約15分）

   ```
   ffmpeg -i 投稿用.mp4 -i 直した部分.mp4 -filter_complex \
     "[1:v]setpts=PTS-STARTPTS+<秒>/TB[c];[0:v][c]overlay=eof_action=pass:enable='between(t,<秒>,<終わりの秒>)'[v]" \
     -map "[v]" -map 0:a -c:v libx264 -preset fast -crf 19 -pix_fmt yuv420p -c:a copy -movflags +faststart 新しい版.mp4
   ```

4. 確かめる: 長さが元と同じ・つなぎ目の前後で元との差が小さい・差し込んだ所は直した版と一致（画の差の平均）
5. `<収録ID>_vNN_投稿用.mp4` として 40_完成 に置き、ラベル A/B/C を付ける（スキル `bireishoin-drive-filing`）。チャプターは時刻が変わらなければそのまま

美麗さんの好み（顔の補正の強さなど）は好みカルテ `backend/config/taste/美麗.json` に足す。

## 画面の決まり（北原さんが選んだ形）

| 部品 | 形 |
|---|---|
| OP のタイトル | **T2**: 色紙が左（少し傾ける）、右に番組名（金）・回（赤）・金の線・肩書き・ゲスト名（金）・聞き手 |
| 章の見出し | **C2**: 帯なし。金の「第n章」・金の細線・白い縁取りの明朝 38px。**絵の上端（y=42）まで詰める**（美麗さんの頭に近いと言われた） |
| 名前のポップ | 白い縁取りのゴシックで肩書き、金の線、金の明朝で名前。右寄せ。聞き手は一人の場面の右の壁、ゲストは**二人の頭の間・上の壁**（引きの画で頭が上がるので、寄りの画だけで決めない） |
| 番組 OP | **斜線なし**の薄紫の背景に、白い縁取りの明朝の言葉が左から**書き足されていく**（1枚3.5秒。きっちり一文字ずつでなく、境目をぼかして筆で書くように）。金の線が中央から伸びる。最後に金の番組名も書き足して、光が一度走る。**いずれ美麗さんの手書きの映像に差し替える前提の試作** |
| 補足のテロップ | 上の真ん中（二人の頭の間の壁）。濃い紫の半透明の箱・金の言葉・白い説明・下に金の線 |
| ED | 左に告知と色紙、右半分は YouTube の終了画面（動画・登録ボタン）を置く余白。**YouTube の要素は最小サイズと端の余白がある**ので、右下の動画枠は1つ・登録の金の丸は大きめ（290px）で少し上（11/28 ひな形修正）。付け方は `program-package` の手順6。**2回目からは `python -m backend.program_package.endscreen` で 1920x1080 の下絵と置き方の見本を作り、その png を ED に使う**（第1回で置けた枠に合わせる・本文 52px 以上・`check` が文字のかぶりを NG にする） |
| 色 | サムネと同じ（収録の壁の薄紫＝美麗書院のテーマカラー・金・赤） |

## 決まりの経緯

| 日付 | 北原さんの判断 |
|---|---|
| 10-23 | Shorts が一区切りしたので、本編の番組化のクオリティアップに着手 |
| 10-23 | OP のタイトルは T2（色紙が左・文字が右） |
| 10-23 | 章の見出しは C2（帯なし）。美麗さんの頭に近すぎる → 文字の大きさはそのまま上に詰める |
| 10-23 | 冒頭のシーン集は良い。**番組専用 OP**（これまでの対談のシーン集＋音楽）を最初に入れて番組らしく |
| 10-23 | 第1章の表示が無い・美麗さんとゲストの名前のポップが無い・章の表示が短すぎる → 直す |
| 10-23 | 音楽は当面 仮の曲（北原さんのライブ用の曲。公開には使わない）。北原さんが YouTube・商用可のオリジナル曲を作ったら差し替える |
| 10-23 | 番組 OP のカット集は、そのあとの今回のハイライトと役割が同じ → **文字だけのテレビ番組らしいタイトル映像**に。第1章の見出しが美麗さんの頭に掛かる → 右上へ |
| 10-23 | 久木田さんの名前が（引きの画で）頭に掛かる → 頭の来る所を測って避け、テストで検査。番組 OP の背景の斜線は不要。言葉は**書き足されていく**形に（一文字ずつきっちりでなくてよい）。この OP を元に、後日美麗さんの手書きを撮って差し替え、唯一無二の OP にする |
| 10-23 | v66 は「とても良い」。プレゼントの締切は**動画公開から2週間後**（公開日は後日） |
| 11-28 | 美麗さんが冒頭の顔を自分で直した → 直した38秒だけを差し込んで v72（1080p のまま）。ED の終了画面は YouTube の最小サイズで右下2枠が入らず、ひな形を直した。ED の下絵は `endscreen` で自動にした（右下2つはやめる） |
