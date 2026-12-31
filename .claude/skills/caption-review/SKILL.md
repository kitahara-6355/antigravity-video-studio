---
name: caption-review
description: 実写の対談動画の字幕を、人の手間を最小にして確定し、同じ字幕で作り直せる形にする。書き出した字幕を人に見てもらうとき（要確認の所だけ候補から選ぶ）、レビュー画面の印を校正台帳に入れるとき、承認した編集を固定して raw から作り直すときに使う。
---

# 字幕の朱入れ（通しで見て直す・直しを残す・作り直して確かめる）

文字起こしと校閲（AI）は呼ぶたびに揺れる。人が見て直した所は**素材ごとの校正台帳**に残し、
書き出しのたびに機械的に当てる。完成版は「raw + 校正台帳 + コード」で作り直せる。

2026-10-17 に北原さんが 52回目の 18分までを見て 14か所を直した。どれも文字起こしか校閲の
聞き違い・書き換えで、多くは別の音声認識（ReazonSpeech）が正しく聞いていた。

## 人の手間を最小にする流れ（既定）

raw4 の61回目は、通しで3回見て（52回目の18分まで・53回目・59回目）朱35件を書いて作った。
いまの既定は次の流れで、**人がするのは ③ と ⑤ だけ**:

1. 書き出す（台帳なしで始めてよい。人名・社名は全体の辞書が AI の後にも当たる）
2. 要確認の所を出す。字幕と、ほかの聞き取り（文字起こしの2回目・3回目・1回目、音声認識）を並べ、
   音声認識か2つ以上の聞き取りが食い違う字幕に印。印には、食い違った所だけをその聞き取りの字に替えた候補を付ける
3. **人は「機械の要確認」タブで聞き、正しい候補を押す。字幕のままでよければ何もしなくてよい
   （「このまま」は記録用）。どの候補も違うときだけ「朱を入れる」で字を書く**
4. 印を台帳に入れて書き出し直す（手順 4・5）
5. **人が承認する**
6. 承認した編集を固定する（手順 7）。以後は AI の控えが無くても、コードが変わっても、raw から同じ字幕の動画を作り直せる

raw4 のゼロからの版での実測（2026-10-19）: 要確認 229枚（2つ以上が食い違う 135枚を先に並べる）、
聞く長さは合わせて約13分（全編 43分）。台帳の直しでまだ要った26件のうち24件に印が付き、
8件は候補を押すだけ、16件はどの聞き取りも正しく聞いておらず字を書く必要があった
（残り2件は表記と、後で取り消した直し）。

## 人に見せる前の仕上げ（2026-12-08 第2回から・既定）

北原さん「手作業を減らし、第1回で決めたルールの再適用でクオリティを上げた状態でチェックを始めたい」。
②の要確認を人に出す前に、機械と Claude で直せる所を直す。第2回（上野回）は要確認 110 → 47 か所。

1. **台本を読む。** raw のフォルダ（Drive 10_raw/<日付>_<ゲスト>）や近くに「当日手持ち台本」がある。
   ゲストの名前の字・肩書・座右の銘・番組の流れはここが正。`claude_reading.json` の `glossary` に入れる
   その前に、`kai pre` が **仕上げの読み手**（`backend/subtitle_engine/final_reader.py`・無料枠の Gemini）を回す。
   音と、下書き・ほかの聞き取り2つ・前の回で人が直した例を渡し、直す字幕だけを返させる。第2回での実測: 直しが要る字幕が
   100枚あたり 53.9 → 43.6 枚、聞き違いの字が 461 → 203 字（101 か所は良く、28 か所は悪くなった）。
   読んだ後の要確認は、手元の音声認識と読み手の聞き取りの両方が食い違う所だけに付く（第2回で 72 → 30 枚）。残る間違いは
   ほとんど書き方の違いで、書道の「書く」・医師の「診る」・大切な言葉の1字違いは `tidy.spelling` が先に直す。
   前の回の例は `/mnt/project-files/outputs/caption_examples/`（人の名前と字幕の文が入るので公開リポジトリに置かない）。
   **回を公開したら、その回の例を足す**: `python -m backend.subtitle_engine.final_reader examples --draft 回のフォルダ/字幕/ゼロ.subtitles.json --approved 回のフォルダ/lock.json --out .../caption_examples/<収録ID>.json`。
   字幕の辞書（聞き違い）は `/mnt/project-files/outputs/caption_dictionary/*.csv`（`AVS_CAPTION_DICT` で変えられる）。
   案の行に掛かる言葉だけが「候補」として読み手に渡る。仕事の種類別・和歌山の話し言葉の表ができたら、CSV にして同じフォルダに足す
   （列は「正しい表記」か「話した形」と「聞き違い・変換違いの例」）。読み手の記録の `words` が見せた候補
   同じ言葉のくり返しを機械で消す決まりは入れない（第1回では正しい字幕を壊した）
   「直しが要る字幕」には、人の版のほうが聞き違いの物や言い回しの好みも入る。案の誤りの数は、案に使っていない聞き取りを渡して見る:
   `python -m backend.revenue.caption_effort measure 案 固定 --ear 聞き取り.txt`（第1回 90/696 枚・第2回 55/330 枚）
