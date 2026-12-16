"""形B 向けの「人ごと・お客様ごと」の分け方（tenancy）と、スタジオの記録を読む MCP サーバー（段取り11の一部）。

データはすべて合成（お客様「合成書院」「別書院」、人「編集A」「編集B」）。外には出ない・AI を呼ばない。
確かめること:
- 置き場は1か所で決まり、あるお客様の処理で別のお客様の記録には出られない（名前の形・..・リンク・行の customer）
- お客様をまたぐ月1の分析は、名前を外した集計だけ
- MCP の initialize → tools/list → tools/call を標準入出力の模擬でやり取りし、答えの形が合う。書く道具は無い
"""
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import mcp_server
import pytest
from council import __main__ as council_cli
from council import core
from soul import monthly, taste_karte, tenancy
from soul import voice_ledger as vl

REPO = Path(__file__).resolve().parents[2]
A, B = "合成書院", "別書院"


def _ev(i, by, kind, at, customer=A, episode="回1", **kw):
    return vl.Event(id=f"{customer}-{by}-{i}", at=at, by=by, kind=kind, customer=customer, episode=episode, **kw)


def _voices():
    return [
        _ev(1, "編集A", "fix", "2026-12-10T10:00:00+09:00", cap=3, text="えっと、そうです", fix="そうです"),
        _ev(2, "編集A", "keep", "2026-12-10T10:00:30+09:00", cap=4, text="はい"),
        _ev(3, "編集A", "pick", "2026-12-10T10:01:00+09:00", text="サムネはどれにしますか", fix="笑顔の2人",
            about="thumb", extra={"q": "thumb", "option": "o1"}),
        _ev(4, "編集B", "pick", "2026-12-10T11:00:00+09:00", text="サムネはどれにしますか", fix="笑顔の2人",
            about="thumb", extra={"q": "thumb", "option": "o1"}),
        _ev(5, "編集A", "comment", "2026-12-10T10:02:00+09:00", note="字が小さい", about="画面"),
        _ev(1, "編集C", "fix", "2026-12-11T09:00:00+09:00", customer=B, episode="回9", cap=1, text="秘密の字",
            fix="別の秘密"),
    ]


