"""Drive の読み書きを Google 公式の CLI（gwscli）越しに行う口。

2027-02-01 から、AI が Workspace のデータに触るときは公式の窓口（MCP か Workspace CLI）を
通す決まりになる。今の道具（raw_source・asset_store・drive_organize・review_pack）は
Drive API を直接呼んでいるので、**同じ呼び方のまま**中身だけを CLI に替える。

    AVS_DRIVE_VIA=cli          # 2027-02-01 より前に CLI を通すとき。無ければ、AI の作業だけ
                               # その日から自動で CLI に替わる（GitHub の自動実行は替わらない）
    AVS_GWS_AI_TOKEN_JSON      # AI 用の許可（`backend.services.gws_login` で作る）
    AVS_GWSCLI                 # gwscli の場所（PATH に無いときだけ）

    python -m backend.services.gws_drive status                       # 用意が足りているか（外に出ない）
    python -m backend.services.gws_drive selftest                     # 小さいファイルで全部の操作を試す
    python -m backend.services.gws_drive selftest --big-mb 500        # 大きいファイルの速さも測る

その場の用事（curl や Python で Drive API を直接呼ぶ代わり。いつでも CLI を通る）:

    python -m backend.services.gws_drive ls <フォルダid> [--since 2026-12-30T00:00:00Z] [--type video/]
    python -m backend.services.gws_drive get <id> <保存先>
    python -m backend.services.gws_drive put <ファイル> --to <フォルダid> [--name 名前] [--labels "A-T12 B-C02"]
    python -m backend.services.gws_drive labels <id>                  # 付いているラベルを見る
    python -m backend.services.gws_drive mark <id> "A-T12 B-C02"      # 夜の処理に渡すラベルの値を付ける

## 権限の分け方

許可は1回で3つ（読むだけ・アプリの物だけ・全体）もらい、使うときに**1つに絞った**短命の鍵を取る。
raw を読む道具は、これまでどおり書けない鍵しか持たない。返ってきた鍵の範囲が頼んだ物と
違えば、何もせずに止まる。

## 直接の API と違う所

- CLI は md5 を返さない。送った後に**読み戻して md5 を測り**、合えば Drive の印
  （`MD5_MARK`、md5 と大きさ）に控える。次からは印を md5 として返す。大きさが印と違えば使わない。
- 人が置いた物（raw など）の md5 と、動画の幅・長さは、Apps Script が毎日 2〜5時に書く
  「動画の指紋の控え.json」から足す（gws-apps の Fingerprint.js、`Fingerprints`）。大きさが違う物と、
  控えの後に変わった物には使わない。控えが無ければ md5 なしで動き、確かめは大きさだけになる
- 検索は、作った直後の物が載らないことがある。この実行の中で作った・変えた物は手元で足す
- ラベルは読めるが付けられない（付けるのは Apps Script の夜の処理。値を決めて渡すなら印 `avs_labels`）
- `drive.file` で見える物は許可のクライアントしだいなので、置き場のルートを自分では作り直さない
  （`refuse_new_root`）

CLI の返事の形は gwscli の `--schema` による。本物の Drive で確かめた（2026-12-24・12-29、版 1.0.24）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.services.google_oauth import (
    DRIVE_FILE_SCOPES,
    DRIVE_READONLY_SCOPES,
    DRIVE_SCOPES,
    CredentialsNotFoundError,
    GoogleAuthError,
    agent_must_use_official,
)

VIA_ENV = "AVS_DRIVE_VIA"
CLI_ENV = "AVS_GWSCLI"
AI_TOKEN_JSON_ENV = "AVS_GWS_AI_TOKEN_JSON"
TOKEN_URL = "https://oauth2.googleapis.com/token"
FOLDER_MIME = "application/vnd.google-apps.folder"
MD5_MARK = "avs_md5"
LABELS_MARK = "avs_labels"    # 夜の処理（gws-apps の NightLabel.js）が読んで、本物のラベルを付ける
LEDGER_FOLDER = "10gP0aulIbJQjwB_rJ2ABfPWnulFJfyiy"   # 経営管理/30_台帳と設定（Apps Script だけが書く）
FINGERPRINTS = "動画の指紋の控え.json"
TIMEOUT = 120                 # 名前や一覧の操作（秒）
TRANSFER_TIMEOUT = 3 * 3600   # 動画の送り・取り込み（秒）
ATTEMPTS = 4

Runner = Callable[[Sequence[str], Mapping[str, str], float], "subprocess.CompletedProcess[str]"]


class GwsCliError(OSError):
    """CLI が失敗した。OSError なので、呼び出し側の「Drive の失敗」にそのまま入る。"""


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """公式の CLI を通すか。知らない値は、黙って直接の API に落とさずに止める。

    2027-02-01 からの AI の作業は、指定が無くても CLI。`api` を選んでも直接の API には戻らず、鍵を読む所で止まる。
    """
    value = (os.environ if env is None else env).get(VIA_ENV, "").strip().lower()
    if value == "api":
        return False
    if value == "":
        return agent_must_use_official(env)
    if value == "cli":
        return True
    raise GoogleAuthError(f"{VIA_ENV} は api か cli です（今: {value}）")


def cli_path(env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    found = env.get(CLI_ENV) or shutil.which("gwscli")
    if not found:
        raise GwsCliError(f"gwscli がありません（npm install -g @googleworkspace/gwscli か {CLI_ENV}）")
    return found


# --- 鍵 ----------------------------------------------------------------------


def _post_form(url: str, body: Mapping[str, str]) -> tuple[int, dict[str, Any]]:
    data = urllib.parse.urlencode(dict(body)).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data), timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.load(e)
        except ValueError:
            return e.code, {}


class TokenSource:
    """AI 用の許可から、範囲を絞った短命の鍵を取る。切れる5分前に取り直す。"""

    def __init__(self, scopes: Sequence[str], *, env: Mapping[str, str] | None = None,
                 post: Callable[[str, Mapping[str, str]], tuple[int, dict[str, Any]]] = _post_form,
                 clock: Callable[[], float] = time.monotonic):
        self.scopes = tuple(scopes)
        self._env = os.environ if env is None else env
        self._post = post
        self._clock = clock
        self._token = ""
        self._until = 0.0

    def __call__(self) -> str:
        if self._token and self._clock() < self._until:
            return self._token
        raw = self._env.get(AI_TOKEN_JSON_ENV, "")
        if not raw:
            raise CredentialsNotFoundError(
                f"AI 用の許可がありません（環境変数 {AI_TOKEN_JSON_ENV}）。"
                "手順書 docs/GWS_AI_LOGIN_20261224.md")
        try:
            info = json.loads(raw)
            body = {"client_id": info["client_id"], "client_secret": info["client_secret"],
                    "refresh_token": info["refresh_token"], "grant_type": "refresh_token",
                    "scope": " ".join(self.scopes)}
        except (ValueError, KeyError, TypeError):
            raise GoogleAuthError(f"環境変数 {AI_TOKEN_JSON_ENV} の形が違います（1行の JSON のまま貼る）") from None
        status, got = self._post(TOKEN_URL, body)
        if status != 200 or not got.get("access_token"):
            raise GoogleAuthError(f"AI 用の許可で鍵を取れません: {got.get('error') or status}。"
                                  "許可が取り消されたか、範囲が足りません")
        granted = set(str(got.get("scope") or "").split())
        if granted != set(self.scopes):
            raise GoogleAuthError("取れた鍵の範囲が頼んだ物と違います（"
                                  + (", ".join(sorted(granted)) or "記録なし") + "）。何もしていません")
        self._token = str(got["access_token"])
        self._until = self._clock() + float(got.get("expires_in") or 3600) - 300
        return self._token


# --- 検索式（今の道具が書く形だけ） --------------------------------------------


_STR = r"'((?:[^'\\]|\\.)*)'"
_TERMS = (
    ("name", re.compile(rf"name (=|contains) {_STR}")),
    ("parent", re.compile(rf"{_STR} in parents")),
    ("mime", re.compile(rf"mimeType (=|!=|contains) {_STR}")),
    ("trashed", re.compile(r"trashed = (true|false)")),
    ("prop", re.compile(r"appProperties has \{ ?key='([^']*)' and value='([^']*)' ?\}")),
)


def _unquote(value: str) -> str:
    return re.sub(r"\\(.)", r"\1", value)


def _quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def parse_query(query: str) -> list[tuple[str, ...]]:
    """Drive API の検索式を読む。**知らない書き方は、条件を落とさずに止める。**"""
    terms: list[tuple[str, ...]] = []
    rest = query.strip()
    while True:
        for kind, pattern in _TERMS:
            m = pattern.match(rest)
            if m:
                groups = m.groups()
                if kind in ("name", "mime"):
                    groups = (groups[0], _unquote(groups[1]))
                elif kind == "parent":
                    groups = (_unquote(groups[0]),)
                terms.append((kind, *groups))
                rest = rest[m.end():].strip()
                break
        else:
            raise GwsCliError(f"公式の CLI に直せない検索です: {query}")
        if not rest:
            return terms
        if not rest.startswith("and "):
            raise GwsCliError(f"公式の CLI に直せない検索です: {query}")
        rest = rest[4:].strip()


def cli_query(terms: Sequence[tuple[str, ...]]) -> str:
    out = []
    for kind, *a in terms:
        if kind == "name":
            out.append(f"title {a[0]} '{_quote(a[1])}'")
        elif kind == "parent":
            out.append(f"parentId = '{_quote(a[0])}'")
        elif kind == "mime":
            out.append(f"mimeType {a[0]} '{_quote(a[1])}'")
        elif kind == "trashed":
            out.append(f"trashed = {a[0]}")
        else:
            out.append(f"appProperties has {{ key = '{a[0]}' and value = '{a[1]}' }}")
    return " and ".join(out)


def matches(terms: Sequence[tuple[str, ...]], f: Mapping[str, Any]) -> bool:
    """1つの物が検索式に当たるか。検索が古い・ゆるい答えを返しても、ここで外す。"""
    def compare(op: str, have: str, want: str) -> bool:
        return want in have if op == "contains" else (have == want) == (op == "=")

    for kind, *a in terms:
        if kind == "name":
            ok = compare(a[0], str(f.get("name") or ""), a[1])
        elif kind == "parent":
            ok = not f.get("parents") or a[0] == "root" or a[0] in f["parents"]
        elif kind == "mime":
            ok = compare(a[0], str(f.get("mimeType") or ""), a[1])
        elif kind == "trashed":
            ok = bool(f.get("trashed")) == (a[0] == "true")
        else:
            ok = f.get("appProperties", {}).get(a[0]) == a[1]
        if not ok:
            return False
    return True


# --- 返事の形を Drive API にそろえる --------------------------------------------


def to_rest(f: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"id": f.get("id"), "name": f.get("title"), "mimeType": f.get("mimeType"),
                           "trashed": bool(f.get("trashed"))}
    if f.get("parentId"):
        out["parents"] = [f["parentId"]]
    if f.get("fileSize") is not None:
        out["size"] = str(f["fileSize"])
    for src, dest in (("createdTime", "createdTime"), ("modifiedTime", "modifiedTime"), ("viewUrl", "webViewLink")):
        if f.get(src):
            out[dest] = f[src]
    props = {p.get("name"): p.get("value", "") for p in f.get("appProperties") or []}
    if props:
        out["appProperties"] = props
    md5, _, size = str(props.get(MD5_MARK) or "").partition(":")
    if md5 and size == out.get("size"):
        out["md5Checksum"] = md5
    return out


def labels_to_rest(f: Mapping[str, Any]) -> dict[str, Any]:
    labels = []
    for label in f.get("labels") or []:
        fields: dict[str, Any] = {}
        for x in label.get("fields") or []:
            v: dict[str, Any] = {"id": x.get("id")}
            if x.get("selectionValues"):
                v["selection"] = [s.get("id") for s in x["selectionValues"]]
            if x.get("dateValue"):
                v["dateString"] = [x["dateValue"]]
            if x.get("textValue"):
                v["text"] = [x["textValue"]]
            if x.get("integerValue") is not None:
                v["integer"] = [x["integerValue"]]
            if x.get("userEmails"):
                v["user"] = [{"emailAddress": u, "displayName": u} for u in x["userEmails"]]
            fields[str(x.get("id"))] = v
        labels.append({"id": label.get("id"), "fields": fields})
    return {"labels": labels}


class Fingerprints:
    """Apps Script が夜に書く「動画の指紋の控え」。{id: [md5, 大きさ, 更新日時, 幅, 高さ, 長さms]}。

    1回だけ読む。読めないときは控えなしで続ける（中身の照合が大きさだけになることを知らせる）。
    """

    def __init__(self, load: Callable[[], Mapping[str, Any]]):
        self._load = load
        self._at = 0.0
        self._files: Mapping[str, Any] | None = None

    def add(self, out: dict[str, Any]) -> dict[str, Any]:
        """Drive API の形の1件に、控えの md5 と動画の情報を足す。今の中身の控えと言えなければ足さない。"""
        if not out.get("size") or out.get("mimeType") == FOLDER_MIME:
            return out
        if self._files is None:
            self._read()
        row = (self._files or {}).get(str(out["id"]))
        if not row or str(row[1]) != out["size"]:
            return out
        if out.get("modifiedTime") != row[2] and _when(out.get("modifiedTime")) >= self._at:
            return out
        out.setdefault("md5Checksum", row[0])
        if len(row) == 6:
            out["videoMediaMetadata"] = {"width": row[3], "height": row[4], "durationMillis": str(row[5])}
        return out

    def _read(self) -> None:
        self._files = {}
        try:
            got = self._load()
            self._at, self._files = _when(got["at"]), dict(got["files"])
        except (GwsCliError, GoogleAuthError, ValueError, KeyError, TypeError) as e:
            print(f"（動画の指紋の控えを読めないので、中身の照合は大きさだけです: {e}）", file=sys.stderr)


def _when(text: Any) -> float:
    """Drive の日時を秒にする。読めなければ「今より後」とみなし、控えを使わせない。"""
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("inf")


def read_fingerprints(cli: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """「動画の指紋の控え」を読む。置き場（30_台帳と設定）にある同じ名前の1つだけを使う。"""
    got = cli("search_files", {"query": f"title = '{FINGERPRINTS}' and parentId = '{LEDGER_FOLDER}'",
                               "excludeContentSnippets": True})
    hits = [f for f in got.get("files") or []
            if f.get("title") == FINGERPRINTS and f.get("parentId") == LEDGER_FOLDER and not f.get("trashed")]
    if len(hits) != 1:
        raise GwsCliError(f"「{FINGERPRINTS}」が {len(hits)} つあります")
    with tempfile.TemporaryDirectory(prefix="gws_fp_") as tmp:
        dest = Path(tmp) / "fp.json"
        cli("download_file_content", {"fileId": hits[0]["id"], "destinationPath": dest}, parse=False)
        return json.loads(dest.read_text(encoding="utf-8"))


# --- CLI ---------------------------------------------------------------------


def _run(cmd: Sequence[str], env: Mapping[str, str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(cmd), env=dict(env), timeout=timeout, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", check=False)


def _message(p: subprocess.CompletedProcess[str]) -> str:
    """失敗の理由だけを取り出す。操作の失敗は JSON、送り・取り込みの失敗は「Error:」の行＋使い方の全文で来る。"""
    text = "\n".join(x for x in (p.stderr, p.stdout) if x)
    m = re.search(r"^Error: (.*)$", text, re.MULTILINE)
    line = m.group(1).rstrip("{ ") if m else ""
    detail = re.search(r'"(?:text|message)": ("(?:[^"\\]|\\.)*")', text)
    if detail:
        line = f"{line} {json.loads(detail.group(1))}".strip()
    return line or text.strip()[-300:] or f"終了コード {p.returncode}"


_BUSY = re.compile(r"rate limit|quota|too many requests|resource.?exhausted|\b429\b", re.IGNORECASE)
_FLAKY = re.compile(r"unavailable|internal error|deadline|connection reset|timed? ?out|\b50[0234]\b", re.IGNORECASE)


class Cli:
    """`gwscli drive <操作>` を1回呼ぶ。鍵は環境変数で渡す（引数に出さない）。"""

    def __init__(self, token: Callable[[], str], *, path: str | None = None, run: Runner = _run,
                 sleep: Callable[[float], None] = time.sleep):
        self._token = token
        self._path = path
        self._run = run
        self._sleep = sleep

    def __call__(self, tool: str, flags: Mapping[str, Any], *, write: bool = False,
                 timeout: float = TIMEOUT, parse: bool = True) -> dict[str, Any]:
        self._path = self._path or cli_path()
        cmd = [self._path, "drive", tool]
        cmd += [f"--{k}" if v is True else f"--{k}={v}" for k, v in flags.items() if v not in (None, False)]
        for attempt in range(ATTEMPTS):
            env = {**{k: v for k, v in os.environ.items() if not k.endswith(("_JSON", "_KEY", "_SECRET", "_TOKEN"))},
                   "GWSCLI_OAUTH_TOKEN": self._token(), "GWSCLI_TELEMETRY_ENABLED": "0"}
            try:
                p = self._run(cmd, env, timeout)
            except subprocess.TimeoutExpired:
                raise GwsCliError(f"{tool}: {timeout:.0f} 秒待っても終わりません"
                                  + ("（書けたかは分かりません）" if write else "")) from None
            got: dict[str, Any] = {}
            if p.returncode == 0:
                if not parse:
                    return got
                try:
                    got = json.loads(p.stdout or "{}")
                except ValueError:
                    raise GwsCliError(f"{tool}: 返事が JSON ではありません") from None
                if isinstance(got, dict) and not got.get("isError"):
                    return got
            message = _message(p)
            # 書く操作は、受け付けられていないと分かる「混んでいる」のときだけやり直す（二重に作らない）
            again = _BUSY.search(message) or (not write and _FLAKY.search(message))
            if not again or attempt == ATTEMPTS - 1:
                raise GwsCliError(f"{tool}: {message}")
            self._sleep(2 ** (attempt + 1))
        raise AssertionError("到達しない")


class _Request:
    """googleapiclient の request と同じ呼び方（execute / next_chunk）。"""

    def __init__(self, fn: Callable[[], dict[str, Any]]):
        self._fn = fn

    def execute(self, num_retries: int = 0) -> dict[str, Any]:
        return self._fn()

    def next_chunk(self, num_retries: int = 0) -> tuple[None, dict[str, Any]]:
        return None, self._fn()


def _md5(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "md5").hexdigest()


def _prop(key: str, value: str, *, public: bool = False) -> str:
    return json.dumps({"name": key, "value": value, **({"isPublic": True} if public else {})},
                      ensure_ascii=False)


class CliDrive:
    """`build("drive", "v3")` の代わり。`files()` の list・get・create・update・listLabels だけを持つ。"""

    refuse_new_root = True
    can_trash = False   # CLI は人に「1回だけ許す」を聞く。道具が代わりに答えない（2026-12-24 に実物で確認）

    def __init__(self, cli: Cli, *, read_only: bool = False, read_back: bool = True,
                 fingerprints: Fingerprints | None = None):
        self._cli = cli
        self._read_only = read_only
        self._read_back = read_back   # False なら大きさだけ確かめる（小さい物を何百も置くとき）
        self._touched: dict[str, dict[str, Any]] = {}
        self._rest = (lambda f: fingerprints.add(to_rest(f))) if fingerprints else to_rest

    def files(self) -> CliDrive:
        return self

    def _guard(self) -> None:
        if self._read_only:
            raise GwsCliError("読み取り専用の口では書けません。何もしていません")

    def _keep(self, f: Mapping[str, Any]) -> dict[str, Any]:
        """作った・変えた物を覚える。検索に載るまでの間、一覧に足す。"""
        out = self._rest(f)
        if not out["id"]:
            raise GwsCliError("返事に id がありません")
        self._touched[str(out["id"])] = out
        return dict(out)

    # --- 読む ---

    def list(self, *, q: str, orderBy: str | None = None, **_: Any) -> _Request:
        terms = parse_query(q)

        def fn() -> dict[str, Any]:
            found: dict[str, dict[str, Any]] = {}
            page: str | None = None
            while True:
                got = self._cli("search_files", {"query": cli_query(terms), "pageSize": 100,
                                                 "pageToken": page, "excludeContentSnippets": True})
                for f in got.get("files") or []:
                    found[str(f.get("id"))] = self._rest(f)
                following = got.get("nextPageToken")
                if not following:
                    break
                if following == page:
                    raise GwsCliError("search_files: 同じページが続きます。途中までの一覧は使いません")
                page = following
            found.update(self._touched)
            files = [f for f in found.values() if matches(terms, f)]
            if orderBy == "name":
                files.sort(key=lambda f: str(f.get("name") or ""))
            return {"files": files}

        return _Request(fn)

    def _metadata(self, file_id: str) -> dict[str, Any]:
        return self._cli("get_file_metadata", {"fileId": file_id, "excludeContentSnippets": True})

    def get(self, *, fileId: str, **_: Any) -> _Request:
        return _Request(lambda: self._rest(self._metadata(fileId)))

    def listLabels(self, *, fileId: str, **_: Any) -> _Request:
        return _Request(lambda: labels_to_rest(self._metadata(fileId)))

    def label_names(self, file_id: str) -> list[tuple[str, str, str]]:
        """付いているラベルを（ラベル、項目、値）の名前で返す。"""
        return [(str(label.get("title")), str(x.get("title")), "・".join(str(v.get("title")) for v in x["selectionValues"]))
                for label in self._metadata(file_id).get("labels") or []
                for x in label.get("fields") or [] if x.get("selectionValues")]

    def mark_labels(self, file_id: str, codes: str) -> None:
        """付けたいラベルの値を印にする。本物のラベルは、夜の処理が空の項目だけに付ける。"""
        self._guard()
        codes = label_codes(codes)
        got = self._cli("update_file", {
            "fileId": file_id, "upsertAppProperties": _prop(LABELS_MARK, codes, public=True)}, write=True)
        self._keep(got)

    def download_to(self, file_id: str, dest: Path) -> None:
        self._cli("download_file_content", {"fileId": file_id, "destinationPath": dest},
                  timeout=TRANSFER_TIMEOUT, parse=False)
        if not dest.is_file():
            raise GwsCliError(f"取り込んだはずのファイルがありません: {dest.name}")

    # --- 書く ---

    def create(self, *, body: Mapping[str, Any], media_body: Any = None, **_: Any) -> _Request:
        return _Request(lambda: self._create(body, media_body))

    def update(self, *, fileId: str, body: Mapping[str, Any] | None = None, media_body: Any = None,
               addParents: str | None = None, removeParents: str | None = None, **_: Any) -> _Request:
        return _Request(lambda: self._update(fileId, dict(body or {}), media_body, addParents))

    def _create(self, body: Mapping[str, Any], media: Any) -> dict[str, Any]:
        self._guard()
        unknown = set(body) - {"name", "mimeType", "parents", "appProperties"}
        props = body.get("appProperties") or {}
        parents = body.get("parents") or [None]
        if unknown or len(parents) > 1 or len(props) > 1:
            raise GwsCliError(f"公式の CLI に直せない作り方です: {sorted(unknown) or '親か印が2つ以上'}")
        flags: dict[str, Any] = {"title": body["name"], "parentId": parents[0]}
        for k, v in props.items():
            flags["addAppProperties"] = _prop(k, v)
        if media is None:
            flags["contentMimeType"] = body["mimeType"]
            return self._keep(self._cli("create_file", flags, write=True))
        path = Path(media._filename)
        flags.update(self._content(path, media), disableConversionToGoogleType=True)
        made = self._keep(self._cli("create_file", flags, write=True, timeout=TRANSFER_TIMEOUT))
        if self._read_back:
            return self._confirm(made["id"], path)
        if made.get("size") != str(path.stat().st_size):
            raise GwsCliError(f"{path.name}: 送った大きさが合いません（Drive {made.get('size', '記録なし')} bytes）")
        return made

    @staticmethod
    def _content(path: Path, media: Any) -> dict[str, Any]:
        """送る中身。空のファイルは公式の窓口が受け取らない（2026-12-24 に実物で確認）ので、送る前に止める。"""
        if not path.stat().st_size:
            raise GwsCliError(f"{path.name}: 中身が空のファイルは、公式の CLI では Drive に置けません")
        return {"filePath": path, "contentMimeType": media.mimetype()}

    def _update(self, file_id: str, body: dict[str, Any], media: Any, parent: str | None) -> dict[str, Any]:
        self._guard()
        if media is not None:
            if body or parent:
                raise GwsCliError("中身の差し替えと、名前や場所の変更は分けてください")
            path = Path(media._filename)
            self._cli("upload_file_revision", {"fileId": file_id, **self._content(path, media)},
                      write=True, timeout=TRANSFER_TIMEOUT)
            return self._confirm(file_id, path)
        if body == {"trashed": True} and not parent:
            raise GwsCliError("ゴミ箱へ入れる操作は、公式の CLI では毎回、人の答えが要ります。何もしていません")
        if set(body) - {"name"} or not (body or parent):
            raise GwsCliError(f"公式の CLI に直せない変え方です: {sorted(body)}")
        return self._keep(self._cli("update_file", {"fileId": file_id, "title": body.get("name"),
                                                    "parentId": parent}, write=True))

    def _confirm(self, file_id: str, sent: Path) -> dict[str, Any]:
        """送った物を読み戻して md5 を測る。合えば印を付ける。合わなければ測った値をそのまま返す。"""
        with tempfile.TemporaryDirectory(prefix="gws_confirm_") as tmp:
            back = Path(tmp) / "back"
            self.download_to(file_id, back)
            md5, size = _md5(back), back.stat().st_size
        if md5 == _md5(sent):
            self._keep(self._cli("update_file", {
                "fileId": file_id, "upsertAppProperties": _prop(MD5_MARK, f"{md5}:{size}", public=True),
            }, write=True))
        else:
            self._keep(self._metadata(file_id))
        self._touched[file_id].update(md5Checksum=md5, size=str(size))
        return dict(self._touched[file_id])


def label_codes(text: str) -> str:
    """定義ID（分類定義書の「A-T12」の形）だけを並べる。違う形が混じっていたら止める。"""
    codes = text.split()
    wrong = [c for c in codes if not re.fullmatch(r"[ABC]-[A-Z]\d{2}", c)]
    if wrong or not codes:
        raise GwsCliError(f"ラベルの値は「A-T12 B-C02」の形で書きます: {' '.join(wrong) or '空です'}")
    return " ".join(codes)


def put_file(drive: CliDrive, path: Path, folder: str, *, name: str | None = None,
             labels: str | None = None) -> dict[str, Any]:
    """1つ置く。同じ名前が1つあれば中身を差し替え（版の履歴に残る）、2つ以上あれば選ばずに止まる。"""
    from googleapiclient.http import MediaFileUpload

    name = name or path.name
    codes = label_codes(labels) if labels else None   # 送る前に形を確かめる
    media = MediaFileUpload(str(path), mimetype=mimetypes.guess_type(name)[0] or "application/octet-stream")
    quoted = f"name = '{_quote(name)}' and '{_quote(folder)}' in parents and trashed = false"
    same = drive.files().list(q=quoted).execute()["files"]
    if len(same) > 1:
        raise GwsCliError(f"「{name}」がこのフォルダに {len(same)} つあります。どれを直すか決められません")
    if same:
        got = drive.files().update(fileId=same[0]["id"], media_body=media).execute()
    else:
        got = drive.files().create(body={"name": name, "parents": [folder]}, media_body=media).execute()
    if got.get("md5Checksum") != _md5(path):
        raise GwsCliError(f"「{name}」（{got['id']}）: 送った物と Drive の物が違います")
    if codes:
        drive.mark_labels(got["id"], codes)
    return {**got, "replaced": bool(same)}


def build_drive(scopes: Sequence[str], *, read_back: bool = True) -> CliDrive:
    """`scopes` に絞った鍵で動く口。鍵はここで1回取り、足りなければ何もせずに止まる。"""
    token = TokenSource(scopes)
    path = cli_path()
    token()
    # 控えは人と Apps Script の置き場にあるので、読むだけの鍵を別に取って読む（drive.file では見えない）
    reader = Cli(TokenSource(DRIVE_READONLY_SCOPES), path=path)
    return CliDrive(Cli(token, path=path), read_only=tuple(scopes) == DRIVE_READONLY_SCOPES,
                    read_back=read_back, fingerprints=Fingerprints(lambda: read_fingerprints(reader)))


# --- 試す --------------------------------------------------------------------


def status(env: Mapping[str, str] | None = None) -> list[str]:
    """用意が足りているか。**外に出ない。** 足りない物を返す。"""
    env = os.environ if env is None else env
    lacking = []
    try:
        print(f"CLI: {cli_path(env)}")
    except GwsCliError as e:
        lacking.append(str(e))
    if not env.get(AI_TOKEN_JSON_ENV):
        lacking.append(f"AI 用の許可（環境変数 {AI_TOKEN_JSON_ENV}）")
    print(f"今の道具の通り道: {'公式の CLI' if enabled(env) else '直接の API'}（{VIA_ENV}）")
    return lacking


def selftest(service: Any, big_mb: int = 0, *, clock: Callable[[], float] = time.monotonic) -> list[str]:
    """マイドライブに試しのフォルダを作り、道具が使う操作を1つずつ試す。

    CLI ではゴミ箱へ入れられないので、試しのフォルダは残る。名前を最後の行に出し、人が消す。
    """
    from googleapiclient.http import MediaFileUpload

    files = service.files()
    done: list[str] = []
    stamp = str(int(time.time()))
    root = files.create(body={"name": f"_CLIの試し_{stamp}", "mimeType": FOLDER_MIME,
                              "appProperties": {"avs_selftest": stamp}}).execute()["id"]

    def expect(name: str, ok: bool) -> None:
        if not ok:
            raise GwsCliError(f"試し: {name} が思った通りになりません（フォルダ {root} を残しています）")
        done.append(name)

    with tempfile.TemporaryDirectory(prefix="gws_selftest_") as tmp:
        path = Path(tmp) / "試し.txt"
        path.write_text("1", encoding="utf-8")
        a = files.create(body={"name": path.name, "parents": [root]},
                         media_body=MediaFileUpload(str(path), mimetype="text/plain")).execute()
        expect("送る・読み戻して確かめる", a.get("md5Checksum") == _md5(path))
        path.write_text("22", encoding="utf-8")
        b = files.update(fileId=a["id"], media_body=MediaFileUpload(str(path), mimetype="text/plain")).execute()
        expect("中身を差し替える", b.get("md5Checksum") == _md5(path) and b["id"] == a["id"])
        expect("印の md5 を読む", files.get(fileId=a["id"]).execute().get("md5Checksum") == _md5(path))
        sub = files.create(body={"name": "中", "mimeType": FOLDER_MIME, "parents": [root]}).execute()["id"]
        files.update(fileId=a["id"], body={"name": "動かした.txt"}, addParents=sub, removeParents=root).execute()
        got = files.get(fileId=a["id"]).execute()
        expect("名前と場所を変える", got["name"] == "動かした.txt" and got.get("parents") == [sub])
        fresh = CliDrive(service._cli)   # 手元の控えなしで、検索だけで見えるか
        for name, q in (("検索で見つかる", f"name = '動かした.txt' and '{sub}' in parents and trashed = false"),
                        ("印で見つかる", f"appProperties has {{ key='avs_selftest' and value='{stamp}' }}")):
            start = clock()
            while not fresh.files().list(q=q).execute()["files"]:
                if clock() - start > 60:
                    expect(name, False)
                time.sleep(3)
            expect(f"{name}（{clock() - start:.0f} 秒）", True)
        if big_mb:
            big = Path(tmp) / "big.bin"
            with big.open("wb") as f:
                for _ in range(big_mb):
                    f.write(os.urandom(1024 * 1024))
            start = clock()
            c = files.create(body={"name": big.name, "parents": [root]},
                             media_body=MediaFileUpload(str(big), mimetype="application/octet-stream")).execute()
            expect(f"大きいファイル {big_mb} MB の往復（{clock() - start:.0f} 秒）", c.get("md5Checksum") == _md5(big))
    done.append(f"終わり。マイドライブの「_CLIの試し_{stamp}」は手でゴミ箱へ入れてください")
    return done


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Drive を Google 公式の CLI 越しに使う口")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="用意が足りているか（外に出ない）")
    t = sub.add_parser("selftest", help="試しのフォルダで全部の操作を試す")
    t.add_argument("--big-mb", type=int, default=0, help="この大きさのファイルの速さも測る")
    c = sub.add_parser("ls", help="フォルダの中（1つ下だけ）を古い順に出す")
    c.add_argument("folder")
    c.add_argument("--since", default="", help="この日時より後に置かれた物だけ（例 2026-12-30T00:00:00Z）")
    c.add_argument("--type", default="", help="種類の頭（例 video/ image/）")
    c = sub.add_parser("get", help="1つ取り込む")
    c.add_argument("id")
    c.add_argument("dest", type=Path)
    c = sub.add_parser("put", help="1つ置く。同じ名前があれば中身の差し替え")
    c.add_argument("file", type=Path)
    c.add_argument("--to", required=True, help="フォルダの id")
    c.add_argument("--name")
    c.add_argument("--labels", help="付けたいラベルの値（例 \"A-T12 B-C02\"）。夜の処理が付ける")
    c = sub.add_parser("labels", help="付いているラベルを見る")
    c.add_argument("id")
    c = sub.add_parser("mark", help="付けたいラベルの値を印にする。夜の処理が付ける")
    c.add_argument("id")
    c.add_argument("codes")
    args = p.parse_args(argv)
    try:
        if args.command in ("ls", "get", "labels"):
            drive = build_drive(DRIVE_READONLY_SCOPES)
            if args.command == "get":
                drive.download_to(args.id, args.dest)
                print(args.dest)
            elif args.command == "labels":
                for row in drive.label_names(args.id) or [("ラベルなし",)]:
                    print("\t".join(row))
            else:
                since = _when(args.since) if args.since else 0.0
                if since == float("inf"):
                    raise GwsCliError(f"--since の日時が読めません: {args.since}")
                found = drive.files().list(q=f"'{_quote(args.folder)}' in parents and trashed = false").execute()["files"]
                for f in sorted(found, key=lambda f: str(f.get("createdTime"))):
                    if _when(f.get("createdTime")) > since and str(f["mimeType"]).startswith(args.type):
                        print("\t".join((f["id"], str(f.get("createdTime")), f.get("size", "-"), f["mimeType"], f["name"])))
            return 0
        if args.command == "put":
            got = put_file(build_drive(DRIVE_SCOPES), args.file, args.to, name=args.name, labels=args.labels)
            print(f"{'差し替え' if got['replaced'] else '新しく'}: {got['id']}\t{got['name']}\t{got.get('webViewLink', '')}")
            return 0
        if args.command == "mark":
            build_drive(DRIVE_SCOPES).mark_labels(args.id, args.codes)
            print(f"印を付けました: {label_codes(args.codes)}")
            return 0
        if args.command == "status":
            lacking = status()
            for line in lacking:
                print(f"  足りない: {line}")
            return 1 if lacking else 0
        for scopes in (DRIVE_READONLY_SCOPES, DRIVE_FILE_SCOPES):
            TokenSource(scopes)()
        print("  ✓ 範囲を絞った鍵（読むだけ・アプリの物だけ）")
        for line in selftest(build_drive(DRIVE_SCOPES), args.big_mb):
            print(f"  ✓ {line}")
    except (GoogleAuthError, OSError) as e:
        print(f"🚫 {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