2. **Claude が字幕を通しで読む**（AI 料 0 円・約20分）。
   仕上げの読み手が回った回では、字の直しを足しても良くならない（2026-12-29 実測: 100枚あたり 第2回 43.0 → 54.5、第1回 53.7 → 53.3）。
   はっきりした誤り・カット・テロップだけを見る。要確認と、それ以外の明らかな誤りを
   `fix`（直して入れる）・`ok`（字幕のままが正しい）・`ask`（音を聞き直す）・`para`（意訳案を候補に足す・入れない）に分ける。
   撮り直す前のオープニングや「OK」の後の撮影外のやり取りは `cuts`（カットの候補・人が「切る・残す」を選ぶ）。
   知らないと分かりにくい言葉（3〜6個）は `telops`（`[{"head": 言葉, "body": 短い説明, "source": 確かめた先の URL か本人の言葉の秒}]`）に
   説明の下書きを書く。`kai run` が字幕に出る所へ置く（`source` の無い物は使わない。用語集にある言葉は書かなくてよい）
3. **聞き直す**（`relisten`・工程 relisten の段・無料枠）。`ask` の所だけ前後 0.6 秒つきの短い音で聞かせ、
   確か（0.85 以上）で候補を選んだら入れ、字幕のままが確かなら外す。上の段が 503 で混んでいたら `--model` で下げる
4. **当てる**（`prereview`）。辞書・S01（句読点・…）・S10（7 秒超の2行を2枚に）も当て、決まりの点検が 0 件になるのを確かめる
5. **確認用は字幕を焼かない 360p**（`--overlay`）。直した字と焼いた字が食い違わず、画面が字幕を重ねる

```
PYTHONPATH=./backend:. python -m backend.subtitle_engine.relisten --sheet review_captions.json \
    --video <カット後の動画> --asks asks.json --out relisten.json --guest "<台本の肩書と名前>" --terms "<名前,用語>"
PYTHONPATH=./backend:. python -m backend.subtitle_engine.prereview --sidecar <書き出し>.subtitles.json \
    --sheet review_captions.json --reading claude_reading.json --answers relisten.json \
    --asr <素材の隣の _align_rz_*.json> --overlay --out-sidecar pre.subtitles.json --out-sheet pre_review_captions.json --out-log pre_log.json
```

前の画面（URL に `&ui=old` を付けて開く）の「要確認を片付ける」は、カットの候補（切る・残す）を先に、要確認をその後に1か所ずつ流す。
既定の読んで直す画面（下）には、このボタンは出ない。

- 撮り直す前のオープニングと「オッケーです」の後は、Claude が読まなくても `prereview` が自動で候補に出す（決まり S32）。
  意訳案は候補に並ぶだけで、字幕には入れない（S33）。どちらも 2026-12-08 北原さんの決定（dev-records 0021）
