# 番組の見本（第1回の公開版を測った数）

`python -m backend.program_package.compare measure` で第1回の公開版を測った結果を、番組ごとに 1 つの json で置く。
数だけを置き、映像・音・字幕は置かない（リポジトリは公開）。

- `format`: 大きさ
- `op` / `ed`: 曲のファイル名（`track`）、曲の何秒目から鳴っているか（`song_at`）、声との差（`minus_voice_db`）
- `tolerance`: 許す幅（無ければ compare.py の既定）

回ごとに `compare check 測った.json --ref <この json>` で照らし、外れがあれば確認用にしない。
