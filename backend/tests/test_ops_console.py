"""運用の状態（backend/ops_state.py）と運用の画面（.claude/skills/ops-console/webapp）の登録・構文。外には出ない。"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from backend import gas_deploy as gd
from backend import ops_state as ops
from backend.soul import voice_ledger as vl

ROOT = Path(__file__).resolve().parents[2]
WEBAPP = ROOT / ".claude" / "skills" / "ops-console" / "webapp"
CAPTION_WEBAPP = ROOT / ".claude" / "skills" / "caption-review" / "webapp"


def _w(path: Path, body) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body if isinstance(body, str) else json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return path


def _status(state: dict) -> dict:
    return {s["id"]: s["status"] for s in state["stages"]}


def _pick(q: str, episode: str = "v1", n: int = 1) -> vl.Event:
    return vl.Event(id=f"e{q}{n}", at="2026-12-16T10:00:00+09:00", by="美麗", kind="pick",
                    episode=episode, text=q, about=q, extra={"q": q})


@pytest.fixture
def ep(tmp_path: Path) -> Path:
    folder = tmp_path / "20261201_テスト"
    folder.mkdir()
    return folder


def _caption_pack(ep: Path) -> Path:
    pack = ep / "_確認用_v1_小分け"
    _w(pack / "review_pack.json", {"kind": "x", "label": "v1", "segments": []})
    return pack


def _ledger(state: str) -> dict:
    return {"items": [{"recording": "20261201_テスト", "kind": "episode", "key": "v2", "state": state}]}


# ---------------------------------------------------------------- 判定


def test_empty_folder_is_claude_to_prepare(ep):
    st = ops.build(ep, now="t")
    assert _status(st) == {"caption": "用意中", "pick": "用意中", "finish": "まだ", "publish": "まだ", "upload": "まだ"}
    assert st["current"] == "caption" and st["turn"] == ["Claude"]
    assert st["recording"] == ep.name
    finish = next(s for s in st["stages"] if s["id"] == "finish")
    assert finish["who"] == "" and "字幕の確認" in finish["detail"]


def test_caption_turn_then_done_by_marks(ep):
    pack = _caption_pack(ep)
    st = ops.build(ep)
    cap = st["stages"][0]
    assert cap["status"] == "番" and cap["who"] == "美麗・北原"
    assert st["turn"] == ["美麗", "北原", "Claude"]  # 人ごとに分けて重ねない（選ぶ画面は用意中）
    assert cap["evidence"] == ["_確認用_v1_小分け/review_pack.json"]
    _w(pack / "marks.json", [])
    st = ops.build(ep)
    assert _status(st)["caption"] == "済み"
    assert _status(st)["finish"] == "用意中"  # 前が済んだので Claude が確認用を作る番


def test_pick_reads_answers_from_voice_ledger(ep):
    pack = _caption_pack(ep)
    _w(pack / "choices.json", {"questions": [
        {"id": "thumb", "kind": "image"}, {"id": "title", "kind": "text"}, {"id": "scenes", "kind": "scenes"}]})
    assert ops.required_questions(json.loads((pack / "choices.json").read_text("utf-8"))) == ["thumb", "title"]
    no_root = next(s for s in ops.build(ep)["stages"] if s["id"] == "pick")
    assert no_root["status"] == "番" and "--voice-root" in no_root["detail"]
    half = next(s for s in ops.build(ep, events=[_pick("thumb")])["stages"] if s["id"] == "pick")
    assert half["status"] == "番" and "2 件のうち 1 件" in half["detail"]
    other = ops.build(ep, events=[_pick("thumb", "別の回"), _pick("title", "別の回")])
    assert _status(other)["pick"] == "番"  # 別の回の答えは数えない
    done = ops.build(ep, events=[_pick("thumb"), _pick("title")])
    assert _status(done)["pick"] == "済み"


def test_pick_does_not_wait_for_caption(ep):
    _w(ep / "choices.json", {"label": "v1", "questions": [{"id": "thumb", "kind": "image"}]})
    st = ops.build(ep, events=[_pick("thumb")])
    assert _status(st)["caption"] == "用意中" and _status(st)["pick"] == "済み"


def test_finish_needs_review_copy_and_approval(ep):
    _w(_caption_pack(ep) / "marks.json", [])
    _w(ep / "20261201_テスト_v2_確認用360p.mp4", "x")
    st = ops.build(ep, ledger=_ledger("承認待ち"))
    fin = next(s for s in st["stages"] if s["id"] == "finish")
    assert fin["status"] == "番" and fin["who"] == "北原" and "v2" in fin["detail"]
    assert _status(ops.build(ep, ledger=_ledger("承認済み")))["finish"] == "済み"
    assert _status(ops.build(ep, recording="別の収録", ledger=_ledger("承認済み")))["finish"] == "番"


def _ready_for_publish(ep: Path) -> None:
    _w(_caption_pack(ep) / "marks.json", [])


def _plan(ep: Path, errors=(), items=("main.mp4", "s1.mp4")) -> dict:
    rows = [{"kind": "main", "file": f, "title": "t"} for f in items]
    plan = {"kind": ops.PLAN_KIND, "plan_id": ops.plan_id(rows), "items": rows, "errors": list(errors)}
    _w(ep / ops.PLAN_NAME, plan)
    return plan


def test_publish_ok_must_match_current_plan(ep):
    _ready_for_publish(ep)
    manual = {"finish": {"by": "北原", "evidence": "チャットで OK"}, "pick": {"by": "美麗", "evidence": "e"}}
    assert _status(ops.build(ep, previous={"manual": manual}))["publish"] == "用意中"
    _plan(ep, errors=["main.mp4: ファイルがありません"])
    pub = next(s for s in ops.build(ep, previous={"manual": manual})["stages"] if s["id"] == "publish")
    assert pub["status"] == "用意中" and "1 件" in pub["detail"]
    plan = _plan(ep)
    assert _status(ops.build(ep, previous={"manual": manual}))["publish"] == "番"
    _w(ep / ops.OK_NAME, {"plan_id": "古い表", "decision": "ok", "by": "北原"})
    assert _status(ops.build(ep, previous={"manual": manual}))["publish"] == "番"
    _w(ep / ops.OK_NAME, {"plan_id": plan["plan_id"], "decision": "fix", "note": "2本目の時刻"})
    pub = next(s for s in ops.build(ep, previous={"manual": manual})["stages"] if s["id"] == "publish")
    assert pub["status"] == "用意中" and "2本目の時刻" in pub["detail"]
    _w(ep / ops.OK_NAME, {"plan_id": plan["plan_id"], "decision": "ok", "by": "北原", "at": "x"})
    st = ops.build(ep, previous={"manual": manual})
    assert _status(st)["publish"] == "済み" and st["current"] == "upload" and st["turn"] == ["Claude"]


def test_upload_done_when_every_row_has_an_id(ep):
    _ready_for_publish(ep)
    plan = _plan(ep)
    _w(ep / ops.OK_NAME, {"plan_id": plan["plan_id"], "decision": "ok"})
    manual = {"finish": {"by": "北原", "evidence": "e"}, "pick": {"by": "美麗", "evidence": "e"}}
    _w(ep / ops.UPLOAD_LOG_NAME, {"main.mp4": {"video_id": "A"}})
    up = next(s for s in ops.build(ep, previous={"manual": manual})["stages"] if s["id"] == "upload")
    assert up["status"] == "用意中" and "2 本のうち 1 本" in up["detail"]
    _w(ep / ops.UPLOAD_LOG_NAME, {"main.mp4": {"video_id": "A"}, "s1.mp4": {"video_id": "B"}})
    st = ops.build(ep, previous={"manual": manual})
    assert st["current"] == "" and st["current_name"] == "すべて済み" and st["turn"] == []


# ---------------------------------------------------------------- 人が決めたこと


def test_manual_done_needs_who_and_evidence_and_survives_rebuild(ep):
    with pytest.raises(ops.OpsError):
        ops.set_manual({}, "字幕の確認", "済み", by="北原")
    with pytest.raises(ops.OpsError):
        ops.set_manual({}, "caption", "番", by="北原", evidence="e")
    prev = ops.set_manual({}, "字幕の確認", "済み", by="北原", evidence="12/16 チャット")
    st = ops.build(ep, previous=prev)
    cap = st["stages"][0]
    assert cap["status"] == "済み" and cap["by_hand"] and "12/16 チャット" in cap["detail"]
    again = ops.build(ep, previous=st)
    assert _status(again)["caption"] == "済み"
    assert _status(ops.build(ep, previous=ops.set_manual(again, "caption", "auto")))["caption"] == "用意中"


def test_due_is_kept_and_earliest_open_one_is_next(ep):
    prev = ops.set_due({}, "pick", "2026-12-18")
    prev = ops.set_due(prev, "投稿の表", "2026-12-22")
    st = ops.build(ep, previous=prev)
    assert st["next_due"] == "2026-12-18"
    assert next(s for s in st["stages"] if s["id"] == "pick")["due"] == "2026-12-18"
    assert ops.build(ep, previous=st)["due"] == {"pick": "2026-12-18", "publish": "2026-12-22"}
    assert "pick" not in ops.set_due(st, "pick", "none")["due"]
    with pytest.raises(ops.OpsError):
        ops.set_due({}, "pick", "12/18")
    with pytest.raises(ops.OpsError):
        ops.set_due({}, "サムネ", "2026-12-18")


# ---------------------------------------------------------------- 投稿の表


def _publish_folder(ep: Path) -> None:
    _w(ep / "本編_貼り付け用_v1.txt", "■ タイトル\n本編のタイトル\n■ 説明\n説明です\n■ タグ\n書道, 対談\n")
    _w(ep / "投稿文.txt", "■ 01 s1.mp4\n【タイトル】\nショート1\n【説明】\n説明 #書道\n")
    for name in ("x_投稿用.mp4", "s1.mp4"):
        _w(ep / name, "x")


def test_publish_plan_writes_rows_and_stable_id_without_uploading(ep):
    _publish_folder(ep)
    kw = {"main_at": datetime(2099, 1, 1, 20, tzinfo=ops.JST), "deadline": date(2099, 1, 10),
          "now": datetime(2026, 12, 16, tzinfo=timezone.utc)}
    plan = ops.build_publish_plan(ep, **kw)
    assert plan["kind"] == ops.PLAN_KIND and plan["errors"] == []
    assert [i["file"] for i in plan["items"]] == ["x_投稿用.mp4", "s1.mp4"]
    assert plan["items"][0]["tags"] == ["書道", "対談"] and "| 本編 |" in plan["markdown"]
    assert ops.build_publish_plan(ep, **kw)["plan_id"] == plan["plan_id"]
    _w(ep / "投稿文.txt", "■ 01 s1.mp4\n【タイトル】\nショート1（直し）\n【説明】\n説明 #書道\n")
    assert ops.build_publish_plan(ep, **kw)["plan_id"] != plan["plan_id"]
    assert not (ep / ops.UPLOAD_LOG_NAME).exists()


def test_publish_plan_cli_and_stop_reasons(ep, capsys):
    _publish_folder(ep)
    rc = ops._cli(["publish-plan", str(ep), "--main-at", "2099-01-01T20:00", "--deadline", "2099-01-10"])
    assert rc == 0 and json.loads((ep / ops.PLAN_NAME).read_text("utf-8"))["plan_id"]
    (ep / "投稿文.txt").unlink()
    _w(ep / "投稿文.txt", "見出しなし")
    assert ops._cli(["publish-plan", str(ep), "--main-at", "2099-01-01T20:00", "--deadline", "2099-01-10"]) == 2
    assert "止めました" in capsys.readouterr().err


# ---------------------------------------------------------------- CLI と台帳の行


def test_cli_update_show_due_set_and_repo_guard(ep, tmp_path, capsys):
    _caption_pack(ep)
    root = tmp_path / "voice"
    assert ops._cli(["update", str(ep), "--voice-root", str(root)]) == 0
    st = json.loads((ep / ops.STATE_NAME).read_text("utf-8"))
    assert st["kind"] == ops.KIND and st["current"] == "caption" and st["voice_root"] == str(root)
    assert ops._cli(["due", str(ep), "字幕の確認", "2026-12-18"]) == 0
    st = ops.load_state(ep)
    assert st["due"] == {"caption": "2026-12-18"} and st["voice_root"] == str(root)  # 声の台帳は引き継ぐ
    assert ops._cli(["set", str(ep), "caption", "済み", "--by", "北原", "--evidence", "e"]) == 0
    assert _status(ops.load_state(ep))["caption"] == "済み"
    assert ops._cli(["set", str(ep), "caption", "済み"]) == 2
    capsys.readouterr()
    assert ops._cli(["show", str(ep)]) == 0 and "字幕の確認: 済み" in capsys.readouterr().out
    assert ops._cli(["update", str(ROOT / "backend")]) == 2  # リポジトリの中には書かない


def test_ledger_rows_follow_config_columns(ep, capsys):
    _caption_pack(ep)
    ops.write_state(ep, ops.build(ep, previous=ops.set_due({}, "caption", "2026-12-18"), now="2026-12-16T10:00"))
    cols = ops.load_config()["columns"]
    row = ops.ledger_row(ops.load_state(ep), cols)
    assert row == {"回": ep.name, "今の工程": "字幕の確認", "誰の番": "美麗・北原・Claude", "締切": "2026-12-18",
                   "ひとこと": "字幕の画面で確かめてください", "更新": "2026-12-16T10:00"}
    assert ops.main(["rows", str(ep)]) == 0
    assert json.loads(capsys.readouterr().out)["head"] == list(cols.values())


# ---------------------------------------------------------------- 画面（Code.js）と backend の約束


def _js_object(src: str, name: str) -> dict:
    m = re.search(r"var " + name + r" = (\{[^;]*\});", src)
    assert m, name
    return json.loads(re.sub(r"(\w+):", r'"\1":', m.group(1)).replace("'", '"'))


def test_code_js_matches_backend_names():
    src = (WEBAPP / "Code.js").read_text(encoding="utf-8")
    assert _js_object(src, "DEFAULT_COLUMNS") == ops.load_config()["columns"]
    assert _js_object(src, "STAGE_NAMES") == ops.STAGE_NAMES
    for const, name in (("STATE", ops.STATE_NAME), ("PLAN", ops.PLAN_NAME), ("OK_FILE", ops.OK_NAME)):
        assert f"var {const} = '{name}';" in src
    assert "'avs.ops_state'" in src and ops.KIND == "avs.ops_state"
    # 投稿・予約の口が無い（記録を残すだけ）
    for banned in ("YouTube.", "UrlFetchApp", "MailApp", "GmailApp"):
        assert banned not in src
    assert set(ops.load_config()["script_properties"]) == set(re.findall(r"getProperty\('([A-Z_]+)'\)", src))


def test_html_pages_exist_for_every_ui():
    src = (WEBAPP / "Code.js").read_text(encoding="utf-8")
    pages = re.findall(r"\[\s*'(\w+)',\s*'[^']+'\s*\]", src)
    assert set(pages) == {"Index", "Publish", "Monthly"}
    for page in pages:
        html = (WEBAPP / f"{page}.html").read_text(encoding="utf-8")
        assert "google.script.run" in html and "function esc(" in html


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い")
def test_code_js_and_page_scripts_parse(tmp_path):
    files = [WEBAPP / "Code.js"]
    for page in ("Index", "Publish", "Monthly"):
        html = (WEBAPP / f"{page}.html").read_text(encoding="utf-8")
        scripts = re.findall(r"<script>(.*?)</script>", html, re.DOTALL)
        assert scripts, page
        out = tmp_path / f"{page}.js"
        out.write_text("\n".join(scripts), encoding="utf-8")
        files.append(out)
    for f in files:
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, timeout=30, check=False)
        assert r.returncode == 0, f"{f.name}: {r.stderr}"


# ---------------------------------------------------------------- gas_deploy への登録


class FakeClient:
    def __init__(self):
        self.calls = []

    def create_project(self, title):
        self.calls.append(("create", title))
        return "NEWSID"

    def put_content(self, sid, files):
        self.calls.append(("put", sid, sorted(f["name"] for f in files)))

    def create_version(self, sid, desc):
        self.calls.append(("version", sid))
        return 1

    def create_deployment(self, sid, version, desc):
        self.calls.append(("deployment", sid, version))
        return "NEWDID"


def test_registry_has_ops_console_with_same_scopes_as_caption_review():
    entry = gd.load_registry()["ops-console"]
    assert entry["account"] == "info@kitahara-birei.com" and entry["kind"] == "webapp"
    src = gd.resolve_source(entry)
    assert src == WEBAPP
    names = {(f["name"], f["type"]) for f in gd.collect_files(src, entry.get("include"))}
    assert names == {("appsscript", "JSON"), ("Code", "SERVER_JS"), ("Index", "HTML"),
                     ("Publish", "HTML"), ("Monthly", "HTML")}
    mine = json.loads((WEBAPP / "appsscript.json").read_text("utf-8"))
    theirs = json.loads((CAPTION_WEBAPP / "appsscript.json").read_text("utf-8"))
    assert set(mine["oauthScopes"]) == set(theirs["oauthScopes"])  # 許可は字幕の画面と同じ組
    assert mine["webapp"] == theirs["webapp"]


def test_create_makes_project_version_and_webapp_deployment():
    entry = dict(gd.load_registry()["ops-console"], scriptId="")
    with pytest.raises(gd.GuardError):  # 権限は全部が新しいので、明示しないと作らない
        gd.create(FakeClient(), entry, say=lambda s: None)
    client = FakeClient()
    assert gd.create(client, entry, dry_run=True, allow_new_scopes=True, say=lambda s: None) is None
    assert client.calls == []
    out = gd.create(client, entry, allow_new_scopes=True, label="git t", say=lambda s: None)
    assert out == {"scriptId": "NEWSID", "deploymentId": "NEWDID"}
    assert [c[0] for c in client.calls] == ["create", "put", "version", "deployment"]
    assert client.calls[1][2] == ["Code", "Index", "Monthly", "Publish", "appsscript"]


def test_create_refuses_existing_and_push_refuses_missing_script_id():
    with pytest.raises(gd.GuardError):
        gd.create(FakeClient(), {"name": "x", "scriptId": "SID", "source": str(WEBAPP)}, say=lambda s: None)
    blank = dict(gd.load_registry()["ops-console"], scriptId="")
    with pytest.raises(gd.GuardError, match="create"):
        gd.push(None, blank, say=lambda s: None)  # type: ignore[arg-type]
    with pytest.raises(gd.GuardError, match="create"):
        gd.deploy(None, blank, say=lambda s: None)  # type: ignore[arg-type]


def test_cli_create_dry_run_needs_no_key(capsys, monkeypatch):
    monkeypatch.delenv(gd.SCRIPT_TOKEN_JSON_ENV, raising=False)
    if gd.load_registry()["ops-console"].get("scriptId"):
        pytest.skip("ops-console はもう作ってある")
    assert gd.main(["create", "ops-console", "--dry-run"]) == 1  # 新しい権限で止まる
    assert gd.main(["create", "ops-console", "--dry-run", "--allow-new-scopes"]) == 0
    assert "dry-run なので作っていません" in capsys.readouterr().out
    assert gd.main(["push", "ops-console", "--dry-run"]) == 1