- 朱入れが終わったら、シート「朱入れの印」の json 列を配列にして `prereview.apply_marks(pre の sidecar, 印)` で当てる。
  直しは字幕ごと置き換え、`cut` は字幕 `cap`〜`cutTo` を区間ごと抜いて後ろを詰める（途中のカットは字幕の前後 0.5 秒まで。
  揮毫など字の無い間を食わない）。その後 `edit_standards --check` で S08（1行18字）を見て、人が打った長い直しに改行を入れ、
  `edit_lock make` で固定する。第2回は 22:35 → 18:24・341 枚

### 読んで直す画面（2026-12-09 から既定）

北原さん「この画面、根本的に UI/UX 何とかならない？」。Descript・YouTube Studio の字幕エディタ・CapCut の作法にした。
- 字幕の一覧が主役。動画は上に固定し、行をタップするとその行をくり返し流しながら、その場で打ち直す（「違和感あり」→後で直す、の2段はやめた）。
  「このまま」で OK、「決定・次へ」で保存。絞り込みは「全部・要確認・直した所」。印は前と同じ形でシート「朱入れの印」に入る
- **場面へ飛ぶリンク**（2026-12-23 北原さん）: URL に `&cap=<字幕の番号>` を付けると、その行を開いてくり返す。`&filter=flag` は要確認だけの一覧。
  要確認の行は、前と後の字幕まで含めてくり返し、前後の話も文字で出す（美麗さんの見え方では文字は出さず、動画のくり返しだけ）。チャットの一覧には1か所ずつこのリンクを付ける
- カットは別の画面で決める（北原さん「字幕とカットは別々の画面で別々に判断で問題ない」）。前の画面は URL に `&ui=old` を付けて開く
- **確認用の動画は本番と同じ字幕を焼いた版にする**（`edit_lock render` の出力を 360p に縮める）。字幕を画面で重ねる版（overlay）は
  本番と見た目が違い、本番のチェックにならない（北原さん 12/9）。直した字は一覧で緑になる
- 2026-12-23 から: 初めは「見てほしい所」だけを出し、大きなボタン1つで進む（変えなければ「このままでOK」、変えると「この字に直す」）。
  10秒は取り消せる。端末の名前が「美麗」のときは1画面に1か所だけ出し、合っている字を押せば次へ進む（✏️ちがう・🔁もう一度・おまかせ）。
  終わると「ほかの字幕も見る」で一覧が開く。克洋さんの見え方は一覧のまま
- 画面では「北原」を「克洋」と出す（`shownName`）。シートに残る名前は「北原」のままなので、読む側は変えない
- 確かめ: `node read_check.js <控え> <動画.webm>`（読んで直す画面）、`layout_check.js`（前の画面・`?ui=old`）

## 生の声を貯める（2026-12-16 上野さんの回から・既定）

北原さん「ソウルベースの利用者の生の声を蓄積する仕組みを、2本目の動画編集から」（段1の案のコメント）。
画面での操作と感想を、人ごと・お客様ごとに**消さずに足す**。好みカルテや月1回の分析は、この記録から作る。

- ウェブアプリは、印を付ける・直す・「このまま」・カットを切る／残す・取り消すたびに、同じシートの
  **「生の声」タブ**に1行足す（`Code.js` の `addVoice_`）。「朱入れの印」タブは今の答えなので上書き・削除するが、
  「生の声」は書き換えも削除もしない。声が足せなくても印の保存は止めない
- 画面右上の **「ひとこと」** で、気づいたこと・してほしいことをそのまま送れる（字幕・カット・音楽・サムネ・この画面・そのほか）。
  ウェブアプリは「生の声」タブ、Artifact は db の `runs/<run>/voice` に入る
- お客様の名前は `review_pack.json` の `customer`（無ければスクリプトのプロパティ `customer`、それも無ければ美麗書院）。
  回の名前は `label`。画面の見出しは `title`（無ければ「美麗チャンネル 対談」）
- Claude は「生の声」タブを Sheets で読み（見出しつきの values をそのまま JSON に保存）、記録に足す。
  同じ行を何度足しても増えない。置き場は**リポジトリの外**（公開のため。`/mnt/project-files/soul/voice/` と Drive）

