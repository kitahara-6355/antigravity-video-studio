# AI 用の許可を作る手順（2027-01 前半・北原さんの作業は2回、合わせて15分ほど）

2027-02-01 から、AI が Google ドライブを触るときは Google 公式の窓口を通す決まりになる。
道具の側は用意ができている（`backend/services/gws_drive.py`）。足りないのは、AI 用の印が付いた許可だけ。
お金はかからない。今の許可はそのまま残し、うまくいかなければ設定1つで元に戻せる。

公式の説明: [Workspace CLI](https://developers.google.com/workspace/guides/workspace-cli)（2026-12-23 時点の内容で確認）。

## ① AI 用の許可を作る（スマホ・約10分・info@ で）

1. [Drive の公式の窓口](https://console.cloud.google.com/apis/library/drivemcp.googleapis.com?project=avs-prod-free-kb)を開き、「有効にする」を押す
2. [許可を作る画面](https://console.cloud.google.com/auth/clients/create?project=avs-prod-free-kb)を開く
3. 種類は「デスクトップ アプリ」（Desktop app）、名前は `avs-ai-agent`
4. **「Use this client for an AI-powered agent」にチェックを入れる**（日本語の画面では「AI」「エージェント」の入った項目）
5. 「作成」を押し、出てきた「クライアント ID」と「クライアント シークレット」を、クラウド環境の環境変数に2行で足す

   ```
   AVS_GWS_AI_CLIENT_ID=（クライアント ID）
   AVS_GWS_AI_CLIENT_SECRET=（クライアント シークレット）
   ```

チャットには貼らない。プロジェクトは必ず `avs-prod-free-kb`（表示名 avs-prod-free）。
別のプロジェクトで作ると、今までに AI が置いた物が見えなくなるおそれがある。

## ② 1回だけログインする（①の後に始めた作業で・約5分）

1. Claude が出した URL を開き、info@ でログインする
2. チェックの欄が出たら、全部にチェックを入れて「許可」を押す
3. **「このサイトにアクセスできません」と出るのが正常。** その画面の URL を全部コピーして、チャットに貼る
   （中の番号は1回きりで、Claude の手元の合言葉が無ければ使えない）
4. Claude が、できた鍵のメモを info@ のマイドライブに置く。中身を環境変数 `AVS_GWS_AI_TOKEN_JSON` に貼り、メモはゴミ箱へ入れる

## Claude の側（鍵が入った後に始めた作業で）

```
npm install -g @googleworkspace/gwscli
python -m backend.services.gws_login url                          # ②の1で渡す URL
python -m backend.services.gws_login finish --drive-folder <ID>   # 貼ってもらった URL を標準入力へ
python -m backend.services.gws_drive status
python -m backend.services.gws_drive selftest --big-mb 500        # 試しのフォルダだけを使い、最後にゴミ箱へ
AVS_DRIVE_VIA=cli python -m backend.raw_source --list
AVS_DRIVE_VIA=cli python -m backend.asset_store list ""
```

全部通ったら、環境変数に `AVS_DRIVE_VIA=cli` を足して切り替える（北原さんの OK の後）。戻すときはその行を消す。

### まだ確かめていないこと

- 本物の許可での動き。引数の形は、無効な鍵で本物の CLI に当てて「認証で断られる所」まで確かめた
- AI が今までに置いた物（`drive.file`）と置き場の印が、同じプロジェクトの新しい許可から見えるか。
  見えなければ `asset_store` は新しい置き場を作らずに止まる
- 大きい動画の速さ。送った後に読み戻して確かめるので、送りだけの約2倍かかる
- CLI が書く操作の前に人の確認を求めるか（求められたら、待たずに失敗で終わる）

### CLI に替えると変わること

- Drive の md5 が取れない。AI が送った物は自前の印で補うが、**raw と人が置いた物には md5 が無い**。
  重複の点検と「動かした後に中身が同じか」は大きさだけになるので、`drive_layout` の点検は、
  Apps Script が夜に md5 を表へ控える仕組みを足してから切り替える
- ラベルは読めるが付けられない（Apps Script の夜の処理が付ける）
- 1日5,000回まで。1ファイルを送るのに3回ほど使う
- `workspace_sync.py`（旧い経路）は直接の API のまま
