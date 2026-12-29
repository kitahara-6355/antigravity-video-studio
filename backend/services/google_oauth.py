"""Google API のユーザー認証（OAuth）を一箇所に集約する。

## なぜサービスアカウントではないのか

素材の置き場は AI Pro 契約の**個人 Drive**（5TB）。サービスアカウントは
それ自身の容量枠を持たず、個人 Drive の枠も使えない。共有ドライブに逃がす
手もあるが、共有ドライブは Google Workspace の機能で AI Pro には無い。
したがって「ユーザー本人として動く」OAuth 以外の経路が無い。

旧 `workspace_sync.py` は `from_service_account_file` だけを見ており、
認証に失敗すると黙ってスタブへ落ちていた。その設計はここで打ち切る。

## 認証情報は2種類ある

| ファイル | 中身 | 作る人 |
|---|---|---|
| クライアント秘密 | GCP で発行する OAuth クライアント ID | ユーザー（GCP コンソール） |
| トークン | 同意後に得る access/refresh token | `scripts/google_oauth_login.py` |

どちらも秘密。`.gitignore` で塞いであるが、リポジトリ外に置くのが望ましい。
`ANTIGRAVITY_GOOGLE_CLIENT_SECRET` / `ANTIGRAVITY_GOOGLE_TOKEN` で差し替わる。

## クラウドのセッションではトークンの「中身」を環境変数で受ける（M2）

クラウドのセッションにはファイルを置けない。`ANTIGRAVITY_GOOGLE_TOKEN_JSON` に
トークンの JSON そのものが入っていれば、ファイルより優先してそれを使う。
この経路ではリフレッシュ後のトークンを**書き戻さない**（書き戻す先が無い。
リフレッシュトークン自体は変わらないので、次回も同じ値で更新できる）。

## 過程の資産を書くトークンは別に持つ（2026-10-18 北原さん決定）

raw を読むトークン（`drive.readonly`）とは混ぜない。書き込みは `drive.file`
（アプリが作ったファイルだけ見える・触れる）だけのトークンで行う。
クラウドでは `AVS_ASSETS_GOOGLE_TOKEN_JSON`、ローカルでは
`backend/data/google/token_assets_file.json` から読む（`backend/asset_store.py`）。
`read_token_info` / `load_credentials` に環境変数名とファイルを渡すと、その口だけを見る。

## 失敗したら例外を上げる

このモジュールは**フォールバックしない**。認証できないまま処理を続けると、
他人の動画を預かる運用で「成功したように見えて何もしていない」状態になる。
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

try:
    from backend.path_resolver import project_root
except ImportError:  # backend/ を直接 sys.path に載せている経路向け
    from path_resolver import project_root

logger = logging.getLogger(__name__)

__all__ = [
    "ASSETS_TOKEN_JSON_ENV",
    "DRIVE_FILE_SCOPES",
    "DRIVE_READONLY_SCOPES",
    "DRIVE_SCOPES",
    "ORGANIZER_TOKEN_JSON_ENV",
    "SCRIPT_SCOPES",
    "SCRIPT_TOKEN_JSON_ENV",
    "TOKEN_JSON_ENV",
    "YOUTUBE_CHANNEL_TOKEN_ENVS",
    "YOUTUBE_CLIENT_ID_ENV",
    "YOUTUBE_CLIENT_SECRET_ENV",
    "YOUTUBE_COMMENTS_SCOPES",
    "YOUTUBE_COMMENTS_TOKEN_JSON_ENV",
    "YOUTUBE_SCOPES",
    "YOUTUBE_TOKEN_JSON_ENV",
    "SHEETS_SCOPES",
    "agent_must_use_official",
    "refuse_direct_for_agents",
    "CredentialsNotFoundError",
    "GoogleAuthError",
    "assets_token_path",
    "script_token_path",
    "youtube_token_path",
    "youtube_comments_token_path",
    "client_secret_path",
    "load_credentials",
    "read_token_info",
    "token_path",
    "token_scopes",
]


class GoogleAuthError(RuntimeError):
    """Google 認証まわりの失敗。呼び出し側はこれだけ捕まえればよい。"""


class CredentialsNotFoundError(GoogleAuthError):
    """認証情報がまだ用意されていない（初回セットアップ未実施）。"""


# ---- スコープ ----
#
# `drive.file` はアプリ自身が作成したファイルにしかアクセスできない。
# 手で Drive に置いた撮影 RAW を読む用途があるので使えない。
# 読み取りと書き込みの両方が要るため `drive` を使う。
DRIVE_SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/drive",)

# raw 素材を読むだけの口（M2・憲法 §11「raw は聖域」）。クラウドのセッションに
# 渡すトークンはこれだけで作る。書けないトークンなら、誤って raw を消しようがない。
DRIVE_READONLY_SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/drive.readonly",)

# 過程の資産（AI の出力・字幕・実行記録）を書く口。アプリが作ったファイルしか
# 見えないので、raw にも他人のファイルにも届かない。raw を読む口とはトークンを分ける。
DRIVE_FILE_SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/drive.file",)

# 進捗の書き戻しがあるので readonly では足りない。
SHEETS_SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/spreadsheets",)

# AI の作業で Workspace の直接の API が閉じる時刻（2027-02-01 0:00 JST。Google の公式発表 2026-11-24）。
AGENT_RULE_FROM = 1801407600.0
# YouTube は Google Workspace のサービスの一覧に無いので、この決まりの外。
_OUTSIDE_WORKSPACE = ("https://www.googleapis.com/auth/youtube", "https://www.googleapis.com/auth/yt-analytics")

# トークンの中身（JSON）を直接受ける環境変数。クラウドのセッション用。
TOKEN_JSON_ENV = "ANTIGRAVITY_GOOGLE_TOKEN_JSON"

# 過程の資産を書くトークン（drive.file）の中身を受ける環境変数。クラウドのセッション用。
ASSETS_TOKEN_JSON_ENV = "AVS_ASSETS_GOOGLE_TOKEN_JSON"
ASSETS_TOKEN_NAME = "token_assets_file.json"

# 「動画制作」を整理する（移す・名前を変える）トークン（drive 全体・2026-10-22 北原さん決定）。
# 人が置いたファイルも動かせるので、使うのは backend/drive_organize.py だけ。
# 中身を変える・消す口はそちらに作らない（raw を守る歯止めは道具の側にある）。
ORGANIZER_TOKEN_JSON_ENV = "AVS_DRIVE_ORGANIZER_TOKEN_JSON"
ORGANIZER_TOKEN_NAME = "token_drive_organizer.json"

# Apps Script をクラウドから送り込む（コードの書き換え・版・公開）トークン
# （2026-11-13 北原さん決定 dev-records 0012「クラウド優先」）。PC の clasp の代わり。
# cloud-platform を求めないので、clasp が切れる原因の「Google Cloud セッション管理」の
# 再認証には当たらない見込み（仮説・実測で確かめる）。使うのは backend/gas_deploy.py だけ。
SCRIPT_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/script.projects",
    "https://www.googleapis.com/auth/script.deployments",
)
SCRIPT_TOKEN_JSON_ENV = "AVS_SCRIPT_TOKEN_JSON"
SCRIPT_TOKEN_NAME = "token_apps_script.json"

# 美麗チャンネルへの予約投稿（2026-11-28 北原さん決定・第2回から自動化）。
# info@ をブランドアカウントの管理者にして info@ で1回許可する。使うのは backend/youtube_publish.py だけ。
# `youtube` 1つでアップ・再生リスト・サムネまでできる。コメント読みはできない
# （2026-12-10 実測: commentThreads.list が 403 insufficient authentication scopes）。
# 2026-12-07: スマホだけで鍵を作る（機器向けの許可）ため youtube.upload を外した。
# 機器向けの許可で使える YouTube の範囲は youtube と youtube.readonly だけ（Google 2026-11-19 更新）。
YOUTUBE_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/youtube",
)
YOUTUBE_TOKEN_JSON_ENV = "AVS_YOUTUBE_TOKEN_JSON"
# 鍵は選んだチャンネル1つにだけ効く。チャンネルごとに環境の秘密の設定を分ける（2026-12-07）。
YOUTUBE_CHANNEL_TOKEN_ENVS: dict[str, str] = {
    "birei": YOUTUBE_TOKEN_JSON_ENV,              # 美麗チャンネル（書家 北原美麗）
    "nyasan": "AVS_YOUTUBE_TOKEN_NYASAN_JSON",    # DX事務所のにゃーさん
}
YOUTUBE_CLIENT_ID_ENV = "AVS_YOUTUBE_CLIENT_ID"          # 種類「テレビと入力が限られたデバイス」
YOUTUBE_CLIENT_SECRET_ENV = "AVS_YOUTUBE_CLIENT_SECRET"
YOUTUBE_TOKEN_NAME = "token_youtube_publish.json"

# コメントを読む口（2026-12-17・朝の報告に出す）。使うのは backend/youtube_comments.py だけで、
# 読むだけ（返信・削除・非表示はしない）。commentThreads.list は youtube.force-ssl が要る。
# force-ssl は機器向けの許可では取れないので、PC のブラウザで1回許可する
# （python scripts/google_oauth_login.py --youtube-comments）。投稿の鍵とは混ぜない。
YOUTUBE_COMMENTS_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/youtube.force-ssl",
)
YOUTUBE_COMMENTS_TOKEN_JSON_ENV = "AVS_YOUTUBE_COMMENTS_TOKEN_JSON"
YOUTUBE_COMMENTS_TOKEN_NAME = "token_youtube_comments.json"


def _from_env(*names: str) -> Path | None:
    """環境変数を順に見て、最初の非空値を返す。空文字は未設定扱い。"""
    for name in names:
        value = os.environ.get(name)
        if value:
            return Path(value)
    return None


def _default_dir() -> Path:
    """既定の保存先（`<project_root>/backend/data/google`）。"""
    return project_root() / "backend" / "data" / "google"


def client_secret_path() -> Path:
    """GCP で発行した OAuth クライアント秘密の場所。"""
    return _from_env("ANTIGRAVITY_GOOGLE_CLIENT_SECRET") or (
        _default_dir() / "client_secret.json"
    )


def token_path() -> Path:
    """同意後に得たトークンの保存先。"""
    return _from_env("ANTIGRAVITY_GOOGLE_TOKEN") or (_default_dir() / "token.json")


def organizer_token_path() -> Path:
    """「動画制作」を整理するトークン（drive 全体）のローカルの保存先。"""
    return token_path().parent / ORGANIZER_TOKEN_NAME


def script_token_path() -> Path:
    """Apps Script を送り込むトークンのローカルの保存先。"""
    return token_path().parent / SCRIPT_TOKEN_NAME


def youtube_token_path() -> Path:
    """美麗チャンネルへ予約投稿するトークンのローカルの保存先。"""
    return token_path().parent / YOUTUBE_TOKEN_NAME


def youtube_comments_token_path() -> Path:
    """美麗チャンネルのコメントを読むトークンのローカルの保存先。"""
    return token_path().parent / YOUTUBE_COMMENTS_TOKEN_NAME


def assets_token_path() -> Path:
    """過程の資産を書くトークン（drive.file）のローカルの保存先。

    読み取り専用のトークン（`token_raw_readonly.json`）と同じく、通常のトークンの隣に置く。
    """
    return token_path().parent / ASSETS_TOKEN_NAME


# 実物の import をこの2関数に閉じ込める。テストはここを差し替えるだけで済み、
# googleapiclient が無い環境でもテストが動く。
def _credentials_from_info(info: dict[str, Any], scopes: Sequence[str]) -> Any:
    from google.oauth2.credentials import Credentials

    return Credentials.from_authorized_user_info(info, list(scopes))


def _transport_request() -> Any:
    from google.auth.transport.requests import Request

    return Request()


def _refresh_error_types() -> tuple[type[BaseException], ...]:
    """`credentials.refresh()` が投げうる例外の型。

    以前ここは全例外を受ける広い catch だった。フィットネス関数 FF-26 が
    「技術的負債レジストリに未登録の広い catch」として検出する。
    実際に投げられるのは google.auth の例外階層と、その下で起きる OSError なので、
    そこまで絞れば十分で、全例外を受ける必要はない。

    ライブラリ未導入時は import 自体が先に失敗するため、ここは呼ばれない。
    """
    from google.auth import exceptions as google_auth_exceptions

    return (google_auth_exceptions.GoogleAuthError, OSError)


def _save_token(path: Path, credentials: Any) -> None:
    """更新後のトークンを書き戻す。

    パーミッションを 0600 に絞る。POSIX でのみ意味があるが、CI(Linux) が
    基準環境なので Windows 前提にはしない。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.loads(credentials.to_json())
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if os.name == "posix":
        os.chmod(path, 0o600)