```
python -m backend.soul.voice_ledger add voice_rows.json --root /mnt/project-files/soul/voice
python -m backend.soul.voice_ledger add-marks marks.json --root /mnt/project-files/soul/voice \
    --by 北原 --episode "上野さんの回 v1" --day 2026-12-08        # 前からある「朱入れの印」を後から入れる
python -m backend.soul.voice_ledger summary --root /mnt/project-files/soul/voice [--person 美麗]
```

- 記録は `<root>/<お客様>/<人>.jsonl`。形B（お客様の Workspace に入れる）を見すえ、最初から分けて持つ
- `Code.js` を直したら、main に入れると同じ URL に出る（手順 3b の 2）

## 美麗さんが選ぶ画面（サムネ・曲・直したい場面・2026-12-16 上野さんの回から）

段1の案の2番目。字幕の確認用と同じ日に美麗さんへ頼む「サムネ・曲・部分の直し」（interview-episode-flow の D）を、
LINE の往復でなくスマホの画面で受ける。字幕の画面と同じウェブアプリで、URL に `&ui=pick` を付けて開く。

- 問いの控え `choices.json` を、字幕の確認用と**同じ小分けのフォルダ**に置く。問いは3種類:
  `image`（サムネの候補の絵）・`audio`（曲の候補。頭から45秒、`start`・`seconds` で変える）・`scenes`（同じフォルダの動画を見て、直したい所で止めて書く）
- 2026-12-23 から1画面に1問。押すと自動で次の問いへ進み、「もどる」で戻れる。「おまかせ」は答えを残さずに進む（仕上げでは「仮の答え」＝
  いちばん上の案を使う）。だから**いちばん上には、いちばんよい案を置く**。説明・ひとこと・自分で書く欄は、開いた人にだけ出る
- 押したらすぐ保存（送るボタンは無い）。答えはシートの **「選んだもの」**（問いごと・人ごとに最新の1行）と
  **「直したい場面」**（1場面1行。直す・消すができる）タブ。どの操作も「生の声」タブに1行足す（種類「選んだ」「直したい場面」「取り消し」）
- どれも違うときは、問いの下のひとことに書く（「ほかの案」として残る）。画面の一番下の「この画面へのひとこと」も「生の声」に入る
- 絵と音は `choices.json` に書いた物だけを渡す（`getAsset` が他のファイルを断る）。1つ 5MB まで
- 問いの書き方と置き方は `backend/subtitle_engine/choice_pack.py` の先頭。候補の元（サムネの絵・曲）はリポジトリの外に置く

```
PYTHONPATH=./backend python -m backend.subtitle_engine.choice_pack make spec.json OUTDIR
PYTHONPATH=./backend python -m backend.subtitle_engine.choice_pack upload OUTDIR --pack <小分けのフォルダ id>
# 美麗さんに送る URL: <ウェブアプリの URL>?pack=<フォルダ id>&ui=pick
```

- 答えを受けたら、「選んだもの」「直したい場面」タブを Sheets で読んで仕上げに使い、「生の声」タブは `voice_ledger add` で記録に足す
- 問いの型はほかに2つ（2026-12-16）。どちらも絵や音を使わず、問いをそのまま `choices.json` に入れる
  - `text`（文字の案から1つ。タイトルの候補など）: `options` は `{id, text, note}`。`allow_free: true` で「自分で書く」欄。答えは `{"pick": id}` か `{"free": 文}`
  - `slider`（指で動かす）: `min`・`max`・`step`・`default`・`unit`・`labels`・`preview`（値ごとの言葉）。既定の値のままでは答えにしない（一度動かすか「このままでよい」）。答えは `{"value": 数}`
  - 答えは `saveAnswer` が「選んだもの」に入れ、「生の声」に種類「選んだ」で `answer` 付きの1行を足す。記録からは `voice_ledger.pick_answer(声)` で読む
- テンプレート選びは `image` の問いで、選ぶものに `"template": "<型の id>"` を付ける。`choice_template.template_question(OUTDIR, segments=…)` が
  型の一覧（`template_constants`）から作る（字幕を渡すと合いそうな型が先頭で「おすすめ」。見本の絵が無い型は色と字の見本を描く）
