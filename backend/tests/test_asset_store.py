"""backend/asset_store.py — 過程の資産の置き場（Drive・drive.file）。

守りたい性質:

1. **drive.file ちょうどのトークンでなければ、何も送らずに止まる**（読み取り用・Drive 全体・混ざったもの）
2. 資産の口は資産のトークンだけを見る。読み取り用のトークンには落ちない
3. フォルダは何度用意しても1つ。同じ md5 の物は送り直さない
4. Drive の md5・大きさが手元と違えば成功と言わない。同じ名前で中身が違えば新しい版にする
5. ディレクトリを相対パスのまま送り、マニフェストを返す

Google には接続しない（Drive は下の偽物）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import urllib.parse
from pathlib import Path

import pytest

from backend import asset_store, drive_organize, raw_source
from backend.services import google_oauth, gws_drive, gws_login

FILE = "https://www.googleapis.com/auth/drive.file"
READONLY = "https://www.googleapis.com/auth/drive.readonly"
FULL = "https://www.googleapis.com/auth/drive"
FOLDER = asset_store.FOLDER_MIME


def _token(scopes) -> str:
    return json.dumps({"token": "at", "refresh_token": "SECRET-RT", "client_id": "cid",
                       "client_secret": "cs", "scopes": scopes})


@pytest.fixture(autouse=True)
def _isolated_tokens(monkeypatch, tmp_path):
    """実行環境の本物のトークンを読まない。ローカルの保存先も tmp に向ける。"""
    for name in (google_oauth.TOKEN_JSON_ENV, google_oauth.ASSETS_TOKEN_JSON_ENV,
                 asset_store.ROOT_NAME_ENV, gws_drive.VIA_ENV, gws_drive.AI_TOKEN_JSON_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTIGRAVITY_GOOGLE_TOKEN", str(tmp_path / "google" / "token.json"))


# --- 偽の Drive ----------------------------------------------------------------


class _Req:
    def __init__(self, fn, chunks=1):
        self._fn = fn
        self._chunks = chunks
        self.calls = 0

    def execute(self, num_retries=0):
        return self._fn()

    def next_chunk(self, num_retries=0):
        self.calls += 1
        if self.calls < self._chunks:
            return object(), None
        return None, self._fn()


class _Media:
    def __init__(self, path, resumable):
        self.path = path
        self.resumable = resumable


class FakeDrive:
    """files().list / create / update だけを持つ偽物。検索式は asset_store が作る形だけ読む。

    `corrupt` に名前を入れると、その名前の送信は中身を1バイト欠かして保存する（途中で切れた）。
    """

    def __init__(self):
        self.items: dict[str, dict] = {}
        self.corrupt: set[str] = set()
        self.creates = 0
        self.updates = 0
        self.lists: list[str] = []
        self._n = 0

    def files(self):
        return self

    def _new_id(self):
        self._n += 1
        return f"id{self._n:04d}"

    @staticmethod
    def _content(name, media, corrupt):
        data = media.path.read_bytes()
        if name in corrupt:
            data = data[:-1]
        return {"md5Checksum": hashlib.md5(data).hexdigest(), "size": str(len(data))}

    def list(self, q, fields, pageToken=None, pageSize=100, orderBy=None, **_):
        self.lists.append(q)

        def run():
            hits = [dict(f) for f in self.items.values() if _matches(f, q)]
            hits.sort(key=lambda f: f["name"])
            return {"files": hits}
        return _Req(run)

    def create(self, body, fields, media_body=None, **_):
        def run():
            self.creates += 1
            f = {"id": self._new_id(), "name": body["name"],
                 "mimeType": body.get("mimeType", "application/octet-stream"),
                 "parents": body.get("parents", ["root"]), "trashed": False,
                 "appProperties": body.get("appProperties", {})}
            if media_body is not None:
                f.update(self._content(body["name"], media_body, self.corrupt))
            self.items[f["id"]] = f
            return dict(f)
        return _Req(run, chunks=3 if media_body is not None and media_body.resumable else 1)

    def update(self, fileId, media_body=None, fields=None, body=None, addParents=None,
               removeParents=None, **_):
        if media_body is None:  # 動かす・名前を変える・ゴミ箱へ（中身は変えない）
            def meta():
                f = self.items[fileId]
                f.update(body or {})
                if addParents:
                    f["parents"] = [x for x in f["parents"] if x != removeParents] + [addParents]
                return dict(f)
            return _Req(meta)

        def run():
            self.updates += 1
            f = self.items[fileId]
            f.update(self._content(f["name"], media_body, self.corrupt))
            return dict(f)
        return _Req(run, chunks=2 if media_body.resumable else 1)

    # 便利: 名前のパスで物を探す（テストの確認用）
    def named(self, name, parent=None):
        return [f for f in self.items.values()
                if f["name"] == name and (parent is None or parent in f["parents"])]


def _unquote(s):
    return s.replace("\\'", "'").replace("\\\\", "\\")


def _matches(f, q):
    for term in q.split(" and "):
        term = term.strip()
        if term == "trashed = false":
            if f.get("trashed"):
                return False
        elif m := re.fullmatch(r"name = '((?:[^'\\]|\\.)*)'", term):
            if f["name"] != _unquote(m.group(1)):
                return False
        elif m := re.fullmatch(r"'((?:[^'\\]|\\.)*)' in parents", term):
            if _unquote(m.group(1)) not in f.get("parents", []):
                return False
        elif m := re.fullmatch(r"mimeType (=|!=) '([^']*)'", term):
            same = f.get("mimeType") == m.group(2)
            if same != (m.group(1) == "="):
                return False
        elif term.startswith("appProperties has {"):
            # 「appProperties has { key='k' and value='v' }」は " and " で2つに割れる
            key = re.search(r"key='([^']*)'", term).group(1)
            if key not in f.get("appProperties", {}):
                return False
        elif m := re.fullmatch(r"value='([^']*)' }", term):
            if m.group(1) not in f.get("appProperties", {}).values():
                return False
        else:
            raise AssertionError(f"偽の Drive が読めない検索式: {term}")
    return True


@pytest.fixture()
def drive(monkeypatch):
    monkeypatch.setattr(asset_store, "_media", lambda path, resumable: _Media(path, resumable))
    return FakeDrive()


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


# --- 1. 権限の確認 ---------------------------------------------------------------


def test_a_drive_file_token_passes(monkeypatch):
    monkeypatch.setenv(google_oauth.ASSETS_TOKEN_JSON_ENV, _token([FILE]))
    _, source = asset_store.load_token_info()
    assert google_oauth.ASSETS_TOKEN_JSON_ENV in source


@pytest.mark.parametrize("scopes", [
    [READONLY],
    [FULL],
    [FILE, READONLY],
    [FILE, FULL],
    [FILE, "https://www.googleapis.com/auth/spreadsheets"],
    [],
])
def test_a_token_other_than_exactly_drive_file_is_refused(monkeypatch, scopes):
    monkeypatch.setenv(google_oauth.ASSETS_TOKEN_JSON_ENV, _token(scopes))
    with pytest.raises(asset_store.ScopeError) as exc:
        asset_store.load_token_info()
    assert "--assets" in str(exc.value)
    assert "何も送っていません" in str(exc.value)
    assert "SECRET-RT" not in str(exc.value)


def test_a_missing_token_is_refused_with_the_login_hint():
    with pytest.raises(google_oauth.CredentialsNotFoundError) as exc:
        asset_store.load_token_info()
    assert google_oauth.ASSETS_TOKEN_JSON_ENV in str(exc.value)
    assert "--assets" in str(exc.value)


def test_the_readonly_token_is_never_used_as_the_assets_token(monkeypatch):
    """読み取り用の口に drive.file のトークンが入っていても、資産の口は拾わない。"""
    monkeypatch.setenv(google_oauth.TOKEN_JSON_ENV, _token([FILE]))
    with pytest.raises(google_oauth.CredentialsNotFoundError):
        asset_store.load_token_info()


def test_the_local_token_file_is_read(monkeypatch, tmp_path):
    path = google_oauth.assets_token_path()
    path.parent.mkdir(parents=True)
    path.write_text(_token([FILE]), encoding="utf-8")
    _, source = asset_store.load_token_info()
    assert source == str(path)
    assert path.name == "token_assets_file.json"


def test_build_drive_checks_the_scope_before_loading_credentials(monkeypatch):
    """広すぎるトークンでは認証の段まで進まない（API にも届かない）。"""
    monkeypatch.setenv(google_oauth.ASSETS_TOKEN_JSON_ENV, _token([FULL]))
    monkeypatch.setattr(asset_store, "load_credentials",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("認証へ進んだ")))
    with pytest.raises(asset_store.ScopeError):
        asset_store._build_drive()


def test_cli_put_with_a_broad_token_sends_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv(google_oauth.ASSETS_TOKEN_JSON_ENV, _token([FULL]))
    monkeypatch.setattr(asset_store, "load_credentials",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("認証へ進んだ")))
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    assert asset_store.main(["put", str(tmp_path), "--to", "job"]) == 1
    assert "drive.file" in capsys.readouterr().err


def test_raw_source_refuses_the_drive_file_token():
    """逆向きの混同も止まる: 資産のトークンでは raw を読まない。"""
    with pytest.raises(raw_source.TooBroadScopeError):
        raw_source.check_read_only({"scopes": [FILE]})


# --- 2. CLI check（外に出ない） ---------------------------------------------------


def test_cli_check_passes_with_a_drive_file_token(monkeypatch, capsys):
    monkeypatch.setenv(google_oauth.ASSETS_TOKEN_JSON_ENV, _token([FILE]))
    monkeypatch.setattr(asset_store, "_build_drive",
                        lambda: (_ for _ in ()).throw(AssertionError("check で Drive を作った")))
    assert asset_store.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "drive.file" in out and "AVS 過程の資産" in out
    assert "SECRET-RT" not in out


def test_cli_check_fails_without_a_token(capsys):
    assert asset_store.main(["check"]) == 1
    assert "--assets" in capsys.readouterr().err


def test_cli_without_a_command_shows_help():
    assert asset_store.main([]) == 2


# --- 3. フォルダ ------------------------------------------------------------------


def test_the_root_is_created_once_in_my_drive_and_found_again(drive):
    first = asset_store.ensure_root(drive)
    second = asset_store.ensure_root(drive)

    assert first == second
    [root] = drive.named("AVS 過程の資産")
    assert root["parents"] == ["root"]  # parents を付けずに作る = マイドライブ
    assert root["mimeType"] == FOLDER
    assert drive.creates == 1


def test_the_root_name_comes_from_the_env(drive, monkeypatch):
    monkeypatch.setenv(asset_store.ROOT_NAME_ENV, "試しの置き場")
    asset_store.ensure_root(drive)
    assert drive.named("試しの置き場")


def test_a_renamed_or_moved_root_is_still_found_by_its_mark(drive):
    """共有ドライブへ移して名前を変えても、印で同じ置き場を見つける（新しく作らない）。"""
    root = asset_store.ensure_root(drive)
    drive.items[root]["name"] = "30_AVS_作業"
    drive.items[root]["parents"] = ["shared-drive-folder"]
    assert asset_store.ensure_root(drive) == root
    assert drive.creates == 1


def test_a_root_name_set_in_the_env_is_looked_up_by_name_too(drive, monkeypatch):
    """試しの置き場を名前で分けたいときは、名前と印の両方で探す（本番の置き場を使わない）。"""
    main = asset_store.ensure_root(drive)
    monkeypatch.setenv(asset_store.ROOT_NAME_ENV, "試しの置き場")
    assert asset_store.ensure_root(drive) != main


def test_a_subfolder_with_the_root_name_is_not_taken_for_the_root(drive):
    root = asset_store.ensure_root(drive)
    asset_store.ensure_path(drive, root, "AVS 過程の資産")  # 下に同じ名前
    assert asset_store.ensure_root(drive) == root


def test_a_trashed_root_is_not_reused(drive):
    old = asset_store.ensure_root(drive)
    drive.items[old]["trashed"] = True
    assert asset_store.ensure_root(drive) != old


def test_two_roots_with_the_same_name_stop(drive):
    asset_store.ensure_root(drive)
    for f in list(drive.items.values()):
        dup = dict(f, id="dup")
        drive.items["dup"] = dup
    with pytest.raises(asset_store.PathError):
        asset_store.ensure_root(drive)


def test_ensure_path_is_idempotent(drive):
    root = asset_store.ensure_root(drive)
    a = asset_store.ensure_path(drive, root, "job/sub/dir")
    created = drive.creates
    b = asset_store.ensure_path(drive, root, "job/sub/dir")
    c = asset_store.ensure_path(drive, root, "/job//sub/dir/")

    assert a == b == c
    assert drive.creates == created
    [job] = drive.named("job", root)
    [sub] = drive.named("sub", job["id"])
    assert drive.named("dir", sub["id"])[0]["id"] == a


def test_ensure_path_with_an_empty_path_is_the_root(drive):
    root = asset_store.ensure_root(drive)
    assert asset_store.ensure_path(drive, root, "") == root


@pytest.mark.parametrize("bad", ["../x", "a/../b", "./a"])
def test_ensure_path_refuses_dot_segments(drive, bad):
    with pytest.raises(asset_store.PathError):
        asset_store.ensure_path(drive, "root-id", bad)


def test_names_with_quotes_are_escaped_in_the_query(drive):
    root = asset_store.ensure_root(drive)
    a = asset_store.ensure_path(drive, root, "北原's 対談")
    assert asset_store.ensure_path(drive, root, "北原's 対談") == a
    assert any("北原\\'s" in q for q in drive.lists)


# --- 4. 1ファイルの送信 ------------------------------------------------------------


def test_put_uploads_resumably_and_checks_md5_and_size(drive, tmp_path):
    root = asset_store.ensure_root(drive)
    p = tmp_path / "captions.srt"
    p.write_bytes(b"1\n00:00:00,000 --> 00:00:01,000\n\xe3\x81\x82\n")

    entry = asset_store.put(drive, p, root)

    assert entry["state"] == "uploaded" and entry["new_version"] is False
    assert entry["md5"] == _md5(p.read_bytes())
    assert entry["size"] == p.stat().st_size
    assert drive.items[entry["id"]]["parents"] == [root]


def test_the_real_media_is_resumable_and_chunked(tmp_path):
    """本物の MediaFileUpload を作るだけ（送らない）。分割の大きさは 256KB の倍数。"""
    pytest.importorskip("googleapiclient")
    p = tmp_path / "a.bin"
    p.write_bytes(b"x" * 10)
    media = asset_store._media(p, True)
    assert media.resumable() is True
    assert media.chunksize() == asset_store.CHUNK_BYTES
    assert asset_store.CHUNK_BYTES % (256 * 1024) == 0


def test_put_skips_a_file_already_there_with_the_same_md5(drive, tmp_path):
    root = asset_store.ensure_root(drive)
    p = tmp_path / "run.json"
    p.write_text('{"ok": true}', encoding="utf-8")
    first = asset_store.put(drive, p, root)
    creates = drive.creates

    again = asset_store.put(drive, p, root)

    assert again["state"] == "already" and again["id"] == first["id"]
    assert drive.creates == creates and drive.updates == 0


def test_a_mismatch_after_upload_is_an_error_not_a_success(drive, tmp_path):
    root = asset_store.ensure_root(drive)
    p = tmp_path / "broken.bin"
    p.write_bytes(b"0123456789")
    drive.corrupt.add("broken.bin")

    with pytest.raises(asset_store.UploadError) as exc:
        asset_store.put(drive, p, root)
    assert "成功ではありません" in str(exc.value)


def test_same_name_different_md5_becomes_a_new_version(drive, tmp_path):
    """別のファイルを増やさず、既存のファイルの中身を差し替える。"""
    root = asset_store.ensure_root(drive)
    p = tmp_path / "notes.txt"
    p.write_text("v1", encoding="utf-8")
    first = asset_store.put(drive, p, root)
    p.write_text("v2 — 直した", encoding="utf-8")

    second = asset_store.put(drive, p, root)

    assert second["state"] == "uploaded" and second["new_version"] is True
    assert second["id"] == first["id"]
    assert drive.updates == 1
    assert len(drive.named("notes.txt", root)) == 1
    assert drive.items[first["id"]]["md5Checksum"] == _md5("v2 — 直した".encode())


def test_a_broken_upload_is_repaired_by_putting_again(drive, tmp_path):
    root = asset_store.ensure_root(drive)
    p = tmp_path / "x.bin"
    p.write_bytes(b"abcdef")
    drive.corrupt.add("x.bin")
    with pytest.raises(asset_store.UploadError):
        asset_store.put(drive, p, root)
    drive.corrupt.clear()

    entry = asset_store.put(drive, p, root)

    assert entry["state"] == "uploaded" and entry["new_version"] is True


def test_a_mismatch_on_the_new_version_is_also_an_error(drive, tmp_path):
    root = asset_store.ensure_root(drive)
    p = tmp_path / "y.bin"
    p.write_bytes(b"one")
    asset_store.put(drive, p, root)
    p.write_bytes(b"two!")
    drive.corrupt.add("y.bin")
    with pytest.raises(asset_store.UploadError):
        asset_store.put(drive, p, root)


def test_two_files_with_the_same_name_stop_without_sending(drive, tmp_path):
    root = asset_store.ensure_root(drive)
    for i in (1, 2):
        drive.items[f"d{i}"] = {"id": f"d{i}", "name": "dup.txt", "mimeType": "text/plain",
                                "parents": [root], "md5Checksum": f"{i}" * 32, "size": "1"}
    p = tmp_path / "dup.txt"
    p.write_text("new", encoding="utf-8")
    with pytest.raises(asset_store.UploadError):
        asset_store.put(drive, p, root)
    assert drive.updates == 0


def test_an_empty_file_is_sent_in_one_request(drive, tmp_path):
    root = asset_store.ensure_root(drive)
    p = tmp_path / "empty.log"
    p.write_bytes(b"")
    entry = asset_store.put(drive, p, root)
    assert entry["state"] == "uploaded" and entry["size"] == 0


# --- 5. ディレクトリの送信とマニフェスト -----------------------------------------------


def _tree(base):
    (base / "captions").mkdir(parents=True)
    (base / "ai" / "council").mkdir(parents=True)
    (base / "empty").mkdir()
    (base / "run.json").write_text('{"model": "standard"}', encoding="utf-8")
    (base / "captions" / "final.srt").write_text("1\n字幕\n", encoding="utf-8")
    (base / "ai" / "council" / "notes.md").write_text("提案", encoding="utf-8")
    return base


def test_put_tree_keeps_relative_paths_and_returns_a_manifest(drive, tmp_path):
    local = _tree(tmp_path / "job1")
    logs = []

    manifest = asset_store.put_tree(drive, local, "jobs/job1", log=logs.append)

    assert [e["path"] for e in manifest] == [
        "ai/council/notes.md", "captions/final.srt", "run.json"]
    for e in manifest:
        assert e["state"] == "uploaded"
        assert e["md5"] == _md5((local / e["path"]).read_bytes())
        assert e["size"] == (local / e["path"]).stat().st_size
        assert set(e) >= {"path", "id", "md5", "size", "state"}
    root = asset_store.ensure_root(drive)
    job1 = asset_store.find_path(drive, root, "jobs/job1")
    council = asset_store.find_path(drive, root, "jobs/job1/ai/council")
    assert drive.items[manifest[0]["id"]]["parents"] == [council]
    assert asset_store.find_path(drive, root, "jobs/job1/empty") is not None  # 空のフォルダも作る
    assert drive.items[manifest[2]["id"]]["parents"] == [job1]
    # 送る前に件数と合計を出す
    assert logs[0].startswith("送る: 3 件・合計")


def test_put_tree_twice_sends_nothing_new(drive, tmp_path):
    local = _tree(tmp_path / "job1")
    asset_store.put_tree(drive, local, "jobs/job1", log=lambda _: None)
    creates = drive.creates

    again = asset_store.put_tree(drive, local, "jobs/job1", log=lambda _: None)

    assert {e["state"] for e in again} == {"already"}
    assert drive.creates == creates and drive.updates == 0


def test_put_tree_names_what_it_does_not_send(drive, tmp_path):
    local = _tree(tmp_path / "job1")
    (tmp_path / "elsewhere").mkdir()
    (local / "linked").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    logs = []

    asset_store.put_tree(drive, local, "jobs/job1", log=logs.append)

    assert any("送らない" in line and "linked" in line for line in logs)


def test_put_tree_refuses_a_missing_directory(drive, tmp_path):
    with pytest.raises(asset_store.UploadError):
        asset_store.put_tree(drive, tmp_path / "absent", "x", log=lambda _: None)


def test_list_tree_reads_back_what_was_put(drive, tmp_path):
    local = _tree(tmp_path / "job1")
    manifest = asset_store.put_tree(drive, local, "jobs/job1", log=lambda _: None)

    listed = asset_store.list_tree(drive, "jobs/job1")

    assert sorted((e["path"], e["md5"]) for e in listed) == sorted(
        (e["path"], e["md5"]) for e in manifest)
    with pytest.raises(asset_store.PathError):
        asset_store.list_tree(drive, "jobs/nope")


# --- 6. CLI put / list（Drive は偽物） ------------------------------------------------


def test_cli_put_writes_the_manifest_to_stdout(drive, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(asset_store, "_build_drive", lambda: drive)
    local = _tree(tmp_path / "job1")

    assert asset_store.main(["put", str(local), "--to", "jobs/job1"]) == 0

    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert doc["root"] == "AVS 過程の資産" and doc["dest"] == "jobs/job1"
    assert len(doc["files"]) == 3
    assert "送る: 3 件" in captured.err


def test_cli_put_writes_the_manifest_to_a_file(drive, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(asset_store, "_build_drive", lambda: drive)
    local = _tree(tmp_path / "job1")
    out = tmp_path / "manifest.json"

    assert asset_store.main(["put", str(local), "--to", "jobs/job1", "--manifest", str(out)]) == 0

    assert len(json.loads(out.read_text(encoding="utf-8"))["files"]) == 3
    assert capsys.readouterr().out == ""


def test_cli_put_reports_a_mismatch_and_writes_no_manifest(drive, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(asset_store, "_build_drive", lambda: drive)
    local = _tree(tmp_path / "job1")
    drive.corrupt.add("run.json")
    out = tmp_path / "manifest.json"

    assert asset_store.main(["put", str(local), "--to", "jobs/job1", "--manifest", str(out)]) == 1

    assert not out.exists()
    assert "合いません" in capsys.readouterr().err


def test_cli_list_prints_the_files(drive, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(asset_store, "_build_drive", lambda: drive)
    asset_store.put_tree(drive, _tree(tmp_path / "job1"), "jobs/job1", log=lambda _: None)

    assert asset_store.main(["list", "jobs/job1"]) == 0
    out = capsys.readouterr().out
    assert "captions/final.srt" in out and "3 件" in out

    assert asset_store.main(["list", "jobs/nope"]) == 1


# --- 6. 置き場の中で動かす（収録ID で並べ直す・2026-10-21） ------------------------


def _seed(drive, tmp_path, rel):
    """`rel`（a/b/file）を送っておく。"""
    local = tmp_path / "seed"
    target = local / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"data")
    root = asset_store.ensure_root(drive)
    asset_store.put_tree(drive, local, "", root_id=root, log=lambda _: None)
    return root


def test_move_renames_and_reparents_without_resending(drive, tmp_path):
    root = _seed(drive, tmp_path, "raw4_20250922/repro_20261018/assets/a.json")
    file_id = drive.named("a.json")[0]["id"]
    creates = drive.creates

    done = asset_store.move(drive, "raw4_20250922/repro_20261018",
                            "収録/20250922_久木田ヒロノブ/再現_20261018", root_id=root)

    moved = asset_store.find_path(drive, root, "収録/20250922_久木田ヒロノブ/再現_20261018/assets")
    assert moved is not None
    assert drive.named("a.json")[0]["id"] == file_id  # 送り直していない
    assert drive.updates == 0
    assert drive.creates - creates == 2  # 収録・20250922_久木田ヒロノブ のフォルダだけ
    assert done["pruned"] == ["raw4_20250922"]  # 空になった元はゴミ箱へ
    assert asset_store.find_path(drive, root, "raw4_20250922") is None


def test_move_keeps_a_source_parent_that_still_has_other_things(drive, tmp_path):
    root = _seed(drive, tmp_path, "raw4/repro/a.json")
    _seed(drive, tmp_path / "2", "raw4/other.txt")
    done = asset_store.move(drive, "raw4/repro", "収録/x/repro", root_id=root)
    assert done["pruned"] == []
    assert asset_store.find_path(drive, root, "raw4") is not None


def test_move_refuses_an_existing_destination_or_a_missing_source(drive, tmp_path):
    root = _seed(drive, tmp_path, "a/f.txt")
    _seed(drive, tmp_path / "2", "b/f.txt")
    with pytest.raises(asset_store.PathError, match="既にあります"):
        asset_store.move(drive, "a", "b", root_id=root)
    with pytest.raises(asset_store.PathError, match="ありません"):
        asset_store.move(drive, "nope", "c", root_id=root)
    with pytest.raises(asset_store.PathError, match="自分の中"):
        asset_store.move(drive, "a", "a/inner", root_id=root)
    assert asset_store.find_path(drive, root, "a") is not None


# --- 公式の CLI 越し（gws_drive・2027-02-01 の決まり） ----------------------------
#
# CLI の呼び出し（引数の列）をまねる偽物。返事の形は gwscli 1.0.0 の --schema に合わせる。


class FakeGws:
    """`gwscli drive …` の偽物。`lag` の間は、作った・変えた物が検索に載らない（古い内容を返す）。"""

    def __init__(self):
        self.files: dict[str, dict] = {}
        self.data: dict[str, bytes] = {}
        self.index: dict[str, dict] = {}
        self.lag = False
        self.corrupt = False
        self.fail: list[tuple[int, str]] = []
        self.calls: list[tuple[str, dict]] = []
        self.envs: list[dict] = []

    def run(self, cmd, env, timeout):
        assert cmd[1] == "drive"
        flags: dict = {}
        for word in cmd[3:]:
            key, eq, value = word[2:].partition("=")
            flags[key] = value if eq else True
        self.calls.append((cmd[2], flags))
        self.envs.append(dict(env))
        if self.fail:
            code, text = self.fail.pop(0)
            return subprocess.CompletedProcess(cmd, code, "", json.dumps(
                {"content": [{"text": text, "type": "text"}], "isError": True}))
        out = getattr(self, "_" + cmd[2])(flags)
        if not self.lag:
            self.index = json.loads(json.dumps(self.files))
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out) if out is not None else "saved", "")

    def _bytes(self, flags):
        body = (open(flags["filePath"], "rb").read() if "filePath" in flags
                else flags["textContent"].encode())
        return body[:-1] if self.corrupt else body

    def _create_file(self, flags):
        fid = f"f{len(self.files)}"
        f = {"id": fid, "title": flags["title"], "mimeType": flags["contentMimeType"], "trashed": False,
             "parentId": flags.get("parentId", "my-drive")}
        if "addAppProperties" in flags:
            f["appProperties"] = [json.loads(flags["addAppProperties"])]
        if f["mimeType"] != FOLDER:
            assert flags["disableConversionToGoogleType"] is True
            self.data[fid] = self._bytes(flags)
            f["fileSize"] = str(len(self.data[fid]))
        self.files[fid] = f
        return f

    def _upload_file_revision(self, flags):
        self.data[flags["fileId"]] = self._bytes(flags)
        self.files[flags["fileId"]]["fileSize"] = str(len(self.data[flags["fileId"]]))
        return {"id": "rev"}

    def _update_file(self, flags):
        f = self.files[flags["fileId"]]
        f["title"] = flags.get("title", f["title"])
        f["parentId"] = flags.get("parentId", f["parentId"])
        if "upsertAppProperties" in flags:
            new = json.loads(flags["upsertAppProperties"])
            f["appProperties"] = [p for p in f.get("appProperties", []) if p["name"] != new["name"]] + [new]
        return f

    def _get_file_metadata(self, flags):
        return self.files[flags["fileId"]]

    def _download_file_content(self, flags):
        with open(flags["destinationPath"], "wb") as out:
            out.write(self.data[flags["fileId"]])
        return None

    def _search_files(self, flags):
        """ゆるい検索: ゴミ箱かどうかだけ見て、1件ずつのページで返す（絞り込みは受け手の仕事）。"""
        hits = [f for f in self.index.values() if not f["trashed"]]
        at = int(flags.get("pageToken") or 0)
        more = {"nextPageToken": str(at + 1)} if at + 1 < len(hits) else {}
        return {"files": hits[at:at + 1], **more}


@pytest.fixture
def gws():
    return FakeGws()


def _cli_drive(gws, **kw):
    return gws_drive.CliDrive(gws_drive.Cli(lambda: "SHORT-TOKEN", path="gwscli", run=gws.run,
                                            sleep=lambda _: None), **kw)


def _cli_root(service):
    key, value = asset_store.ROOT_MARK
    return service.files().create(body={"name": "置き場", "mimeType": FOLDER,
                                        "appProperties": {key: value}}).execute()["id"]


@pytest.mark.parametrize("lag", [False, True])
def test_the_store_works_the_same_through_the_official_cli(gws, tmp_path, lag):
    """送る・送り直さない・新しい版・並べ直しが、検索に載るのが遅れても同じに動く。"""
    gws.lag = lag
    service = _cli_drive(gws)
    root = _cli_root(service)
    assert asset_store.ensure_root(service) == root
    local = tmp_path / "job"
    (local / "sub").mkdir(parents=True)
    (local / "sub" / "a's.json").write_text("{}", encoding="utf-8")
    (local / "一.txt").write_text("1", encoding="utf-8")

    def put():
        got = asset_store.put_tree(service, local, "jobs/1", root_id=root, log=lambda _: None)
        return {f["path"]: (f["state"], f["new_version"]) for f in got}

    assert set(put().values()) == {("uploaded", False)}
    assert set(put().values()) == {("already", False)}
    (local / "sub" / "a's.json").write_text("[]", encoding="utf-8")
    assert sorted(put().values()) == [("already", False), ("uploaded", True)]
    assert len([f for f in gws.files.values() if f["mimeType"] == FOLDER]) == 4  # 置き場・jobs・1・sub

    asset_store.move(service, "jobs/1", "収録/x", root_id=root)
    assert asset_store.find_path(service, root, "収録/x/sub")
    assert asset_store.find_path(service, root, "jobs")   # 空のフォルダは残す（ゴミ箱は人の答えが要る）


def test_the_cli_never_answers_the_trash_question_and_refuses_empty_files(gws, tmp_path):
    service = _cli_drive(gws)
    root = _cli_root(service)
    calls = len(gws.calls)
    with pytest.raises(gws_drive.GwsCliError, match="人の答え"):
        service.files().update(fileId=root, body={"trashed": True}).execute()
    from googleapiclient.http import MediaFileUpload

    empty = tmp_path / "空.txt"
    empty.touch()
    with pytest.raises((gws_drive.GwsCliError, asset_store.UploadError), match="中身が空"):
        service.files().create(body={"name": "空.txt", "parents": [root]},
                               media_body=MediaFileUpload(str(empty), mimetype="text/plain")).execute()
    assert len(gws.calls) == calls


def test_a_broken_upload_through_the_cli_is_not_a_success(gws, tmp_path):
    service = _cli_drive(gws)
    root = _cli_root(service)
    path = tmp_path / "a.bin"
    path.write_bytes(b"12345")
    gws.corrupt = True
    with pytest.raises(asset_store.UploadError, match="成功ではありません"):
        asset_store.put(service, path, root)
    assert "appProperties" not in gws.files["f1"]  # 確かめられていない物に印を付けない
    with pytest.raises(gws_drive.GwsCliError, match="大きさ"):
        light = _cli_drive(gws, read_back=False)
        light.files().create(body={"name": "b", "parents": [root]},
                             media_body=asset_store._media(path, True)).execute()


def test_the_md5_mark_is_not_used_when_the_size_changed():
    f = {"id": "x", "title": "a", "mimeType": "text/plain", "fileSize": "5",
         "appProperties": [{"name": gws_drive.MD5_MARK, "value": "abc:5", "isPublic": True}]}
    assert gws_drive.to_rest(f)["md5Checksum"] == "abc"
    assert "md5Checksum" not in gws_drive.to_rest({**f, "fileSize": "6"})


def test_the_cli_never_makes_a_second_root_or_writes_to_raw(gws, tmp_path):
    with pytest.raises(asset_store.PathError, match="新しくは作りません"):
        asset_store.ensure_root(_cli_drive(gws))
    raw = _cli_drive(gws, read_only=True)
    with pytest.raises(gws_drive.GwsCliError, match="読み取り専用"):
        raw.files().update(fileId="x", body={"trashed": True}).execute()
    with pytest.raises(gws_drive.GwsCliError, match="読み取り専用"):
        raw.files().create(body={"name": "x", "mimeType": FOLDER}).execute()
    assert gws.files == {}


def test_raw_videos_are_listed_and_fetched_through_the_cli(gws, tmp_path):
    folder = "RAWFOLDER"
    for i, (name, mime, parent) in enumerate((("b.mp4", "video/mp4", folder), ("a.mov", "video/quicktime", folder),
                                              ("memo.txt", "text/plain", folder), ("c.mp4", "video/mp4", "別"))):
        gws.files[f"v{i}"] = {"id": f"v{i}", "title": name, "mimeType": mime, "parentId": parent,
                              "trashed": False, "fileSize": "3"}
        gws.data[f"v{i}"] = b"abc"
    gws.index = gws.files
    service = _cli_drive(gws, read_only=True)
    videos = raw_source.list_videos(service, folder)
    assert [v["name"] for v in videos] == ["a.mov", "b.mp4"]
    got = raw_source.fetch_videos(service, videos, tmp_path / "raw", free_bytes=lambda _: 10 ** 12)
    assert [p.read_bytes() for p in got] == [b"abc", b"abc"]


@pytest.mark.parametrize("query", [
    "name = 'a' or name = 'b'", "fullText contains 'x'", "trashed = false and size > 3", ""])
def test_a_query_the_cli_cannot_express_stops(query):
    with pytest.raises(gws_drive.GwsCliError, match="直せない"):
        gws_drive.parse_query(query)


def test_queries_are_rewritten_for_the_cli():
    q = gws_drive.cli_query(gws_drive.parse_query(
        r"trashed = false and name = 'it\'s' and 'P' in parents and mimeType contains 'video/' "
        "and appProperties has { key='k' and value='1' }"))
    assert q == (r"trashed = false and title = 'it\'s' and parentId = 'P' and mimeType contains 'video/' "
                 "and appProperties has { key = 'k' and value = '1' }")


def test_only_a_refused_write_is_retried(gws):
    """混んでいて断られた書き込みはやり直す。書けたか分からない失敗はやり直さない（二重に作らない）。"""
    body = {"name": "x", "mimeType": FOLDER}
    gws.fail = [(1, "Rate limit exceeded")]
    _cli_drive(gws).files().create(body=body).execute()
    assert len(gws.files) == 1
    gws.fail = [(1, "Service unavailable")]
    with pytest.raises(gws_drive.GwsCliError, match="unavailable"):
        _cli_drive(gws).files().create(body=body).execute()
    assert len(gws.files) == 1
    gws.fail = [(1, "Service unavailable")]
    assert _cli_drive(gws).files().get(fileId="f0").execute()["name"] == "x"


def test_the_reason_of_a_failed_transfer_is_read_without_the_help_text():
    """送り・取り込みの失敗は、理由の後に使い方の全文が付いて来る（gwscli 1.0.0 の実物の形）。"""
    err = ('Using the OAuth access token from the GWSCLI_OAUTH_TOKEN environment variable.\n'
           'Error: drive:create_file Drive MCP upload failed (status 401): {\n  "error": {\n    "code": 401,\n'
           '    "message": "Invalid Credentials"\n  }\n}\nUsage:\n  gwscli drive [command]\n')
    got = gws_drive._message(subprocess.CompletedProcess([], 1, "", err))
    assert got == "drive:create_file Drive MCP upload failed (status 401): Invalid Credentials"


def test_the_token_goes_by_environment_and_other_secrets_do_not(gws, monkeypatch):
    monkeypatch.setenv("AVS_SCRIPT_TOKEN_JSON", "別の鍵")
    _cli_drive(gws).files().create(body={"name": "x", "mimeType": FOLDER}).execute()
    assert gws.envs[0]["GWSCLI_OAUTH_TOKEN"] == "SHORT-TOKEN"
    assert "AVS_SCRIPT_TOKEN_JSON" not in gws.envs[0]
    assert "SHORT-TOKEN" not in str(gws.calls)


def _ai_env():
    return {gws_drive.AI_TOKEN_JSON_ENV: _token([READONLY, FILE, FULL])}


def test_the_key_is_narrowed_and_a_wider_one_is_refused():
    asked = []

    def post(url, body):
        asked.append(body["scope"])
        return 200, {"access_token": "t", "expires_in": 3600, "scope": post.scope}

    post.scope = READONLY
    now = [0.0]
    source = gws_drive.TokenSource([READONLY], env=_ai_env(), post=post, clock=lambda: now[0])
    assert source() == source() == "t"
    assert asked == [READONLY]
    now[0] = 3400  # 切れる少し前に取り直す
    source()
    assert len(asked) == 2
    post.scope = f"{READONLY} {FULL}"
    with pytest.raises(google_oauth.GoogleAuthError, match="範囲"):
        gws_drive.TokenSource([READONLY], env=_ai_env(), post=post)()
    with pytest.raises(google_oauth.CredentialsNotFoundError):
        gws_drive.TokenSource([READONLY], env={}, post=post)()


def test_the_switch_routes_each_tool_to_its_own_scope(monkeypatch):
    seen = []
    monkeypatch.setattr(gws_drive, "build_drive", lambda scopes, **kw: seen.append((tuple(scopes), kw)))
    monkeypatch.setenv(gws_drive.VIA_ENV, "cli")
    raw_source._build_drive()
    asset_store._build_drive()
    drive_organize._build_drive()
    assert seen == [((READONLY,), {}), ((FILE,), {}), ((FULL,), {})]
    monkeypatch.setenv(gws_drive.VIA_ENV, "clii")
    with pytest.raises(google_oauth.GoogleAuthError):
        raw_source._build_drive()


FEB = google_oauth.AGENT_RULE_FROM


def test_from_february_only_an_ai_session_moves_to_the_cli_by_itself(monkeypatch):
    """2027-02-01 から、AI の作業は指定が無くても CLI。GitHub の自動実行と人の PC は変わらない。"""
    clock = [FEB - 1]
    monkeypatch.setattr(google_oauth.time, "time", lambda: clock[0])
    ai, ci = {"CLAUDECODE": "1"}, {"GITHUB_ACTIONS": "true"}
    assert not gws_drive.enabled(ai)
    clock[0] = FEB
    assert gws_drive.enabled(ai) and not gws_drive.enabled(ci)
    assert not gws_drive.enabled({**ai, gws_drive.VIA_ENV: "api"})   # 選べるが、鍵を読む所で止まる（下）


@pytest.mark.parametrize("scopes", [google_oauth.DRIVE_SCOPES, google_oauth.SHEETS_SCOPES, google_oauth.SCRIPT_SCOPES])
def test_from_february_an_ai_session_cannot_open_the_direct_api(monkeypatch, scopes):
    from backend.subtitle_engine import review_pack

    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr(google_oauth.time, "time", lambda: FEB)
    monkeypatch.setattr(google_oauth, "_credentials_from_info", lambda info, s: "opened")
    monkeypatch.setenv(google_oauth.TOKEN_JSON_ENV, _token(scopes))
    with pytest.raises(google_oauth.GoogleAuthError, match="2027-02-01"):
        google_oauth.load_credentials(scopes)
    with pytest.raises(google_oauth.GoogleAuthError, match="2027-02-01"):
        review_pack.access_token()
    assert google_oauth.load_credentials(google_oauth.YOUTUBE_SCOPES) == "opened"   # YouTube は対象の外
    monkeypatch.delenv("CLAUDECODE")
    assert google_oauth.load_credentials(scopes) == "opened"


def test_every_direct_door_to_workspace_is_known():
    """直接の API の口を増やすときは、必ず `load_credentials`（閉じる門）を通す。鍵を自分で替える道を足さない。"""
    root = Path(gws_drive.__file__).resolve().parents[1]
    allowed = {"services/gws_drive.py", "services/gws_login.py", "services/google_oauth.py",
               "subtitle_engine/review_pack.py",
               # YouTube（この決まりの外）
               "services/youtube_uploader.py", "services/youtube_analytics_client.py", "youtube_device_login.py"}
    own_keys = {p.relative_to(root).as_posix() for p in root.rglob("*.py")
                if "tests" not in p.parts and "test_" not in p.name
                and re.search(r"oauth2\.googleapis\.com/token|from_authorized_user_info|refresh_token=",
                              p.read_text(encoding="utf-8", errors="replace"))}
    assert own_keys <= allowed, f"鍵を自分で替えています: {sorted(own_keys - allowed)}"


def _fingerprints(files, at="2026-12-29T17:00:00+00:00"):
    return gws_drive.Fingerprints(lambda: {"at": at, "files": files})


def test_the_nightly_list_fills_in_what_the_cli_does_not_return(gws):
    """人が置いた raw にも md5 と長さが付き、今の一覧・取り込みがそのまま使える。"""
    old, new = "2026-12-01T00:00:00Z", "2026-12-30T00:00:00Z"
    for i, (size, when) in enumerate([("5", old), ("6", old), ("5", new)]):
        gws.files[f"r{i}"] = {"id": f"r{i}", "title": f"{i}.mp4", "mimeType": "video/mp4", "trashed": False,
                              "parentId": "raw", "fileSize": size, "modifiedTime": when}
    gws.index = gws.files
    listed = raw_source.list_videos(_cli_drive(gws, read_only=True, fingerprints=_fingerprints(
        {f"r{i}": ["abc", 5, old, 1920, 1080, 61000] for i in range(3)})), "raw")
    assert [f.get("md5Checksum") for f in listed] == ["abc", None, None]   # 大きさが違う・控えの後に変わった
    assert raw_source._video_info(listed[0]) == ("1920x1080  1:01", 61.0)


def test_without_the_nightly_list_the_tools_still_run_and_say_so(gws, capsys):
    def broken():
        raise gws_drive.GwsCliError("ありません")

    gws.files["r"] = gws.index["r"] = {"id": "r", "title": "a.mp4", "mimeType": "video/mp4", "trashed": False,
                                       "parentId": "raw", "fileSize": "5"}
    service = _cli_drive(gws, read_only=True, fingerprints=gws_drive.Fingerprints(broken))
    assert [f.get("md5Checksum") for f in raw_source.list_videos(service, "raw") * 2] == [None, None]
    assert capsys.readouterr().err.count("大きさだけ") == 1


def test_the_nightly_list_is_taken_only_from_its_own_folder(gws):
    cli = gws_drive.Cli(lambda: "T", path="gwscli", run=gws.run)
    good = {"id": "a", "title": gws_drive.FINGERPRINTS, "mimeType": "application/json", "trashed": False,
            "parentId": gws_drive.LEDGER_FOLDER, "fileSize": "2"}
    gws.data.update(a=b'{"at": "x", "files": {}}', b=b"{}")
    gws.index = {"b": {**good, "id": "b", "parentId": "elsewhere"}}
    gws._search_files = lambda flags: {"files": list(gws.index.values())}
    with pytest.raises(gws_drive.GwsCliError, match="0 つ"):
        gws_drive.read_fingerprints(cli)
    gws.index["a"] = good
    assert gws_drive.read_fingerprints(cli) == {"at": "x", "files": {}}


def test_the_selftest_walks_every_operation_and_names_what_it_leaves(gws):
    done = gws_drive.selftest(_cli_drive(gws), big_mb=1)
    assert len(done) == 8
    assert gws.files["f0"]["title"] in done[-1]


def test_labels_are_read_in_the_shape_the_layout_check_expects():
    got = gws_drive.labels_to_rest({"labels": [{"id": "L", "fields": [
        {"id": "s", "selectionValues": [{"id": "ok", "title": "目視OK"}]},
        {"id": "d", "dateValue": "2026-12-24"}, {"id": "u", "userEmails": ["a@example.com"]}]}]})
    fields = got["labels"][0]["fields"]
    assert fields["s"]["selection"] == ["ok"] and fields["d"]["dateString"] == ["2026-12-24"]
    assert fields["u"]["user"][0]["displayName"] == "a@example.com"


# --- AI 用の許可をスマホで作る（gws_login） ---------------------------------------


def test_the_login_url_and_the_pasted_url_make_one_key(tmp_path):
    pending = tmp_path / "p.json"
    url = gws_login.start("cid", "a@example.com", pending)
    asked = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
    assert set(asked["scope"].split()) == {READONLY, FILE, FULL}
    assert "verifier" not in url and pending.stat().st_mode & 0o077 == 0
    sent = {}

    def post(_, body):
        sent.update(body)
        return 200, {"refresh_token": "RT", "scope": asked["scope"]}

    back = f"{gws_login.REDIRECT}?state={asked['state']}&code=4/abc&scope=x"
    with pytest.raises(google_oauth.GoogleAuthError, match="別の回"):
        gws_login.finish(back.replace("state=", "state=z"), "cid", "cs", pending=pending, post=post)
    key = json.loads(gws_login.finish(back + "\n", "cid", "cs", pending=pending, post=post))
    assert sent["code"] == "4/abc" and key["refresh_token"] == "RT"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).decode()
    assert challenge.rstrip("=") == asked["code_challenge"]
    with pytest.raises(google_oauth.GoogleAuthError, match="待っている許可"):
        gws_login.finish(back, "cid", "cs", pending=pending, post=post)


def test_a_login_with_an_unchecked_item_is_refused(tmp_path):
    pending = tmp_path / "p.json"
    url = gws_login.start("cid", "a@example.com", pending)
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
    with pytest.raises(google_oauth.GoogleAuthError, match="チェックが外れた"):
        gws_login.finish(f"{gws_login.REDIRECT}?state={state}&code=c", "cid", "cs", pending=pending,
                         post=lambda *_: (200, {"refresh_token": "RT", "scope": READONLY}))


def _wire(monkeypatch, gws):
    scopes = []

    def build(asked, **_):
        scopes.append(tuple(asked))
        return _cli_drive(gws, read_only=tuple(asked) == (READONLY,))
    monkeypatch.setattr(gws_drive, "build_drive", build)
    return scopes


def test_one_file_can_be_put_marked_listed_and_fetched_by_command(gws, tmp_path, monkeypatch, capsys):
    """直接の API を書かずに、1つ置く・ラベルの値を渡す・一覧・取り込みができる。"""
    scopes = _wire(monkeypatch, gws)
    src = tmp_path / "a.txt"
    src.write_text("1", encoding="utf-8")
    put = ["put", str(src), "--to", "F", "--name", "お礼's.txt", "--labels", "A-T12  B-C02"]
    assert gws_drive.main(put) == 0
    src.write_text("22", encoding="utf-8")
    assert gws_drive.main(put) == 0   # 同じ名前は、2つ目を作らず中身の差し替え
    assert "差し替え" in capsys.readouterr().out
    (fid, f), = gws.files.items()
    assert {"name": "avs_labels", "value": "A-T12 B-C02", "isPublic": True} in f["appProperties"]

    f.update(createdTime="2026-12-30T00:00:00Z", labels=[{"title": "A 分類", "fields": [
        {"title": "種類", "selectionValues": [{"title": "企画書"}]}]}])
    gws.index = gws.files
    assert gws_drive.main(["ls", "F", "--since", "2026-12-29T00:00:00Z", "--type", "text/"]) == 0
    assert "お礼's.txt" in capsys.readouterr().out
    assert gws_drive.main(["ls", "F", "--since", "2026-12-30T00:00:00Z"]) == 0
    assert capsys.readouterr().out == ""
    assert gws_drive.main(["labels", fid]) == 0
    assert capsys.readouterr().out == "A 分類\t種類\t企画書\n"
    assert gws_drive.main(["get", fid, str(tmp_path / "back")]) == 0
    assert (tmp_path / "back").read_text(encoding="utf-8") == "22"
    assert scopes == [(FULL,)] * 2 + [(READONLY,)] * 4   # 読む命令は書けない鍵で動く


def test_put_stops_before_sending_when_unsure(gws, tmp_path, monkeypatch, capsys):
    _wire(monkeypatch, gws)
    src = tmp_path / "a.txt"
    src.write_text("1", encoding="utf-8")
    assert gws_drive.main(["put", str(src), "--to", "F", "--labels", "企画書"]) == 1   # 値の形が違う
    assert not gws.files
    for i in range(2):
        gws.files[f"x{i}"] = {"id": f"x{i}", "title": "a.txt", "mimeType": "text/plain", "trashed": False,
                              "parentId": "F", "fileSize": "1"}
    gws.index = gws.files
    assert gws_drive.main(["put", str(src), "--to", "F"]) == 1   # 同じ名前が2つ
    assert "2 つあります" in capsys.readouterr().err and len(gws.files) == 2