@pytest.fixture
def soul(tmp_path):
    """合成の記録の置き場: 2つのお客様の声・A の評議会・A の回のフォルダ（確認の控えと state.json）。"""
    root = tmp_path / "soul"
    t = tenancy.Tenancy(root)
    vl.append(t.voice_root(), _voices())
    result = {"kind": "title", "kept": ["t1"], "dropped": ["t2"], "decided_by": "人（評議会は絞るだけ）",
              "candidates": [{"rank": 1, "key": "t1", "label": "", "text": "案1", "total": 21.0, "kept": True,
                              "why": "合計 21.0 で 1 番目", "scores": []},
                             {"rank": 2, "key": "t2", "label": "", "text": "案2", "total": 12.0, "kept": False,
                              "why": "合計 12.0 で 2 番目", "scores": []}]}
    core.record(t.council_dir(A), result, episode="回1")
    ep = t.episode_dir(A, "回1")
    ep.mkdir(parents=True)
    sheet = {"captions": [{"i": 3, "s": 1.0, "e": 2.0, "t": "えっと、そうです"}, {"i": 4, "s": 2.0, "e": 3.0, "t": "はい"},
                          {"i": 5, "s": 3.0, "e": 4.0, "t": "まだ"}],
             "flags": [{"i": 3, "why": "聞き直し", "options": [{"t": "そうです"}]}, {"i": 5, "why": "機械が疑う", "options": []}],
             "cuts": [{"id": "cut1", "s": 9.0, "e": 12.0, "rec": "ask", "why": "カット候補: 撮り直す前のオープニング"}]}
    (ep / "review_sheet.json").write_text(json.dumps(sheet, ensure_ascii=False), encoding="utf-8")
    state = {"date": "2026-12-10", "days": 8, "versions": 3, "to_check": 2, "work_minutes": {"編集A": 12},
             "steps": [{"id": "export", "label": "書き出し", "done": True, "at": "2026-12-12"}]}
    (ep / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return root


# ---- 名前の形と置き場 ----

@pytest.mark.parametrize("bad", ["", " 合成", "合成 ", "a/b", "a\\b", "..", "../別書院", ".隠し", "_all", "a:b",
                                 "改\n行", "x" * 65, 3, None])
def test_unsafe_names_are_refused_not_rewritten(bad):
    with pytest.raises(tenancy.TenancyError):
        tenancy.safe_name(bad)


def test_safe_names_keep_japanese_and_unify_the_form():
    assert tenancy.safe_name("合成書院") == "合成書院"
    assert tenancy.safe_name("が") == "が"  # 見た目が同じ名前は同じフォルダ


def test_root_inside_the_public_repo_is_refused():
    with pytest.raises(tenancy.TenancyError):
        tenancy.Tenancy(REPO / "tmp_soul")


def test_one_place_decides_every_record_path(tmp_path):
    t = tenancy.Tenancy(tmp_path)
    assert t.voice_path(A, "編集A") == tmp_path / "voice" / A / "編集A.jsonl"
    assert t.voice_path(A, "編集A") == vl.ledger_path(t.voice_root(), A, "編集A")  # 前からの台帳と同じ形
    assert t.karte_path(A, "編集A") == tmp_path / "karte" / A / "編集A.json"
    assert t.council_log(A) == tmp_path / "council" / A / core.LOG_NAME
    assert t.monthly_dir(A) == tmp_path / "monthly" / A
    assert t.across_dir() == tmp_path / "monthly" / tenancy.ACROSS
    assert t.episode_dir(A, "回1") == tmp_path / "episodes" / A / "回1"
    with pytest.raises(tenancy.TenancyError):
        t.voice_path(A, "../../別書院/編集C")


def test_pinned_customer_cannot_reach_another_customer(tmp_path):
    t = tenancy.Tenancy(tmp_path, A)
    assert t.resolve_customer(None) == A
    assert t.customers() == [A]
    with pytest.raises(tenancy.TenancyError, match="ほかのお客様"):
        t.voice_path(B, "編集C")
    with pytest.raises(tenancy.TenancyError):
        t.across_dir()


def test_guard_stops_dotdot_and_links_out_of_the_customer(tmp_path, soul):
    t = tenancy.Tenancy(soul)
    with pytest.raises(tenancy.TenancyError):
        t.guard(t.base("voice", A) / ".." / B / "編集C.jsonl", A)
    # A のフォルダの中から B の台帳を指すリンク
    link = t.base("voice", A) / "編集Z.jsonl"
    os.symlink(t.voice_path(B, "編集C"), link)
    with pytest.raises(tenancy.TenancyError):
        t.read_voice(A)
    link.unlink()
    # お客様のフォルダそのものがリンク
    os.symlink(t.base("voice", B), soul / "voice" / "第三書院")
    with pytest.raises(tenancy.TenancyError, match="リンク"):
        t.read_voice("第三書院")


def test_lines_of_another_customer_inside_the_folder_are_not_read(soul):
    t = tenancy.Tenancy(soul)
    stray = vl.Event(id="stray", at="2026-12-12T00:00:00+09:00", by="編集A", kind="comment", customer=B, note="迷子")
    with t.voice_path(A, "編集A").open("a", encoding="utf-8") as fh:
        fh.write(stray.to_json() + "\n")
    got = t.read_voice(A, "編集A")
    assert got and all(e.customer == A for e in got)
    assert "stray" not in {e.id for e in got}
    assert {e.customer for e in t.read_voice(B)} == {B}


def test_voice_append_can_be_held_to_one_customer(tmp_path):
    t = tenancy.Tenancy(tmp_path)
    evs = _voices()
    with pytest.raises(ValueError, match="ほかのお客様"):
        vl.append(t.voice_root(), evs, customer=A)
    assert not (tmp_path / "voice").exists(), "止めたのに一部を書いた"
    r = vl.append(t.voice_root(), [e for e in evs if e.customer == A], customer=A)
    assert r["added"] == 5
    assert vl.append(t.voice_root(), evs)["added"] == 1  # 省けば今までどおり（声ごとの置き場へ）


def test_taste_karte_cli_uses_the_karte_place(soul, capsys):
    t = tenancy.Tenancy(soul)
    assert taste_karte.main(["build", "--soul-root", str(soul), "--customer", A, "--who", "編集A",
                             "--today", "2026-12-16"]) == 0
    karte = json.loads(t.karte_path(A, "編集A").read_text(encoding="utf-8"))
    assert (karte["customer"], karte["person"], karte["source"]["events"]) == (A, "編集A", 4)
    assert taste_karte.main(["build", "--soul-root", str(soul), "--who", "編集A"]) == 1  # お客様が要る


def test_council_cli_records_into_the_customer_place(tmp_path, capsys):
    cands = tmp_path / "cands.json"
    cands.write_text(json.dumps({"kind": "title", "candidates": [{"key": f"t{i}", "text": f"案{i}"} for i in range(4)]},
                                ensure_ascii=False), encoding="utf-8")
    root = tmp_path / "soul"
    assert council_cli.main(["rank", str(cands), "--soul-root", str(root), "--customer", A, "--episode", "回2"]) == 0
    assert [r["episode"] for r in tenancy.Tenancy(root).read_council(A)] == ["回2"]
    assert council_cli.main(["rank", str(cands), "--soul-root", str(root), "--customer", "../別書院"]) == 1
    assert council_cli.main(["rank", str(cands), "--soul-root", str(root)]) == 1  # お客様が要る


# ---- 月1の分析: お客様をまたぐときは名前を外す ----

def test_monthly_will_not_mix_customers_with_names(soul):
    root = tenancy.Tenancy(soul).voice_root()
    with pytest.raises(ValueError, match="--across"):
        monthly.build(root, "2026-12")
    assert monthly.build(root, "2026-12", customer=A)["people"]


def test_across_customers_shows_only_nameless_totals(soul, tmp_path):
    root = tenancy.Tenancy(soul).voice_root()
    rep = monthly.across(root, "2026-12")
    o = rep["overall"]
    assert (o["customers"], o["people"], o["voices"]) == (2, 3, 6)
    assert rep["people_spread"]["count"]["values"] == [1, 1, 4]  # 名前を外して小さい順
    assert rep["episodes_spread"] is None  # 回の実績が少ないので出さない
    text = json.dumps(rep, ensure_ascii=False) + monthly.across_markdown(rep)
    for secret in (A, B, "編集A", "編集B", "編集C", "回1", "回9", "秘密", "字が小さい", "合成書院-編集A-1"):
        assert secret not in text, f"お客様をまたぐ集計に {secret} が出た"
    files = monthly.write_across(rep, tmp_path / "out")
    assert set(files) == {"across.json", "across.md"}


def test_shareable_hides_spread_of_small_groups():
    rep = {"month": "2026-12", "overall": {"voices": 3, "decisions": 2, "kinds": {"直した": 2}, "people": 2,
                                           "episodes": [], "episodes_with_minutes": 0, "episodes_within_target": None},
           "people": [{"count": 2, "person": "編集A"}, {"count": 1, "person": "編集B"}],
           "proposals": [{"target": "画面", "why": "編集Aさんの取り消し", "evidence": ["x"]}]}
    out = monthly.shareable([rep])
    assert out["people_spread"] is None
    assert out["proposals_by_target"] == {"画面": 1}
    assert "編集A" not in json.dumps(out, ensure_ascii=False)


# ---- MCP: 道具 ----

def _tools(soul, customer=None):
    return mcp_server.StudioTools(soul, customer)


def test_tools_are_read_only_and_take_customer_and_person(soul):
    tools = _tools(soul).list_tools()
    names = {t["name"] for t in tools}
    assert names == {"episode_status", "voice_summary", "taste_karte", "council_ranking", "monthly_report",
                     "review_todo", "monthly_across"}
    for t in tools:
        assert t["annotations"]["readOnlyHint"] is True and t["annotations"]["destructiveHint"] is False
        if t["name"] != "monthly_across":
            assert {"customer", "person"} <= set(t["inputSchema"]["properties"])
            assert "customer" in t["inputSchema"]["required"]
    pinned = {t["name"]: t for t in _tools(soul, A).list_tools()}
    assert "monthly_across" not in pinned
    assert "customer" not in pinned["voice_summary"]["inputSchema"]["required"]


def test_voice_summary_and_pick_tally_stay_inside_the_customer(soul):
    got = _tools(soul).call("voice_summary", {"customer": A})
    assert [p["person"] for p in got["people"]] == ["編集A", "編集B"]
    assert got["pick_tally"] == [{"question": "thumb", "title": "サムネはどれにしますか", "answers": {"笑顔の2人": 2},
                                  "n": 2, "episodes": ["回1"]}]
    assert "秘密" not in json.dumps(got, ensure_ascii=False)
    one = _tools(soul).call("voice_summary", {"customer": A, "person": "編集B"})
    assert [p["person"] for p in one["people"]] == ["編集B"]


def test_episode_status_reads_what_is_known_and_says_unknown(soul):
    got = _tools(soul).call("episode_status", {"customer": A, "episode": "回1"})
    ep = got["episodes"][0]
    steps = {s["id"]: s for s in ep["steps"]}
    assert steps["review_sheet"]["state"] == "済"
    assert steps["caption_review"]["state"] == "途中"  # 要確認 2 か所のうち 1 か所
    assert "2 か所のうち 1 か所" in steps["caption_review"]["detail"]
    assert steps["picks"]["state"] == "途中" and steps["council"]["state"] == "済"
    assert ep["recorded_steps"] == [{"id": "export", "label": "書き出し", "state": "済", "at": "2026-12-12",
                                     "from": "state.json"}]
    every = _tools(soul).call("episode_status", {"customer": B})
    assert [e["episode"] for e in every["episodes"]] == ["回9"]
    assert {s["id"]: s["state"] for s in every["episodes"][0]["steps"]}["review_sheet"] == "分からない"


def test_karte_council_monthly_and_review_todo(soul):
    t = _tools(soul)
    k = t.call("taste_karte", {"customer": A, "person": "編集A"})
    assert k["from"] == "built_now" and k["karte"]["person"] == "編集A" and "好みカルテ" in k["text"]
    assert not tenancy.Tenancy(soul).karte_path(A, "編集A").exists(), "見るだけの道具が書いた"
    c = t.call("council_ranking", {"customer": A})
    assert c["total_runs"] == 1 and c["runs"][0]["kept"] == ["t1"]
    assert [x["key"] for x in c["runs"][0]["candidates"]] == ["t1", "t2"]
    assert t.call("council_ranking", {"customer": B})["runs"] == []
    m = t.call("monthly_report", {"customer": A, "month": "2026-12", "person": "編集A"})
    assert [p["person"] for p in m["report"]["people"]] == ["編集A"]
    assert m["report"]["overall"]["episodes"][0]["work_minutes_total"] == 12  # state.json の回の実績
    r = t.call("review_todo", {"customer": A, "episode": "回1"})
    assert r["count"] == 2 and r["items"][0] == {"i": 3, "s": 1.0, "e": 2.0, "text": "えっと、そうです",
                                                 "why": "聞き直し", "options": ["そうです"]}
    assert r["cuts"][0]["id"] == "cut1"
    assert t.call("review_todo", {"customer": B, "episode": "回9"})["available"] is False
    across = t.call("monthly_across", {"month": "2026-12"})
    assert across["overall"]["customers"] == 2


@pytest.mark.parametrize("args", [
    {"customer": "../別書院"},
    {"customer": A, "person": "../別書院/編集C"},
    {"customer": A, "episode": "../../voice"},
    {"customer": A, "unknown": 1},
    {},
])
def test_bad_arguments_are_refused(soul, args):
    with pytest.raises(mcp_server.ToolError):
        _tools(soul).call("episode_status", args)


def test_pinned_server_refuses_other_customers(soul):
    t = _tools(soul, A)
    assert [p["person"] for p in t.call("voice_summary", {})["people"]] == ["編集A", "編集B"]
    with pytest.raises(mcp_server.ToolError, match="ほかのお客様"):
        t.call("voice_summary", {"customer": B})
    with pytest.raises(mcp_server.ToolError):
        t.call("monthly_across", {"month": "2026-12"})


# ---- MCP: 標準入出力の JSON-RPC ----

def _talk(server, messages):
    raw = "".join((m if isinstance(m, str) else json.dumps(m, ensure_ascii=False)) + "\n" for m in messages)
    out = io.StringIO()
    server.serve(io.StringIO(raw), out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def _session(customer=None):
    return [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "voice_summary", "arguments": {"customer": customer or A, "person": "編集A"}}},
    ]


