---
name: solo-finish
description: 美麗さんが1人で、スマホの選ぶ画面だけで対談のショートを仕上げる流れ（段取り8）。場面の候補を評議会で3つに絞り、好みカルテで並べ、場面・サムネの表情・タイトル・切る強さを選んでもらい、答え（生の声の記録）から縦切りの書き出しの命令と投稿の表の下書きを作る。上野さんの回から使う。北原さんが見るのは最後の投稿の表だけ。
---

# 美麗さんが1人でショートを仕上げる（段取り8）

2026-12-15 北原さんの方針「美麗さんの好みを自分で学べる、美麗さんが自分1人で編集できる」。
決定0019（部分の直し・サムネ・曲は美麗さんの担当）のとおり、**選ぶのは美麗さん**、Claude は候補を出して仕上げる側。
部品は `backend/solo_finish/`。AI の API は呼ばない（0円）。**投稿はしない**（投稿の表の下書きまで）。

## 美麗さんのスマホの手順（これだけ）

1画面に1つずつ聞きます。上から順に押していけば終わります。

1. 北原さんか Claude から届いたリンクを押す（選ぶ画面が開きます）
2. 「S1：ショートにする場面はどれにしますか」 → 絵を1つ押す（上ほど、いつも選ぶ感じに近い順です）
3. 「サムネに使う左の方の表情はどれにしますか」 → 顔を1つ押す。右の方も同じ
4. 「タイトルはどれにしますか」 → 文を1つ押す。自分で書きたいときは下の欄に書いて押す（「／」で2行に分かれます）
5. 「話していない間を、どのくらい詰めますか」 → つまみを動かす。下に「約○秒になります」と出ます（60秒まで）
6. S2、S3…も同じ。全部押したら終わりです。あとは何もしなくてかまいません

選び直したいときは、もう一度押せば新しい方になります（前の答えも記録には残ります）。
どれも違うときは、下の欄に「どんなのがいいか」を書いて「書いたことを残す」を押します。選び直しを頼まず、Claude が候補を出し直します（`status` は段 plan に戻り、指示書の `others` に書いたことが残ります）。
画面の上の一言（`status` の文）が「あと ○ つ」「次は ○○ です」と案内します。

## Claude の進め方

### 0. 回のフォルダを用意する（リポジトリの外。共有フォルダか Drive の写し）

声・絵・出演者の情報は公開リポジトリに入れない（リポジトリの中を指すと止まる）。

| ファイル | 中身 | 作り方 |
|---|---|---|
| `solo_episode.json` | `recording`・`episode`（選ぶ画面と生の声で使う回の名前と同じ）・`person`（美麗）・`customer`・`names`・`subtitles`・`lock`・`raw`・`video`（完成版。静止画を出すとき）・`speaker_side`・`channels`・`voice_root`・`due`・`posts`（`footer`・`tags`・`main_url`・`pace`） | 手で書く。名前は北原さんが決めた表記のまま |
| `shorts_candidates.json` | `{"shorts": [{"key": "S1", "candidates": [{"key": "a", "parts": [["15:02","15:53"]], "hook": "実績", "catch": ["1行目","2行目"], "titles": [...], "body": [...], "tags": [...], "post_label": "...", "still": "（任意）"}]}]}` | **Claude が字幕を全文読んで書く**（shorts-cut 手順1の基準。1本につき候補を4〜6個。60秒は詰めた長さで見る）|
| `thumb_choices.json` | サムネの表情の候補 | `python -m backend.program_package.face_pick 完成版.mp4 --out <回のフォルダ>`（無ければサムネの問いは出ない）|
| `<字幕>.subtitles.json` | 承認済みの字幕 | Drive `40_完成/<収録ID>/` から |

時刻はすべて完成版の時刻（shorts-cut と同じ）。

### 1. plan: 選ぶ画面の問いを作る

```
PYTHONPATH=./backend python -m backend.solo_finish plan <回のフォルダ> [--karte 美麗.json] [--metrics past.json]
```

- ショートごとに、評議会（`backend/council`）で場面を3つに絞る。60秒は**いちばん強く詰めた長さ**で見る
  （詰めれば入る場面は落とさない）。外した候補も点と理由ごと `solo/council_log.jsonl` に残る
- 好みカルテで並べる。`--karte` が無ければ生の声の記録から作る。回をまたいで同じ種類の問い（`s1_scene`・`s2_scene`…）の好みを足し合わせる
- 切る強さの既定は、美麗さんが前の回で選んだ強さのまん中（記録が無ければ 50）
- 出る物: `solo/choices_spec.json`（選ぶ画面の問い）・`solo/plan.json`（段の控え）
- 問いの型: 場面とサムネは `image`、タイトルは `text`、切る強さは `slider`（選ぶ画面の型。2026-12-16 の #131 で画面に入った）

続けて `choice_pack make solo/choices_spec.json <小分けのフォルダ>` → `upload`（caption-review の選ぶ画面と同じ）。
`plan` は全部の問い（`image`・`text`・`slider`）を選ぶ画面の決まり（`choice_pack.check`）で確かめてから書き出す。

### 2. 美麗さんに知らせる

`status` の文をそのまま送る（1〜3行）:

```
PYTHONPATH=./backend python -m backend.solo_finish status <回のフォルダ> [--voice <声の置き場>] [--json]
```

段は plan → answer（美麗さんが選ぶ）→ apply → render → post。美麗さんの操作があるのは answer だけ。

### 3. apply: 答えから仕上げの指示書を作る

ウェブアプリのシート「生の声」を `voice_ledger add` で記録に足してから:

```
PYTHONPATH=./backend python -m backend.solo_finish apply <回のフォルダ> [--voice <声の置き場>]
```

- 問いごとに**最後の答え**を使う。どの決まりにも、もとの記録の id（`evidence`）が付く
- 足りない答えは「まだ」の一覧に出る。60秒を超える1本は書き出しに回さず、切る強さを上げてもらう（status が案内する）
- 出る物: `solo/instructions.json`（どの場面を・どの区間で・どのタイトルとサムネで）

### 4. render: 書き出しの命令と投稿の表の下書き

```
PYTHONPATH=./backend python -m backend.solo_finish render <回のフォルダ> [--main-at 2026-12-27T20:00 --deadline 2027-01-10] [--run]
```

- `solo/render/shorts_spec.json`（shorts.py・shorts_kit.py の指定ファイル。`layout: vertical` で話している人を追う縦切り）と
  `solo/render/commands.txt`（書き出しの命令）を書く
- **既定は命令を書くだけ。** 重い書き出しは木曜8時のあとに置く決まりなので、`--run` は人が決めて付ける
- `--main-at` と `--deadline` があれば `solo/投稿の表_下書き.md`（youtube_publish と同じ日程・表の形）を書く

### 5. 北原さんに投稿の表を見せる（北原さんが見るのはここだけ）

書き出しの後、program_gate の提案（shorts-cut 手順4）を通し、投稿の表の下書きを北原さんに送る。
OK が出たら、本編とあわせて `python -m backend.youtube_publish plan <回フォルダ> ...` で確かめてから予約する
（`run --yes` は北原さんの OK の後だけ）。

## 守ること

- **選ぶのは美麗さん。** 評議会は絞るだけ、好みカルテは並べるだけ。Claude は場面・タイトル・サムネを先に決めない（決定0019）
- **声は消さずに足す。** 答えは生の声の記録から読むだけで、書き換えない
- **0円。** AI の API を呼ばない。書き出しも ffmpeg（ローカル）だけ
- **投稿しない。** 投稿の表の下書きまで。投稿は北原さんの OK の後