- カットの強さのスライダーは `cut_plan.cut_slider_question(候補, 全体の秒)`（候補は確認の控えの `cuts`）。カットの候補を1つずつ「切る・残す」で選ぶ流れ
  （決定0021）は残し、スライダーはまとめて決める近道。答えの値は `cut_plan.slider_marks(候補, 値, decisions_from_marks(候補, 印))` で
  印の形にして、ほかの印と一緒に `prereview.apply_marks` に渡す（1つずつ選んだ候補はその答えのまま）
- `pick.html` を直したら、手順 3b の 2 で出す（`build.sh` が `Pick.html` に写す）

## 部品

| 部品 | 場所 | 役目 |
|---|---|---|
| 校正台帳 | `backend/config/reviews/<素材>.json` | 人の直し（素材の秒つき）と、その素材の用語 |
| 台帳を当てる | `backend/subtitle_engine/review_ledger.py` | 校閲・表記統一の後、整形の前に当てる。当たらない直しは警告 |
| 画面の控え | `review_sheet.py export` | 書き出しの字幕から、画面が読む JSON を作る |
| 機械の要確認 | `backend/subtitle_engine/review_flags.py` | 字幕と、音声認識・文字起こしの2回目・3回目・1回目が食い違う字幕に印と候補（数は値で比べる） |
| レビュー画面 | `caption_review.html`（このフォルダ） | 印を付ける・印の所だけ再生・正しい字を書く（Artifact と info@ のウェブアプリで同じ画面） |
| スマホ用の小分け | `backend/subtitle_engine/review_pack.py` | 確認用 360p を小分けにして Drive に置く（ウェブアプリが読む） |
| ウェブアプリ | `webapp/`（このフォルダ） | Apps Script の本体（Code.js）と送り方（build.sh・`gas_deploy`、予備に clasp） |
| 画面の配置の点検 | `layout_check.js`（このフォルダ） | 画面が1画面に収まり、字幕の長さや送りでボタンが動かないことを確かめる |
| 印を台帳へ | `review_sheet.py import` | 画面の印を、違う字だけの短い直しにして台帳に足す |
| 作り直しの確かめ | `review_sheet.py compare` | 承認した書き出しと作り直しの字幕の違いを出す |
| 編集の固定 | `backend/subtitle_engine/edit_lock.py` | 承認した書き出しの区間と字幕を素材に結び付けて残し、AI を呼ばずにそのまま作り直す |
| 選ぶ画面 | `pick.html`（このフォルダ）・`backend/subtitle_engine/choice_pack.py` | 美麗さんがスマホでサムネ・曲・直したい場面を選ぶ（ウェブアプリの `?ui=pick`）。問いと絵・音を小分けのフォルダに置く |
| 生の声の記録 | `backend/soul/voice_ledger.py` | 画面の操作とひとことを、人ごと・お客様ごとに消さずに足す。人ごとのまとめを出す |

`review_sheet.py` は `backend/subtitle_engine/` にある。どれも `python -m backend.subtitle_engine.<名前>` で動く。

## 手順

### 1. 台帳つきで書き出す

```
PYTHONPATH=./backend python -m backend.agents.pipeline_coordinator <素材>.mp4 \
    --transcriber gemini --review backend/config/reviews/<素材>.json
```

- 台帳が壊れていれば API を呼ぶ前に止まる
- 校閲の工程の記録に「人の直し N件（当たらない M件）」が出る。当たらない直しは警告にも出る
- 実行記録（`output/runs/<実行>/run.json`）の proofread の `review` に、当たった（applied）・既に直っていた
  （already）・字の近い所に当てた（near・置き換える前の字は `was`）・当たらなかった（missing）直しの id が残る
- 当て方は3段: `from` をそのまま探す → 用語を当てる → 残りは `to` が既にあるか、言った所から5秒の中で
  `from` か `to` に似ている所（同じ字が長い方の 65% 以上・4字以上の直しだけ）を探す。キャッシュ無しで起こし直すと
  AI が同じ所を別の字に聞き違える（2026-10-18 の再現テストで 39件中28件が当たらなかった）ので、似ている所に当てて
  「字の近い所に当てた」として警告に出す。当てた所が合っているかは人が見る
