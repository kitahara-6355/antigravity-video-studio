"""AI 用の許可（公式の CLI が受け付ける鍵）を、スマホの画面だけで作る。

デスクトップ用の許可は、終わると `http://127.0.0.1/...` に戻る。クラウドの作業場では
受け取れないので、**スマホに出た「開けません」の画面の URL** を貼ってもらう。
その URL の中の番号は1回きり・数分で切れ、手元の合言葉（PKCE）が無ければ使えない。

    python -m backend.services.gws_login url                              # 開く URL を出す
    python -m backend.services.gws_login finish --drive-folder <ID>       # 貼ってもらった URL を標準入力へ

できた鍵は画面にもディスクにも出さず、info@ のマイドライブのメモに置く
（環境の秘密の設定 `AVS_GWS_AI_TOKEN_JSON` に貼ったら、メモはゴミ箱へ）。
手順書: docs/GWS_AI_LOGIN_20261224.md
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from backend.services.google_oauth import (
    DRIVE_FILE_SCOPES,
    DRIVE_READONLY_SCOPES,
    DRIVE_SCOPES,
    GoogleAuthError,
)
from backend.services.gws_drive import AI_TOKEN_JSON_ENV, TOKEN_URL, _post_form

CLIENT_ID_ENV = "AVS_GWS_AI_CLIENT_ID"
CLIENT_SECRET_ENV = "AVS_GWS_AI_CLIENT_SECRET"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
REDIRECT = "http://127.0.0.1:8085/"
SCOPES = (*DRIVE_READONLY_SCOPES, *DRIVE_FILE_SCOPES, *DRIVE_SCOPES)
PENDING = Path.home() / ".cache" / "avs" / "gws_login.json"
MEMO = f"一時_{AI_TOKEN_JSON_ENV}_貼ったらゴミ箱へ.txt"
VALID_SECONDS = 3600


def client(env: Mapping[str, str]) -> tuple[str, str]:
    values = env.get(CLIENT_ID_ENV, "").strip(), env.get(CLIENT_SECRET_ENV, "").strip()
    if not all(values):
        raise GoogleAuthError(f"環境の秘密の設定に {CLIENT_ID_ENV} と {CLIENT_SECRET_ENV} が要ります"
                              "（入れた後に始めた作業からしか読めません）")
    return values


def start(client_id: str, account: str, pending: Path = PENDING) -> str:
    """開いてもらう URL を作り、合言葉を手元に控える。"""
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(16)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    pending.parent.mkdir(parents=True, exist_ok=True)
    pending.touch(mode=0o600)
    pending.write_text(json.dumps({"verifier": verifier, "state": state, "at": time.time()}), encoding="utf-8")
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
        "login_hint": account, "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})


def code_from(pasted: str, state: str) -> str:
    """貼ってもらった URL から番号を取り出す。別の回の URL は受けない。"""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(pasted.strip()).query)
    if query.get("error"):
        raise GoogleAuthError(f"許可が止まりました: {query['error'][0]}")
    if not query.get("code"):
        raise GoogleAuthError("URL に番号（code=）がありません。最後の画面の URL を全部コピーしてください")
    if query.get("state") != [state]:
        raise GoogleAuthError("別の回の URL です。最後に出した URL からやり直してください")
    return query["code"][0]


def finish(pasted: str, client_id: str, secret: str, *, pending: Path = PENDING,
           post: Callable[[str, Mapping[str, str]], tuple[int, dict[str, Any]]] = _post_form) -> str:
    """番号を鍵に替え、`AVS_GWS_AI_TOKEN_JSON` に貼る1行を返す。合言葉は1回で捨てる。"""
    if not pending.exists():
        raise GoogleAuthError("待っている許可がありません。先に url を実行してください")
    kept = json.loads(pending.read_text(encoding="utf-8"))
    if time.time() - kept["at"] > VALID_SECONDS:
        pending.unlink()
        raise GoogleAuthError("時間が空きすぎました。url からやり直してください")
    code = code_from(pasted, kept["state"])
    pending.unlink()
    status, got = post(TOKEN_URL, {"client_id": client_id, "client_secret": secret, "code": code,
                                   "code_verifier": kept["verifier"], "redirect_uri": REDIRECT,
                                   "grant_type": "authorization_code"})
    if status != 200 or not got.get("refresh_token"):
        raise GoogleAuthError(f"鍵に替えられません: {got.get('error') or status}。url からやり直してください")
    lacking = set(SCOPES) - set(str(got.get("scope") or "").split())
    if lacking:
        raise GoogleAuthError("許可の画面でチェックが外れた項目があります: " + ", ".join(sorted(lacking)))
    return json.dumps({"type": "authorized_user", "client_id": client_id, "client_secret": secret,
                       "refresh_token": got["refresh_token"], "token_uri": TOKEN_URL,
                       "scopes": sorted(SCOPES)}, separators=(",", ":"))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="AI 用の許可をスマホで作る")
    sub = p.add_subparsers(dest="command", required=True)
    u = sub.add_parser("url", help="開いてもらう URL を出す")
    u.add_argument("--account", default="info@kitahara-birei.com")
    f = sub.add_parser("finish", help="標準入力の URL を鍵に替え、Drive のメモに置く")
    f.add_argument("--drive-folder", required=True, help="info@ のマイドライブのフォルダ ID（共有ドライブは不可）")
    args = p.parse_args(argv)
    try:
        client_id, secret = client(os.environ)
        if args.command == "url":
            print(start(client_id, args.account))
            return 0
        from backend.youtube_device_login import put_memo_on_drive

        link = put_memo_on_drive(finish(sys.stdin.read(), client_id, secret), args.drive_folder, MEMO)
        print(f"鍵のメモを置きました: {link}\n環境の秘密の設定 {AI_TOKEN_JSON_ENV} に貼ったら、メモはゴミ箱へ")
    except GoogleAuthError as e:
        print(f"🚫 {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
