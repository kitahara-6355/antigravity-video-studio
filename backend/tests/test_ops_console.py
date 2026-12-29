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
        assert "<?!= include_('Style') ?>" in html  # 見た目は1か所（Style.html）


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
    # 2026-12-25 から正本は gws-apps。ここに残る古い写しを本番へ送らない
    assert gd.resolve_source(entry).as_posix() == "/home/user/gws-apps/ops-console/gas"
    names = {(f["name"], f["type"]) for f in gd.collect_files(WEBAPP, entry.get("include"))}
    assert names == {("appsscript", "JSON"), ("Code", "SERVER_JS"), ("Index", "HTML"),
                     ("Publish", "HTML"), ("Monthly", "HTML"), ("Style", "HTML")}
    mine = json.loads((WEBAPP / "appsscript.json").read_text("utf-8"))
    theirs = json.loads((CAPTION_WEBAPP / "appsscript.json").read_text("utf-8"))
    assert set(mine["oauthScopes"]) == set(theirs["oauthScopes"])  # 許可は字幕の画面と同じ組
    assert mine["webapp"] == theirs["webapp"]


def test_create_makes_project_version_and_webapp_deployment():
    entry = dict(gd.load_registry()["ops-console"], scriptId="", source=str(WEBAPP))
    with pytest.raises(gd.GuardError):  # 権限は全部が新しいので、明示しないと作らない
        gd.create(FakeClient(), entry, say=lambda s: None)
    client = FakeClient()
    assert gd.create(client, entry, dry_run=True, allow_new_scopes=True, say=lambda s: None) is None
    assert client.calls == []
    out = gd.create(client, entry, allow_new_scopes=True, label="git t", say=lambda s: None)
    assert out == {"scriptId": "NEWSID", "deploymentId": "NEWDID"}
    assert [c[0] for c in client.calls] == ["create", "put", "version", "deployment"]
    assert client.calls[1][2] == ["Code", "Index", "Monthly", "Publish", "Style", "appsscript"]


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


# ---------------------------------------------------------------- 今日の画面（home・saveReply）。シートと Drive は偽物


CASE_HEAD = ["番号", "受付日", "案件", "美麗さんのやること", "完了日", "状態", "次の一手（誰が）", "克洋さんのやること"]


def _home_world(replies=()):
    def d(s):
        return {"$d": s + "+09:00"}

    cases = [
        CASE_HEAD,
        ["B-101", d("2026-12-28T00:00:00"), "見本の抽選", "当選者を決める", d("2027-01-05T00:00:00"), "進行中", "", "名前を聞く https://example.com/a"],
        ["B-102", "2026-12-20", "見本の動画", "なし", "12/21 に延期: 1/9（土）20:00 公開（1/2 は取りやめ）", "進行中（自動）", "", ""],
        ["B-103", "2026-12-20", "終わった件", "見る", "", "完了（12/21）", "", "見る"],
        ["B-104", "2026-12-20", "待ちの件", "返事をする", "", "待ち（自動）", "", ""],
    ]
    tabs = {"案件": cases}
    if replies:
        tabs["画面からの返事"] = [["日時", "番号", "案件", "人", "返事", "ひとこと", "いつまで", "しるし"], *replies]
    office_head = ["受付番号", "受付日時", "入口", "区分", "確からしさ", "確認", "状態", "件", "行き先案", "期限"]
    sns = {
        "投稿予定": [["投稿ID", "顧客ID", "SNS", "予定日時", "タイトル", "状態", "投稿URL", "投稿日時（実際）"],
                 ["P1", "C1", "ショート", d("2027-01-02T18:00:00"), "見本 第1回｜副題 #AI", "投稿済み", "https://example.com/1", d("2027-01-02T18:00:10")],
                 ["P2", "C1", "ショート", d("2027-01-08T18:00:00"), "見本 第2回", "予約済み", "", ""],
                 ["P3", "C1", "ショート", d("2027-01-05T18:00:00"), "出し忘れ", "承認済み", "", ""],
                 ["P4", "C2", "ショート", d("2027-01-08T18:00:00"), "止めた顧客", "予約済み", "", ""]],
        "実績": [["計測日", "投稿ID", "再生・表示", "いいね"], ["", "P1", 10, 0], ["", "P1", 25, 1]],
        "顧客": [["顧客ID", "状態", "月の投稿本数（契約）"], ["C1", "契約中", 12], ["C2", "停止", 8]],
        "チャンネル": [["計測日", "登録者", "長尺の総再生時間（365日・時間）", "Shortsの再生（90日）"], [d("2027-01-06T00:30:00"), 3, 0, 500]],
    }
    return {
        "now": "2027-01-06T08:00:00+09:00",
        "sheets": {"C": tabs, "S": sns, "O": {
            "受付台帳": [office_head, ["u1", "2027-01-05 09:00", "Drive", "K99", "", "", "予約", "", "", ""],
                     ["u2", "2027-01-05 09:00", "Drive", "K01", "", "", "済", "", "", ""],
                     ["u3", "2027-01-05 09:00", "Drive", "K05", "", "", "美麗さん確認待ち", "口座振替_2027-01", "", ""]],
            "画面の鍵": [["鍵", "人"], ["k-1", "克洋さん"], ["k-2", "美麗さん"]]}},
        "files": [{"id": "cfg", "name": "運用の画面_設定.json",
                   "json": {"casesSheet": "C", "snsSheet": "S", "officeSheet": "O", "officeUrl": "https://example.com/office"}}],
    }