- 書き出しの後、`backend/branding/proper_nouns.json` と `backend/usage_tracker/usage_data.json` を
  `git checkout` で戻す（実行が書き換える）

### 2. 確認用の動画と画面の控えを置く

- 360p の全編版を作り、共有フォルダ（`/mnt/project-files/outputs/<フォルダ>/`）に置く
- 同じフォルダに画面の控えを書く:

```
PYTHONPATH=./backend python -m backend.subtitle_engine.review_sheet export <プレビュー>.subtitles.json \
    --run r53 --label 53回目 --video <360p のファイル名> \
    --asr <素材のフォルダ>/_align_rz_<鍵>.json --material <素材のフォルダ>/<素材>.mp4 \
    --out /mnt/project-files/outputs/<フォルダ>/review_captions.json
```

- `--material` を付けると、素材の隣の文字起こしのキャッシュ（1回目・2回目・3回目）も並べ、要確認に候補を付ける。
  スキル interview-edit の `edit_job` の確認用ファイルの手順は、これを自分で付ける

- 置いたファイルは streamhash で照合する（共有フォルダはヘッダが書き換わる）

### 3. レビュー画面を公開・更新する

- `caption_review.html` の `DIR`・`VIDEO`・`SHEET` を置き場に合わせる
- 画面は1画面に収める（43分を通して見るので、ページがスクロールしたりボタンが動いたりすると続かない）。
  伸び縮みするのは動画だけで、ボタンの帯と字幕の窓は高さを決めてある。画面を直したら、公開の前に
  `node .claude/skills/caption-review/layout_check.js <画面の控え>` を流す。14通りの大きさで、スクロール・はみ出し・
  「違和感あり」や字幕の窓の動き・字の欠け・ボタンの帯の入りきらなさが1つでもあれば終了コード 1（Playwright と ffmpeg を使う）
- Artifact で公開する。capabilities は `{files: {project: "<プロジェクトの chan_ id>"}, db: {}, user: {}}`
- 印は db の `runs/<run>/marks/c<字幕番号>` に1字幕1件で入る（`cap`・`t`・`src`・`text`・`fix`・`note`・`state`）
- 公開したら ArtifactData で `runs/<run>/marks` を1回読んで、読めることを確かめる
- 既定の画面の使い方は、上の「読んで直す画面」のとおり（一覧の行をタップして打ち直す）
- 前の画面（URL に `&ui=old` を付けて開く。カットを決めるときに使う）の使い方: 見ながら M（違和感あり）で印 →「印の所だけ再生」で聞き直し →「正しくは」に字を書く。
  「機械の要確認」タブは「要確認の所だけ再生」で続けて聞ける（2つ以上の聞き取りが食い違う所が先）。
  候補を押すとその字が「正しくは」に入り、「このまま」は問題なしの印になる。再生中の M はいま再生している
  字幕に付き、食い違いの説明がメモに入る

### 3b. スマホで2人で見る（info@ のウェブアプリ・2026-11-13〜）

同じ `caption_review.html` を info@ の Apps Script ウェブアプリとして出すと、北原さん・美麗さんが
それぞれのスマホで開き、離れていても同じ印を見て直せる。0 円（Drive・Apps Script・シートは定額内）。

1. 確認用 360p を小分けにして Drive に置く（クラウドのスレッドで。`AVS_ASSETS_GOOGLE_TOKEN_JSON` を使う）
   ```
   PYTHONPATH=./backend python -m backend.subtitle_engine.review_pack sheet <控え>.json --offset <秒> \
       --fixes <直し>.json --run v67 --label v67 --video <確認用>.mp4 --duration <秒> --out v67_review.json
   PYTHONPATH=./backend python -m backend.subtitle_engine.review_pack make <確認用360p>.mp4 v67_review.json OUT
   PYTHONPATH=./backend python -m backend.subtitle_engine.review_pack upload OUT --parent <40_完成/<回> の id>
   ```
   `40_完成/<回>/_確認用_<版>_小分け` に `seg_*.ts`（約6秒・240KB ずつ）と `review_pack.json` が入る。
   前の版の控えを使い回すときは、版の間のずれを音で測って `--offset` に入れる（久木田回 v62→v67 は +33.674 秒）