def test_initialize_list_and_call_over_stdio(soul):
    server = mcp_server.StdioMCPServer(_tools(soul))
    replies = _talk(server, _session() + [
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "voice_summary",
                                                                     "arguments": {"customer": "../別書院"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "resources/write"},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "delete_everything", "arguments": {}}},
        "{これは JSON ではない",
        {"jsonrpc": "2.0", "id": 7, "method": "ping"},
    ])
    assert server.initialized
    assert [r.get("id") for r in replies] == [1, 2, 3, 4, 5, 6, None, 7]  # 通知には答えない
    init = replies[0]["result"]
    assert init["protocolVersion"] == "2025-06-18"
    assert init["capabilities"] == {"tools": {"listChanged": False}}
    assert init["serverInfo"]["name"] == mcp_server.SERVER_NAME
    tools = replies[1]["result"]["tools"]
    assert all({"name", "description", "inputSchema"} <= set(t) for t in tools)
    call = replies[2]["result"]
    assert call["isError"] is False and call["content"][0]["type"] == "text"
    assert json.loads(call["content"][0]["text"]) == call["structuredContent"]
    assert call["structuredContent"]["people"][0]["person"] == "編集A"
    assert replies[3]["result"]["isError"] is True and "止めました" in replies[3]["result"]["content"][0]["text"]
    assert replies[4]["error"]["code"] == mcp_server.METHOD_NOT_FOUND
    assert replies[5]["error"]["code"] == mcp_server.INVALID_PARAMS
    assert replies[6]["error"]["code"] == mcp_server.PARSE_ERROR
    assert replies[7]["result"] == {}