def _fake_gas(tmp_path, world, fn, *args):
    f = tmp_path / "world.json"
    f.write_text(json.dumps(world, ensure_ascii=False), encoding="utf-8")
    r = subprocess.run(["node", str(WEBAPP.parent / "preview" / "fake_gas.js"), "call", str(f), fn, json.dumps(args)],
                       capture_output=True, text=True, timeout=30, check=True)
    return json.loads(r.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い")
def test_home_collects_what_each_person_does_next(tmp_path):
    home = json.loads(_fake_gas(tmp_path, _home_world(), "home")["value"])
    assert home["problems"] == [] and home["today"] == "2027-01-06"
    got = [(t["who"], t["title"], t["due"], t["url"]) for t in home["tasks"]]
    assert got == [("克洋", "見本の抽選", "2027-01-05", "https://example.com/a"), ("美麗", "見本の抽選", "2027-01-05", ""),
                   ("克洋", "届いた書類・メールを見る", "", "https://example.com/office?k=k-1"),
                   ("美麗", "口座振替の書類を見る", "", "https://example.com/office?k=k-2")]
    assert home["tasks"][0]["body"] == "名前を聞く"  # アドレスは文に出さず、ボタンにする
    assert [(m["title"], m["due"], m["wait"]) for m in home["moving"]] == [("見本の動画", "2027-01-09", False), ("待ちの件", "", True)]
    posts = home["posts"]
    assert [(p["title"], p["late"]) for p in posts["up"]] == [("出し忘れ", True), ("見本 第2回", False)]
    assert [(p["title"], p["views"]) for p in posts["recent"]] == [("見本 第1回", 25)]
    assert (posts["posted"], posts["quota"], posts["channel"]["subs"]) == (1, 12, 3)


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い")
def test_home_shows_katsuhiro_for_records_that_still_say_kitahara(tmp_path):
    # 美麗さんも名字が北原なので、画面には「克洋」と出す（2026-12-23）。前の列名・前の返事・文の中の「北原さん」も読める
    world = _home_world()
    mark = json.loads(_fake_gas(tmp_path, world, "home")["value"])["tasks"][0]["mark"]
    world = _home_world([["2027-01-06T07:00", "B-101:北原", "見本の抽選", "北原", "済んだ", "", "", mark]])
    cases = world["sheets"]["C"]["案件"]
    cases[0][7] = "北原さんのやること"
    cases[2][2:4] = ["北原美麗の動画", "北原さんに渡す"]
    home = json.loads(_fake_gas(tmp_path, world, "home")["value"])
    assert home["people"] == ["克洋", "美麗"] and [t["key"] for t in home["done"]] == ["B-101:克洋"]
    assert [(t["title"], t["body"]) for t in home["tasks"] if t["key"] == "B-102:美麗"] == [("北原美麗の動画", "克洋さんに渡す")]


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い")
def test_home_shows_the_rest_when_one_sheet_is_unreadable(tmp_path):
    world = _home_world()
    del world["sheets"]["S"]
    home = json.loads(_fake_gas(tmp_path, world, "home")["value"])
    assert home["problems"] == ["投稿"] and home["posts"] is None and len(home["tasks"]) == 4
    empty = json.loads(_fake_gas(tmp_path, {**world, "files": []}, "home")["value"])
    assert empty["ready"] is False and empty["tasks"] == [] and empty["problems"] == []


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い")
def test_reply_is_appended_undone_and_expires_when_the_task_changes(tmp_path):
    mark = json.loads(_fake_gas(tmp_path, _home_world(), "home")["value"])["tasks"][1]["mark"]
    out = _fake_gas(tmp_path, _home_world(), "saveReply", "B-101:美麗", "済んだ", "", 1, mark)
    assert out["value"] is True and out["sheets"]["C"]["案件"][1][3] == "当選者を決める"  # 元の行は変えない
    row = out["sheets"]["C"]["画面からの返事"][1]
    assert row == ["2027-01-06T08:00", "B-101:美麗", "見本の抽選", "美麗", "済んだ", "", "", mark]

    def titles(*rows):
        home = json.loads(_fake_gas(tmp_path, _home_world(rows), "home")["value"])
        return [[t["key"] for t in home[k] if t["who"] == "美麗" and t["from"] == "案件"] for k in ("tasks", "done", "later")]

    key = "B-101:美麗"
    assert titles(row) == [[], [key], []]
    assert titles(row, [*row[:4], "取り消し", "", "", mark]) == [[key], [], []]
    assert titles([*row[:7], "古い"]) == [[key], [], []]  # 中身が変わったら、もう一度出す
    assert titles([*row[:4], "あとで", "", "2027-01-07", mark]) == [[], [], [key]]
    assert titles([*row[:4], "あとで", "", "2027-01-06", mark]) == [[key], [], []]
    for bad in (("B-999:美麗", "済んだ"), ("B-101:だれか", "済んだ"), ("office:克洋", "済んだ"), (key, "消す"), (key, "ひとこと")):
        assert "error" in _fake_gas(tmp_path, _home_world(), "saveReply", *bad, "", 1, mark)


class _LiveClient:
    """今の中身と、公開中の版の中身を別々に持つ相手。"""
    def __init__(self, head, live):
        self.head, self.live, self.calls = head, live, []

    def get_content(self, sid, version=None):
        return self.live if version else self.head

    def deployed_version(self, sid, did):
        return 3

    def put_content(self, sid, files):
        self.calls.append("put")

    def create_version(self, sid, desc):
        self.calls.append("version")
        return 4

    def update_deployment(self, sid, did, version, desc):
        self.calls.append(("deploy", version))


def test_deploy_after_a_push_still_moves_the_public_version(tmp_path):
    """先に push だけしてあると送る物は無い。それでも公開が古い版なら上げる（黙って終わらない）。"""
    (tmp_path / "appsscript.json").write_text("{}", encoding="utf-8")
    (tmp_path / "Code.js").write_text("new", encoding="utf-8")
    entry = {"name": "x", "scriptId": "SID", "deploymentId": "DID", "source": str(tmp_path)}
    now = gd.collect_files(tmp_path)
    old = [{**f, "source": "old"} if f["name"] == "Code" else f for f in now]

    client = _LiveClient(now, old)
    assert gd.deploy(client, entry, dry_run=True, say=lambda s: None) is None and client.calls == []
    assert gd.deploy(client, entry, say=lambda s: None) == 4
    assert client.calls == ["version", ("deploy", 4)]

    same = _LiveClient(now, now)
    assert gd.deploy(same, entry, say=lambda s: None) is None and same.calls == []
