---
name: ops-console
description: 対談の回ごとの運用（字幕の確認・選ぶ画面・仕上げの確認・投稿の表・予約投稿）を、GWS のウェブアプリ「運用の画面」で北原さん・美麗さんがスマホから見て進められるようにする。回の状態ファイル ops_state.json を作り直すとき、投稿の表を画面に出して北原さんの OK を受けるとき、月1の報告を画面で見せるとき、運用の画面を送り込む（gas_deploy）ときに使う。
---

# 運用の画面（段取り10・2026-12-16）

完成の物差し「対談1本を、人の作業はスマホで合計15分以内」のうち、字幕と選ぶ画面の**後ろ**の工程
（仕上げの確認・投稿の表の OK・月1の報告）と、「次に誰が何をするか」を GWS で回すための画面と手順。
人向けの手順書の元は `docs/ops/運用の手順.md`（GWS の 法人資産/60_業務改善・参考資料/Claude資料 に写す。写すのは北原さんか、Drive に書いてよい道具）。

**2026-12-23 に「今日やること」の画面へ作り直した**（北原さん「著名事例を参考に抜本的に使いやすく」）。開くと、自分の番のことが1つだけ大きく出て、
「済んだ・あしたにする・ひとこと送る」を押せる（取り消せる）。下の4つの切り替えは 今日・投稿・対談・道具。

- 費用は0円。AI も課金のある API も呼ばない（Apps Script・Drive・シートは Business Standard の定額内）
- 画面に出す名前は「克洋」「美麗」（美麗さんも名字が北原なので。2026-12-23 本人）。回の状態ファイルや前の記録の「北原」は `Code.js` の `person_` でそろえる
- **美麗さんの側は直感型に絞る**（2026-12-23）: 絵が1つ・短い文が1つ・大きなボタンが1つ。押すと次が出る。説明・理由・予定・数字・一覧は出さない。
  シートの「美麗さんのやること」は、動作1つの短い文（46字まで。それより先は切る）で書く
- 画面で押すのは**記録だけ**。投稿・予約は `python -m backend.youtube_publish run ... --yes` で、北原さんの OK の後に Claude がする
- 字幕の画面と選ぶ画面は今までどおり caption-review のウェブアプリ。運用の画面はそこへのリンクを出すだけ

## 部品

| 部品 | 場所 | 役目 |
|---|---|---|
| 回の状態 | `backend/ops_state.py` | 回のフォルダの物から工程ごとの済み・まだを決め、`ops_state.json` を書く。締切と手で付けた済みは消さない |
| 投稿の表 | 同じ（`publish-plan`） | `youtube_publish` の下書きを `publish_plan.json` にする（上げない） |
| 設定 | `backend/config/ops_console.json` | 案件台帳のシートの列の名前（仮）・ファイル名・スクリプトのプロパティの一覧 |
| 画面 | `webapp/`（このフォルダ） | `Code.js`・`Index.html`（今日・投稿・対談・道具）・`Publish.html`（投稿の確認）・`Monthly.html`（月のふりかえり）・`Style.html`（共通の見た目） |
| 手元の下見 | `preview/fake_gas.js` | シートと Drive を偽物にして `Code.js` をそのまま動かす。試験と、送る前にスマホ幅で触るときに使う |
| 送り込み | `python -m backend.gas_deploy create|push|deploy ops-console` | 台帳 `backend/config/gas_projects.json` |

## 今日の画面が読む先（2026-12-23）

このリポジトリは公開なので、シートの id は書かない。Drive の `運用の画面_設定.json` に置き、画面は名前で探して読む（変えたら10分で効く）。

| 名前 | 中身 |
|---|---|
| `casesSheet` | 美麗さんの案件のシート。タブ「案件」を読む。`美麗さんのやること`・`克洋さんのやること`（前の名前 `北原さんのやること` も読む）の列がそのまま画面の文になる。「なし」か空なら出さない |
| `snsSheet` | SNS 運用のシート（投稿予定・実績・顧客・チャンネル） |
| `officeSheet`・`officeUrl` | 事務の受付のシートと画面。待っている数だけ出す。画面の鍵はシート「画面の鍵」から開くたびに読み、写さない |
| `links` | 道具の一覧（`group`・`title`・`note`・`url`・人を限るときだけ `who`） |

- 押した答えは、案件のシートのタブ「画面からの返事」に足すだけ。元の行は変えない。**Claude は案件の行を直す前にこのタブを読む**
- `済んだ`・`あとで` は、やることの文か期限を直すと外れて、もう一度画面に出る（文のしるしで見分ける）
- やることの文は、相手がする動作で短く書く（例「抽選で選んだ人の名前を、美麗さんに聞く」）。途中の記録は `次の一手` に書く
- 見た目の決まりは `Style.html` の頭。本文17px・補助15px（下の切り替えと数の札は14px以下でもよい）、押す所は高さ48px以上（主なボタンは60px）、「取り消す」は10秒、濃い桃色の大きなボタンは1つのまとまりに1つ、色だけで伝えない

## 工程と、済み・まだの決め方

