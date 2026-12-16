"""生の声の記録（人ごと・お客様ごとに消さずに足す）。

2026-12-16 北原さん: 利用者の生の声を貯める仕組みを上野さんの回から入れる。1回学習させたら
記録が消えた反省（D-44）から、声は追記だけにし、取り消しも1件として足す。
"""
import json

import pytest
from soul import voice_ledger as vl

HEAD = vl.VOICE_HEAD


def _row(rid, by, op, mark, *, customer="美麗書院", episode="上野さんの回 v1", at="2026-12-16T07:30:00+09:00"):
    payload = {"type": "mark", "id": rid, "at": at, "by": by, "customer": customer, "episode": episode, "op": op,
               "mark": mark, "markId": f"c{mark.get('cap', 0)}"}
    kind = vl.KINDS[vl.classify(op, mark)]
    return [rid, at, by, customer, episode, kind, mark.get("cap", ""), mark.get("text", ""), mark.get("fix", ""),
            mark.get("note", ""), json.dumps(payload, ensure_ascii=False)]


def _comment(rid, by, text, about="音楽"):
    payload = {"type": "comment", "id": rid, "at": "2026-12-16T08:00:00+09:00", "by": by, "customer": "美麗書院",
               "episode": "上野さんの回 v1", "text": text, "about": about}
    return [rid, payload["at"], by, "美麗書院", payload["episode"], "ひとこと", "", "", "", text,
            json.dumps(payload, ensure_ascii=False)]


@pytest.mark.parametrize("op,mark,kind", [
    ("delete", {}, "undo"),
    ("set", {"cut": True, "state": "fixed"}, "cut"),
    ("update", {"state": "ok", "note": "カット候補を残す: OK の後"}, "keep_cut"),
    ("set", {"state": "ok"}, "keep"),
    ("set", {"state": "fixed", "fix": "上野先生"}, "fix"),
    ("set", {"state": "fixed", "fix": "  "}, "mark"),
    ("set", {"state": "open"}, "mark"),
])
def test_classify(op, mark, kind):
    assert vl.classify(op, mark) == kind


def test_rows_go_to_person_and_customer_files(tmp_path):
    rows = [HEAD,
            _row("v1", "北原", "set", {"cap": 12, "text": "うえの", "fix": "上野", "state": "fixed"}),
            _row("v2", "美麗", "set", {"cap": 40, "state": "ok", "text": "はい"}),
            _comment("v3", "美麗", "OP の曲はもう少し明るい方が好き")]
    r = vl.append(tmp_path, vl.rows_to_events(rows))
    assert r["added"] == 3
    assert (tmp_path / "美麗書院" / "北原.jsonl").exists()
    assert len(vl.read(tmp_path / "美麗書院" / "美麗.jsonl")) == 2


def test_append_never_duplicates_or_rewrites(tmp_path):
    rows = [HEAD, _row("v1", "北原", "set", {"cap": 1, "fix": "a", "state": "fixed"})]
    vl.append(tmp_path, vl.rows_to_events(rows))
    path = tmp_path / "美麗書院" / "北原.jsonl"
    before = path.read_text(encoding="utf-8")
    # 同じシートをもう一度読み、取り消しの操作が足された
    rows.append(_row("v2", "北原", "delete", {"cap": 1}))
    r = vl.append(tmp_path, vl.rows_to_events(rows))
    assert r == {"added": 1, "known": 1, "files": {str(path): 1}}
    after = path.read_text(encoding="utf-8")
    assert after.startswith(before)  # 前の行はそのまま（追記だけ）
    assert [e.kind for e in vl.read(path)] == ["fix", "undo"]


def test_broken_json_column_falls_back_to_visible_columns(tmp_path):
    row = ["v9", "2026-12-16", "美麗", "美麗書院", "上野さんの回 v1", "直した", "7", "まなぶ", "学ぶ", "", "{壊れた"]
    ev = vl.rows_to_events([HEAD, row])[0]
    assert (ev.kind, ev.cap, ev.text, ev.fix) == ("fix", 7, "まなぶ", "学ぶ")


def test_rows_without_id_are_skipped_and_missing_person_stops():
    assert vl.rows_to_events([HEAD, ["", "", "北原"] + [""] * 8]) == []
    with pytest.raises(ValueError):
        vl.rows_to_events([HEAD, ["v1", "2026-12-16", "", "美麗書院", "", "直した", "", "", "", "", ""]])


def test_backfill_from_marks_is_idempotent(tmp_path):
    marks = [{"id": "c3", "cap": 3, "text": "あ", "fix": "亜", "state": "fixed", "at": "2026-12-08T10:00:00Z",
              "by": "kZ3abcdefghijklmnop"},
             {"id": "c9", "cap": 9, "state": "fixed", "cut": True, "cutTo": 14, "by": "美麗"}]
    evs = vl.marks_to_events(marks, by="北原", episode="上野さんの回 v1", day="2026-12-08")
    assert [e.by for e in evs] == ["北原", "美麗"]  # 利用者の番号は渡された名前に替える
    assert evs[1].kind == "cut" and evs[1].extra["cutTo"] == 14
    assert vl.append(tmp_path, evs)["added"] == 2
    assert vl.append(tmp_path, vl.marks_to_events(marks, by="北原", episode="上野さんの回 v1",
                                                  day="2026-12-08"))["added"] == 0


