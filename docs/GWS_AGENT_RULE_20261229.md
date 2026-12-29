# 2027-02-01 からの Google の決まりと、この道具の備え（2026-12-29 点検）

## 決まり（公式で確かめたこと）

- 2027-02-01 から、AI が動かす道具が Google Workspace のデータに触るときは、公式の窓口（MCP か Workspace CLI `gwscli`）を通す。直接の API（REST）は使えない。[発表](https://workspaceupdates.googleblog.com/2026/11/mcp-servers-cli-standardized-usage-tiers-now-available.html)・[規約](https://workspace.google.com/terms/ai-tools)
- 守らないと、道具やアカウントの利用を止められることがある（規約）
- Drive・Docs・Sheets・Gmail・カレンダーのほか、**Apps Script も Workspace のサービスの一覧に入っている**。YouTube は一覧に無い。[一覧](https://workspace.google.com/terms/user_features.html)
- 公式の窓口は無料で、1日 5,000 回まで（プロジェクトと製品ごと）。[上限](https://developers.google.com/workspace/tools-safety)
- 「社内専用」の届け出は、データを社外のサービスに渡さないことが条件なので、Claude を使う作業では当てにしない

**書かれていないこと**: 規約は、人が書いた決まった手順のプログラムを AI が起動するだけの場合を、はっきり書いていない。Apps Script には公式の窓口がまだ無い。どちらも安全な側に取り、「Claude の作業から起動する物は AI が動かす道具」とみなす。GitHub の自動実行と Apps Script の予約は、AI を通さず決まった手順を回すだけなので、今のままでよいとみなす。

## 備え

| 道具 | 2/1 から |
|---|---|
| raw の取り込み・過程の資産・整理・字幕と選ぶ画面の置き場 | Claude の作業では、自動で公式の CLI に替わる（`gws_drive.enabled`）。設定は要らない |
| 動画の指紋（md5）・長さ | CLI は返さない。Apps Script が毎日 2〜5時に「動画の指紋の控え.json」を書き、CLI の口が足す |
| ラベルを付ける | CLI ではできない。Apps Script の夜の処理が付ける。値を決めて渡すときは、公開の印 `avs_labels`（例「A-T12 B-C02」）を付けて置く |
| Apps Script の送り込み（`gas_deploy`） | Claude の作業では止まる。main に入れると GitHub の自動実行が送る（gws-apps の `deploy.yml`） |
| その場で1つ置く・取り込む・一覧 | `python -m backend.services.gws_drive put\|get\|ls\|labels\|mark`（いつでも CLI を通る。直接の API の curl や Python を書かない） |
| 新しい Apps Script の道具 | Claude は作れない。空のプロジェクトを人が1回作り、id を gws-apps の `scripts/projects.json` に足す。あとは main に入れるだけ |
| Sheets・Docs の読み書き | Claude のコネクタ（公式の窓口）か `gwscli` |
| YouTube の投稿・コメント・数字 | 対象の外。変わらない |
| GitHub の自動実行（第1回の作り直し）・人の PC | 変わらない |

直接の API の鍵は `google_oauth.load_credentials` の1か所で止める（`refuse_direct_for_agents`）。Claude の作業かどうかは、Claude Code が入れる環境変数 `CLAUDECODE` で見分ける。

## 控えができた後の確かめ（2026-12-30）

- Apps Script が 12/30 2:05 に「動画の指紋の控え.json」（233 KB）を作った
- その控えだけを使い、`drive_layout audit` を CLI と直接の API で比べた。FAIL 55・WARN 40 で、並べ直すと1行も違わない（57秒 → 82秒）
- `put`・`ls`・`mark` は本物の Drive で確かめた。置いた物の md5 と印が、直接の API から見ても合う
- 洗い出しで見つけた物: にゃーさんの受付判定と絵の確かめ（共有フォルダの道具）、好みえらびの送り込み（どの台帳にも無かった）、
  手順書の古い書き方。どれも直した

## 本物の Drive で比べた結果（2026-12-29、読むだけ）

- `drive_layout audit` は、直接の API でも CLI でも FAIL 55・WARN 40 で、中身も同じ（並び順だけ違う）。49秒 → 75秒
- raw の一覧（第1回・第2回）は、大きさ・画素数・長さまで同じ
- 控えが無いと、審査の門が 51 件を「指紋が読めない」とし、承認済みかを確かめられない。**gws-apps の指紋の控えを、先に本番へ入れる**

## 使う前に

- `npm install -g @googleworkspace/gwscli`（ダウンロード先 dl.google.com は許可済み）
- 2/1 より前に試すときは `AVS_DRIVE_VIA=cli`
- ごみ箱へ入れる操作は、CLI が毎回、人の答えを求める。道具は代わりに答えない
- 急に困ったときに `AVS_DRIVE_VIA=api` で戻す道は、2/1 からの Claude の作業では使えない