2. 画面を送る（画面を直したとき）。**main に入れるだけ。** gws-apps の自動実行が毎朝 5:43 に見て、変わっていれば送る。
   急ぐときは gws-apps の Actions「deploy」を「見るだけ」を外して動かす。
   2027-01-31 までは、クラウドから直接送ることもできる（2/1 からは Claude の作業では止まる）
   ```
   python -m backend.gas_deploy push caption-review     # build.sh を流してから Code・Index・Pick を送る（台帳 backend/config/gas_projects.json）
   python -m backend.gas_deploy deploy caption-review   # 同じ URL のまま新しい版にする
   ```
   どちらも使えないときは、人が次のどちらかで送る（予備）。
   - PC の clasp（予備）: `bash .claude/skills/caption-review/webapp/build.sh` → `webapp/` で `clasp push` → `clasp update-deployment <deploymentId>`
   - ブラウザだけ（info@ でスクリプトのエディタを開く）: Code・Index・Pick の中身を GitHub の main の
     `webapp/Code.js`・`caption_review.html`・`pick.html` に置き換えて保存し、「デプロイを管理」で新バージョンにする（2026-12-16 に北原さんが会社の PC で実施）

   どの道でも、人がするのは最初の「許可」だけ（drive・spreadsheets）
3. 開く: `<ウェブアプリの URL>?pack=<フォルダの id>`。`?pack` なしで開くと置いてある回の一覧が出る
4. 見ている人（克洋／美麗）を右上で選ぶ。名前は端末ごとに覚える（localStorage の `avs.who`。選ぶ画面と同じ）。
   まだ覚えていない端末では最初に「どなたが見ていますか」が出て、選ぶまで直しは保存されない（既定の名前は無い。
   2026-12-16 の点検で、既定が「北原」のため美麗さんの直しが北原さんの物として残る恐れが見つかったため）。
   「一緒に（進める）」と「一緒に（ついていく）」を選ぶと、
   進める人の再生位置・止める・印の所だけ再生に、もう片方の画面が1〜2秒で合う。Meet は声だけでよい
5. 印は同じフォルダのシート「朱入れの印」に1行1印で入る（どちらが付けても相手の画面に2秒で出る）。
   Claude はこのシートを読んで手順 4 に進む（json の列が Artifact の印と同じ形）

- 動画は hls.js（cdnjs）で流す。iPhone は iOS 17.1 以降が要る
- 手元の確かめ: google.script.run を手元の RPC に替えて2画面で動かす試験で、印の行き来・一緒に見るのずれ 0.1 秒以内を確認
  （2026-11-13）。本番の端末での確かめは送った後に北原さんのスマホで

### 4. 印を読んで台帳に入れる

- ArtifactData の list で `runs/<run>/marks` を読み、各文書の中身を JSON の配列にして保存する
- 取り込む:

```
PYTHONPATH=./backend python -m backend.subtitle_engine.review_sheet import marks.json \
    --ledger backend/config/reviews/<素材>.json --by 北原 --day YYYY-MM-DD --label 53回目
```

- 「直しにならない印」（メモだけ・問題なし）は表示される。自分で聞いて決めるか、人に聞く
- 同じ語の誤りが何度も出る固有名詞は、直しではなく `glossary` に書く（`wrong` で置き換え・改行で割らない）
- 固有名詞は一次情報で表記を確かめる（社名の正式表記など）。人の指定と違うときは決めてもらう

### 5. 書き出し直して確かめる

- 1 に戻る。記録の「当たらない」が 0 で、誤りの字が字幕に残っていないことを確かめる
- 確認用ファイルと画面の控えを差し替え、画面の `run`（`r54` など）を進める

### 6. 完成版の再現（キャッシュ無し）