def read_token_info(
    json_env: str = TOKEN_JSON_ENV, token_file: Path | None = None,
) -> tuple[dict[str, Any], str, Path | None]:
    """保存済みトークンの中身を読む。リフレッシュはしない。

    環境変数 `json_env`（既定 `ANTIGRAVITY_GOOGLE_TOKEN_JSON`）があればそれを、
    無ければトークンファイル `token_file`（既定 `token_path()`）を読む。
    別の口（過程の資産など）は両方を渡す。渡した口以外は見ない。

    Returns:
        (中身, 出どころの説明, 書き戻し先)。環境変数から読んだときの書き戻し先は None。
        出どころの説明にトークンの中身は含めない（ログに出してよい）。

    Raises:
        CredentialsNotFoundError: トークン未作成。初回セットアップが必要。
        GoogleAuthError: 読み取り不能、または JSON として壊れている。
    """
    raw = os.environ.get(json_env)
    if raw:
        source = f"環境変数 {json_env}"
        try:
            info = json.loads(raw)
        except json.JSONDecodeError as e:
            # e の文字列には中身の断片が入りうるので、位置だけを出す
            raise GoogleAuthError(
                f"{source} が JSON として読めません（{e.lineno} 行 {e.colno} 文字目）。"
                "トークンファイルの中身を1行のまま貼ってください"
            ) from None
        if not isinstance(info, dict):
            raise GoogleAuthError(f"{source} の中身が JSON オブジェクトではありません")
        return info, source, None

    path = token_file or token_path()
    if not path.exists():
        if json_env != TOKEN_JSON_ENV or token_file is not None:
            raise CredentialsNotFoundError(
                f"Google の認証トークンがありません: {path}\n"
                f"クラウドのセッションでは {json_env} に中身を入れます。"
            )
        raise CredentialsNotFoundError(
            f"Google の認証トークンがありません: {path}\n"
            "初回セットアップを実行してください: python scripts/google_oauth_login.py\n"
            "保存先を変えるには ANTIGRAVITY_GOOGLE_TOKEN を設定します。"
            f"クラウドのセッションでは {TOKEN_JSON_ENV} に中身を入れます。"
        )
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise GoogleAuthError(f"認証トークンを読めません ({path}): {e}") from e
    return info, str(path), path


