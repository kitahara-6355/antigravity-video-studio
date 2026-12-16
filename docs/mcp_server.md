# スタジオの記録を読む MCP サーバー

対談動画の自動編集の記録（生の声・好みカルテ・評議会・月1の報告・字幕の要確認）を、
Claude Code や Claude Desktop から読むための口です。2026-12-16 の段取り11で作り直しました。

- **読むだけ**です。記録を書き換える道具はありません
- どの道具もお客様（`customer`）と人（`person`）を引数に取り、そのお客様の記録だけを返します
  （置き場の決まりは `backend/soul/tenancy.py`）
- 費用は0円です（AI を呼ばない・外に出ない）

## 起動

リポジトリ直下で動かします。記録の置き場（`--root`）はリポジトリの外にします（公開のため）。

```
python -m backend.mcp_server --stdio --root /mnt/project-files/soul
python -m backend.mcp_server --stdio --root /mnt/project-files/soul --customer 美麗書院   # 1つのお客様だけ（形B）
```

- `--root` を省くと、環境変数 `AVS_SOUL_ROOT` を使います
- `--customer` を付けると、そのお客様の分だけを出します。ほかのお客様の名前を渡すと断り、
  お客様をまたぐ分析（`monthly_across`）も出しません。お客様の Workspace の中で動かすときはこちら
- mcp パッケージが入っていればそれで話し、無ければ自前の最小実装（改行区切りの JSON-RPC 2.0）で話します。
  `--no-sdk` で自前の実装に固定できます

## 設定の例

Claude Code（リポジトリ直下の `.mcp.json`。このリポジトリには置いていないので、使う人の手元に作る）:

```json
{
  "mcpServers": {
    "avs-studio": {
      "command": "python",
      "args": ["-m", "backend.mcp_server", "--stdio", "--customer", "美麗書院"],
      "env": {"AVS_SOUL_ROOT": "/mnt/project-files/soul"}
    }
  }
}
```

Claude Desktop（`claude_desktop_config.json`）は、起動する場所が決まらないので、リポジトリの場所を
`PYTHONPATH` に書きます:

```json
{
  "mcpServers": {
    "avs-studio": {
      "command": "python",
      "args": ["-m", "backend.mcp_server", "--stdio", "--root", "/path/to/soul"],
      "env": {"PYTHONPATH": "/path/to/antigravity-video-studio"}
    }
  }
}
```

## 道具

| 道具 | 何が分かるか | 引数 |
|---|---|---|
| `episode_status` | 回の状態（字幕の確認の控え・確認の声・選ぶ画面の答え・評議会・回の記録）。分からない所は「分からない」 | customer, person, episode |
| `voice_summary` | 生の声のまとめ（人ごと）と、選ぶ画面の答えの集計（問いごとに、どの案が何回選ばれたか） | customer, person, episode |
| `taste_karte` | 好みカルテ。置いてあればそれ、無ければ台帳からその場で作って見せる（置き場には書かない） | customer, person（必須） |
| `council_ranking` | 評議会の順位（新しい順。候補ごとの順位・合計点・残したか・理由） | customer, person, episode, limit |
| `monthly_report` | 月1の報告（そのお客様の分。名前つき） | customer, person, month（必須） |
| `review_todo` | 字幕の要確認の一覧。person を渡すと、その人の好みカルテの既定の答えも付ける | customer, person, episode（必須）, limit |
| `monthly_across` | お客様をまたいだ月1の分析。名前・声の中身・記録の id を外した集計だけ | month（必須） |

`council_ranking` の記録はお客様ごとで、person は使いません（名前の形だけ確かめます）。

## 記録の置き場（tenancy）

```
<root>/voice/<お客様>/<人>.jsonl              生の声（voice_ledger の --root は <root>/voice）
<root>/karte/<お客様>/<人>.json               好みカルテ（taste_karte build --soul-root で書く）
<root>/council/<お客様>/council_log.jsonl     評議会（python -m backend.council rank --soul-root --customer で足す）
<root>/monthly/<お客様>/                       月1の報告（そのお客様の分）
<root>/monthly/_all/                           お客様をまたいだ月1の分析（monthly report --across）
<root>/episodes/<お客様>/<回>/state.json       回の記録（あれば）
<root>/episodes/<お客様>/<回>/review_sheet.json 字幕の確認の控え（prereview の --out-sheet の写し。あれば）
```

`state.json` の形（どれも省いてよい。無い数は書かない）:

```json
{"date": "2026-12-20", "days": 9, "versions": 3, "to_check": 41, "work_minutes": {"美麗": 12},
 "steps": [{"id": "export", "label": "書き出し", "done": true, "at": "2026-12-19"}]}
```

`date`〜`work_minutes` は月1の報告の「回の実績」としても読みます。

名前（お客様・人・回）は、`/ \ : * ? " < > |`・制御文字・前後の空白・`.` か `_` で始まる名前を受け付けません。
直さずに止めます（直すと、別の名前と同じフォルダになることがあるため）。

## HTTP の口

前からの `/api/v1/mcp`（パイプラインの状態・品質スコア・演出哲学の記録）はそのままです。
お客様の記録は HTTP には出しません（鍵の無い口のため）。
