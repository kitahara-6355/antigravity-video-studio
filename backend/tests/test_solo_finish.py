"""美麗さんが1人でショートを仕上げる流れ（段取り8・backend/solo_finish）。

小さな作り物の回のフォルダで plan → 作り物の答えを生の声の記録に入れる → apply → render（命令の形だけ）→ status。
外部には接続しない。ffmpeg も実行しない（静止画は作り物、書き出しは命令を作るだけ）。
"""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from backend.program_package import shorts as sh
from backend.solo_finish import __main__ as cli
from backend.solo_finish import apply as ap
from backend.solo_finish import folder as fd
from backend.solo_finish import plan as pl
from backend.solo_finish import render as rd
from backend.solo_finish import status as st
from backend.soul import voice_ledger as vl

JST = timezone(timedelta(hours=9))
EP = "作り物の回"


def _segs():
    # 100秒から 3秒しゃべって 2秒あく、を 24 回（220秒まで）
    return [{"start": 100.0 + 5 * i, "end": 103.0 + 5 * i, "text": f"せりふ{i}", "speaker": "SPEAKER_00"}
            for i in range(24)]


def _jpg(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (32, 18), (200, 180, 190)).save(path)
    return str(path)


def _scene(key, a, b, hook, catch, titles=None, still=True, folder=None):
    c = {"key": key, "parts": [[a, b]], "hook": hook, "catch": catch, "body": [f"{key} の説明"], "tags": ["#書道"]}
    if titles:
        c["titles"] = titles
    if still:
        c["still"] = f"stills_in/{key}.jpg"
        _jpg(folder / c["still"])
    return c


@pytest.fixture()
def episode(tmp_path):
    f = tmp_path / "ep"
    f.mkdir()
    (f / "x.subtitles.json").write_text(json.dumps({"segments": _segs()}, ensure_ascii=False), encoding="utf-8")
    shorts = {"shorts": [
        {"key": "S1", "candidates": [
            _scene("a", 100.0, 133.0, "実績", ["一行目A", "二行目A"], ["タイトル案A"], folder=f),
            _scene("b", 140.0, 168.0, "失敗談", ["一行目B", "二行目B"], folder=f),
            _scene("c", 170.0, 198.0, "格言", ["一行目C", "二行目C"], folder=f),
            _scene("d", 100.0, 218.0, "実績", ["長すぎる", "場面"], folder=f),  # 詰めても60秒超え: 評議会が外す
        ]},
        {"key": "S2", "candidates": [
            _scene("a", 120.0, 150.0, "意外な事実", ["一行目E", "二行目E"], folder=f),
            _scene("b", 150.0, 178.0, "格言", ["一行目F", "二行目F"], folder=f),
        ]},
        {"key": "S3", "candidates": [_scene("a", 100.0, 120.0, "実績", ["1つだけ", "の候補"], folder=f)]},
    ]}
    (f / fd.CANDIDATES).write_text(json.dumps(shorts, ensure_ascii=False), encoding="utf-8")
    thumbs = {"questions": [
        {"id": f"thumb_{side}", "kind": "image", "title": "…",
         "options": [{"key": f"{side[0]}{i}", "label": f"{i}", "path": _jpg(f / f"thumbs/{side}_{i}.jpg"),
                      "t": t} for i, t in enumerate((105.0, 145.0, 175.0, 300.0), 1)]}
        for side in ("left", "right")]}
    (f / fd.THUMBS).write_text(json.dumps(thumbs, ensure_ascii=False), encoding="utf-8")
    ep = {"recording": "20261201_作り物", "episode": EP, "person": "美麗", "customer": "美麗書院",
          "names": "書家 北原美麗 × 作り物", "subtitles": "x.subtitles.json", "lock": "r1.lock.json",
          "raw": "raw_concat.mp4", "speaker_side": {"SPEAKER_00": "left"},
          "posts": {"footer": ["▼ 対談の全編はこちら", "{main}"], "tags": ["#Shorts", "#書道"]}}
    (f / fd.EPISODE).write_text(json.dumps(ep, ensure_ascii=False), encoding="utf-8")
    return f