def token_scopes(info: dict[str, Any]) -> set[str]:
    """トークンの中身に記録されたスコープ。

    `Credentials.to_json()` はリストで書くが、空白区切りの文字列で来ることもある。
    """
    scopes = info.get("scopes") or info.get("scope") or []
    if isinstance(scopes, str):
        scopes = scopes.split()
    return {str(s) for s in scopes}


def agent_must_use_official(env: Mapping[str, str] | None = None, now: float | None = None) -> bool:
    """AI の作業で、Workspace（Drive・Sheets・Apps Script など）の直接の API が閉じた後か。

    2027-02-01 から、AI が動かす道具は公式の窓口（MCP か Workspace CLI）しか使えない
    （Workspace AI Tools Addendum）。AI の作業かどうかは Claude Code が入れる `CLAUDECODE` で見分ける。
    GitHub の自動実行や人の PC は決まった手順を回すだけなので、今までどおり直接の API でよい。
    """
    env = os.environ if env is None else env
    return bool(env.get("CLAUDECODE")) and (time.time() if now is None else now) >= AGENT_RULE_FROM


def refuse_direct_for_agents(scopes: Sequence[str]) -> None:
    """閉じた後に、AI の作業から直接の API を使おうとしたら、外に出る前に止める。YouTube は対象の外。"""
    if agent_must_use_official() and any(not s.startswith(_OUTSIDE_WORKSPACE) for s in scopes):
        raise GoogleAuthError(
            "2027-02-01 から、AI の作業では Google Workspace の直接の API を使えません。"
            "Drive は公式の CLI、Apps Script の送り込みは GitHub の自動実行を使います"
            "（docs/GWS_AGENT_RULE_20261229.md）。何もしていません")