- **書き出しを承認したら、AI の出力を保存する。** 素材のフォルダの `_gemini_*`・`_proofread_*`・`_align_rz_*` を
  共有フォルダの `cache/<run>/` に写し、sha256 で照合する。クラウドのコンテナは消えるので、保存しないと
  次の書き出しが一部キャッシュ無しになり、字幕が揺れる。保存した控えを素材の隣に戻せば、同じ字幕を
  API を呼ばずに作り直せる（raw4 は `outputs/raw4_test_20261005/cache/r53/`）
- 聞き取りは5種類（1回目・いまの区切り方の2回目 `b2`・前の区切り方の2回目 `b`・3回目の区間・手元の音声認識）。
  どれもキャッシュ無しなら作られ、区切りは今のコードで同じに決まる（raw4 で 103 か所とも一致）。
  前の区切り方の2回目は、いまの2回目より先に起こし、いまの2回目は区切りが同じチャンクをそこから写す
- キャッシュは素材と同じフォルダに置かれる（`_gemini_*`・`_proofread_*`・`_align_rz_*`）。
  名前の8文字は素材の中身の鍵（どれも同じ8文字）なので、素材を別の場所・別のコンテナに置いても、隣に戻せば使える。
  2026-10-18 まで `_proofread_*`・`_align_rz_*`・`_shots_*` は場所の鍵で、置き場所を変えると使えなかった
  前の名前の控えは、元の素材の隣にあれば新しい名前に写して使う。`cache/r53/`〜`r60/` は前の名前なので、
  別の場所に戻すときは `_proofread_<素材の8文字>.json`・`_align_rz_<素材の8文字>.json` に名前を変える
  映像の切り替わり（`_shots_*`・ffmpeg）は AI ではなく毎回同じに作れるので、保存しなくてよい（43分で約2分）。
  素材を空のフォルダに置くと、キャッシュ無しで走る（ハードリンク `ln` なら容量を使わない）。
  raw から作り直すなら、raw 4本を同じ順で結合してから置く
- **API を全部呼び直す。** 無料枠の段でも1日の回数を食うので、実行前に枠と予算（`.claude/budget.json`）を確かめる
- 比べる:

```
PYTHONPATH=./backend python -m backend.subtitle_engine.review_sheet compare <承認>.subtitles.json <作り直し>.subtitles.json
```

- AI は温度0・seed 固定でも同じ字を返すとは限らない。違いは2種類に分かれる:
  - 台帳の直しが当たらなかった所（記録の「当たらない」）→ 台帳の `from` を見直す。同じ語の聞き違いなら
    `glossary` の `wrong` に足す（どの書き出しでも当たる）
  - AI が前と違う字を書いた所 → 人が見て、正しければそのまま、違えば台帳に足す
- 違いが 0 になれば「raw + 台帳 + コード」で再現できたことになる

### 7. 承認した編集を固定する

- 人が承認したら、その書き出しの字幕（`*.subtitles.json`）を素材に結び付けて固定する:

```
PYTHONPATH=./backend:. python -m backend.subtitle_engine.edit_lock make <承認>.subtitles.json \
    --material <素材>.mp4 --run r61 --label 61回目 --out <置き場>/edit_lock.json
```

- 固定から作り直す（AI を呼ばない・課金なし。素材の中身が違えば止まる）:

```
PYTHONPATH=./backend:. python -m backend.subtitle_engine.edit_lock render <置き場>/edit_lock.json \
    --material <素材>.mp4 --out <出力>.mp4
```

- 出力の横の字幕は固定と同じなので、`review_sheet compare` で違い 0 になる
- 固定は字幕データの資産でもある（番組化の基礎データ）。校正台帳は人の判断の記録として残す。
  台帳と全体の辞書は次の素材の書き出しを良くし、固定はこの素材の完成版を守る

## 原則

- 人の直しは AI に渡さない。AI と表記統一の後、整形の前に当てる
- 直しは「素材の秒 + 違う字だけ」。行の割り付けが変わっても当たる短さにする
- 当たらない直しは黙って捨てない（警告と記録に残す）
- 用語（固有名詞の辞書の確認済みの語と台帳の用語）は改行・字幕の切れ目で割らない
