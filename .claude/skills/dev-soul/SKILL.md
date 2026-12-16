---
name: dev-soul
description: 北原さんの新しい指示（Claude への指示・Doc のコメント）を「開発者ソウル」として記録し、原則の索引（docs/dev_soul/principles.json）に言い換えで足すとき、PR を出す前や月1の分析のときに文書のズレの点検（python -m backend.soul.dev_soul check）を回すとき、ズレを改訂レビューにかけるときに使う。AI の API は呼ばない（0円）。
---

# 開発者ソウルとズレの点検（段取り3）

北原さんが現認した文書と決定（旧版の憲法・VISION_JOURNAL・白書・ユーザーマニュアル・CLAUDE.md・決定記録など）と、
北原さんのこれからの指示を「開発者ソウル」として扱う。新しく作る物がその思想・問題意識・理想の形からズレていないかを
決まった時に機械で突き合わせ、ズレは直さずに改訂レビュー（北原さんとの読み合わせ）に出す。

## 置き場（公開リポジトリには言い換えと場所だけ）

| もの | 場所 | 中身 |
|---|---|---|
| 北原さんの原文 | `/mnt/project-files/soul/developer/北原.jsonl`（リポジトリの外） | 1件1行。消さずに足すだけ |
| 集めた文書の一覧 | `/mnt/project-files/soul/developer/inventory.md`（リポジトリの外） | どの文書を開発者ソウルとして見るか |
| 非公開の決定記録 | dev-records（`decisions/0012` など） | 読むだけ。リポジトリには番号と名前だけ書く |
| 原則の索引 | `docs/dev_soul/principles.json` | 原則の短い言い換え（自分の言葉で1文）・種類・出どころの場所・点検の id |
| 点検の道具 | `backend/soul/dev_soul.py` | 点検（`CHECKS`）と、索引の形の確かめ（`validate`） |

**北原さんの生の言葉・美麗さんの言葉・出演者の個人情報はリポジトリに入れない**（公開のため）。
かぎかっこで引いた文は `validate` が断る。憲法 `backend/branding/PROJECT_CONSTITUTION.md` は書き換えない（北原さんと協働。提案だけ）。

## 1. 新しい指示を開発者ソウルとして受ける

北原さんがチャットで出した指示や、Doc に入れたコメントは、どれも開発者ソウルとして扱う。

1. 原文を `北原.jsonl` に1行足す。形は今ある行と同じ:
   `{"id": <メッセージやコメントの id>, "at": <時刻>, "by": "北原", "source": "chat" か "doc-comment", "where": <どこで>, "topic": [<見出し語>], "text": <原文そのまま>}`
   - 同じ id は2回足さない。直さない・消さない。考えが変わったら、変わったという1行を新しく足す
2. 長く効く考え（問題意識・理想の形・守ること）なら、`principles.json` に1件足すか、今ある1件の出どころに足す
   - `summary` は自分の言葉で1文・80字以内。原文を写さない
   - `kind` は `問題意識`・`理想の形`・`守ること` のどれか
   - `sources` はリポジトリ内なら `ファイル#節`、外なら `soul-developer:北原.jsonl#<id>`・`dev-records:decisions/<番号>`・`drive:<資料名>` のように場所の名前だけ
   - `status` は読み合わせまで `draft`。北原さんと確かめたら `agreed`。役目を終えたら消さずに `retired`
3. 機械で確かめられる考えなら、`dev_soul.py` に点検を1つ足し（`@check("<id>", "<題>")`）、原則の `checks` に id を書く。
   作り物のファイルで見つける・見つけないのテストを `backend/tests/test_dev_soul.py` に足す
4. `python -m backend.soul.dev_soul validate` が OK になるのを確かめる（どの点検も、どれかの原則に結び付いていること）

## 2. 点検を回す時

```
python -m backend.soul.dev_soul check                       # 表を画面に出す
python -m backend.soul.dev_soul check --md <出力先.md>      # 改訂レビューに出す表（出力先はリポジトリの外）
python -m backend.soul.dev_soul check --json                # 機械が読む形（見つけた所を全部）
python -m backend.soul.dev_soul check --only owner_role     # 1つだけ
python -m backend.soul.dev_soul list                        # 点検の一覧
```

- **PR を出す前**: 憲法・VISION_JOURNAL・ユーザーマニュアル・CLAUDE.md・`.claude/skills/` を変える PR では必ず回し、
  件数と、その PR で増えたズレ・減ったズレを PR の本文に1行書く。ズレが増えるなら、なぜかを書く
- **月1の分析のとき**（`monthly-soul`）: `--md` で表を作り、月の報告と同じ出し先に置く
- **段の終わり**と、北原さんが方針を変えたとき（新しい決定記録が入ったとき）

点検は読むだけで、ファイルを書き換えない。外にも接続しない。

## 3. ズレが出たら改訂レビューにかける

1. 表の1行ごとに「どの原則と、どの文書のどこが、どう食い違うか」と直し方の案が出る。重さは
   **ズレ**（文書どうしがはっきり食い違う）と**要確認**（人が読んで決める）
2. どちらに合わせるかは Claude が決めない。北原さんとの読み合わせに出す
   - 文書のほうを直す: 憲法は置き換えの文の案を `docs/specs/` に draft で出し、読み合わせのあとで北原さんの承認を得て直す。
     スキル文書やマニュアルは PR で直す（draft で出し、チャットの承認でマージ）
   - 原則のほうを直す: 言い換えを直すか、`status` を `retired` にして理由を `note` に書く
3. 決まったことは、決定記録（dev-records）と Drive の Claude資料に写すよう親のスレッドに伝える（7分類の資産化）
4. 文書を直したら点検をもう一度回し、その行が消えたことを確かめる

## 最初の6つの点検（2026-12-16）

| id | 原則 | 何を突き合わせるか |
|---|---|---|
| `cloud_vs_clasp` | P01 クラウドで最後まで回す | CLAUDE.md 第7条の gas_deploy と、スキル文書に残る PC の clasp 手順（「予備」と書いた行は除く） |
| `owner_role` | P02 編集する人が1人で決められる | 憲法 §7.1・§7.2 の「決めるのは管理者・チャンネル主は好き嫌い」の行 |
| `metered_api` | P03 定額と無料の範囲だけ | 憲法 §5.2 の Gemini の記述と、backend の本番のコードで google.genai / Vertex を読む所（テスト・過去版・廃止予定は除く） |
| `defer_trigger` | P04 後送でも捨てない | 憲法 §7.3.3 の後送の項目に、項目ごとの再開のきっかけがあるか。きっかけのゲートが正典にあるか |
| `manual_stale` | P05 手引きが実物より古いと迷う | USER_MANUAL.md の最終更新と、後から入った機能（スキルから拾う）が載っているか。版の番号のそろい |
| `journal_duplicates` | P06 なぜ作るかを1本の筋で | VISION_JOURNAL.md の同じ番号・同じ見出しの Entry |

文書の形が変わって点検の目印が見つからないときは、黙って通さず「要確認」として出す。そのときは点検の目印を新しい形に合わせる。
