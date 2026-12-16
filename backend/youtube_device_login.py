"""YouTube の鍵をスマホだけで作る（テレビなどの機器向けの許可・2026-12-07 北原さん）。

PC の `scripts/google_oauth_login.py --youtube` はブラウザを手元で開く必要がある。
こちらはクラウドの作業場で動かし、出てきた短いコードを北原さんがスマホの
google.com/device に入れるだけで済む。

- 機器向けの許可で使える YouTube の範囲は `youtube` と `youtube.readonly` だけ
  （Google の説明 2026-11-19 更新）。`youtube` でアップロードも再生リストもサムネも
  できるので、`youtube` 1つだけを頼む。コメント読みはできない（2026-12-10 実測で 403。
  コメントは別の鍵 AVS_YOUTUBE_COMMENTS_TOKEN_JSON・backend/youtube_comments.py）。
- クライアントは種類「テレビと入力が限られたデバイス」（avs-youtube-device）。
  ID と秘密は環境の秘密の設定（AVS_YOUTUBE_CLIENT_ID / AVS_YOUTUBE_CLIENT_SECRET）から読む。
- できた鍵は画面にもファイルにも出さない。`--drive-folder` を付けると、
  info@ のマイドライブのフォルダに1行のメモとして直接置く（北原さんが環境の秘密の
  設定へ貼り付けたら、ゴミ箱へ移す）。

    python -m backend.youtube_device_login --channel birei --drive-folder <フォルダID>
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from typing import Any

from backend.services.google_oauth import (
    DRIVE_SCOPES,
    ORGANIZER_TOKEN_JSON_ENV,
    YOUTUBE_CHANNEL_TOKEN_ENVS,
    YOUTUBE_CLIENT_ID_ENV,
    YOUTUBE_CLIENT_SECRET_ENV,
    YOUTUBE_SCOPES,
    GoogleAuthError,
    load_credentials,
    organizer_token_path,
)

DEVICE_CODE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"

Post = Callable[[str, Mapping[str, str]], tuple[int, dict[str, Any]]]


class DeviceLoginError(GoogleAuthError):
    """機器向けの許可が終わらなかった。"""


def client_from_env(env: Mapping[str, str] | None = None) -> tuple[str, str]:
    env = os.environ if env is None else env
    cid = env.get(YOUTUBE_CLIENT_ID_ENV, "").strip()
    secret = env.get(YOUTUBE_CLIENT_SECRET_ENV, "").strip()
    missing = [n for n, v in ((YOUTUBE_CLIENT_ID_ENV, cid), (YOUTUBE_CLIENT_SECRET_ENV, secret)) if not v]
    if missing:
        raise DeviceLoginError(
            f"環境の秘密の設定に {', '.join(missing)} がありません。入れた後に始めた作業からしか読めません")
    return cid, secret


def device_code_body(client_id: str) -> dict[str, str]:
    return {"client_id": client_id, "scope": " ".join(YOUTUBE_SCOPES)}


def token_body(client_id: str, secret: str, device_code: str) -> dict[str, str]:
    return {"client_id": client_id, "client_secret": secret,
            "device_code": device_code, "grant_type": GRANT_TYPE}


def poll_token(post: Post, client_id: str, secret: str, device: Mapping[str, Any], *,
               sleep: Callable[[float], None] = time.sleep,
               clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """北原さんがコードを入れるまで待つ。間隔は Google の指示どおり（slow_down で +5 秒）。"""
    interval = float(device.get("interval", 5))
    deadline = clock() + float(device.get("expires_in", 1800))
    body = token_body(client_id, secret, str(device["device_code"]))
    while clock() < deadline:
        sleep(interval)
        status, data = post(TOKEN_URL, body)
        if status == 200 and data.get("refresh_token"):
            return data
        err = data.get("error")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5
            continue
        if err == "access_denied":
            raise DeviceLoginError("許可の画面で「拒否」が押されました")
        if err == "expired_token":
            break
        if status == 200:
            raise DeviceLoginError("鍵は返ってきましたが、更新用の鍵（refresh_token）がありません")
        raise DeviceLoginError(f"許可が止まりました: {err or status}")
    raise DeviceLoginError("コードの期限が切れました。もう一度始めてください")


def authorized_user_json(token: Mapping[str, Any], client_id: str, secret: str) -> str:
    """load_credentials が読める形（authorized_user）の1行 JSON。"""
    scopes = str(token.get("scope") or " ".join(YOUTUBE_SCOPES)).split()
    return json.dumps({
        "type": "authorized_user",
        "client_id": client_id,
        "client_secret": secret,
        "refresh_token": token["refresh_token"],
        "token_uri": TOKEN_URL,
        "scopes": scopes,
    }, ensure_ascii=False, separators=(",", ":"))


def memo_name(channel: str) -> str:
    return f"一時_{YOUTUBE_CHANNEL_TOKEN_ENVS[channel]}_貼ったらゴミ箱へ.txt"


def _http_post(url: str, body: Mapping[str, str]) -> tuple[int, dict[str, Any]]:
    import requests
    r = requests.post(url, data=dict(body), timeout=30)
    try:
        data = r.json()
    except ValueError:
        data = {}
    return r.status_code, data


def put_memo_on_drive(text: str, folder_id: str, name: str) -> str:
    """鍵を Drive のメモに直接書く（作業場のディスクにも画面にも出さない）。"""
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseUpload
    creds = load_credentials(DRIVE_SCOPES, json_env=ORGANIZER_TOKEN_JSON_ENV,
                             token_file=organizer_token_path())
    drive = build("drive", "v3", credentials=creds, cache_discovery=False)
    media = MediaIoBaseUpload(io.BytesIO(text.encode("utf-8")), mimetype="text/plain")
    f = drive.files().create(body={"name": name, "parents": [folder_id]}, media_body=media,
                             fields="id,webViewLink", supportsAllDrives=True).execute()
    return str(f.get("webViewLink") or f["id"])


def main(argv: list[str] | None = None, *, post: Post = _http_post) -> int:
    p = argparse.ArgumentParser(description="YouTube の鍵をスマホのコード入力で作る")
    p.add_argument("--channel", choices=sorted(YOUTUBE_CHANNEL_TOKEN_ENVS), default="birei")
    p.add_argument("--drive-folder", required=True,
                   help="鍵のメモを置く info@ のマイドライブのフォルダ ID（共有ドライブは不可）")
    args = p.parse_args(argv)
    cid, secret = client_from_env()
    status, device = post(DEVICE_CODE_URL, device_code_body(cid))
    if status != 200 or "user_code" not in device:
        raise DeviceLoginError(f"コードを出せませんでした: {device.get('error') or status}")
    print(f"スマホで {device.get('verification_url', 'https://www.google.com/device')} を開き、"
          f"コード {device['user_code']} を入れてください（info@ でログインし、チャンネルを選ぶ）",
          flush=True)
    token = poll_token(post, cid, secret, device)
    link = put_memo_on_drive(authorized_user_json(token, cid, secret), args.drive_folder,
                             memo_name(args.channel))
    print(f"鍵のメモを置きました: {link}\n"
          f"中身を環境の秘密の設定 {YOUTUBE_CHANNEL_TOKEN_ENVS[args.channel]} に貼ったら、メモはゴミ箱へ")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GoogleAuthError as e:
        print(f"止めました: {e}", file=sys.stderr)
        sys.exit(2)