回のフォルダ（Drive の `40_完成/<収録ID>/` を手元に写した物。リポジトリの外）にある物だけで決める。

| 工程 | 誰の番 | 用意できた印 | 済みの印 |
|---|---|---|---|
| 字幕の確認 | 美麗・北原 | `review_pack.json`（`_確認用_<版>_小分け`） | `marks*.json`（シート「朱入れの印」を取り込んだ控え） |
| 選ぶ画面 | 美麗 | `choices.json` | 生の声の記録（`--voice-root`）に、場面の問い以外の全部の問いの答え（pick）がある。回の名前は同じフォルダの `review_pack.json` の label |
| 仕上げの確認 | 北原 | 名前に「確認用」が入った mp4 | 承認の台帳 `program_approvals.json` にこの収録の本編が「承認済み」 |
| 投稿の表 | 北原 | `publish_plan.json` | `publish_ok.json` が OK で、表の id（`plan_id`）が今の表と同じ |
| 予約投稿 | Claude | 投稿の表が済み | `youtube_upload_log.json` に表の全部の行の記録 |

- 印が無い工程は「用意中」（Claude の番）。前の工程が済んでいないうちは「まだ」。選ぶ画面は字幕の確認を待たない
- 表を作り直すと `plan_id` が変わり、前の OK は使えない（もう一度押してもらう）
- 決め方に当てはまらない済み（例 チャットで OK をもらった）は `set ... 済み --by 北原 --evidence "<日時と言葉>"`。証拠なしでは付けない

## 手順（1回分）

すべてリポジトリの根で。回のフォルダを `EP`（例 `/mnt/project-files/ops/<収録ID>`）とする。

1. 回のフォルダに、Drive の `40_完成/<収録ID>/` の物（小分けの `review_pack.json`・`choices.json`・確認用の mp4 の名前・
   `publish_ok.json`）と、取り込んだ `marks.json` をそろえる。Drive の読み取りはコネクタか鍵のある道具で（読むだけ）
2. 締切を決めたら入れる（北原さんと決めた日だけ。推測で入れない）
   ```
   python -m backend.ops_state due EP 字幕の確認 2026-12-18
   ```
3. 状態を作る
   ```
   python -m backend.ops_state update EP --voice-root /mnt/project-files/soul/voice
   ```
4. 投稿の表を作る（本編の公開日時とショートの締切が決まってから）
   ```
   python -m backend.ops_state publish-plan EP --main-at 2026-12-20T20:00 --deadline 2027-01-03 [--thumb サムネ.png]
   ```
   直す所（`errors`）があると画面の OK は押せない。直して作り直す
5. `ops_state.json` と `publish_plan.json` を Drive の `40_完成/<収録ID>/` に置く
   （この2つだけを入れたフォルダを `python -m backend.drive_layout put finished <そのフォルダ> --to <収録ID>`。同じ名前は中身の差し替えになる）
6. 北原さんに一覧の URL を伝える。投稿の表は一覧の「投稿の表」の「開く」から（`?ui=publish&ep=<回のフォルダ id>`）
7. OK が出たら（`publish_ok.json` を読んで手順3で「済み」になったら）`youtube_publish run ... --yes` で予約し、手順3をもう一度
8. 案件台帳のシートで回すとき（設定 `SOURCE=sheet`）は、`python -m backend.ops_state rows EP...` の行をシートに貼る

## 画面の設定（スクリプトのプロパティ）

一覧は `backend/config/ops_console.json` の `script_properties`。最低限 `CAPTION_URL`（字幕の画面の URL）と
`MONTHLY_FOLDER_ID`（月1の報告の置き場）を入れる。案件台帳のシートの列の形は仮なので、`LEDGER_COLUMNS` で名前だけ変えられる。
画面側の既定の列（`Code.js` の `DEFAULT_COLUMNS`）は設定の `columns` と同じにしておく（テストで確かめる）。

## 送り込む（鍵のある所で・初回だけ create）

```
python -m backend.gas_deploy create ops-console --dry-run --allow-new-scopes   # 足すファイルと権限を見る（鍵なしで流せる）
python -m backend.gas_deploy create ops-console --allow-new-scopes             # 作って公開。出た scriptId・deploymentId を台帳に書いてコミット
python -m backend.gas_deploy deploy ops-console                                # 2回目から（同じ URL のまま）
```

- 権限は字幕の画面と同じ組（drive・spreadsheets・script.scriptapp）。初回は info@ で一度 URL を開いて「許可」を押す（人がするのはこれだけ）
- `create` は台帳を書き換えない。出た id を台帳に書いてコミットする（記録は GitHub に残す）

## 確かめ

```
python -m pytest -q backend/tests/test_ops_console.py
node .claude/skills/ops-console/preview/fake_gas.js serve <見本の world.json>   # http://localhost:8123 をスマホ幅で触る
```

判定・人が決めたことの引き継ぎ・投稿の表の id・案件台帳の列・`Code.js` と backend の名前の一致・`node --check`・
gas_deploy の登録と create を見る。本番の画面での確かめは、送り込んだ後に北原さんのスマホで。
