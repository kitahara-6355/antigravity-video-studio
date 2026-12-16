"""scripts/google_oauth_login.py の `--readonly` / `--assets` / `--token`（M2）。

同意画面は開かない。スコープと保存先の決め方、保存形式だけを見る。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "google_oauth_login.py"


@pytest.fixture(scope="module")
def login():
    spec = importlib.util.spec_from_file_location("google_oauth_login", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["google_oauth_login"] = module
    spec.loader.exec_module(module)
    return module


def test_readonly_requests_only_drive_readonly(login):
    """読み取り専用の口に、読み書きのスコープを混ぜない。"""
    scopes, _ = login.resolve_plan(readonly=True, token=None)
    assert scopes == ["https://www.googleapis.com/auth/drive.readonly"]


def test_readonly_has_its_own_default_file(login, monkeypatch, tmp_path):
    """通常のトークン（読み書き）を上書きしない。"""
    monkeypatch.setenv("ANTIGRAVITY_GOOGLE_TOKEN", str(tmp_path / "token.json"))
    _, out = login.resolve_plan(readonly=True, token=None)
    assert out == tmp_path / "token_raw_readonly.json"


def test_token_flag_overrides_the_destination(login, tmp_path):
    target = tmp_path / "x" / "t.json"
    assert login.resolve_plan(readonly=True, token=target)[1] == target
    assert login.resolve_plan(readonly=False, token=target)[1] == target


def test_default_mode_is_unchanged(login, monkeypatch, tmp_path):
    """既存の使い方（引数なし）は従来どおり drive + sheets を token.json に。"""
    monkeypatch.setenv("ANTIGRAVITY_GOOGLE_TOKEN", str(tmp_path / "token.json"))
    scopes, out = login.resolve_plan(readonly=False, token=None)
    assert scopes == login.SCOPES
    assert out == tmp_path / "token.json"


def test_readonly_token_is_saved_on_one_line(login):
    """環境変数に貼るので1行。中身は損なわない。"""
    src = json.dumps({"token": "at", "refresh_token": "rt", "scopes": ["s"]}, indent=4)
    one = login.serialize_token(src, one_line=True)
    assert "\n" not in one
    assert json.loads(one) == json.loads(src)
    assert "\n" in login.serialize_token(src, one_line=False)


def test_args_are_parsed(login, tmp_path):
    args = login._parse_args(["--readonly", "--token", str(tmp_path / "t.json")])
    assert args.readonly is True
    assert args.token == tmp_path / "t.json"
    assert login._parse_args([]).readonly is False


# --- --assets（過程の資産を書く口・drive.file） ------------------------------------


def test_assets_requests_only_drive_file(login):
    scopes, _ = login.resolve_plan(readonly=False, token=None, assets=True)
    assert scopes == ["https://www.googleapis.com/auth/drive.file"]


def test_assets_has_its_own_default_file(login, monkeypatch, tmp_path):
    """読み取り用・通常のトークンを上書きしない。"""
    monkeypatch.setenv("ANTIGRAVITY_GOOGLE_TOKEN", str(tmp_path / "token.json"))
    _, out = login.resolve_plan(readonly=False, token=None, assets=True)
    assert out == tmp_path / "token_assets_file.json"
    assert out != login.resolve_plan(readonly=True, token=None)[1]


def test_token_flag_overrides_the_assets_destination(login, tmp_path):
    target = tmp_path / "a.json"
    assert login.resolve_plan(readonly=False, token=target, assets=True)[1] == target


def test_readonly_and_assets_cannot_be_combined(login, capsys):
    """1本のトークンに読みと書きを混ぜない。"""
    with pytest.raises(SystemExit):
        login._parse_args(["--readonly", "--assets"])
    assert "--assets" in capsys.readouterr().err
    with pytest.raises(ValueError):
        login.resolve_plan(readonly=True, token=None, assets=True)


def test_assets_flag_is_parsed(login):
    assert login._parse_args(["--assets"]).assets is True
    assert login._parse_args([]).assets is False


def test_assets_token_is_saved_on_one_line_and_names_its_env(login, monkeypatch, tmp_path, capsys):
    """同意の流れを偽物にして、保存の形と案内だけを見る（ブラウザも Google も使わない）。"""
    import types

    secret = tmp_path / "client_secret.json"
    secret.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("ANTIGRAVITY_GOOGLE_CLIENT_SECRET", str(secret))
    monkeypatch.setenv("ANTIGRAVITY_GOOGLE_TOKEN", str(tmp_path / "token.json"))
    asked = {}

    class _Flow:
        @classmethod
        def from_client_secrets_file(cls, path, scopes):
            asked["scopes"] = scopes
            return cls()

        def run_local_server(self, port):
            return types.SimpleNamespace(to_json=lambda: json.dumps(
                {"refresh_token": "SECRET-RT", "scopes": asked["scopes"]}, indent=2))

    fake = types.ModuleType("google_auth_oauthlib.flow")
    fake.InstalledAppFlow = _Flow
    monkeypatch.setitem(sys.modules, "google_auth_oauthlib.flow", fake)

    assert login.main(["--assets"]) == 0

    out = tmp_path / "token_assets_file.json"
    text = out.read_text(encoding="utf-8")
    assert "\n" not in text
    assert json.loads(text)["scopes"] == ["https://www.googleapis.com/auth/drive.file"]
    printed = capsys.readouterr().out
    assert "AVS_ASSETS_GOOGLE_TOKEN_JSON" in printed
    assert "SECRET-RT" not in printed


# --- --organize（「動画制作」を整理する口・drive 全体・2026-10-22） ---------------------


def test_organize_requests_only_drive(login):
    scopes, _ = login.resolve_plan(readonly=False, token=None, organize=True)
    assert scopes == ["https://www.googleapis.com/auth/drive"]


def test_organize_has_its_own_default_file(login, monkeypatch, tmp_path):
    monkeypatch.setenv("ANTIGRAVITY_GOOGLE_TOKEN", str(tmp_path / "token.json"))
    _, out = login.resolve_plan(readonly=False, token=None, organize=True)
    assert out == tmp_path / "token_drive_organizer.json"
    assert out != login.resolve_plan(readonly=False, token=None, assets=True)[1]


def test_organize_cannot_be_combined(login, capsys):
    for other in ("--readonly", "--assets"):
        with pytest.raises(SystemExit):
            login._parse_args([other, "--organize"])
    with pytest.raises(ValueError):
        login.resolve_plan(readonly=False, token=None, assets=True, organize=True)
    assert login._parse_args(["--organize"]).organize is True


def test_script_requests_only_apps_script_scopes(login, monkeypatch, tmp_path):
    """Apps Script を送り込む口（2026-11-13）。Drive や cloud-platform を混ぜない。"""
    monkeypatch.setenv("ANTIGRAVITY_GOOGLE_TOKEN", str(tmp_path / "token.json"))
    scopes, out = login.resolve_plan(readonly=False, token=None, script=True)
    assert scopes == ["https://www.googleapis.com/auth/script.projects",
                      "https://www.googleapis.com/auth/script.deployments"]
    assert out == tmp_path / "token_apps_script.json"


def test_script_cannot_be_combined(login):
    with pytest.raises(ValueError):
        login.resolve_plan(readonly=False, token=None, organize=True, script=True)


# --- --youtube（美麗チャンネルへ予約投稿する口・2026-11-28） ----------------------------


def test_youtube_requests_only_youtube_scopes(login, monkeypatch, tmp_path):
    monkeypatch.setenv("ANTIGRAVITY_GOOGLE_TOKEN", str(tmp_path / "token.json"))
    scopes, out = login.resolve_plan(readonly=False, token=None, youtube=True)
    assert scopes == ["https://www.googleapis.com/auth/youtube"]
    assert out == tmp_path / "token_youtube_publish.json"
    with pytest.raises(ValueError):
        login.resolve_plan(readonly=True, token=None, youtube=True)
    assert login._parse_args(["--youtube"]).youtube is True


# --- スマホだけで YouTube の鍵を作る（機器向けの許可・2026-12-07） ------------------------

from backend import youtube_device_login as ydl  # noqa: E402


def test_device_login_asks_only_scopes_the_device_flow_allows():
    """機器向けの許可で使える YouTube の範囲は youtube と youtube.readonly だけ。"""
    allowed = {"https://www.googleapis.com/auth/youtube",
               "https://www.googleapis.com/auth/youtube.readonly"}
    body = ydl.device_code_body("cid")
    assert body["client_id"] == "cid"
    assert set(body["scope"].split()) <= allowed


def test_device_login_needs_client_from_env():
    with pytest.raises(ydl.DeviceLoginError, match="AVS_YOUTUBE_CLIENT_SECRET"):
        ydl.client_from_env({"AVS_YOUTUBE_CLIENT_ID": "x"})
    assert ydl.client_from_env({"AVS_YOUTUBE_CLIENT_ID": " a ",
                                "AVS_YOUTUBE_CLIENT_SECRET": "b"}) == ("a", "b")


class _Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def sleep(self, s):
        self.slept.append(s)
        self.t += s

    def now(self):
        return self.t


def test_device_login_waits_then_returns_token():
    answers = [(428, {"error": "authorization_pending"}), (403, {"error": "slow_down"}),
               (200, {"refresh_token": "r", "scope": "https://www.googleapis.com/auth/youtube"})]
    sent = []

    def post(url, body):
        sent.append((url, body))
        return answers.pop(0)

    c = _Clock()
    tok = ydl.poll_token(post, "cid", "sec", {"device_code": "d", "interval": 5, "expires_in": 600},
                         sleep=c.sleep, clock=c.now)
    assert tok["refresh_token"] == "r"
    assert c.slept == [5, 5, 10]  # slow_down で 5 秒のばす
    assert sent[0][1]["grant_type"] == ydl.GRANT_TYPE and sent[0][1]["device_code"] == "d"


def test_device_login_stops_on_denied_and_expiry():
    c = _Clock()
    with pytest.raises(ydl.DeviceLoginError, match="拒否"):
        ydl.poll_token(lambda u, b: (403, {"error": "access_denied"}), "c", "s",
                       {"device_code": "d"}, sleep=c.sleep, clock=c.now)
    c = _Clock()
    with pytest.raises(ydl.DeviceLoginError, match="期限"):
        ydl.poll_token(lambda u, b: (428, {"error": "authorization_pending"}), "c", "s",
                       {"device_code": "d", "interval": 5, "expires_in": 12},
                       sleep=c.sleep, clock=c.now)


def test_device_login_token_is_readable_by_load_credentials():
    import json as _json
    info = _json.loads(ydl.authorized_user_json({"refresh_token": "r"}, "cid", "sec"))
    assert info["type"] == "authorized_user" and info["refresh_token"] == "r"
    assert info["scopes"] == ["https://www.googleapis.com/auth/youtube"]
    assert "AVS_YOUTUBE_TOKEN_NYASAN_JSON" in ydl.memo_name("nyasan")