def _no_ffmpeg(cmd):
    raise AssertionError(f"ffmpeg を呼んではいけない: {cmd}")


def _pick(n, qid, option, fix="", at="2026-12-18T10:00:00+09:00"):
    return vl.Event(id=f"v{n}", at=at, by="美麗", kind="pick", episode=EP, text=qid, fix=fix, about=qid,
                    extra={"q": qid, "option": option})


def _q(spec, qid):
    return next(q for q in spec["questions"] if q["id"] == qid)


def test_plan_apply_render_status_の通し(episode, tmp_path):
    voice = tmp_path / "voice"
    assert st.status(episode, [])["stage"] == "plan"

    plan = pl.build(episode, run=_no_ffmpeg)
    spec = json.loads((episode / "solo" / fd.SPEC).read_text(encoding="utf-8"))
    assert [s["key"] for s in plan["shorts"]] == ["S1", "S2"]
    assert plan["skipped"][0]["short"] == "S3"  # 候補が1つでは選べない

    # 場面は評議会で3つに絞る（60秒超えは外す）・外した候補も記録に残る
    scene = _q(spec, "s1_scene")
    assert scene["kind"] == "image" and len(scene["options"]) == 3
    assert "d" not in {o["council_key"] for o in scene["options"]}  # 詰めても60秒に入らない
    log = (episode / "solo" / "council_log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(log) == 2 and "d" in json.loads(log[0])["result"]["dropped"]
    # サムネは場面の中のコマだけ（300秒のコマは入らない）
    left = _q(spec, "s1_thumb_left")
    assert left["kind"] == "image" and {o["key"] for o in left["options"]} == {"l1", "l2", "l3"}
    assert {q["id"] for q in spec["questions"]} >= {"s1_thumb_right", "s2_thumb_left", "s2_thumb_right"}
    # タイトルは共通ルールの text の形・切る強さは slider の形
    title = _q(spec, "s1_title")
    assert title["kind"] == "text" and title["allow_free"] is True
    assert title["options"][0] == {"id": "t1", "text": "タイトル案A", "note": "場面「一行目A／二行目A」の案"}
    assert all(set(o) == {"id", "text", "note"} for o in title["options"])
    cut = _q(spec, "s1_cut")
    assert (cut["kind"], cut["min"], cut["max"], cut["step"], cut["default"], cut["unit"]) == \
        ("slider", 0, 100, 5, 50, "%")
    assert cut["labels"] == {"0": "切らない", "100": "強く切る"}
    assert [p["at"] for p in cut["preview"]] == [0, 25, 50, 75, 100]
    assert cut["preview"][0]["text"] == "約33秒になります"

    # 答えを半分だけ入れる → まだの一覧と、次にすること
    vl.append(voice, [_pick(1, "s1_scene", "b", "一行目B／二行目B"), _pick(2, "s1_title", "t2")])
    events = vl.read_all(voice)
    s = st.status(episode, events)
    assert s["stage"] == "answer" and 1 <= len(s["lines"]) <= 3
    assert s["lines"][0] == "選ぶ画面で、あと 8 つ選んでください。"
    doc = ap.build(episode, events)
    assert [m["question"] for m in doc["missing"]][:3] == ["s1_thumb_left", "s1_thumb_right", "s1_cut"]
    assert not any(it["ready"] for it in doc["shorts"])

    # 残りを入れる（S1 の場面は選び直し・S2 のタイトルは自分で書いた）
    later = "2026-12-18T11:00:00+09:00"
    vl.append(voice, [
        _pick(3, "s1_scene", "a", at=later), _pick(4, "s1_thumb_left", "l1"), _pick(5, "s1_thumb_right", "r1"),
        _pick(6, "s1_cut", "60", "60%"),
        _pick(7, "s2_scene", "a"), _pick(8, "s2_thumb_left", "l2"), _pick(9, "s2_thumb_right", "r3"),
        _pick(10, "s2_title", "free", "自分で／書いた題"), _pick(11, "s2_cut", "0", "0%"),
    ])
    events = vl.read_all(voice)
    assert st.status(episode, events)["stage"] == "apply"
    doc = ap.build(episode, events)
    assert doc["missing"] == []
    s1, s2 = doc["shorts"]
    assert s1["ready"] and s1["scene"]["key"] == "a" and s1["evidence"]["scene"] == "v3"  # 最後の答え
    assert s1["title"]["text"] == _q(spec, "s1_title")["options"][1]["text"] and s1["title"]["from"] == "pick"
    assert s1["thumb"]["left"]["t"] == 105.0 and s1["cut_level"] == 60.0
    assert s1["seconds"] < 33.0 and len(s1["parts"]) > 1  # 間を詰めた（言葉は切らない）
    assert s2["title"] == {"text": "自分で／書いた題", "from": "free", "lines": ["自分で", "書いた題"]}
    assert s2["parts"] == [[120.0, 150.0]] and s2["seconds"] == 30.0  # 強さ 0 は切らない
    assert st.status(episode, events)["stage"] == "render"

    # render: 命令の形だけ（実行しない）と投稿の表の下書き
    calls = []
    main_at = datetime.now(JST).replace(microsecond=0) + timedelta(days=10)
    res = rd.build(episode, runner=calls.append, main_at=main_at, deadline=(main_at + timedelta(days=14)).date())
    assert calls == [] and res["ran"] == []
    assert res["keys"] == ["S1", "S2"]
    assert "-m backend.program_package.shorts " in res["commands"][0] and "--only S1 S2" in res["commands"][0]
    assert "backend.program_package.shorts_kit" in res["commands"][1]
    sspec = json.loads((episode / "solo" / "render" / "shorts_spec.json").read_text(encoding="utf-8"))
    # 既定は額縁。3本に1本だけ縦の試し（2本の回でも1本は試す: 最後の S2）
    assert sspec["layout"] == "frame" and sspec["clips"][1]["title"] == ["自分で", "書いた題"]
    assert [c["layout"] for c in sspec["clips"]] == ["frame", "vertical"]
    assert sspec["trials"] == {"S2": "縦長の試し（3本に1本）"}
    assert "試し: S2 は縦長の試し（3本に1本）" in res["table"]
    assert sspec["posts"]["items"]["S2"]["title"] == "自分で 書いた題"
    assert sspec["post_order"]["order"] == ["S1", "S2"]
    assert "| ショート |" in res["table"] and "投稿はまだしていません" in \
        (episode / "solo" / "投稿の表_下書き.md").read_text(encoding="utf-8")
    assert "木曜8時" in (episode / "solo" / "render" / "commands.txt").read_text(encoding="utf-8")

    # 書き出しができたら最後の段（北原さんが投稿の表を見る）
    out = episode / "solo" / "render" / "out"
    out.mkdir(parents=True)
    for k in ("S1", "S2"):
        (out / f"20261201_作り物_{k}.mp4").write_bytes(b"")
    assert st.status(episode, events)["stage"] == "post"

    # 答えを変えて指示書を作り直したら、前の動画では「できました」と言わない（控えがあれば、変えた1本だけ）
    made = json.loads((episode / "solo" / "render" / "shorts_spec.json").read_text(encoding="utf-8"))
    for c in made["clips"]:
        sh.note_path(out / f"20261201_作り物_{c['key']}.mp4").write_text(
            json.dumps(sh._made_from(made, c)), encoding="utf-8")
    assert st.status(episode, events)["stage"] == "post"
    voice2 = tmp_path / "voice2"
    vl.append(voice2, [_pick(12, "s2_cut", "80", "80%", at="2026-12-19T11:00:00+09:00")])
    changed = events + vl.read_all(voice2)
    assert st.status(episode, changed)["stage"] == "apply"
    doc = ap.build(episode, changed)
    assert st.status(episode, changed)["stage"] == "render" and st._rendered(episode, doc) == ["S1"]
    # 控えを残す前の動画は、指示書より古ければ数えない
    for k in ("S1", "S2"):
        sh.note_path(out / f"20261201_作り物_{k}.mp4").unlink()
        os.utime(out / f"20261201_作り物_{k}.mp4", (1, 1))
    assert st._rendered(episode, doc) == []

    # --run を付けたときだけ命令を流す（流す前に字の形を確かめる）
    fonts = []
    rd.build(episode, run=True, runner=calls.append, fonts=lambda: fonts.append(1))
    assert len(calls) == 2 and fonts == [1]

    # 見た目を1本だけ変えて、その1本だけ出し直す（2026-12-17 上野回の S3 を縦から額縁へ）
    assert rd.set_layouts(episode, {"S2": "frame"}) == ["S2"]
    assert rd.set_layouts(episode, {"S2": "frame"}) == []  # 2回目は変えない
    doc = json.loads((episode / "solo" / fd.INSTRUCTIONS).read_text(encoding="utf-8"))
    s2 = doc["shorts"][1]
    assert s2["layout"] == "frame" and s2["trial"] == "" and "vertical から frame" in s2["notes"][-1]
    calls.clear()
    res = rd.build(episode, run=True, runner=calls.append, fonts=lambda: None, only=["S2"])
    sspec = json.loads((episode / "solo" / "render" / "shorts_spec.json").read_text(encoding="utf-8"))
    assert [c["layout"] for c in sspec["clips"]] == ["frame", "frame"] and sspec["trials"] == {}
    assert res["keys"] == ["S2"] and "--only S2" in res["commands"][0] and len(calls) == 2
    with pytest.raises(fd.SoloError, match="frame か vertical"):
        rd.set_layouts(episode, {"S2": "square"})
    with pytest.raises(fd.SoloError, match="S9"):
        rd.set_layouts(episode, {"S9": "frame"})
    with pytest.raises(fd.SoloError, match="S9"):
        rd.build(episode, only=["S9"])


def test_60秒を超える答えは書き出しに回さず_美麗さんに切る強さを聞き直す(episode, tmp_path):
    shorts = json.loads((episode / fd.CANDIDATES).read_text(encoding="utf-8"))
    shorts["shorts"] = shorts["shorts"][:1]
    shorts["shorts"][0]["candidates"][1]["parts"] = [[140.0, 205.0]]  # 65秒・間を詰めれば60秒に入る（評議会は残す）
    (episode / fd.CANDIDATES).write_text(json.dumps(shorts, ensure_ascii=False), encoding="utf-8")
    plan = pl.build(episode, run=_no_ffmpeg, keep=3)
    spec = json.loads((episode / "solo" / fd.SPEC).read_text(encoding="utf-8"))
    assert "b" in {o["council_key"] for o in _q(spec, "s1_scene")["options"]}
    b = plan["shorts"][0]["scenes"]["b"]
    assert b["seconds"] == 65.0 and b["seconds_tightest"] <= 60
    voice = tmp_path / "voice"
    vl.append(voice, [_pick(1, "s1_scene", "b"), _pick(2, "s1_thumb_left", "l2"), _pick(3, "s1_thumb_right", "r2"),
                      _pick(4, "s1_title", "t1"), _pick(5, "s1_cut", "0")])
    events = vl.read_all(voice)
    doc = ap.build(episode, events)
    assert not doc["shorts"][0]["ready"] and "60秒を超えます" in doc["shorts"][0]["problems"][0]
    s = st.status(episode, events)
    assert s["stage"] == "answer" and "60秒を超えます" in s["lines"][-1]
    assert rd.build(episode)["keys"] == []
    vl.append(voice, [_pick(6, "s1_cut", "80", at="2026-12-18T12:00:00+09:00")])
    assert ap.build(episode, vl.read_all(voice))["shorts"][0]["ready"]


def test_好みカルテで場面の並びが変わり_前の回の切る強さが既定になる(episode):
    karte = {"settings": {"min_records_to_rank": 2},
             "picks": {"s4_scene": {"n": 3, "confidence": 0.8, "numeric": {}, "tags": {"山=格言": 1.0}}}}
    old = [vl.Event(id=f"o{i}", at="2026-11-30", by="美麗", kind="pick", episode="前の回", about="s1_cut",
                    extra={"option": v}) for i, v in enumerate(("70", "80", "75"))]
    plan = pl.build(episode, karte=karte, events=old, run=_no_ffmpeg)
    spec = json.loads((episode / "solo" / fd.SPEC).read_text(encoding="utf-8"))
    assert _q(spec, "s1_scene")["options"][0]["council_key"] == "c"  # 格言の場面が先頭に
    assert _q(spec, "s1_cut")["default"] == 75
    assert plan["karte"] is True
    # カルテが無ければ評議会の順のまま
    pl.build(episode, run=_no_ffmpeg)
    spec2 = json.loads((episode / "solo" / fd.SPEC).read_text(encoding="utf-8"))
    assert _q(spec2, "s1_scene")["options"][0]["council_key"] != "c"


def test_静止画が無ければ完成版から1枚出す命令を使う(episode):
    shorts = json.loads((episode / fd.CANDIDATES).read_text(encoding="utf-8"))
    for c in shorts["shorts"][1]["candidates"]:
        c.pop("still")
    (episode / fd.CANDIDATES).write_text(json.dumps(shorts, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(fd.SoloError, match="完成版"):
        pl.build(episode, run=_no_ffmpeg)
    ep = json.loads((episode / fd.EPISODE).read_text(encoding="utf-8"))
    ep["video"] = "kansei.mp4"
    (episode / "kansei.mp4").write_bytes(b"")
    (episode / fd.EPISODE).write_text(json.dumps(ep, ensure_ascii=False), encoding="utf-8")
    seen = []

    def fake(cmd):
        seen.append(cmd)
        _jpg(Path(cmd[-1]))

    pl.build(episode, run=fake)
    assert len(seen) == 2 and seen[0][0] == "ffmpeg" and "-frames:v" in seen[0]
    assert seen[0][seen[0].index("-ss") + 1] == "135.000"  # 区間の真ん中


def test_切る強さは言葉を切らずに間だけ詰める():
    segs = _segs()
    parts = [(100.0, 113.0)]
    assert fd.tighten(parts, segs, 0) == [(100.0, 113.0)]
    tight = fd.tighten(parts, segs, 100)
    assert fd.length(tight) == pytest.approx(13.0 - 2 * (2.0 - fd.GAP_TIGHT))
    for s in segs[:3]:  # どの字幕も、どこかの区間にまるごと入っている
        assert any(a <= s["start"] and s["end"] <= b for a, b in tight)
    assert fd.allowed_gap(1) == fd.GAP_LOOSE and fd.allowed_gap(100) == fd.GAP_TIGHT


def test_自分で書いたタイトルは_ひとことの欄に入っていても読む():
    titles = {"t1": {"text": "案の文", "scene": "a"}}
    note_only = vl.Event(id="n1", at="2026-12-18", by="美麗", kind="pick", about="s1_title", note="ひとことの欄の題",
                         extra={"q": "s1_title"})
    assert ap.read_text(note_only, titles) == {"text": "ひとことの欄の題", "from": "free"}
    same = vl.Event(id="n2", at="2026-12-18", by="美麗", kind="pick", about="s1_title", fix="案の文",
                    extra={"q": "s1_title", "option": "free"})
    assert ap.read_text(same, titles) == {"text": "案の文", "from": "pick", "option": "t1"}
    assert ap.read_slider(vl.Event(id="n3", at="", by="美麗", kind="pick", fix="65%")) == 65.0


def test_選ぶ画面の答えの欄_answer_を先に読む():
    titles = {"t1": {"text": "案の文", "scene": "a"}, "t2": {"text": "二つ目", "scene": "a"}}
    picked = vl.Event(id="a1", at="2026-12-18", by="美麗", kind="pick", about="s1_title", fix="二つ目",
                      extra={"q": "s1_title", "option": "t2", "answer": {"pick": "t2"}})
    assert ap.read_text(picked, titles) == {"text": "二つ目", "from": "pick", "option": "t2"}
    free = vl.Event(id="a2", at="2026-12-18", by="美麗", kind="pick", about="s1_title",
                    extra={"q": "s1_title", "answer": {"free": "自分の題"}})
    assert ap.read_text(free, titles) == {"text": "自分の題", "from": "free"}
    slid = vl.Event(id="a3", at="", by="美麗", kind="pick", fix="", extra={"answer": {"value": 70}})
    assert ap.read_slider(slid) == 70.0


def test_回のフォルダはリポジトリの中に置けない():
    with pytest.raises(fd.SoloError, match="リポジトリの中"):
        pl.build(fd.REPO / "backend")


def test_CLI_は止める理由を日本語で返し_status_を1から3行で出す(episode, tmp_path, capsys):
    assert cli.main(["apply", str(episode)]) == 1
    assert "生の声の記録の置き場" in capsys.readouterr().err
    assert cli.main(["status", str(episode)]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert 1 <= len(lines) <= 3 and "準備中" in lines[0]


def test_どれも違うとひとことだけ書いた答えは_選び直しを頼まず_候補の出し直しに回す(episode, tmp_path):
    pl.build(episode, run=_no_ffmpeg)
    spec = json.loads((episode / "solo" / fd.SPEC).read_text(encoding="utf-8"))
    first = {q["id"]: q["options"][0].get("key") or q["options"][0].get("id") for q in spec["questions"]
             if q.get("options")}
    voice = tmp_path / "voice"
    other = _pick(1, "s1_scene", "", "ほかの案")
    other.note = "もっと笑っている場面がいい"
    asks = ["s1_thumb_left", "s1_thumb_right", "s1_title", "s2_scene", "s2_thumb_left", "s2_thumb_right", "s2_title"]
    rest = [_pick(n, q, first[q]) for n, q in enumerate(asks, 2)]
    rest += [_pick(10, "s1_cut", "50"), _pick(11, "s2_cut", "50")]
    vl.append(voice, [other] + rest)
    events = vl.read_all(voice)
    doc = ap.build(episode, events)
    assert doc["missing"] == []
    assert doc["others"] == [{"short": "S1", "question": "s1_scene", "title": doc["others"][0]["title"],
                              "note": "もっと笑っている場面がいい", "evidence": "v1"}]
    assert not doc["shorts"][0]["ready"] and doc["shorts"][1]["ready"]
    s = st.status(episode, events)
    assert s["stage"] == "plan" and "どれも違う" in s["lines"][0] and len(s["lines"]) <= 3
    assert "選んでください" not in "".join(s["lines"])
    # 後から候補を選べば、その答えで仕上げに進む
    vl.append(voice, [_pick(20, "s1_scene", first["s1_scene"], at="2026-12-18T12:00:00+09:00")])
    doc = ap.build(episode, vl.read_all(voice))
    assert doc["others"] == [] and doc["shorts"][0]["ready"]


def test_試しの形は3本に1本_各組の最後_足りない回でも1本():
    assert fd.trial_positions(0, 3) == []
    assert fd.trial_positions(1, 3) == [0]
    assert fd.trial_positions(2, 3) == [1]
    assert fd.trial_positions(3, 3) == [2]
    assert fd.trial_positions(7, 3) == [2, 5]
    assert fd.trial_positions(4, 0) == []


def test_回の控えで試しを止めたり_既定を縦にしたりできる():
    def lays(ep):
        shorts = fd.assign_layouts([{"key": f"S{i}"} for i in range(1, 4)], ep)
        return [(s["layout"], bool(s["trial"])) for s in shorts]

    assert lays({"layout": "frame", "trial_layout": dict(fd.TRIAL_LAYOUT)}) == \
        [("frame", False), ("frame", False), ("vertical", True)]
    assert lays({"layout": "frame", "trial_layout": None}) == [("frame", False)] * 3
    assert lays({"layout": "vertical", "trial_layout": dict(fd.TRIAL_LAYOUT)}) == [("vertical", False)] * 3
    assert lays({"layout": "frame", "trial_layout": {"layout": "vertical", "every": 1}}) == [("vertical", True)] * 3


def test_試しの1本は_選ぶ画面で美麗さんに縦長だと伝え_指示書にも残る(episode, tmp_path):
    plan = pl.build(episode, run=_no_ffmpeg)
    assert [(s["key"], s["layout"], s["trial"]) for s in plan["shorts"]] == \
        [("S1", "frame", ""), ("S2", "vertical", "縦長の試し（3本に1本）")]
    spec = json.loads((episode / "solo" / fd.SPEC).read_text(encoding="utf-8"))
    assert fd.TRIAL_HINT in _q(spec, "s2_scene")["hint"]
    assert fd.TRIAL_HINT not in _q(spec, "s1_scene")["hint"]
    doc = ap.collect(episode, [])
    assert [(it["key"], it["layout"], it["trial"]) for it in doc["shorts"]] == \
        [("S1", "frame", ""), ("S2", "vertical", "縦長の試し（3本に1本）")]


def test_仮の答えは_まだ選んでいない問いだけいちばん上の案で埋め_美麗さんの答えが届けば答えを使う(episode, tmp_path):
    # 2026-12-16 北原さん「ミレイさんが選ぶ工程を一旦スキップして進められませんか？」
    plan = pl.build(episode, run=_no_ffmpeg)
    spec = json.loads((episode / "solo" / fd.SPEC).read_text(encoding="utf-8"))
    assert ap.build(episode, [])["missing"]  # 既定は仮で埋めない
    doc = ap.build(episode, [], provisional=True)
    assert doc["provisional"] is True and doc["missing"] == [] and "仮" in doc["note"]
    s1, s2 = doc["shorts"]
    top = next(iter(plan["shorts"][0]["scenes"]))
    assert s1["ready"] and s1["scene"]["key"] == top and s1["evidence"]["scene"] == ap.PROVISIONAL
    assert s1["title"]["from"] == "provisional"
    assert plan["shorts"][0]["titles"][s1["title"]["option"]]["scene"] == top  # その場面のタイトル案
    assert s1["cut_level"] == float(_q(spec, "s1_cut")["default"])
    assert s1["thumb"]["left"]["key"] == _q(spec, "s1_thumb_left")["options"][0]["key"]
    assert set(s1["provisional"]) == {"scene", "title", "cut", "thumb_left", "thumb_right"}
    # 美麗さんの答えとしては記録しない（生の声の記録は空のまま）
    voice = tmp_path / "voice"
    assert vl.read_all(voice) == []

    # 書き出しの表にも仮だと出る
    main_at = datetime.now(JST).replace(microsecond=0) + timedelta(days=10)
    res = rd.build(episode, main_at=main_at, deadline=(main_at + timedelta(days=14)).date())
    assert res["keys"] == ["S1", "S2"] and "仮の答え: S1・S2" in res["table"]
    sspec = json.loads((episode / "solo" / "render" / "shorts_spec.json").read_text(encoding="utf-8"))
    assert "仮の答え" in sspec["note"]
    # 回に共通のハッシュタグ（#書道）と同じものは1本ごとの方から外す（shorts_kit が重なりで止めるため）
    assert sspec["posts"]["tags"] == ["#Shorts", "#書道"]
    assert all("#書道" not in it["tags"] for it in sspec["posts"]["items"].values())

    # 美麗さんが S1 の場面を選び、S2 は「どれも違う」と書いた
    second = list(plan["shorts"][0]["scenes"])[1]
    other = _pick(2, "s2_scene", "", "ほかの案")
    other.note = "もっと笑っている場面がいい"
    vl.append(voice, [_pick(1, "s1_scene", second), other])
    doc = ap.build(episode, vl.read_all(voice), provisional=True)
    s1, s2 = doc["shorts"]
    assert s1["scene"]["key"] == second and s1["evidence"]["scene"] == "v1" and "scene" not in s1["provisional"]
    assert plan["shorts"][0]["titles"][s1["title"]["option"]]["scene"] == second  # 仮のタイトルも場面に合わせる
    assert not s2["ready"] and doc["others"][0]["question"] == "s2_scene"  # 仮で埋めず、出し直しに回す
    # 全部答えがそろえば仮は残らない
    assert st.status(episode, vl.read_all(voice))["stage"] in ("answer", "plan")


def test_CLI_の_apply_は仮の答えなら声の記録が無くても通る(episode, capsys):
    pl.build(episode, run=_no_ffmpeg)
    assert cli.main(["apply", str(episode)]) == 1
    assert cli.main(["apply", str(episode), "--provisional"]) == 0
    out = capsys.readouterr().out
    assert "仕上げられる 2 本" in out and "仮の答え: S1" in out