def test_unknown_protocol_version_gets_the_newest_one(soul):
    server = mcp_server.StdioMCPServer(_tools(soul))
    r = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}})
    assert r["result"]["protocolVersion"] == mcp_server.PROTOCOL_VERSIONS[0]
    assert server.handle({"jsonrpc": "1.0", "id": 2, "method": "ping"})["error"]["code"] == mcp_server.INVALID_REQUEST


def test_stdio_process_end_to_end(soul):
    """本物の起動口（python -m backend.mcp_server --stdio --no-sdk）を、標準入出力だけでやり取りする。"""
    msgs = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in _session(B))
    env = {k: v for k, v in os.environ.items() if k != mcp_server.SOUL_ROOT_ENV}
    proc = subprocess.run([sys.executable, "-m", "backend.mcp_server", "--stdio", "--no-sdk", "--root", str(soul),
                           "--customer", A], input=msgs, capture_output=True, text=True, cwd=REPO, env=env, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    replies = [json.loads(line) for line in proc.stdout.splitlines()]  # 標準出力は JSON-RPC だけ
    assert [r["id"] for r in replies] == [1, 2, 3]
    assert "monthly_across" not in {t["name"] for t in replies[1]["result"]["tools"]}
    assert replies[2]["result"]["isError"] is True  # A に固定したサーバーで B を聞いた
    none = subprocess.run([sys.executable, "-m", "backend.mcp_server", "--stdio", "--no-sdk"], input="",
                          capture_output=True, text=True, cwd=REPO, env=env, timeout=30, check=False)
    assert none.returncode == 2 and "AVS_SOUL_ROOT" in none.stderr
