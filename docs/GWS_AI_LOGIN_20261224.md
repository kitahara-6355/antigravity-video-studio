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
python -m backend.services.gws_drive selftest --big-mb 500        # 試しのフォルダだけを使う。フォルダは手でゴミ箱へ
AVS_DRIVE_VIA=cli python -m backend.raw_source --list
AVS_DRIVE_VIA=cli python -m backend.asset_store list ""
```

全部通ったら、環境変数に `AVS_DRIVE_VIA=cli` を足して切り替える（北原さんの OK の後）。戻すときはその行を消す。

### 本物で確かめたこと（2026-12-24）

- ①と②は北原さんが済ませた（日本語の画面の項目名は「このクライアントを AI 搭載エージェントに使用する」）
- 送る・差し替える・名前と場所を変える・検索・印は、全部通った。**500 MB の往復（送って読み戻して確かめる）は 38 秒**
- AI が今までに置いた物と置き場の印は、同じプロジェクトの新しい許可からそのまま見える
- **ゴミ箱へ入れる操作は、CLI が毎回、人の答えを求める。** 道具は代わりに答えない。`asset_store move` は空の元フォルダを残す
- **中身が空のファイルは受け取られない。** 送る前に、ファイルの名前を出して止まる

### CLI に替えると変わること

（2026-12-29 追記: 長さ・画素数・md5 は、Apps Script が夜に書く控えから足せるようにした。[GWS_AGENT_RULE_20261229.md](GWS_AGENT_RULE_20261229.md)）

- 動画の長さと画素数は一覧に出ない（大きさと名前は同じ）。長さは取り込んでから ffprobe で測る
- Drive の md5 が取れない。AI が送った物は自前の印で補うが、**raw と人が置いた物には md5 が無い**。
  重複の点検と「動かした後に中身が同じか」は大きさだけになるので、`drive_layout` の点検は、
  Apps Script が夜に md5 を表へ控える仕組みを足してから切り替える
- ラベルは読めるが付けられない（Apps Script の夜の処理が付ける）
- 1日5,000回まで。1ファイルを送るのに3回ほど使う
- `workspace_sync.py`（旧い経路）は直接の API のまま