def test_root_inside_repo_is_refused():
    with pytest.raises(ValueError, match="リポジトリの中"):
        vl.append(vl.REPO / "backend" / "data" / "voice", [])


def test_summary_per_person(tmp_path):
    rows = [HEAD,
            _row("v1", "美麗", "set", {"cap": 1, "text": "a", "fix": "b", "state": "fixed"}),
            _row("v2", "美麗", "set", {"cap": 2, "state": "ok"}),
            _row("v3", "美麗", "set", {"cap": 3, "state": "ok"}),
            _row("v4", "美麗", "set", {"cap": 4, "cut": True, "state": "fixed"}),
            _comment("v5", "美麗", "サムネの顔はもっと笑顔がいい", about="サムネ")]
    vl.append(tmp_path, vl.rows_to_events(rows))
    s = vl.summarize(vl.read_all(tmp_path, person="美麗"))
    p = s["people"][0]
    assert p["count"] == 5 and p["fix_rate"] == pytest.approx(0.333) and p["cut_rate"] == 1.0
    assert p["recent_fixes"] == [{"episode": "上野さんの回 v1", "cap": 1, "from": "a", "to": "b"}]
    assert p["comments"][0]["about"] == "サムネ"
    assert "美麗" in vl._format(s)


def test_cli_add_and_summary(tmp_path, capsys):
    rows = tmp_path / "rows.json"
    rows.write_text(json.dumps({"values": [HEAD, _comment("v1", "北原", "字幕の画面は見やすい", about="画面")]},
                               ensure_ascii=False), encoding="utf-8")
    root = tmp_path / "voice"
    assert vl.main(["add", str(rows), "--root", str(root)]) == 0
    assert vl.main(["summary", "--root", str(root)]) == 0
    assert "字幕の画面は見やすい" in capsys.readouterr().out


def test_pick_and_scene_payloads(tmp_path):
    rows = [vl.VOICE_HEAD,
            ["p1", "", "美麗", "美麗書院", "上野さんの回", "選んだ", "", "", "", "",
             json.dumps({"type": "pick", "id": "p1", "at": "2026-12-17T08:00:00Z", "by": "美麗", "q": "thumb",
                         "qTitle": "サムネはどれにしますか", "option": "a", "optionLabel": "笑顔", "note": ""})],
            ["p2", "", "美麗", "美麗書院", "上野さんの回", "選んだ", "", "", "", "",
             json.dumps({"type": "pick", "id": "p2", "at": "2026-12-17T08:01:00Z", "by": "美麗", "q": "thumb",
                         "qTitle": "サムネはどれにしますか", "option": "b", "optionLabel": "書く手", "note": "手がいい"})],
            ["s1", "", "美麗", "美麗書院", "上野さんの回", "直したい場面", "", "", "", "",
             json.dumps({"type": "scene", "id": "s1", "at": "2026-12-17T08:02:00Z", "by": "美麗", "op": "set",
                         "sceneId": "sabc12", "scene": {"t": 12.5, "cap": 3, "text": "こんにちは", "note": "顔を明るく"}})],
            ["s2", "", "美麗", "美麗書院", "上野さんの回", "直したい場面", "", "", "", "",
             json.dumps({"type": "scene", "id": "s2", "at": "2026-12-17T08:03:00Z", "by": "美麗", "op": "set",
                         "sceneId": "sdef34", "scene": {"t": 80, "note": "ここは切りたい"}})],
            ["s3", "", "美麗", "美麗書院", "上野さんの回", "取り消し", "", "", "", "",
             json.dumps({"type": "scene", "id": "s3", "at": "2026-12-17T08:04:00Z", "by": "美麗", "op": "delete",
                         "sceneId": "sdef34", "scene": {"t": 80, "note": "ここは切りたい"}})]]
    evs = vl.rows_to_events(rows)
    assert [e.kind for e in evs] == ["pick", "pick", "scene", "scene", "undo"]
    assert evs[1].fix == "書く手" and evs[1].text == "サムネはどれにしますか" and evs[1].about == "thumb"
    assert evs[2].cap == 3 and evs[2].extra["t"] == 12.5
    vl.append(tmp_path, evs)
    p = vl.summarize(vl.read_all(tmp_path))["people"][0]
    assert p["picks"] == [{"episode": "上野さんの回", "question": "サムネはどれにしますか", "choice": "書く手", "note": "手がいい"}]
    assert [s["note"] for s in p["scenes"]] == ["顔を明るく"]  # 取り消した場面は出ない
    assert "選んだ: サムネはどれにしますか → 書く手" in vl._format(vl.summarize(evs))