def load_credentials(
    scopes: Sequence[str], *,
    json_env: str = TOKEN_JSON_ENV, token_file: Path | None = None,
) -> Any:
    """保存済みトークンを読み、必要ならリフレッシュして返す。

    `json_env` / `token_file` は `read_token_info` と同じ。既定は従来の口。

    Raises:
        CredentialsNotFoundError: トークン未作成。初回セットアップが必要。
        GoogleAuthError: 読み取り不能、リフレッシュ不能、または AI の作業では使えない口。
    """
    refuse_direct_for_agents(scopes)
    info, source, save_to = read_token_info(json_env, token_file)

    try:
        credentials = _credentials_from_info(info, scopes)
    except (ValueError, KeyError) as e:
        raise GoogleAuthError(f"認証トークンの形式が不正です ({source}): {e}") from e

    if getattr(credentials, "expired", False):
        if not getattr(credentials, "refresh_token", None):
            raise GoogleAuthError(
                f"認証トークンが期限切れで、リフレッシュトークンがありません ({source})。"
                "再度 python scripts/google_oauth_login.py を実行してください。"
            )
        try:
            credentials.refresh(_transport_request())
        except _refresh_error_types() as e:
            raise GoogleAuthError(f"認証トークンのリフレッシュに失敗しました: {e}") from e
        if save_to is not None:
            _save_token(save_to, credentials)
        logger.info("[Google OAuth] トークンをリフレッシュしました")

    return credentials
