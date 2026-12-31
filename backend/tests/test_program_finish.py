"""飾り・画像インサート・曲まで通しで作る（backend/program_package/finish.py）と、その部品のつなぎ目。

本物の書き出し（42 分）は検査の場では流さない。つなぎ目（承認済みの案だけが飾りに入る、
曲の台帳から音の指定ができる、確かめと控えが残る）を、作った絵と作った音で確かめる。
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from backend.program_package import episode as ep
from backend.program_package import finish as fin
from backend.program_package import inserts as ins
from backend.program_package import music as mu
from backend.program_package import opening
from backend.tests.test_program_inserts import CAPS, SETUP, the_map
from backend.tests.test_program_music import song

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg が無い")
ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "backend" / "config" / "episode" / "20250922_久木田ヒロノブ.json"
PROGRAM = ROOT / "backend" / "config" / "program" / "美麗の書道対談.json"


def video(path, seconds, size="640x360"):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s={size}:r=10:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=f=300:r=48000:d={seconds}", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", "-shortest", str(path)], check=True)
    return path


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    """にせの本編（中身が b"b" など）は点検できないので、点検のテストの外では「警告なし」にする。元の関数を返す。"""
    from backend.program_package import kai
    real = kai._rules
    monkeypatch.setattr(kai, "_voices", lambda spec, lock: [])
    monkeypatch.setattr(kai, "_rules", lambda folder, spec, lock: ([], []))
    return real


@pytest.fixture
def plan_file(tmp_path):
    plan = ins.propose({}, CAPS, the_map(), SETUP)
    plan["setup"] = SETUP
    path = tmp_path / "inserts.json"
    ins.save_plan(path, plan)
    return path


def test_未承認の案は飾りに入らない(tmp_path, plan_file):
    src = video(tmp_path / "v62.mp4", 80)
    assert ep._inserts({"recording": "x", "inserts": str(plan_file)}, src, tmp_path) == []


def test_承認した案だけが飾りと同じ形で入る(tmp_path, plan_file):
    src = video(tmp_path / "v62.mp4", 80)
    plan = ins.load_plan(plan_file)
    ins.decide(plan, ["board-0110"], ins.APPROVED, by="北原", evidence="チャット", people=["北原"])
    ins.save_plan(plan_file, plan)
    got = ep._inserts({"recording": "x", "inserts": str(plan_file)}, src, tmp_path)
    assert [(at, sec) for _, at, sec in got] == [(70, 5.0)]
    assert Image.open(got[0][0]).size == (1280, 720)
    assert ep._inserts({"recording": "x", "inserts": False}, src, tmp_path) == []


def test_案の置き場が無い回は何も入らない(tmp_path):
    assert ep._inserts({"recording": "まだ無い回"}, tmp_path / "x.mp4", tmp_path) == []


def ledger(**over):
    led = {"tracks": {"a": {"title": "A", "artist": "x", "source": "自作", "file": "a.wav"},
                      "b": {"title": "B", "artist": "y", "source": "OpenTracks", "file": "b.wav"}},
           "programs": {"美麗の書道対談": {"op": {"track": "a", "volume": 0.9, "start": None},
                                     "bgm": {"track": "b", "volume_db": -22, "fade": 3.0},
                                     "ed": {"track": "a", "volume": 0.7, "fade_out": 5.5}}}, "peak_db": -1.5}
    led.update(over)
    return led


@pytest.fixture
def songs(tmp_path):
    song(tmp_path / "a.wav")
    song(tmp_path / "b.wav", seconds=30, loud=())
    return tmp_path


def test_曲の台帳から音の指定を作りOPの使い始めは山に合わせる(songs):
    a = mu.plan(opening.load(PROGRAM), ledger(), songs)
    assert a["op_music"]["start"] == pytest.approx(19.5, abs=0.1) and a["op_music"]["path"].endswith("a.wav")
    assert a["bgm"]["volume_db"] == -22 and "ranges" not in a["bgm"]
    assert a["ed_music"]["fade_out"] == 5.5 and a["tracks"]["bgm"]["source"] == "OpenTracks"


def test_台帳で決めた使い始めはそのまま使う(songs):
    led = ledger()
    led["programs"]["美麗の書道対談"]["op"]["start"] = 3.0
    assert mu.plan(opening.load(PROGRAM), led, songs)["op_music"]["start"] == 3.0


@pytest.mark.parametrize("change,word", [({"source": ""}, "出どころ"), ({"file": None}, "決まっていません"),
                                         ({"file": "無い.wav"}, "ありません")])
def test_出どころやファイルの無い曲では止まる(songs, change, word):
    led = ledger()
    led["tracks"]["b"].update(change)
    with pytest.raises(mu.MusicError, match=word):
        mu.plan(opening.load(PROGRAM), led, songs)


def test_曲を止める区間を避けてBGMを敷く():
    assert mu.bgm_ranges(2558.0, [[1790.0, 1834.0]]) == [[0.0, 1790.0], [1834.0, 2558.0]]
    assert mu.bgm_ranges(100.0, [[0.0, 5.0], [95.0, 100.0]]) == [[5.0, 95.0]]
    assert mu.bgm_ranges(100.0, [[3.0, 99.0]]) == []  # 短い切れ端には敷かない


def test_本物の台帳は読めて出どころが書いてある():
    led = json.loads(mu.LEDGER.read_text(encoding="utf-8"))
    use = led["programs"]["美麗の書道対談"]
    for role in ("op", "bgm", "ed"):
        assert led["tracks"][use[role]["track"]]["source"].strip()


def test_通しで作ると曲が入り確かめと控えが残る(tmp_path, songs, monkeypatch):
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    spec.update(source=str(video(tmp_path / "v62.mp4", 30)), inserts=False,
                package=str(ROOT / spec["package"]), program=str(PROGRAM))
    total = ep.op_length(spec) + 30 + spec["ending"]["seconds"]

    def fake_build(s, out, cards_only=False):  # 飾りの書き出し（8 分）の代わりに、同じ長さの絵を置く
        assert ep.program_of(s)["music"] is None  # OP の曲は remix が入れるので、番組 OP は無音で作る
        out.mkdir(parents=True, exist_ok=True)
        return video(out / f"{s['recording']}_{s['version']}.mp4", total)

    monkeypatch.setattr(ep, "build", fake_build)
    monkeypatch.setattr(mu, "LEDGER", tmp_path / "music.json")
    (tmp_path / "music.json").write_text(json.dumps(ledger(), ensure_ascii=False), encoding="utf-8")
    song(songs / "a.wav", loud=((25.0, 30.0, 0.01), (30.0, 50.0, 0.6)))  # S31: 番組名の前でためて開く曲
    note = fin.finish(spec, tmp_path / "out", "v99", music_dir=str(songs))
    final = tmp_path / "out" / note["file"]
    assert final.exists() and abs(mu.read(final).size / mu.SR - total) < 0.5
    checks = {c["id"]: c for c in note["checks"]}
    assert checks["op_climax"]["ok"], checks["op_climax"]
    assert checks["op_shape"]["ok"], checks["op_shape"]  # 決まり S31
    assert "quality" in checks and note["state"].startswith("承認待ち")
    assert not checks["heads"]["ok"] and "地図" in checks["heads"]["detail"]  # 地図なしは「確かめていない」と残す
    assert [s["step"] for s in note["steps"]] == ["飾り", "曲"]
    assert (tmp_path / "out" / "20250922_久木田ヒロノブ_v99_仕上げの控え.json").exists()


def test_渡した音の指定の曲が無ければ書き出す前に止まる(tmp_path, monkeypatch):
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    spec.update(source=str(video(tmp_path / "v62.mp4", 5)), inserts=False,
                package=str(ROOT / spec["package"]), program=str(PROGRAM))
    audio = tmp_path / "AUDIO.json"
    audio.write_text(json.dumps({"op_music": {"path": str(tmp_path / "無い.m4a")}, "bgm": None}), encoding="utf-8")
    monkeypatch.setattr(ep, "build", lambda *a, **k: pytest.fail("書き出しまで進んだ"))
    with pytest.raises(mu.MusicError, match="ありません"):
        fin.finish(spec, tmp_path / "out", "v99", audio_path=str(audio))


def test_曲のファイルが置き場に無ければ書き出す前に止まる(tmp_path, monkeypatch):
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    spec.update(source=str(video(tmp_path / "v62.mp4", 5)), inserts=False,
                package=str(ROOT / spec["package"]), program=str(PROGRAM))
    monkeypatch.setattr(ep, "build", lambda *a, **k: pytest.fail("書き出しまで進んだ"))
    with pytest.raises(mu.MusicError, match="曲のファイルがありません"):
        fin.finish(spec, tmp_path / "out", "v99", music_dir=str(tmp_path))


def test_渡した音の指定でもOPの使い始めが無ければ山に合わせる(tmp_path, songs):
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    spec.update(program=str(PROGRAM))
    audio = tmp_path / "AUDIO.json"
    audio.write_text(json.dumps({"op_music": {"path": str(songs / "a.wav"), "volume": 0.9}, "bgm": None}), encoding="utf-8")
    a = fin.audio_of(spec, None, str(audio), None, 30.0)
    assert a["op_music"]["start"] == pytest.approx(19.5, abs=0.1) and "山の入り" in a["op_music"]["start_note"]
    audio.write_text(json.dumps({"op_music": {"path": str(songs / "a.wav"), "start": 0.0}}), encoding="utf-8")
    assert fin.audio_of(spec, None, str(audio), None, 30.0)["op_music"]["start"] == 0.0  # 書いた数はそのまま


@pytest.mark.parametrize("exception", [None, "2026-11-26 北原さん「この回は例外としてOK」"])
def test_OPの形の不合格は台帳に例外が書いてあるときだけ通す(tmp_path, songs, monkeypatch, exception):
    """第1回の OP（カラフルな生活）は S31 を満たさないが、北原さんが例外と決めた（2026-11-26）。
    例外は台帳に決めた人と言葉で書き、仕上げの控えに「例外」と残す。書いていなければ不合格のまま。"""
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    spec.update(source=str(video(tmp_path / "v62.mp4", 30)), inserts=False,
                package=str(ROOT / spec["package"]), program=str(PROGRAM))
    total = ep.op_length(spec) + 30 + spec["ending"]["seconds"]
    monkeypatch.setattr(ep, "build", lambda s, out, cards_only=False: (
        out.mkdir(parents=True, exist_ok=True), video(out / f"{s['recording']}_{s['version']}.mp4", total))[1])
    led = ledger()
    if exception:
        led["programs"]["美麗の書道対談"]["op"]["s31_exception"] = exception
    monkeypatch.setattr(mu, "LEDGER", tmp_path / "music.json")
    (tmp_path / "music.json").write_text(json.dumps(led, ensure_ascii=False), encoding="utf-8")
    song(songs / "a.wav", loud=((0.0, 60.0, 0.3),))  # ためも開きも無い曲
    note = fin.finish(spec, tmp_path / "out", "v99", music_dir=str(songs))
    shape = {c["id"]: c for c in note["checks"]}["op_shape"]
    assert shape["ok"] is bool(exception)
    assert ("例外" in shape["detail"]) is bool(exception)


# ---- 門を通らない版は確認用にしない（2026-12-18）----
# 12-17 北原さん「品質が低い動画をプレビューに出さないでください」。第2回 v1 は揮毫の途中のカットと「あっ」の
# 字幕が入ったまま確認用になった。仕上げの確かめを一つでも通らなければ、確認用（360p）を作らない。

NG_LOCK = {"ranges": [[0.0, 50.0], [55.0, 120.0]],  # 本編 50 秒で素材を 5 秒切っている
           "segments": [{"start": 30.0, "end": 33.0, "text": "それでは書いていただきたいと思います"},
                        {"start": 52.0, "end": 52.3, "text": "あっ"},
                        {"start": 70.0, "end": 73.0, "text": "書きました"}]}


def _quick(tmp_path, monkeypatch, lock):
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    (tmp_path / "lock.json").write_text(json.dumps(lock, ensure_ascii=False), encoding="utf-8")
    spec.update(source=str(video(tmp_path / "v62.mp4", 3)), inserts=False, package=str(ROOT / spec["package"]),
                program=str(PROGRAM), lock=str(tmp_path / "lock.json"))
    monkeypatch.setattr(ep, "build", lambda s, out, cards_only=False: (
        out.mkdir(parents=True, exist_ok=True), video(out / f"{s['recording']}_{s['version']}.mp4", 3))[1])
    from backend.revenue import program_quality as pq
    monkeypatch.setattr(pq, "measure", lambda kind, path: {"passed": True})
    monkeypatch.setattr(pq, "format_report", lambda q: "ok")
    (tmp_path / "map.json").write_text(json.dumps({"version": 1, "frames": []}), encoding="utf-8")
    from backend.program_package import sync, vision
    # 3 秒の試験の映像には声が無い。ずれの門は test の下の方で、声のある音で別に確かめている
    monkeypatch.setattr(sync, "check", lambda *a: {"ok": True, "detail": "", "rows": [{"measured": True}]})
    monkeypatch.setattr(vision, "load", lambda p: {"frames": []})
    monkeypatch.setattr(vision, "check", lambda *a, **k: [])
    from backend.program_package import avsync
    monkeypatch.setattr(avsync, "measure", lambda *a, **k: [{"at": 1.0, "corr": 1.0, "lag": 0.0, "fine": 0.9}])
    monkeypatch.setattr(avsync, "framing", lambda *a, **k: [])
    from PIL import Image

    from backend.program_package import thumbnail as th
    monkeypatch.setattr(th, "frame", lambda s, raw, at: Image.new("RGB", (1920, 1080), (240, 236, 228)))
    return spec


def test_門を一つでも通らない版は確認用を作らない(tmp_path, monkeypatch):
    spec = _quick(tmp_path, monkeypatch, NG_LOCK)
    note = fin.finish(spec, tmp_path / "out", "v99", map_path=str(tmp_path / "map.json"), music=False, review=True)
    kigou = {c["id"]: c for c in note["checks"]}["kigou"]
    assert not kigou["ok"] and any("5.0 秒切っている" in d for d in kigou["detail"]) and any("あっ" in d for d in kigou["detail"])
    assert "review" not in note and note["review_withheld"] == [kigou["label"]]
    assert not list((tmp_path / "out").glob("*確認用*"))


def test_頭に掛かる警告は理由を書いた物だけ通す(tmp_path, monkeypatch):
    from backend.program_package import vision
    spec = _quick(tmp_path, monkeypatch, {"ranges": [[0.0, 120.0]], "segments": NG_LOCK["segments"][::2]})
    monkeypatch.setattr(vision, "check", lambda *a, **k: [{"level": "掛かる", "label": x, "at": 9.0} for x in ("甲", "乙")])
    spec["rules_ok"] = [{"check": "頭と縁", "has": "甲 9", "why": "公開版と同じ"}]
    note = fin.finish(spec, tmp_path / "out", "v99", map_path=str(tmp_path / "map.json"), music=False)
    assert {c["id"]: c for c in note["checks"]}["heads"]["detail"] == ["掛かる: 乙 9.0"]


def test_門を全部通れば確認用を作る(tmp_path, monkeypatch):
    ok = {"ranges": [[0.0, 120.0]], "segments": NG_LOCK["segments"][::2]}
    spec = _quick(tmp_path, monkeypatch, ok)
    note = fin.finish(spec, tmp_path / "out", "v99", map_path=str(tmp_path / "map.json"), music=False, review=True)
    assert all(c["ok"] for c in note["checks"]), note["checks"]
    assert note["review"].endswith("_確認用360p.mp4") and (tmp_path / "out" / note["review"]).exists()


def test_字幕が色紙に重なる所を知らせる(tmp_path):
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"segments": [{"start": 10.0, "end": 14.0, "text": "書きました"}]}, ensure_ascii=False), encoding="utf-8")
    rows = lambda bottom: {"fps": 2.0, "frames": [{"t": 9 + k / 2, "board": [400, 200, 700, bottom]} for k in range(12)]}  # noqa: E731
    assert fin.board_hits({"lock": str(lock)}, rows(500)) == []
    assert "0:10〜0:1" in fin.board_hits({"lock": str(lock)}, rows(640))[0]


def test_口と声がずれた版は門を通さない(tmp_path, monkeypatch):
    from backend.program_package import avsync
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"ranges": [[0, 60]]}), encoding="utf-8")
    monkeypatch.setattr(fin.rx, "timeline", lambda s: {"body": 0.0})
    monkeypatch.setattr(avsync, "measure", lambda *a, **k: [{"at": 5.0, "corr": 1.0, "lag": 0.1, "fine": 0.9}])
    assert not fin.mouth_check({"lock": str(lock), "raw": "x"}, tmp_path / "v.mp4")["ok"]
    monkeypatch.undo()
    assert not fin.mouth_check({"lock": str(lock), "raw": "x"}, tmp_path / "v.mp4")["ok"]     # 素材が無ければ合格にしない


def test_素材に無い黒い縁が付いた版は門を通さない(tmp_path, monkeypatch):
    from backend.program_package import avsync
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"ranges": [[0, 60]]}), encoding="utf-8")
    monkeypatch.setattr(fin.rx, "timeline", lambda s: {"body": 0.0})
    monkeypatch.setattr(avsync, "measure", lambda *a, **k: [{"at": 5.0, "corr": 1.0, "lag": 0.0, "fine": 0.9}])
    monkeypatch.setattr(avsync, "framing", lambda *a, **k: [])
    assert fin.mouth_check({"lock": str(lock), "raw": "x"}, tmp_path / "v.mp4")["ok"]
    monkeypatch.setattr(avsync, "framing", lambda *a, **k: ["素材に無い黒い縁が付いている（左・右）"])
    assert not fin.mouth_check({"lock": str(lock), "raw": "x"}, tmp_path / "v.mp4")["ok"]


@pytest.mark.parametrize(("first", "ok"), [(-12.0, True), (-7.0, False), (-19.0, False)])
def test_冒頭の場面の音の大きさを本編と比べる(tmp_path, monkeypatch, first, ok):
    monkeypatch.setattr(fin.rx, "timeline", lambda s: {"program": 15.0, "body": 32.0, "ed": 20.0})
    monkeypatch.setattr(fin.rx, "duration", lambda p: 600.0)
    monkeypatch.setattr(fin.mu, "lufs", lambda p, start, seconds: first if start == 15.0 else -13.5)
    assert fin.opening_level({}, tmp_path / "v.mp4")["ok"] is ok


def test_第1回の見本がまだ無ければ照らす門は通さない(tmp_path, monkeypatch):
    from backend.program_package import compare
    monkeypatch.setattr(compare, "REFERENCE_DIR", tmp_path / "ref")
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    spec.update(program=str(PROGRAM))
    c = fin.like_first(spec, tmp_path / "x.mp4", {"op_music": None})
    assert not c["ok"] and "見本がまだ無い" in c["detail"]


# ---- 1人でカンタン自動編集の入口（kai.py・2026-12-18）----
# 第2回は白紙の下書きから回の指定を作り、第1回の決め事が抜けた。init は番組の型（第1回の決め事）から作る。

def test_init_は第1回の決め事どおりの指定を作る():
    from backend.program_package import kai
    first = json.loads(SPEC.read_text(encoding="utf-8"))
    s = kai.init("20270110_山田太郎", "第3回", "山田太郎", ["市立病院 院長"], "市立病院 院長")
    for k in ("op_chapter", "chapter_seconds", "chapters_skip", "height", "program"):
        assert s[k] == first[k], k
    assert s["opening"]["title_seconds"] == first["opening"]["title_seconds"]
    for k in ("seconds", "deadline_days", "subscribe"):
        assert s["ending"][k] == first["ending"][k], k
    assert s["title"]["series"] == first["title"]["series"] and s["title"]["host"] == first["title"]["host"]
    host, guest = s["name_pops"]
    assert host == first["name_pops"][0]  # 美麗さんの名前は y=190（第2回 v1 は 42 で字に被った）
    want = first["name_pops"][1]
    assert {k: guest[k] for k in ("seconds", "y", "pitch", "size", "right")} == \
        {k: want[k] for k in ("seconds", "y", "pitch", "size", "right")}
    assert guest["at"] is None and guest["name"] == "山田太郎"  # 出す秒は run が字幕と映像から決める
    assert s["raw"] == "raw.mp4" and s["lock"] == "lock.json"  # 回のフォルダの決まった名前（手で書き換えない）


def test_kaiの指定は色紙を地図の切り出しから取りサムネの指定が要らない(tmp_path, monkeypatch):
    """第2回: kai の指定には thumbnail が無く、地図から決めた shikishi が書き出しで使われていなかった。"""
    from PIL import Image

    from backend.program_package import kai
    th1 = json.loads((ROOT / "backend/config/thumbnails/20250922_久木田ヒロノブ.json").read_text(encoding="utf-8"))
    s = kai.init("20270110_山田太郎", "第3回", "山田太郎", [], "院長")
    assert {k: v for k, v in s["theme"].items() if k != "note"} == th1["theme"]  # 第1回の色
    seen = {}

    def fake_frame(spec, raw, at):
        seen.update(lock=spec["lock"], raw=str(raw), at=at)
        return Image.new("RGB", (1280, 720), "white")

    monkeypatch.setattr(ep.th, "frame", fake_frame)
    s.update(raw=str(tmp_path / "raw.mp4"), lock=str(tmp_path / "lock.json"),
             shikishi={"at": 812.5, "crop": [500, 100, 800, 500]})
    board, theme = ep.board_of(s)
    assert seen == {"lock": str(tmp_path / "lock.json"), "raw": str(tmp_path / "raw.mp4"), "at": 812.5}
    assert theme == th1["theme"] and board.size[1] > 0


# 作り物の回の字幕（本編の秒）: つかみ（話→「すごい」→言い直し）、問いへの答え、揮毫（無言で書く）、見せる所
HIGHLIGHT_SEGMENTS = [
    {"start": 90.0, "end": 93.0, "text": "若い頃は毎日病院に通ってました"},
    {"start": 93.1, "end": 94.0, "text": "すごいですね"},
    {"start": 150.0, "end": 153.5, "text": "僕の書いた「青空」が\n駅のポスターになったんですよ"},
    {"start": 153.6, "end": 154.2, "text": "すごい"},
    {"start": 154.3, "end": 156.8, "text": "先生の字が\nポスターになっております"},
    {"start": 157.0, "end": 160.0, "text": "それは何年前ですか？"},
    {"start": 200.0, "end": 203.0, "text": "若い人にアドバイスというか"},
    {"start": 203.1, "end": 205.0, "text": "続けることが大事じゃな"},
    {"start": 250.0, "end": 253.0, "text": "では先生に\n書いていただきます"},
    {"start": 262.0, "end": 263.0, "text": "あ"},
    {"start": 300.0, "end": 303.0, "text": "はい　見せていただけますか？"},
    {"start": 303.2, "end": 306.0, "text": "「心」の字ができました"},
    {"start": 306.1, "end": 308.0, "text": "どうですか　先生"},
    {"start": 500.0, "end": 503.0, "text": "今日はありがとうございました"},
]


def _kai_folder(tmp_path):
    from backend.program_package import kai
    f = tmp_path / "ep3"
    f.mkdir()
    (f / "raw.mp4").write_bytes(b"x")
    lock = {"ranges": [[0.0, 600.0]], "segments": [
        {"start": 0.4, "end": 3.0, "text": "こんにちは　書家の北原美麗です"},
        {"start": 8.0, "end": 12.0, "text": "本日のゲストは\n山田太郎先生です"},
        {"start": 12.2, "end": 14.0, "text": "よろしくお願いします"}, *HIGHLIGHT_SEGMENTS]}
    (f / "lock.json").write_text(json.dumps(lock, ensure_ascii=False), encoding="utf-8")
    (f / "chapters.txt").write_text("0:00 オープニング\n1:00 二人の話\n4:00 エンディング\n", encoding="utf-8")
    spec = kai.init("20270110_山田太郎", "第3回", "山田太郎", ["市立病院 院長"], "院長")
    spec["shikishi"] = {"at": 310.0, "crop": [400, 100, 800, 600], "note": "試験（地図に色紙が無いので決めておく）"}
    spec["post"].update(word="一期一会", word_kind="座右の銘")
    spec["face"] = {"light": "なし", "hand": False}  # raw.mp4 が本物の動画でないので
    spec["telops_none"] = "試験"
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return f


def _ran(f, *, passed=True):
    """run が終わった回のフォルダ（門を通った控え・本編・貼り付け用）。"""
    from backend.program_package import description, kai
    out = f / "out"
    out.mkdir()
    final = video(out / "20270110_山田太郎_v1.mp4", 3)
    note = {"file": final.name, **({"review": "確認用.mp4"} if passed else {"review_withheld": ["品質ゲート（実測）"]})}
    (out / "20270110_山田太郎_v1_仕上げの控え.json").write_text(json.dumps(note, ensure_ascii=False), encoding="utf-8")
    spec = json.loads((f / kai.SPEC_NAME).read_text(encoding="utf-8"))
    spec["post"].update(title="山田太郎先生と語る", summary="病院の話", intro="市立病院の院長")
    (f / kai.SPEC_NAME).write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    (out / "本編_貼り付け用.txt").write_text(description.for_folder(f, 3.0)["text"], encoding="utf-8")
    return final


def test_package_は門を通った版から公開用の一式と投稿の表を作り何も上げない(tmp_path, monkeypatch):
    """第2回は本編・貼り付け用・ショート・サムネを手で 公開用 に写し、投稿の表を手で作った（pc_commands の最後）。"""
    from datetime import datetime, timedelta, timezone

    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    _ran(f)
    shorts = f / "solo" / "render" / "投稿用"
    shorts.mkdir(parents=True)
    video(shorts / "S1.mp4", 1)
    (shorts / "投稿文.txt").write_text("■ 01 S1.mp4\n【タイトル】\n人と喋るのが好き\n【説明】\n院長の話 #美麗の書道対談\n",
                                       encoding="utf-8")
    from PIL import Image

    from backend.program_package import vision
    monkeypatch.setattr(vision, "thumb_faces", lambda p: ["右の人の笑顔が弱い"])
    Image.new("RGB", (1280, 720)).save(f / "サムネ.png")
    (f / "out" / kai.ED_GUIDE).write_bytes(b"png")
    pub = f / "公開用"
    pub.mkdir()
    (pub / "02_S1_前の順番.mp4").write_bytes(b"x")
    got = kai.package(f, "v1", datetime(2099, 2, 20, 20, 0, tzinfo=timezone(timedelta(hours=9))))
    assert not (pub / "02_S1_前の順番.mp4").exists() and (pub / "前の版" / "02_S1_前の順番.mp4").is_file()
    assert (pub / kai.ED_GUIDE).is_file() and f"終了画面の置き方の見本 {kai.ED_GUIDE}" in got["steps"]
    assert (pub / "20270110_山田太郎_v1_投稿用.mp4").is_file() and (pub / "S1.mp4").is_file()
    assert (pub / "本編_貼り付け用_20270110_山田太郎.txt").is_file() and (pub / "サムネ.png").is_file()
    assert got["items"] == 2 and got["deadline"] == "2099-03-06"
    table = (pub / "投稿の表.md").read_text(encoding="utf-8")
    assert "山田太郎先生と語る" in table and "人と喋るのが好き" in table and "--yes" in table
    assert not [x for x in got["problems"] if "サムネ" in x or "ショート" in x]
    assert "右の人の笑顔が弱い" in got["look"] and "- 右の人の笑顔が弱い" in table


def test_package_は門を通らない版を投稿の表にしない(tmp_path):
    from datetime import datetime, timedelta, timezone

    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    _ran(f, passed=False)
    with pytest.raises(kai.KaiError, match="門を通っていない"):
        kai.package(f, "v1", datetime(2099, 2, 20, 20, 0, tzinfo=timezone(timedelta(hours=9))))
    assert not (f / "公開用").exists()


def test_package_はサムネとショートが無ければ直す所に出す(tmp_path):
    from datetime import datetime, timedelta, timezone

    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    _ran(f)
    got = kai.package(f, "v1", datetime(2099, 2, 20, 20, 0, tzinfo=timezone(timedelta(hours=9))))
    assert got["items"] == 1
    assert any("サムネ" in x for x in got["problems"]) and any("ショート" in x for x in got["problems"])
    assert kai.main(["package", str(f), "--main-at", "2099-02-20T20:00"]) == 2


def _studio(w=1280, h=720):
    """合成の収録のコマ: 薄紫の壁に二人（左に頭 x 300〜400、右に 860〜960）。"""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (200, 150, 170))
    d = ImageDraw.Draw(im)
    for x in (300, 860):
        d.rectangle((x - 60, 330, x + 160, h), fill=(40, 40, 90))       # 服
        d.ellipse((x, 150, x + 100, 290), fill=(60, 45, 40))             # 髪
        d.ellipse((x + 10, 180, x + 90, 300), fill=(225, 185, 160))      # 顔
    return im


def _face(x0):
    """地図の顔（正面・口を開けた形）。"""
    return {"box": [x0 + 10, 180, x0 + 90, 300], "score": 0.95,
            "marks": [x0 + 30, 220, x0 + 70, 220, x0 + 50, 245, x0 + 32, 270, x0 + 68, 270]}


def _two_map():
    from backend.program_package import vision
    return {"version": vision.MAP_VERSION, "video": "body.mp4", "fps": 2.0,
            "frames": [{"t": float(t), "motion": 0.0, "faces": [_face(300), _face(860)]} for t in range(10, 200, 25)]}


def test_サムネの切り抜き枠は候補の頭が全部入り相手の側に入らない():
    """第2回は第1回の枠のままで美麗さん側が背景だけ、作り直した枠でも上野先生のメガネが切れた（12-17）。"""
    from backend.program_package import vision
    m = _two_map()
    left, right = vision.thumb_candidates(m, "left", 4), vision.thumb_candidates(m, "right", 4)
    sides = vision.thumb_sides(left, right, (1280, 720))
    lh = vision.head_box(_face(300)["box"])
    rh = vision.head_box(_face(860)["box"])
    mid = (lh[2] + rh[0]) / 2
    assert sides["left"][0] < lh[0] - 50 and lh[2] + 50 < sides["left"][2] <= mid
    assert mid <= sides["right"][0] < rh[0] - 50 and sides["right"][2] > rh[2] + 50
    assert sides["left"][1] < lh[1] and sides["left"][3] > lh[3] + 100
    framed = vision.thumb_sides(left, right, (1280, 720), [24, 100, 1163, 683])
    assert framed["left"][1] == 100 and framed["right"][3] == 683  # 黒い縁には入れない
    big = vision.thumb_sides(left, right, (1920, 1080))
    assert big["left"] == [round(v * 1.5) for v in sides["left"]] or \
        all(abs(a - b * 1.5) <= 1 for a, b in zip(big["left"], sides["left"]))


def test_kai_thumbs_は地図から枠とコマを決めてサムネを組む(tmp_path, monkeypatch):
    from backend.program_package import kai
    from backend.program_package import thumbnail as th
    f = _kai_folder(tmp_path)
    (f / "map.json").write_text(json.dumps(_two_map()), encoding="utf-8")
    _no_heads(monkeypatch)
    monkeypatch.setattr(th, "frame", lambda s, raw, at: _studio())
    got = kai.thumbs(f, 4, size=(1280, 720))
    assert len(got["made"]) == 3 and not got["skipped"]
    assert all((f / "サムネ候補" / x).is_file() for x in got["made"])
    assert (f / "サムネ候補" / "切り抜き_候補.jpg").is_file()
    t = json.loads((f / "thumbnail.json").read_text(encoding="utf-8"))
    assert t["text"]["right_name"] == "山田太郎" and t["text"]["left_name"] == "書家 北原美麗"
    assert t["shikishi"]["at"] == 310.0 and t["sides"] == got["sides"]
    assert got["notices"]  # 字（line1・line2）は人が書く
    # 1枚は入れておく。人が置いた物は、作り直しても変えない
    assert (f / "サムネ.png").read_bytes() == (f / "サムネ候補" / got["made"][0]).read_bytes()
    assert json.loads((f / "episode.json").read_text(encoding="utf-8"))["auto"]["サムネ"] == got["made"][0]
    (f / "サムネ.png").write_bytes(b"mine")
    kai.thumbs(f, 4, size=(1280, 720))
    assert (f / "サムネ.png").read_bytes() == b"mine"
    # 1つの組が枠に入らなくても、次の組で埋める
    calls, compose = [], th.compose

    def first_fails(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("切れています")
        return compose(*a, **k)
    monkeypatch.setattr(th, "compose", first_fails)
    got = kai.thumbs(f, 4, size=(1280, 720))
    assert len(got["made"]) == 3 and len(got["skipped"]) == 1


def test_サムネの枠は_いつもの場所から外れたコマに引きずられない():
    from backend.program_package import vision
    usual = [{"t": float(i), "box": [250 + i, 280, 345 + i, 400]} for i in range(5)]
    wide = {"t": 99.0, "box": [450, 160, 590, 360]}
    assert vision.same_place([wide, *usual]) == usual
    assert vision.same_place([wide, usual[0]]) == [wide, usual[0]]   # 2つでは、どちらが外れか分からない


def _no_heads(monkeypatch):
    import numpy as np

    from backend.program_package import vision
    monkeypatch.setattr(vision, "head_zones", lambda *a, **k: [[0, 600, 60, 700]])  # 左下の隅に頭（飾りに掛からない）
    monkeypatch.setattr(vision, "head_mask", lambda *a, **k: np.zeros((vision.H, vision.W), bool))
    monkeypatch.setattr(ep.th, "FRAME", ep.th.FRAME)
    monkeypatch.setattr(ep, "CHAPTER_Y", ep.CHAPTER_Y)
    from PIL import Image
    monkeypatch.setattr(ep, "board_of", lambda spec: (Image.new("RGB", (340, 380), (246, 240, 226)),
                                                      {"light": [214, 178, 196], "deep": [92, 52, 78]}))
    if not all((ep.th.FONT_DIR / f).exists() for f in ep.th.FONTS.values()):
        from PIL import ImageFont
        monkeypatch.setattr(ep.th, "font", lambda key, size: ImageFont.load_default(size))


def test_run_は字幕と地図から秒を決めて仕上げに渡す(tmp_path, monkeypatch):
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    seen = {}

    def fake_finish(spec, out, version, **kw):
        seen.update(spec=spec, kw=kw)
        return {"checks": [{"id": "x", "label": "門", "ok": True}], "review": "v1_確認用360p.mp4"}

    note = kai.run(f, "v1", None, burn=lambda lock, raw, out: Path(out).write_bytes(b"b"),
                   scan=lambda video, progress=False: {"version": vision.MAP_VERSION, "video": "body.mp4",
                                                       "fps": 2.0, "frames": []},
                   finish=fake_finish)
    auto, made = note["kai"]["steps"][:-2], note["kai"]["steps"][-2:]
    assert made == ["字幕を焼いた本編を作った", "映像の地図を作った"]
    assert len(auto) == 2 and all(x.startswith("AI が入れた: ") for x in auto)  # 公開日とタイトル
    guest = json.loads((f / "episode.json").read_text(encoding="utf-8"))["name_pops"][1]
    assert guest["at"] == 12.2 and "名前を呼び終えた後" in guest["at_note"]  # 指定に書き戻す（次の run も同じ）
    assert seen["spec"]["lock"] == str(f / "lock.json") and seen["spec"]["program"].endswith("美麗の書道対談.json")
    assert seen["kw"]["review"] is True and seen["kw"]["map_path"] == str(f / "map.json")


def test_字幕を直せば次の_run_が焼き直し区間が変われば地図も作り直す(tmp_path, monkeypatch):
    """固定を直しても焼いた本編が残っていると、古い字幕のまま書き出していた（第2回の「手帳」→「揮毫」）。"""
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    burned, scanned = [], []

    def burn(lock, raw, out):
        burned.append([s["text"] for s in lock["segments"]])
        Path(out).write_bytes(b"b")

    def scan(video, progress=False):
        scanned.append(video)
        return {"version": vision.MAP_VERSION, "video": "body.mp4", "fps": 2.0, "frames": []}

    def go():
        return kai.run(f, "v1", None, burn=burn, scan=scan,
                       finish=lambda *a, **k: {"checks": [], "review": "確認用.mp4"})
    lock = json.loads((f / "lock.json").read_text(encoding="utf-8"))
    lock["approved"] = {"run": "r1", "label": "試験", "sha256": "0" * 64}  # 本物の固定は edit_lock make が付ける
    (f / "lock.json").write_text(json.dumps(lock, ensure_ascii=False), encoding="utf-8")
    go()
    go()
    assert len(burned) == 1 and len(scanned) == 1  # 変わらなければ焼き直さない
    got = kai.fix(f, [{"at": 1.0, "from": "書家", "to": "書道家"}], "北原", "12-18 チャット")
    assert got[0]["after"].startswith("こんにちは　書道家")
    note = go()
    assert len(burned) == 2 and "書道家" in burned[1][0] and len(scanned) == 1
    assert any("焼き直す" in x for x in note["kai"]["steps"])
    lock = json.loads((f / "lock.json").read_text(encoding="utf-8"))
    lock["ranges"] = [[0.0, 500.0]]
    (f / "lock.json").write_text(json.dumps(lock, ensure_ascii=False), encoding="utf-8")
    go()
    assert len(burned) == 3 and len(scanned) == 2  # 区間が変われば秒がずれるので地図も
    with pytest.raises(kai.KaiError, match="字幕がありません"):
        kai.fix(f, [{"at": 100.0, "from": "無い字", "to": "x"}], "北原", "試験")


def _talk(rows):
    return [{"start": float(a), "end": float(a) + 3.0, "text": t} for a, t in rows]


def test_chapters_skeleton_は番組の型の章を話の頭から立てる():
    from backend.program_package import chapters as ch
    segs = _talk([(10, "今日のお客さまです"), (300, "それは確かです"), (301, "よろしくお願いします"),
                  (303, "はい じゃあここで"), (306, "みなさんに"), (309, "言葉を書いていただく"),
                  (370, "ふだんは書かない"), (373, "今日は考えてきてもらったんですよね"), (376, "座右の銘というか"),
                  (430, "分かりました"), (432, "その思いを込めた「前進」という字を"), (435, "書いていただきたいと思います"),
                  (500, "書きました"), (600, "これからも続けます"), (640, "分かりました"), (642, "本当に楽しかったです"),
                  (680, "本日のゲストは山田さんでした"), (690, "どうもありがとうございました")])
    got = ch.skeleton(segs, "前進", "座右の銘")
    assert [(ch.stamp(t), x) for t, x in got] == [
        ("0:00", "オープニング・ゲスト紹介"), ("5:03", "大切にしている言葉「前進」"),
        ("6:13", "座右の銘は「前進」"), ("7:12", "揮毫「前進」"), ("10:40", "エンディング")]
    assert ch.ending(segs[:-4] + segs[-2:]) == 680.0      # 相づちが無ければ「本日のゲストは」
    assert ch.ending(segs[:-1]) is None                     # お礼が無ければ出さない
    assert ch.skeleton(segs)[-2] == (435.0, "揮毫")          # 言葉が無ければ頼みの所
    assert ch.skeleton(_talk([(5, "こんにちは")])) == [(0.0, "オープニング・ゲスト紹介")]


def test_kai_chapters_は案を書き_chapters_txt_は上書きしない(tmp_path):
    from backend.program_package import kai
    f = tmp_path / "回"
    f.mkdir()
    (f / "episode.json").write_text(json.dumps({"recording": "r", "post": {"word": "前進", "word_kind": ""}}),
                                    encoding="utf-8")
    with pytest.raises(kai.KaiError, match="lock.json"):
        kai.chapters_draft(f)
    (f / "lock.json").write_text(json.dumps({"segments": _talk(
        [(300, "言葉を書いていただく"), (432, "「前進」という字を"), (435, "書いていただきたいと思います"),
         (500, "書きました")])}), encoding="utf-8")
    got = kai.chapters_draft(f)
    assert got[-1] == (432.0, "揮毫「前進」") and (300.0, "大切にしている言葉「前進」") in got
    text = (f / "チャプター案.txt").read_text(encoding="utf-8")
    assert "7:12 揮毫「前進」" in text
    (f / "chapters.txt").write_text("x", encoding="utf-8")
    with pytest.raises(kai.KaiError, match="上書きしない"):
        kai.chapters_draft(f)


def test_kai_lock_は確認の印を当てて素材に結び付けた固定を作る(tmp_path):
    from backend.program_package import kai
    f = tmp_path / "回"
    f.mkdir()
    side = {"ranges": [[0.0, 30.0]], "segments": [
        {"start": 1.0, "end": 3.0, "text": "テイク1です"}, {"start": 5.0, "end": 8.0, "text": "書家の先生"},
        {"start": 10.0, "end": 13.0, "text": "よろしく"}]}
    (f / "pre.subtitles.json").write_text(json.dumps(side, ensure_ascii=False), encoding="utf-8")
    marks = [{"cap": 0, "cut": True, "cutTo": 0, "state": "fixed"},
             {"cap": 1, "fix": "書道家の先生", "state": "fixed"}]
    with pytest.raises(kai.KaiError, match="raw.mp4"):
        kai.lock(f, f / "pre.subtitles.json", marks)
    (f / "raw.mp4").write_bytes(b"material")
    with pytest.raises(kai.KaiError, match="合わない印"):
        kai.lock(f, f / "pre.subtitles.json", [{"cap": 9, "fix": "x"}])
    log = kai.lock(f, f / "pre.subtitles.json", marks)
    got = json.loads((f / "lock.json").read_text(encoding="utf-8"))
    assert log["fixed"] == [1] and len(log["cuts"]) == 1
    assert [s["text"] for s in got["segments"]] == ["書道家の先生", "よろしく"]
    assert got["segments"][0]["start"] < 5.0 and got["material"]["name"] == "raw.mp4"
    with pytest.raises(kai.KaiError, match="上書きしない"):
        kai.lock(f, f / "pre.subtitles.json", marks)
    assert kai.next_step(f)["step"] == "init"  # 指定がまだ無い


def test_kai_pre_は_job_の出力を写し_通し読みと決まりを当てて_lock_の既定の入力を作る(tmp_path, monkeypatch):
    """第2回は prereview に8つの引数を手で渡し、出力の置き場も手で決めた（12-08）。"""
    from backend.program_package import kai
    f = tmp_path / "回"
    f.mkdir()
    out = tmp_path / "job_out"
    (out / "assets" / "captions").mkdir(parents=True)
    (out / "zero").mkdir()
    side = {"ranges": [[0.0, 30.0]], "segments": [
        {"start": 0.0, "end": 3.0, "text": "テイク1です"},
        {"start": 4.0, "end": 7.0, "text": "上野正美先生です"},
        {"start": 8.0, "end": 10.0, "text": "よろしくお願いします..."}]}
    sheet = {"run": "r", "label": "l", "video": "v.mp4", "captions": [], "flags": [
        {"i": 2, "score": 4, "why": "x", "by": ["音声認識"], "tier": 2, "options": []}]}
    (out / "assets" / "captions" / "zero.subtitles.json").write_text(json.dumps(side, ensure_ascii=False),
                                                                     encoding="utf-8")
    (out / "zero" / "review_captions.json").write_text(json.dumps(sheet, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(kai.KaiError, match="raw.mp4"):
        kai.pre(f)
    (f / "raw.mp4").write_bytes(b"material")
    (f / "job.json").write_text(json.dumps({"out": str(out)}), encoding="utf-8")
    monkeypatch.setenv("AVS_CAPTION_EXAMPLES", str(tmp_path / "手本"))

    def reader(side, raw, tokens, cache, **kw):
        assert kw["skip"] == "" and raw == f / "raw.mp4"
        return (dict(side, segments=[dict(s, text=s["text"].replace("テイク1です", "テイク1ですね")) for s in side["segments"]]),
                {"edits": {"0": "テイク1ですね"}, "pending": [], "lines": 3, "dropped": [], "models": ["m"]})
    got = kai.pre(f, reader=reader)
    assert got["need"] == "reading" and got["copied"] == ["ゼロ.subtitles.json", "ゼロ_確認の控え.json"]
    assert len(got["read"]["edits"]) == 1
    assert kai.next_step(f)["step"] == "init"  # 指定がまだ無い回でも pre だけは回る
    reading = {"glossary": [{"term": "上野雅巳", "wrong": ["上野正美"]}], "items": [{"i": 2, "act": "ok"}],
               "cuts": [{"from_i": 0, "to_i": 0, "rec": "cut", "why": "撮り直す前"}]}
    (f / "字幕" / "通し読み.json").write_text(json.dumps(reading, ensure_ascii=False), encoding="utf-8")
    got = kai.pre(f)
    assert got["copied"] == [] and got["flags"] == 0 and got["cuts"] >= 1 and got["standards_failed"] == []
    (f / "字幕" / "仕上げの記録.json").write_text(json.dumps({"standards_failed": ["S08"]}), encoding="utf-8")
    (f / "episode.json").write_text(json.dumps({"recording": "r"}), encoding="utf-8")
    nx = kai.next_step(f)
    assert nx["step"] == "pre_fix" and "S08" in nx["why"]
    (f / "episode.json").unlink()
    kai.pre(f)
    pre = json.loads((f / "字幕" / "仕上げた.subtitles.json").read_text(encoding="utf-8"))
    assert [s["text"] for s in pre["segments"]] == ["テイク1ですね", "上野雅巳先生です", "よろしくお願いします"]
    assert json.loads((f / "字幕" / "仕上げた_確認の控え.json").read_text(encoding="utf-8"))["overlay"] is True
    seen = {}
    got = kai.pack(f, "drive-folder", cut=lambda raw, ranges, out: (seen.update(ranges=ranges), video(out, 3)),
                   upload=lambda d, parent: f"{parent}-child")
    assert seen["ranges"] == [[0.0, 30.0]] and got["folder"] == "drive-folder-child" and got["cuts"] >= 1
    pk = json.loads((f / "字幕" / "確認用_小分け" / "review_pack.json").read_text(encoding="utf-8"))
    assert pk["overlay"] is True and pk["video"] == "確認用360p.mp4" and pk["duration"] == 30.0 and pk["segments"]
    assert (f / "字幕" / "確認の画面の置き場.txt").read_text(encoding="utf-8").strip() == "drive-folder-child"
    (f / "字幕" / "確認の印.json").write_text(json.dumps([{"cap": 0, "cut": True, "cutTo": 0, "state": "fixed"}]),
                                          encoding="utf-8")
    log = kai.lock(f)
    assert len(log["cuts"]) == 1
    assert json.loads((f / "lock.json").read_text(encoding="utf-8"))["segments"][0]["text"] == "上野雅巳先生です"
    with pytest.raises(kai.KaiError, match="kai fix"):
        kai.pre(f)


def test_kai_next_はフォルダの進み具合から次の1行を出す(tmp_path):
    from backend.program_package import kai
    f = tmp_path / "第3回"
    f.mkdir()
    assert kai.next_step(f)["step"] == "init"
    (f / "episode.json").write_text(json.dumps({"recording": "20270301_山田 太郎", "title": {"episode": "第3回"}}),
                                    encoding="utf-8")
    assert kai.next_step(f)["step"] == "job"
    got = kai.job(f, "/tmp/out")
    assert got["raw"] == {"folder": "20270301_山田 太郎", "parts": "all"} and got["name"] == "20270301_山田_太郎"
    from backend import edit_job
    assert edit_job.load_job(f / "job.json")["label"] == "第3回 20270301_山田 太郎"
    nx = kai.next_step(f)
    assert nx["step"] == "raw" and "edit_job run" in nx["command"]
    (f / "episode.json").write_text(json.dumps({"recording": "r3"}), encoding="utf-8")
    (f / "raw.mp4").write_bytes(b"x")
    assert kai.next_step(f)["step"] == "take"
    (f / "字幕").mkdir()
    (f / "字幕" / "ゼロ.subtitles.json").write_text("{}", encoding="utf-8")
    assert kai.next_step(f)["step"] == "reading"
    (f / "字幕" / "通し読み.json").write_text("{}", encoding="utf-8")
    assert kai.next_step(f)["step"] == "pre"
    (f / "字幕" / "仕上げた.subtitles.json").write_text("{}", encoding="utf-8")
    nx = kai.next_step(f)
    assert nx["step"] == "pack" and "--parent" in nx["command"]
    (f / "字幕" / "確認用_小分け").mkdir()
    (f / "字幕" / "確認用_小分け" / "review_pack.json").write_text("{}", encoding="utf-8")
    assert kai.next_step(f)["step"] == "review"
    (f / "字幕" / "確認の印.json").write_text("[]", encoding="utf-8")
    nx = kai.next_step(f)
    assert nx["step"] == "lock" and nx["command"].endswith("lock " + str(f))
    (f / "lock.json").write_text("{}", encoding="utf-8")
    nx = kai.next_step(f)
    assert nx["step"] == "ending" and "post.word" in nx["why"]  # 章・ED・概要欄が使う言葉を先に
    word = {"word": "一生懸命", "word_kind": "座右の銘"}
    (f / "episode.json").write_text(json.dumps({"recording": "r3", "post": word}), encoding="utf-8")
    assert kai.next_step(f)["step"] == "chapters"
    (f / "チャプター案.txt").write_text("0:00 オープニング・ゲスト紹介\n", encoding="utf-8")
    assert kai.next_step(f)["step"] == "chapters_fill"
    (f / "chapters.txt").write_text("0:00 はじめ\n", encoding="utf-8")
    assert kai.next_step(f)["step"] == "run"
    (f / "episode.json").write_text(json.dumps({"recording": "r3", "post": word, "telop_candidates": [
        {"at": 1.0, "head": "剣閃", "body": "", "power": 3, "why": ""}]}), encoding="utf-8")
    got = kai.next_step(f)
    assert got["step"] == "telops" and '--take "剣閃=説明"' in got["command"]
    (f / "out").mkdir()
    (f / "out" / "r3_v1_仕上げの控え.json").write_text(json.dumps({"review": "r3_v1_確認用.mp4"}), encoding="utf-8")
    assert kai.next_step(f)["step"] == "thumbs"
    (f / "サムネ候補").mkdir()
    (f / "サムネ候補" / "サムネ_P1_L0_R0.png").write_bytes(b"x")
    assert kai.next_step(f)["step"] == "thumb_pick"
    (f / "サムネ.png").write_bytes(b"x")
    nx = kai.next_step(f)
    assert nx["step"] == "shorts" and "kai shorts" in nx["command"]
    (f / "solo_episode.json").write_text("{}", encoding="utf-8")
    assert kai.next_step(f)["step"] == "shorts_candidates"
    (f / "shorts_candidates.json").write_text("{}", encoding="utf-8")
    nx = kai.next_step(f)
    assert nx["step"] == "shorts_finish" and "solo_finish status" in nx["command"]
    (f / "solo" / "render" / "投稿用").mkdir(parents=True)
    assert kai.next_step(f)["step"] == "package"
    (f / "公開用").mkdir()
    (f / "公開用" / "投稿の表.md").write_text("# 投稿の表（下書き・v0）\n", encoding="utf-8")
    assert kai.next_step(f)["step"] == "package"   # 別の版の表では、済んだことにしない
    (f / "公開用" / "投稿の表.md").write_text("# 投稿の表（下書き・v1）\n", encoding="utf-8")
    assert kai.next_step(f)["step"] == "done"


def test_kai_shorts_は番組の型と回の指定からショートの控えを作り_solo_finish_が読める(tmp_path):
    """第2回はショートの控え（名前の表記・字幕・見せ方・投稿文の共通部分）を手で書いた（12-16）。"""
    from backend.program_package import kai
    from backend.solo_finish import folder as fd
    f = _kai_folder(tmp_path)
    final = _ran(f)
    ep = kai.shorts(f)
    assert ep["names"] == "書家 北原美麗 × 山田太郎" and ep["episode"] == "第3回"  # 第1回・第2回と同じ表記
    assert ep["video"] == f"out/{final.name}" and ep["subtitles"] == "lock.json"
    got = fd.episode(f)
    assert got["layout"] == "frame" and got["trial_layout"] == {"layout": "vertical", "every": 3}
    assert got["posts"]["pace"] == "2日おき 20:00" and "#Shorts" in got["posts"]["tags"]
    assert fd.segments(f, got)[0]["text"].startswith("こんにちは")
    with pytest.raises(kai.KaiError, match="上書きしない"):
        kai.shorts(f)
    (f / "solo_episode.json").unlink()
    kai.shorts(f, none="短い回なので本編だけ")
    assert json.loads((f / "episode.json").read_text(encoding="utf-8"))["shorts_none"] == "短い回なので本編だけ"
    (f / "サムネ.png").write_bytes(b"x")
    assert kai.next_step(f)["step"] == "package"


def test_kai_telops_は候補から頭と説明で決め要らなければ理由を残す(tmp_path):
    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    spec["telop_candidates"] = [{"at": 120.0, "head": "剣閃", "body": "フォント", "power": 4, "why": "説明"},
                                {"at": 80.0, "head": "墨", "body": "", "power": 3, "why": "かぎかっこ"}]
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(kai.KaiError, match="説明がありません"):
        kai.telops(f, ["剣閃"])
    with pytest.raises(kai.KaiError, match="候補に無い"):
        kai.telops(f, ["鬼滅=漫画"])
    got = kai.telops(f, ["剣閃=映画の題字に使われた\\n筆文字のフォント", "墨=作品の名前"])
    assert [c["head"] for c in got] == ["墨", "剣閃"] and got[1]["body"] == "映画の題字に使われた\n筆文字のフォント"
    from backend.program_package import telops as tp
    assert tp.decided(json.loads((f / "episode.json").read_text(encoding="utf-8")))["ok"]
    kai.telops(f, [], "説明の要る言葉が無い回")
    s2 = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    assert s2["telops"] == [] and s2["telops_none"] == "説明の要る言葉が無い回"
    assert tp.decided(s2)["ok"]


def test_run_は色紙が見つからなければ書き出す前に人に返す(tmp_path, monkeypatch):
    """色紙が決まらないまま書き出すと、OP の最後と ED の絵が作れずに途中で落ちた（12-18 の通しの試し）。"""
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    del spec["shikishi"]
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    _no_heads(monkeypatch)
    with pytest.raises(kai.KaiError, match="色紙"):
        kai.run(f, "v1", None, burn=lambda lock, raw, out: Path(out).write_bytes(b"b"),
                scan=lambda video, progress=False: {"version": vision.MAP_VERSION, "video": "body.mp4",
                                                    "fps": 2.0, "frames": []},
                finish=lambda *a, **k: pytest.fail("書き出しまで進んだ"))


def test_声の大きさは品質の表と同じ線で書き出す前に測る():
    """声が小さい録音のまま書き出すと、最後の品質の表で落ちて 1080p の書き出しが無駄になる（12-18 の通しの試し）。"""
    from backend.program_package import kai
    assert kai.voice_level("x.mp4", lambda p: -15.6) == (-15.6, "")
    v, why = kai.voice_level("x.mp4", lambda p: -34.1)
    assert v == -34.1 and "小さい" in why and "-18.0" in why
    assert "大きい" in kai.voice_level("x.mp4", lambda p: -6.0)[1]

    def broken(p):
        raise RuntimeError("音の大きさが測れません")
    assert kai.voice_level("x.mp4", broken) == (None, "")


def test_run_は声が小さければ書き出す前に人に返す(tmp_path, monkeypatch):
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    with pytest.raises(kai.KaiError, match="声が小さい"):
        kai.run(f, "v1", None, burn=lambda lock, raw, out: Path(out).write_bytes(b"b"),
                scan=lambda video, progress=False: {"version": vision.MAP_VERSION, "video": "body.mp4",
                                                    "fps": 2.0, "frames": []},
                finish=lambda *a, **k: pytest.fail("書き出しまで進んだ"), level=lambda p: -34.1)


def _paper_board(w=400, h=560):
    """合成の色紙: 薄いクリームの紙に、真ん中だけ墨の太い線（縦書きの字の代わり）。"""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (238, 232, 218))
    d = ImageDraw.Draw(im)
    d.rectangle((w // 2 - 20, h // 5, w // 2 + 20, h * 4 // 5), fill=(25, 25, 25))
    d.rectangle((w // 3, h // 2 - 10, w * 2 // 3, h // 2 + 10), fill=(25, 25, 25))
    return im


def test_色紙の端の門は紙だけなら通し背景の帯や金縁や指を止める():
    """第2回 v1 は切り出しが紙からずれ、OP の最後と ED の色紙の端に背景が残った（12-16 北原さん「額縁ズレ」）。"""
    from PIL import ImageDraw

    from backend.program_package import vision
    assert vision.shikishi_edges(_paper_board())["problems"] == []
    bg = _paper_board()
    ImageDraw.Draw(bg).rectangle((0, 0, 15, 559), fill=(70, 60, 55))  # 左に背景の帯
    e = vision.shikishi_edges(bg)
    assert list(e["lines"]) == ["left"] and e["lines"]["left"] == 16 and "左の端" in e["problems"][0]
    gold = _paper_board()
    ImageDraw.Draw(gold).rectangle((0, 6, 399, 10), fill=(200, 160, 60))  # 上に金縁の線
    assert list(vision.shikishi_edges(gold)["lines"]) == ["top"]
    finger = _paper_board()
    ImageDraw.Draw(finger).ellipse((150, 520, 260, 600), fill=(222, 170, 140))  # 下から指
    f = vision.shikishi_edges(finger)
    assert f["fingers"] == ["bottom"] and any("指" in x for x in f["problems"])


def test_色紙の切り出しは端の線を避けて内へ詰め直らなければ人に返す():
    from PIL import ImageDraw

    from backend.program_package import vision
    bg = _paper_board()
    ImageDraw.Draw(bg).rectangle((384, 0, 399, 559), fill=(70, 60, 55))  # 右に背景の帯 16 画素
    crop = [1000, 200, 1200, 480]  # raw の画素（絵の半分の大きさ）
    got = vision.shikishi_trim(bg, crop)
    assert got[:3] == [1000, 200, 1200 - 9] and got[3] == 480  # 18 画素 × 0.5
    assert vision.shikishi_trim(_paper_board(), crop) == crop
    wide = _paper_board()
    ImageDraw.Draw(wide).rectangle((0, 0, 60, 559), fill=(70, 60, 55))  # 詰めすぎになる帯
    assert vision.shikishi_trim(wide, crop) is None
    finger = _paper_board()
    ImageDraw.Draw(finger).ellipse((150, 520, 260, 600), fill=(222, 170, 140))
    assert vision.shikishi_trim(finger, crop) is None


def test_kaiは地図から選んだ色紙の端を見て詰めるか人に返す(monkeypatch):
    from PIL import ImageDraw

    from backend.program_package import kai, vision
    monkeypatch.setattr(vision, "probe", lambda p: (1920, 1080, 30.0))
    monkeypatch.setattr(vision, "shikishi_pick", lambda m, reveal, size: {"at": 300.0, "crop": [0, 0, 400, 560],
                                                                          "note": "地図から"})

    def band(s, raw, at):
        im = _paper_board()
        ImageDraw.Draw(im).rectangle((384, 0, 399, 559), fill=(70, 60, 55))
        return im

    def finger(s, raw, at):
        im = _paper_board()
        ImageDraw.Draw(im).ellipse((150, 520, 260, 600), fill=(222, 170, 140))
        return im

    def hand(s, raw, at):
        im = _paper_board()
        ImageDraw.Draw(im).ellipse((60, 330, 340, 640), fill=(222, 170, 140))   # 字まで隠れている
        return im
    got = kai._shikishi({}, {"segments": []}, "raw.mp4", "lock.json", band)
    assert got["crop"] == [0, 0, 382, 560] and "詰めた" in got["note"] and "problems" not in got
    ok = kai._shikishi({}, {"segments": []}, "raw.mp4", "lock.json", finger)
    assert ok["clean"] and "指" in ok["note"] and "problems" not in ok   # 端の指だけなら消して使う
    ng = kai._shikishi({}, {"segments": []}, "raw.mp4", "lock.json", hand)
    assert any("指" in x for x in ng["problems"])


def test_色紙の端の門は仕上げの門に入る(tmp_path):
    from PIL import ImageDraw
    spec = {"shikishi": {"at": 3.0, "crop": [0, 0, 400, 560]}, "lock": "x.json", "raw": "raw.mp4"}
    ok = fin.shikishi_check(spec, grab=lambda s, raw, at: _paper_board())
    assert ok["ok"] and ok["id"] == "shikishi"

    def bad(s, raw, at):
        im = _paper_board()
        ImageDraw.Draw(im).rectangle((0, 0, 15, 559), fill=(70, 60, 55))
        return im
    ng = fin.shikishi_check(spec, grab=bad)
    assert not ng["ok"] and "左の端" in ng["detail"][0]
    assert not fin.shikishi_check({"lock": "x.json", "raw": "r"})["ok"]


def test_run_は置く物が無ければ書き出す前に止まる(tmp_path):
    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    (f / "lock.json").unlink()
    with pytest.raises(kai.KaiError, match="lock.json"):
        kai.run(f, "v1", None, finish=lambda *a, **k: pytest.fail("仕上げまで進んだ"))


def test_run_は名前が字幕に無いゲストを人に返す(tmp_path, monkeypatch):
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    (f / "lock.json").write_text(json.dumps({"ranges": [[0, 300]], "segments": []}), encoding="utf-8")
    (f / "body.mp4").write_bytes(b"b")
    (f / "map.json").write_text(json.dumps({"version": vision.MAP_VERSION, "video": "body.mp4", "frames": [], "fps": 2.0}),
                                 encoding="utf-8")
    with pytest.raises(kai.KaiError, match="人が決める"):
        kai.run(f, "v1", None, finish=lambda *a, **k: pytest.fail("仕上げまで進んだ"))


# --- 人が直した部分の差し込み（D07・第1回 v72 で美麗さんの顔の補正を音で合わせて重ねた手順） ---

def _moving(path, seconds, seed=7):
    """コマごとに絵が変わり、音が一意（ずれを測れる）の作り物。"""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=30:duration={seconds}",
                    "-f", "lavfi", "-i", f"anoisesrc=d={seconds}:c=pink:r=48000:seed={seed}", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)], check=True)
    return path


def _fixed(final, out, at, length):
    """final の at から length 秒を明るく直した部分（PowerDirector の顔の補正の代わり）。"""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(at), "-t", str(length), "-i", str(final),
                    "-vf", "eq=brightness=0.15", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(out)], check=True)
    return out


def test_直した部分は音で場所を測ってコマに合わせて重ねる(tmp_path):
    from backend.program_package import patch
    final = _moving(tmp_path / "投稿用.mp4", 12)
    clip = _fixed(final, tmp_path / "顔の補正.mp4", 4.0, 2.0)
    r = patch.run(final, [{"file": str(clip)}], tmp_path / "新しい版.mp4")
    assert r["problems"] == []
    (p,) = r["patches"]
    assert p["at"] == 4.0 and p["frame"] == 120 and p["corr"] > 0.9 and p["measured"]
    assert abs(patch.compare.probe(tmp_path / "新しい版.mp4")["duration"] - patch.compare.probe(final)["duration"]) < 0.1


def test_直した所の区切りの間だけを作り直し_ほかは1コマも変えない(tmp_path):
    """第1回は 38 秒を重ねるのに 44 分を全部作り直していた。"""
    from backend.program_package import patch
    raw = _moving(tmp_path / "元.mp4", 12)
    final = tmp_path / "投稿用.mp4"      # 仕上げと同じ設定で書き出した版
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                    "-pix_fmt", "yuv420p", "-force_key_frames", "expr:gte(t,n_forced*2)", "-c:a", "copy", str(final)],
                   check=True)
    clips = [{"file": str(_fixed(final, tmp_path / f"{at}.mp4", at, 1.0)), "at": at, "length": 1.0} for at in (2.5, 8.5)]
    out = tmp_path / "新しい版.mp4"
    assert patch.splice(final, clips, out) and patch.verify(final, out, clips) == []

    def frames(path):
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v", "-f", "framemd5", "-"],
                           capture_output=True, text=True, check=True).stdout
        return [x.split(",")[-1].strip() for x in r.splitlines() if not x.startswith("#")]
    a, b = frames(final), frames(out)
    assert len(a) == len(b) == 360
    same = [x == y for x, y in zip(a, b, strict=True)]
    assert all(same[:60]) and all(same[120:240]) and all(same[300:]) and not any(same[75:105])


def test_直した部分の場所が違えば確かめで止める(tmp_path):
    from backend.program_package import patch
    final = _moving(tmp_path / "投稿用.mp4", 12)
    clip = _fixed(final, tmp_path / "顔の補正.mp4", 4.0, 2.0)
    r = patch.run(final, [{"file": str(clip), "at": 7.0}], tmp_path / "新しい版.mp4")  # 人が秒を書き間違えた
    assert any("場所が違う" in x for x in r["problems"])


def test_別の映像の直しは音で決まらないので人に返す(tmp_path):
    from backend.program_package import patch
    final = _moving(tmp_path / "投稿用.mp4", 12)
    other = _fixed(_moving(tmp_path / "別の回.mp4", 6, seed=99), tmp_path / "別の直し.mp4", 1.0, 2.0)
    with pytest.raises(patch.PatchError, match="一致度"):
        patch.locate(final, other)


def test_直した部分が門を通らなければ確認用を作らない(tmp_path, monkeypatch):
    spec = _quick(tmp_path, monkeypatch, {"ranges": [[0, 3]], "segments": []})
    spec["patches"] = [{"file": str(tmp_path / "顔の補正.mp4")}]
    from backend.program_package import patch
    monkeypatch.setattr(patch, "run", lambda final, patches, out: (_ for _ in ()).throw(
        patch.PatchError("音で場所が決まりません（一致度 0.31、0.8 未満）")))
    note = fin.finish(spec, tmp_path / "out", "v99", map_path=str(tmp_path / "map.json"), music=False, review=True)
    c = {c["id"]: c for c in note["checks"]}["patches"]
    assert not c["ok"] and "一致度" in c["detail"] and c["label"] in note["review_withheld"]


def test_run_は直したフォルダの部分を指定に入れる(tmp_path, monkeypatch):
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    (f / "直した").mkdir()
    (f / "直した" / "冒頭の顔.mp4").write_bytes(b"c")
    (f / "直した" / "メモ.txt").write_text("x", encoding="utf-8")
    seen = {}
    kai.run(f, "v1", None, burn=lambda lock, raw, out: Path(out).write_bytes(b"b"),
            scan=lambda video, progress=False: {"version": vision.MAP_VERSION, "video": "body.mp4", "fps": 2.0,
                                                "frames": []},
            finish=lambda spec, out, version, **kw: seen.update(spec=spec) or {"checks": []})
    assert json.loads((f / "episode.json").read_text(encoding="utf-8"))["patches"] == [{"file": "直した/冒頭の顔.mp4"}]
    assert seen["spec"]["patches"] == [{"file": str(f / "直した" / "冒頭の顔.mp4")}]


# --- OP の名場面の候補（D14・第1回の型: つかみ → 書いている所 → 見せる所） ---

def test_名場面は第1回の型の3つの枠から既定を選ぶ():
    from backend.program_package import highlights
    r = highlights.propose({"segments": HIGHLIGHT_SEGMENTS})
    hook = r["slots"]["つかみ"]
    assert hook[0]["cut"] == [149.75, 157.05] and "固有の名前" in hook[0]["why"]  # 話＋「すごい」＋言い直し
    assert [c["cut"][0] for c in hook[1:]] == [89.75, 202.85]  # 名前の無いすごい・問いへの答えは後ろ
    assert r["slots"]["書いている所"][0]["cut"] == [294.5, 299.4]  # 揮毫の中の一番長い無言の終わり
    assert r["slots"]["見せる所"][0]["cut"] == [302.95, 308.25]  # 「見せて」の次から
    assert r["cuts"] == [c[0]["cut"] for c in r["slots"].values()] and r["missing"] == []


def test_見せる所が一言で終わる回は少し間があっても作品を掲げ終わるまで続ける():
    from backend.program_package import highlights
    seg = [{"start": 27.0, "end": 29.0, "text": "見せていただけますか？"}, {"start": 29.0, "end": 30.0, "text": "じゃーん"},
           {"start": 30.8, "end": 33.2, "text": "書いて来ました"}, {"start": 35.4, "end": 36.0, "text": "はい"}]
    (c,) = highlights.showing(seg, [{"body": [10.0, 27.0]}])
    assert c["cut"] == [28.75, 33.45]  # 一言だけなら 1.5 秒で終わっていた


def test_書きながら話した回は見せる言葉の直前を書いている所にする():
    from backend.program_package import highlights
    talk = [{"start": 250.0 + 4 * i, "end": 253.5 + 4 * i, "text": "ここは筆を立てて"} for i in range(12)]
    segs = [{"start": 240.0, "end": 243.0, "text": "では手帳を書いていただきたいと思います"}, *talk,
            {"start": 298.0, "end": 300.0, "text": "書きました"}]
    (w,) = highlights.writing(segs, highlights.kigou.find_spans(segs)[0])
    assert w["cut"] == [292.6, 297.5] and "直前" in w["why"]


def test_run_は名場面を字幕から決めて指定に書き戻す(tmp_path, monkeypatch):
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    note = kai.run(f, "v1", None, burn=lambda lock, raw, out: Path(out).write_bytes(b"b"),
                   scan=lambda video, progress=False: {"version": vision.MAP_VERSION, "video": "body.mp4", "fps": 2.0,
                                                       "frames": []},
                   finish=lambda spec, out, version, **kw: {"checks": []})
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    assert spec["opening"]["cuts"] == [[149.75, 157.05], [294.5, 299.4], [302.95, 308.25]]
    assert spec["opening"]["title_seconds"] == 3.5 and set(spec["opening_candidates"]) == {"つかみ", "書いている所", "見せる所"}
    assert any(c.startswith("OP の名場面 3 つ") for c in note["kai"]["placed"])
    assert note["post"]["file"] == "本編_貼り付け用.txt" and "post.summary が書いていない" in note["post"]["problems"]
    assert (f / "out" / "本編_貼り付け用.txt").read_text(encoding="utf-8").startswith("■ タイトル\n")


def test_run_は名場面を人が決めていれば変えない(tmp_path, monkeypatch):
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    spec["opening"]["cuts"] = [[10.0, 15.0]]
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    kai.run(f, "v1", None, burn=lambda lock, raw, out: Path(out).write_bytes(b"b"),
            scan=lambda video, progress=False: {"version": vision.MAP_VERSION, "video": "body.mp4", "fps": 2.0,
                                                "frames": []},
            finish=lambda spec, out, version, **kw: {"checks": []})
    assert json.loads((f / "episode.json").read_text(encoding="utf-8"))["opening"]["cuts"] == [[10.0, 15.0]]


# --- テロップの候補（D15: 知らないと分かりにくい言葉を字幕から） ---

TELOP_SEGMENTS = [
    {"start": 10.0, "end": 12.0, "text": "山田太郎です"},
    {"start": 100.0, "end": 104.0, "text": "その前の青嵐っていうフォントが\nあるんですよね"},
    {"start": 110.0, "end": 112.0, "text": "「あ　分かりました」って言って"},
    {"start": 180.0, "end": 183.0, "text": "Be Original って書くんです"},
    {"start": 250.0, "end": 253.0, "text": "ドクターヘリも\n3回ほど乗りました"},
    {"start": 300.0, "end": 303.0, "text": "これ月刊書道という\n書道の専門誌なんですけども"},
    {"start": 420.0, "end": 422.0, "text": "ありがとうございました"},
]


def test_テロップの候補は説明している言葉と英字と長いカタカナから出す():
    from backend.program_package import telops
    r = telops.propose({"segments": TELOP_SEGMENTS})
    assert [(c["at"], c["head"], c["body"]) for c in r] == [
        (99.8, "青嵐", "フォント"), (179.8, "Be Original", ""), (249.8, "ドクターヘリ", ""),
        (299.8, "月刊書道", "書道の専門誌")]  # 言ったことの引用（「あ　分かりました」）は出さない


def test_テロップを決めていなければ確認用を作らない(tmp_path, monkeypatch):
    spec = _quick(tmp_path, monkeypatch, {"ranges": [[0, 3]], "segments": []})
    spec.pop("telops", None)
    spec["telop_candidates"] = [{"at": 99.8, "head": "青嵐"}]
    note = fin.finish(spec, tmp_path / "out", "v99", map_path=str(tmp_path / "map.json"), music=False, review=True)
    t = {c["id"]: c for c in note["checks"]}["telops"]
    assert not t["ok"] and "候補 1 個" in t["detail"] and t["label"] in note["review_withheld"]
    spec["telops_none"] = "専門の言葉が出ない回"
    note = fin.finish(spec, tmp_path / "out2", "v99", map_path=str(tmp_path / "map.json"), music=False, review=True)
    assert {c["id"]: c for c in note["checks"]}["telops"]["ok"]


def test_run_はテロップの候補を指定に残し_決めるまで書き出さない(tmp_path, monkeypatch):
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    del spec["telops_none"]
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    made = []
    with pytest.raises(kai.KaiError, match="テロップの候補（青空）"):
        kai.run(f, "v1", None, burn=lambda lock, raw, out: Path(out).write_bytes(b"b"),
                scan=lambda video, progress=False: {"version": vision.MAP_VERSION, "video": "body.mp4", "fps": 2.0,
                                                    "frames": []},
                finish=lambda spec, out, version, **kw: made.append(1) or {"checks": []})
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    assert [c["head"] for c in spec["telop_candidates"]] == ["青空"] and not made


# --- 概要欄の型（D17: 第1回の頭・紹介・プレゼント・音楽の表記を番組の型に） ---

def _post_ready(f):
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    spec["post"].update(title="市立病院の院長が書いた「心」", summary="病院の話と、若い人へのことば。",
                        intro="市立病院 院長の", word="心", word_kind="一文字", call="山田", hashtags=["#心"])
    spec["opening"]["cuts"] = [[10.0, 15.0]]
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")


def test_概要欄は番組の型から作り人が書くのは回の所だけ(tmp_path):
    from backend.program_package import description
    f = _kai_folder(tmp_path)
    _post_ready(f)
    r = description.for_folder(f, duration=400.0)
    assert r["problems"] == []
    assert r["title"] == "市立病院の院長が書いた「心」【美麗の書道対談 #3】"
    d = r["description"]
    assert d.startswith("書家・北原美麗が各界の方をお招きし、大切にしている言葉を書いていただく対談シリーズ。\n"
                        "第3回のゲストは、市立病院 院長の山田太郎先生です。")
    assert "最後に、先生が大切にしている一文字「心」を書いていただきました。" in d
    assert "▼チャプター\n0:00 番組オープニング\n" in d and "▼ゲスト\n山田太郎（市立病院 院長）" in d
    assert "OP・ED：BGMer https://bgmer.net" in d and "本編：White cocktail / マニーラ" in d  # 曲の台帳の表記
    assert d.rstrip().endswith("#書道 #心") and r["tags"][:2] == ["書道", "書家"] and "山田太郎" in r["tags"]


def test_概要欄は書いていない所と決まりに合わないチャプターを止める(tmp_path):
    from backend.program_package import description
    f = _kai_folder(tmp_path)
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    spec["post"]["word"] = ""
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    r = description.for_folder(f, duration=100.0)  # post が空・エンディングの章が動画の長さを超える
    assert "post.title が書いていない" in r["problems"] and "post.word が書いていない" in r["problems"]
    assert any(p.startswith("チャプター:") for p in r["problems"])


def test_概要欄のプレゼントは公開日から締切を出す(tmp_path):
    from backend.program_package import description
    f = _kai_folder(tmp_path)
    _post_ready(f)
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    spec["ending"].update(gift_title="「心」の作品をプレゼント", publish_date="2027-01-10")
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    d = description.for_folder(f)["description"]
    assert "🎁 山田先生が書いた「心」の作品を1名さまにプレゼント\nご応募は この動画のコメント欄までどうぞ（締切 1月24日（日）" in d


# --- 台本から回の言葉（D13・2026-12-18） -------------------------------------------------

SCRIPT = """美麗チャンネル 第3回 ゲスト資料

前•青空県立大学 副学長／現・市立山田病院 院長

ゲスト：山田 太郎先生

テーマ：医療 × 書

＜主な質問項目＞

④ 座右の銘『継続』について

・この言葉を座右の銘に選ばれた理由をお聞かせください。いろいろなお話を伺いたいと思っており

ます。

＜番組の流れ＞

オープニング → 医療と人生の歩み → 医療と書の共鳴 → 人

生観 → 揮毫『継続』 →エンディング
"""


def test_揮毫の門は昔話の書いてくださいで止まらず_理由を書いた所は通す(tmp_path):
    from backend.program_package import kigou
    segs = [{"start": 10, "end": 12, "text": "こうやって書いてくださいって言われて"},
            {"start": 700, "end": 702, "text": "では書いていただきます"}, {"start": 720, "end": 721, "text": "はい"},
            {"start": 740, "end": 742, "text": "書きました"}]
    spans, unsure = kigou.find_spans(segs)
    assert len(spans) == 1 and unsure == []
    assert kigou.find_spans(segs[:1])[1]  # 揮毫の場面が1つも無ければ、これまでどおり人に聞く
    (tmp_path / "lock.json").write_text(json.dumps({"ranges": [[0, 800]], "segments": segs}, ensure_ascii=False), encoding="utf-8")
    spec = {"lock": str(tmp_path / "lock.json")}
    assert not fin.kigou_check(spec)["ok"]
    assert fin.kigou_check({**spec, "rules_ok": [{"check": "揮毫", "has": "「はい」", "why": "公開版と同じ"}]})["ok"]


def test_台本からゲストと肩書きと揮毫の言葉を出す():
    from backend.program_package import script
    s = script.parse(SCRIPT)
    assert (s["guest"], s["call"]) == ("山田太郎", "山田")
    assert s["titles"] == ["青空県立大学 前副学長", "市立山田病院 院長"]  # 第2回の名前のポップで人が書いた形
    assert (s["word"], s["word_kind"]) == ("継続", "座右の銘")
    assert s["flow"] == ["オープニング", "医療と人生の歩み", "医療と書の共鳴", "人生観", "揮毫『継続』", "エンディング"]
    assert s["terms"] == ["山田太郎", "青空県立大学", "市立山田病院", "継続", "揮毫"]


def test_台本は空いている所だけに入れ人が書いた所は変えない():
    from backend.program_package import kai, script
    s = script.parse(SCRIPT)
    blank = kai.init("20270110_山田太郎", "第3回", "", [], "院長")
    done = script.seed(blank, s)
    assert blank["name_pops"][1]["name"] == "山田太郎" and blank["title"]["guest"] == "山田太郎"
    assert blank["name_pops"][1]["lines"] == ["青空県立大学 前副学長", "市立山田病院 院長"]
    assert (blank["post"]["word"], blank["post"]["call"], blank["post"]["tags"]) == ("継続", "山田", ["山田太郎"])
    assert any("肩書き" in d for d in done)
    written = kai.init("20270110_山田太郎", "第3回", "山田太郎", ["脳神経外科医"], "院長")
    script.seed(written, s)
    assert written["name_pops"][1]["lines"] == ["脳神経外科医"]


def test_台本の言葉が字幕に無ければ聞き違いの見込みとして知らせる():
    from backend.program_package import script
    lock = {"segments": [{"start": 0, "end": 2, "text": "本日のゲストは\n山田太郎先生です"},
                         {"start": 3, "end": 5, "text": "市立山田病院で"},
                         {"start": 6, "end": 8, "text": "青空県立大学の"},
                         {"start": 9, "end": 11, "text": "継続が大事です　では手帳を"}]}
    r = script.check(lock, script.parse(SCRIPT))
    assert [m["term"] for m in r["missing"]] == ["揮毫"]
    lock["segments"][2]["text"] = "青空県立大会の"
    r = script.check(lock, script.parse(SCRIPT))
    assert r["missing"][0]["term"] == "青空県立大学" and "青空県立大会" in r["missing"][0]["near"]
    assert r["glossary"][0]["term"] == "青空県立大学"


def test_kai_init_は台本があればゲストを書かなくてよい(tmp_path):
    from backend.program_package import kai
    f = tmp_path / "ep3"
    f.mkdir()
    (f / "台本.txt").write_text(SCRIPT, encoding="utf-8")
    assert kai.main(["init", str(f), "--recording", "20270110_山田太郎", "--episode", "第3回", "--tag", "院長"]) == 0
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    assert spec["name_pops"][1]["name"] == "山田太郎" and spec["post"]["word"] == "継続"
    g = tmp_path / "ep4"
    g.mkdir()
    assert kai.main(["init", str(g), "--recording", "x", "--episode", "第4回"]) == 1


# --- 字幕のずれの門（P3・2026-12-18） -----------------------------------------------------


def _talking(seconds=400.0, seed=0):
    """話している所（雑音の塊）と、その字幕。間の長さはばらばら。"""
    import numpy as np

    from backend.program_package import sync
    rng = np.random.default_rng(seed)
    audio = rng.normal(0, 0.003, int(seconds * sync.RATE)).astype(np.float32)
    segs, t = [], 1.0
    while t < seconds - 5:
        n = float(rng.uniform(1.0, 4.0))
        a = int(t * sync.RATE)
        audio[a: a + int(n * sync.RATE)] += rng.normal(0, 0.2, int(n * sync.RATE)).astype(np.float32)
        segs.append({"start": round(t, 2), "end": round(t + n, 2), "text": "話"})
        t += n + float(rng.uniform(0.3, 2.5))
    return audio, segs


def test_字幕が声と合っていれば3か所とも0秒():
    from backend.program_package import sync
    audio, segs = _talking()
    rows = sync.measure(audio, segs, len(audio) / sync.RATE)
    assert [r["where"] for r in rows] == ["頭", "真ん中", "終わり"]
    assert all(r["measured"] and abs(r["late"]) <= 0.04 for r in rows)


def test_字幕が声より遅れていればずれた秒を出す():
    from backend.program_package import sync
    audio, segs = _talking(seed=1)
    late = [{**s, "start": s["start"] + 1.2, "end": s["end"] + 1.2} for s in segs]
    rows = sync.measure(audio, late, len(audio) / sync.RATE)
    assert all(abs(r["late"] - 1.2) <= 0.04 for r in rows)
    early = [{**s, "start": s["start"] - 0.8, "end": s["end"] - 0.8} for s in segs]
    assert all(abs(r["late"] + 0.8) <= 0.04 for r in sync.measure(audio, early, len(audio) / sync.RATE))


def test_字幕が少ない所は測れないとしてNGにしない():
    import numpy as np

    from backend.program_package import sync
    audio = np.zeros(int(400 * sync.RATE), np.float32)
    rows = sync.measure(audio, [{"start": 100, "end": 101, "text": "あ"}], 400.0)
    assert not any(r["measured"] for r in rows)


def test_字幕のずれの門は固定の時刻が声とずれた版を止める(tmp_path):
    import wave

    import numpy as np

    from backend.program_package import sync
    audio, segs = _talking(seed=2)
    path = tmp_path / "body.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sync.RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"segments": segs}, ensure_ascii=False), encoding="utf-8")
    assert fin.sync_check({"source": str(path), "lock": str(lock)})["ok"]
    late = [{**s, "start": s["start"] + 2.0, "end": s["end"] + 2.0} for s in segs]
    lock.write_text(json.dumps({"segments": late}, ensure_ascii=False), encoding="utf-8")
    c = fin.sync_check({"source": str(path), "lock": str(lock)})
    assert not c["ok"] and "2.00 秒遅い" in c["detail"][0]


# --- ED の終了画面（第1回は endscreen の下絵を手で作って ending.image に置いた。kai は10月のひな形に落ちていた） ---

def _ed_run(f, seen):
    from backend.program_package import kai, vision
    return kai.run(f, "v1", None, burn=lambda lock, raw, out: Path(out).write_bytes(b"b"),
                   scan=lambda video, progress=False: {"version": vision.MAP_VERSION, "video": "body.mp4", "fps": 2.0,
                                                       "frames": []},
                   finish=lambda spec, out, version, **kw: seen.update(spec=spec) or {"checks": []})


def test_run_は今回の言葉の終了画面を作って仕上げに渡す(tmp_path, monkeypatch):
    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    seen = {}
    note = _ed_run(f, seen)
    out = f / "out"
    assert seen["spec"]["ending"]["image"] == str(out / kai.ED_IMAGE)
    assert (out / kai.ED_IMAGE).is_file() and (out / kai.ED_GUIDE).is_file() and (out / kai.ED_BOARD).is_file()
    from PIL import Image
    assert Image.open(out / kai.ED_IMAGE).size == (1920, 1080)
    assert any("今回の言葉" in c and "座右の銘「一期一会」" in c for c in note["kai"]["placed"])
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    assert spec["ending"]["image"] is None  # 指定には書かない（言葉を直せば次の run が作り直す）


def test_ED_の言葉もプレゼントも無ければ書き出さない(tmp_path, monkeypatch):
    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    spec["post"]["word"] = ""
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(kai.KaiError, match="ED: 今回の言葉"):
        _ed_run(f, {})


def test_人が置いた終了画面はそのまま使う(tmp_path, monkeypatch):
    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    spec["ending"]["image"] = "手で作ったED.png"
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    seen = {}
    _ed_run(f, seen)
    assert seen["spec"]["ending"]["image"] == str(f / "手で作ったED.png")
    assert not (f / "out" / kai.ED_IMAGE).exists()


def test_ED_の指定は今回の言葉とプレゼントの二つの形():
    from backend.program_package import kai
    spec = kai.init("20270110_山田太郎", "第3回", "山田太郎", [], "院長")
    spec["post"].update(word="一生懸命", word_kind="座右の銘")
    spec["ending"]["word_how"] = ["何事も一生懸命", "気を抜かない"]
    es, need = kai.ending_spec(spec)
    assert need == [] and es["gift"] == {"title": "今回の言葉", "board_text": "一",
                                         "lines": ["山田太郎先生の", "座右の銘「一生懸命」"],
                                         "how": ["何事も一生懸命", "気を抜かない"]}
    spec["ending"].update(gift_title="「縁」の作品をプレゼント", gift_lines=["山田先生が書いた", "「縁」を1名さまに"])
    es, need = kai.ending_spec(spec)
    assert need == ["ED: プレゼントの締切を出すため ending.publish_date（公開日）を書く"]
    spec["ending"]["publish_date"] = "2027-01-17"
    es, need = kai.ending_spec(spec)
    assert need == [] and es["gift"]["deadline"] == "締切 1月31日（日）" and es["gift"]["how"] == kai.GIFT_HOW


def test_repro_lists_when_and_where_the_remade_film_differs(tmp_path):
    """見本と同じ版は違い無し。一部の絵・音・長さを変えた版は、いつ・どこが違うかを出す。"""
    import subprocess

    from backend.program_package import repro

    def film(name, vf="null", af="anull", seconds=12):
        out = tmp_path / name
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "smptebars=s=640x360:r=30",
                        "-f", "lavfi", "-i", "anoisesrc=seed=3:r=48000:a=0.3,aformat=channel_layouts=stereo",
                        "-vf", vf, "-af", af, "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(out)], check=True, timeout=120)
        return out

    ref = film("ref.mp4")
    same = repro.diff(film("same.mp4"), ref)
    assert same["counts"] == {"幅の中": 0, "決めた変更": 0, "要確認": 0}
    box = film("box.mp4", vf="drawbox=x=480:y=200:w=80:h=40:color=white:t=fill:enable='between(t,4,6)'")
    r = repro.diff(box, ref)
    assert len(r["picture"]) == 1 and r["picture"][0]["level"] == "要確認"
    assert r["picture"][0]["where"] == "右の中ほど"
    assert 3.5 <= r["picture"][0]["from"] <= 4.5 and 5.5 <= r["picture"][0]["to"] <= 6.5
    # 字幕の帯: 板が片方にしか無い所は一覧に、絵の違いには数えない
    light = "drawbox=x=0:y=280:w=640:h=80:color=white:t=fill,"
    r = repro.diff(film("cap.mp4", vf=light + "drawbox=x=160:y=300:w=320:h=40:color=black:t=fill:enable='between(t,2,9)'"),
                   film("nocap.mp4", vf=light + "drawbox=x=160:y=300:w=320:h=40:color=black:t=fill:enable='between(t,2,6)'"))
    assert not r["picture"] and len(r["captions"]["missing"]) == 1
    assert r["captions"]["missing"][0]["from"] >= 6 and r["captions"]["missing"][0]["level"] == "要確認"
    quiet = repro.diff(film("quiet.mp4", af="volume=-6dB"), ref)
    assert not quiet["picture"] and any(x["level"] == "要確認" for x in quiet["sound"])
    short = repro.diff(film("short.mp4", seconds=11), ref)
    assert [x["id"] for x in short["numbers"] if x["level"] == "要確認"] == ["duration"]
    # 同じ形が数画素ずれただけの所は、升の差が大きくても幅の中（書き直した見出しの字の間）
    lines = "drawbox=color=white:t=fill,drawgrid=x={}:y=0:w=26:h=34:t=2:color=black,drawbox=color=white:t=46"
    r = repro.diff(film("grid1.mp4", vf=lines.format(4)), film("grid2.mp4", vf=lines.format(6)))
    assert r["picture"] and r["picture"][0]["worst"] > repro.NEAR and r["picture"][0]["level"] == "幅の中"
    # 映像が1コマだけずれている所は幅の中。もっとずれていれば人に見せる
    def moving(late):
        return f"geq=lum='if(lt(abs(X-(320+300*sin((N-{late})/15))),60),230,40)':cb=128:cr=128"
    base = film("move.mp4", vf=moving(0), seconds=4)
    one = repro.diff(film("move1.mp4", vf=moving(1), seconds=4), base)
    assert one["picture"] and all(x["level"] == "幅の中" for x in one["picture"])
    far = repro.diff(film("move6.mp4", vf=moving(6), seconds=4), base)
    assert any(x["level"] == "要確認" for x in far["picture"])


def test_repro_known_changes_need_a_reason_and_never_cover_the_sound():
    """決めて変えた所は理由つきで書いた区切りだけ「決めた変更」になる。ほかの区切りと幅の中はそのまま。"""
    from backend.program_package import repro
    pic = [{"part": "ED", "level": "要確認"}, {"part": "本編", "level": "要確認"}, {"part": "ED", "level": "幅の中"}]
    band = {"look": {"level": "要確認"}, "missing": []}
    repro.decided([{"part": "ED", "why": "新しいひな形"}, {"look": True, "why": "書体を替えた"}], pic, band)
    assert [x["level"] for x in pic] == ["決めた変更", "要確認", "幅の中"]
    assert band["look"] == {"level": "決めた変更", "why": "書体を替えた"}
    for bad in ({"part": "ED"}, {"why": "全部"}):
        with pytest.raises(ValueError):
            repro.decided([bad], pic, band)


def test_peek_finds_what_changed_and_where_without_rendering():
    """前の版と今の指定・固定の違いを本編の秒で出す。区間が変わっても同じ場面どうしを比べる。"""
    from backend.program_package import peek
    old = {"spec": {"telops": [{"at": 30.0, "head": "剣閃"}], "opening": {"cuts": [[1, 2]]}},
           "chapters": "0:00 はじめ\n0:40 次の話\n", "ranges": [[0, 20], [30, 80]],
           "segments": [{"start": 5, "end": 7, "text": "手帳"}, {"start": 25, "end": 27, "text": "そのまま"}]}
    same = json.loads(json.dumps(old))
    assert peek.changes(old, same) == ([], [])
    new = json.loads(json.dumps(old))
    new["segments"][0]["text"] = "揮毫"
    new["spec"]["telops"][0]["at"] = 31.0
    new["spec"]["opening"]["cuts"] = [[3, 4]]
    got, whole = peek.changes(old, new)
    assert [c["at"] for c in got] == [5.0, 5.0, 30.0, 31.0] and whole == ["opening"]
    assert [(w["from"], w["to"]) for w in peek.windows(got)] == [(3.0, 9.0), (28.0, 38.0)]
    # 2つ目の区間を 5 秒遅く始めた: 切れ目だけが違い、後ろの同じ字幕は違いに数えない
    cut = json.loads(json.dumps(old))
    cut["ranges"] = [[0, 20], [35, 80]]
    cut["segments"][1].update(start=20, end=22)
    cut["spec"]["telops"][0]["at"] = 25.0
    cut["chapters"] = "0:00 はじめ\n0:35 次の話\n"
    got, _ = peek.changes(old, cut)
    assert {c["what"] for c in got} >= {"カット"}
    assert not any(c["what"].startswith(("字幕", "テロップ", "章")) for c in got)
    assert peek.pieces(18, 23, cut["ranges"]) == [(18, 20), (35, 38)]


def test_peek_draws_only_the_window_with_captions_and_decorations(tmp_path, monkeypatch):
    """切れ目をまたぐ数秒だけを作り、長さが合い、その間のテロップが重なる。"""
    import subprocess

    from PIL import ImageFont

    from backend.program_package import compare, peek, thumbnail
    monkeypatch.setattr(thumbnail, "font", lambda key, size: ImageFont.load_default(size))  # 書体は CI に無い
    raw = tmp_path / "raw.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=gray:s=1280x720:r=30",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "20", "-c:v", "libx264", "-pix_fmt",
                    "yuv420p", "-c:a", "aac", str(raw)], check=True, timeout=120)
    (tmp_path / "c.txt").write_text("0:00 はじめ\n0:40 次\n1:20 終わり\n", encoding="utf-8")
    spec = {"raw": str(raw), "package": str(tmp_path / "c.txt"), "chapters_skip": ["はじめ"],
            "telops": [{"at": 6.0, "head": "剣閃", "body": "筆文字の書体"}]}
    lock = {"ranges": [[0, 5], [8, 20]], "segments": [{"start": 4.5, "end": 6.5, "text": "こんにちは"}]}

    def lit(p, t):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(p), "-frames:v", "1", "-vf",
                            "format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        return max(r) - min(r)

    p = peek.clip(spec, lock, 3.0, 9.0, tmp_path / "w.mp4")
    got = compare.probe(p)
    assert (got["width"], got["height"]) == (640, 360) and abs(got["duration"] - 6.0) < 0.1
    assert lit(p, 0.5) < 30      # 字幕もテロップも出ていない
    assert lit(p, 2.5) > 100     # 字幕
    assert lit(p, 5.0) > 100     # テロップだけ（字幕は 6.5 秒まで）


# --- 書き出しの途中の点検（qc_rules を kai run につなぐ） ---

def test_本編の点検の警告は直すか理由を書くまで先へ進めない(tmp_path, monkeypatch, rules):
    from backend.program_package import compare, kai, qc_rules
    f = _kai_folder(tmp_path)
    (f / "body.mp4").write_bytes(b"b")
    lock = json.loads((f / "lock.json").read_text(encoding="utf-8"))
    looked = []
    monkeypatch.setattr(compare, "pcm", lambda *a, **k: None)
    monkeypatch.setattr(qc_rules, "CHECKS", {"声の途中のカット": lambda m: ["1:00 切れている", "2:00 切れている"],
                                             "映像": lambda m: looked.append(1) or []})
    spec = kai.resolve(json.loads((f / "episode.json").read_text(encoding="utf-8")), f)

    found, left = rules(f, spec, lock)
    assert len(found) == len(left) == 2
    # 理由は1つずつ。片方の理由で、もう片方は通らない
    spec["rules_ok"] = [{"check": "声の途中のカット", "has": "1:00", "why": "公開版で確かめた"}]
    found, left = rules(f, spec, lock)
    assert [x["why"] for x in found] == ["公開版で確かめた", ""] and len(left) == 1 and "2:00" in left[0]
    assert json.loads((f / "out" / kai.RULES_NAME).read_text(encoding="utf-8")) == found
    assert looked == [1]  # 映像は、本編を焼き直すまで見直さない
    spec["rules_ok"] = [{"check": "声の途中のカット", "why": "全部よい"}]
    with pytest.raises(kai.KaiError, match="has"):
        rules(f, spec, lock)


def test_撮影で決まる映りは止めずに次の撮影へ残す(tmp_path, monkeypatch, rules):
    """編集で直せない構図は理由を書かせない。明るさのように編集で直せる映りは、これまでどおり止める。"""
    from backend.program_package import compare, kai, qc_rules
    f = _kai_folder(tmp_path)
    (f / "body.mp4").write_bytes(b"b")
    monkeypatch.setattr(compare, "pcm", lambda *a, **k: None)
    monkeypatch.setattr(qc_rules, "CHECKS", {"顔の映り": lambda m: ["0:15〜1:00 左の人: 頭の上が空きすぎている",
                                                                "0:15〜1:00 左の人: 顔が背景より暗い（逆光）"]})
    spec = kai.resolve(json.loads((f / "episode.json").read_text(encoding="utf-8")), f)
    found, left = rules(f, spec, json.loads((f / "lock.json").read_text(encoding="utf-8")))
    assert [x["why"] for x in found] == [kai.SHOT_WHY, ""]
    assert len(left) == 1 and "逆光" in left[0]


def test_継ぎ目の控えが無い回でもカットをまたぐ字幕を止めずに知らせる(tmp_path, monkeypatch, rules):
    """第2回は控え（cut_points）が無く、13 枚がカットをまたいでいるのに何も出なかった。"""
    from backend.program_package import compare, kai, qc_rules
    f = _kai_folder(tmp_path)
    (f / "body.mp4").write_bytes(b"b")
    monkeypatch.setattr(compare, "pcm", lambda *a, **k: None)
    monkeypatch.setattr(qc_rules, "CHECKS", {"顔の跳び": lambda m: ["0:20.0 の継ぎ目で顔が跳ぶ"]})
    lock = {"ranges": [[0.0, 20.0], [30.0, 60.0]], "segments": [{"start": 18.0, "end": 22.0, "text": "またぐ字幕"}]}
    spec = kai.resolve(json.loads((f / "episode.json").read_text(encoding="utf-8")), f)
    found, left = rules(f, spec, lock)
    assert {x["check"] for x in found} == {"顔の跳び", "カットまたぎ"} and left == []
    assert all(x["why"].startswith("止めない") for x in found)


def test_点検の警告が残れば仕上げに進まない(tmp_path, monkeypatch):
    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    monkeypatch.setattr(kai, "_rules", lambda folder, spec, lock: ([], ["声の途中のカット: 1:00"]))
    with pytest.raises(kai.KaiError, match="声の途中のカット"):
        _ed_run(f, {})


def test_公開日とタイトルが空ならAIが1つ入れ_人が書いた物は変えない():
    from datetime import date

    from backend.program_package import kai
    program = json.loads((kai.ROOT / kai.PROGRAM).read_text(encoding="utf-8"))
    spec = kai.init("20270110_山田太郎", "第3回", "山田太郎", ["市立病院 院長"], "院長")
    spec["post"]["word"] = "一期一会"
    said = kai.choose(spec, program, date(2027, 1, 12))
    assert spec["ending"]["publish_date"] == "2027-01-24"  # 7日後（火）の次の日曜
    assert spec["post"]["title"] == "院長・山田太郎先生が大切にしている言葉「一期一会」" and len(said) == 2
    spec["post"]["title"] = "人が書いた題"
    assert kai.choose(spec, program, date(2027, 5, 1)) == []
    assert spec["ending"]["publish_date"] == "2027-01-24" and spec["post"]["title"] == "人が書いた題"


def test_公開前の点検は公開日とタイトルとサムネの食い違いを見つける(tmp_path):
    from datetime import datetime

    from PIL import Image

    from backend.program_package import compare, kai
    program = json.loads((kai.ROOT / kai.PROGRAM).read_text(encoding="utf-8"))
    spec = kai.init("20270110_山田太郎", "第3回", "山田太郎", ["市立病院 院長"], "院長")
    spec["ending"]["publish_date"] = "2027-01-24"
    good, small = tmp_path / "a.png", tmp_path / "b.png"
    Image.new("RGB", (1280, 720)).save(good)
    Image.new("RGB", (640, 360)).save(small)

    def ng(title, at, thumb, others=None):
        return {x["id"] for x in compare.failed(
            compare.release(title, datetime.fromisoformat(at), thumb, spec, program, others))}

    title = "山田 太郎先生と語る【美麗の書道対談 #3】"
    assert ng(title, "2027-01-24T20:00", good) == set()
    assert ng("山田次郎先生と語る【美麗の書道対談 #2】", "2027-01-24T20:00", good) == {"title_guest", "title_number"}
    assert ng(title, "2027-01-25T21:00", small, {"第2回": title}) == {"date", "date_rule", "thumb_size", "title_new"}
    assert ng(title, "2027-01-24T20:00", None) == {"thumb"}


def test_聞き違いと揮毫のカットは書き出す前に止める(tmp_path, monkeypatch, rules):
    """第2回 v1 は「揮毫を」が「手帳を」のまま、書いている途中に 5 秒のカットがあるまま 1080p で書き出した。"""
    from backend.program_package import compare, kai, qc_rules
    f = _kai_folder(tmp_path)
    (f / "body.mp4").write_bytes(b"b")
    monkeypatch.setattr(compare, "pcm", lambda *a, **k: None)
    monkeypatch.setattr(qc_rules, "CHECKS", {})
    monkeypatch.setattr(kai, "script_of", lambda folder: {"terms": ["揮毫"]})
    lock = {"ranges": [[0.0, 130.0], [135.0, 300.0]], "segments": [
        {"start": 100.0, "end": 104.0, "text": "手帳を書いていただきたいと思います"},
        {"start": 160.0, "end": 163.0, "text": "恥ずかしいですけども　書きました"}]}
    (f / "lock.json").write_text(json.dumps(lock, ensure_ascii=False), encoding="utf-8")
    spec = kai.resolve(json.loads((f / "episode.json").read_text(encoding="utf-8")), f)
    found, left = rules(f, spec, lock)
    assert {x["check"] for x in found} == {"揮毫", "台本の言葉"} and len(left) == len(found)


def test_字幕のずれを測れなければ合格にしない(tmp_path, monkeypatch):
    """第2回は話しっぱなしで一か所も測れないまま、ずれの門が合格になっていた（2026-12-23）。"""
    from backend.program_package import compare, qc_rules, sync
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"ranges": [[0, 100]], "segments": []}), encoding="utf-8")
    spec = {"source": "body.mp4", "lock": str(lock)}
    monkeypatch.setattr(sync, "check", lambda *a: {"ok": True, "detail": "", "rows": [{"measured": False}]})
    monkeypatch.setattr(compare, "pcm", lambda *a, **k: None)
    monkeypatch.setattr(qc_rules, "caption_sync", lambda m: [])
    monkeypatch.setattr(qc_rules, "onset_lags", lambda m: [(0.0, None)])
    assert not fin.sync_check(spec)["ok"]
    monkeypatch.setattr(qc_rules, "onset_lags", lambda m: [(0.0, 0.02), (50.0, None)])
    assert fin.sync_check(spec)["ok"]


# --- 書き出しを重ねない・説明の決まったテロップを自動で置く（2026-12-24） ------------------------------


def test_同じ回の書き出しは1つだけで_終われば次が始められる(tmp_path):
    """止めた書き出しの ffmpeg が裏に残り、やり直しと同じファイルに2つが書いて壊れた（12-23）。"""
    pytest.importorskip("fcntl")
    from backend.program_package import kai
    f = tmp_path / "ep3"
    with kai.alone(f), pytest.raises(kai.KaiError, match="別の所で書き出し中"), kai.alone(f):
        pass
    with kai.alone(f):
        pass


def test_裏に残った_ffmpeg_が同じ回を扱っていれば始めない(tmp_path, monkeypatch):
    from backend.program_package import kai
    f = tmp_path / "ep3"
    f.mkdir()
    proc = tmp_path / "proc"
    for pid, args in (("11", ["/usr/bin/ffmpeg", "-i", f"{f.resolve()}/raw.mp4", f"{f.resolve()}/body.mp4"]),
                      ("12", ["ffmpeg", "-i", f"{f.resolve()}4/raw.mp4"]), ("13", ["python", f"{f.resolve()}/x"])):
        (proc / pid).mkdir(parents=True)
        (proc / pid / "cmdline").write_bytes("\0".join(args).encode())
    assert kai.left_behind(f, proc) == [11]
    monkeypatch.setattr(kai, "left_behind", lambda folder: [11])
    with pytest.raises(kai.KaiError, match="番号 11"), kai.alone(f):
        pass


def _spoken(*rows):
    return {"segments": [{"start": a, "end": a + 2.0, "text": t} for a, t in [*rows, (900.0, "ありがとうございました")]]}


def test_説明の決まっている言葉は字幕で最初に出る所にテロップを置く():
    from backend.program_package import telops
    terms = [{"head": "文房四宝", "body": "4つの道具"}, {"head": "リハビリの専門職", "body": "三つの仕事", "heard": ["理学療法士"],
                                                       "seconds": 7.5}, {"head": "出ない言葉", "body": "x"}]
    lock = _spoken((30.0, "文房四宝の話です"), (100.0, "文房四宝という\n言葉"), (200.0, "理学療法士の方"), (210.0, "青嵐という字"),
                 (300.0, "青嵐です"))
    got, left = telops.ready(lock, [{"head": "青嵐", "body": "初夏の風", "source": "https://example.com"},
                                    {"head": "無い言葉", "body": "x", "source": "辞書"}, {"head": "確かめていない", "body": "x"}], terms)
    assert [(t["at"], t["head"]) for t in got] == [(99.8, "文房四宝"), (199.8, "リハビリの専門職")]
    assert got[1]["seconds"] == 7.5 and "seconds" not in got[0]
    assert [x.split(":")[0] for x in left] == ["無い言葉", "確かめていない", "青嵐"]  # 出どころの無い説明は使わない・30秒より近い


def test_用語集には人が_OK_した説明だけがある():
    from backend.program_package import telops
    for t in telops.glossary():
        assert t["head"] and t["body"] and t["from"].startswith("第") and "先生" not in t["body"]


def test_run_は通し読みのテロップの下書きを入れて止まらない(tmp_path, monkeypatch):
    from backend.program_package import kai, vision
    f = _kai_folder(tmp_path)
    _no_heads(monkeypatch)
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    del spec["telops_none"]
    (f / "episode.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    (f / "字幕").mkdir()
    (f / "字幕" / "通し読み.json").write_text(json.dumps({"telops": [
        {"head": "青空", "body": "作品の名前", "source": "本人の言葉"}]}, ensure_ascii=False), encoding="utf-8")
    kai.run(f, "v1", None, burn=lambda lock, raw, out: Path(out).write_bytes(b"b"),
            scan=lambda video, progress=False: {"version": vision.MAP_VERSION, "video": "body.mp4", "fps": 2.0, "frames": []},
            finish=lambda spec, out, version, **kw: {"checks": []})
    spec = json.loads((f / "episode.json").read_text(encoding="utf-8"))
    assert [t["head"] for t in spec["telops"]] == ["青空"] and spec["auto"]["テロップ"] == "青空"


def test_peek_は場面ごとの絵の枠の直しも前後だけの秒に直して掛ける():
    from backend.program_package import peek
    pic = [{"from": 0, "to": 18.9, "fade": 1.0, "crop": [0, 0, 640, 360], "place": [0, 0, 1280, 720]}]
    assert peek.picture_at(pic, 30.0, 40.0) == []
    a = peek.picture_at(pic, 10.0, 30.0)[0]
    assert (a["from"], round(a["to"], 1), a["fade"]) == (0.0, 8.9, 1.0)
    assert peek.picture_at(pic, 0.0, 10.0)[0]["fade"] == 0  # 溶け替わりは範囲の外


def test_auto_は次の段を自分で進め_足りない物で止まる(tmp_path, monkeypatch):
    from backend.program_package import auto, kai
    steps = iter(["take", "reading", "pre", "pack", "lock", "ending"])
    monkeypatch.setattr(kai, "next_step", lambda f, v: {"step": next(steps), "why": "なぜ", "command": ""})
    seen = []
    with pytest.raises(auto.Stop) as e:
        auto.go(tmp_path, act=lambda f, step, **kw: seen.append(step), say=lambda x: None)
    assert seen == ["take", "reading", "pre", "pack", "lock"] and e.value.step == "ending" and e.value.code == 2
    monkeypatch.setattr(kai, "next_step", lambda f, v: {"step": "run", "why": "なぜ", "command": ""})
    with pytest.raises(auto.Stop, match="同じ所"):
        auto.go(tmp_path, act=lambda *a, **kw: None, say=lambda x: None)


def test_auto_は切るがおすすめのカットだけを切り_決めた所を控えに残す(tmp_path):
    from backend.program_package import auto, kai
    (tmp_path / "字幕").mkdir()
    sheet = {"flags": [{"i": 1}], "cuts": [
        {"first": 0, "last": 2, "s": 0.0, "e": 9.0, "rec": "cut", "why": "撮り直す前"},
        {"first": 5, "last": 6, "s": 20.0, "e": 25.0, "rec": "ask", "why": "長い"}]}
    kai.sub_path(tmp_path, "pre_sheet").write_text(json.dumps(sheet, ensure_ascii=False), encoding="utf-8")
    auto.advance(tmp_path, "review", out="", version="v1", music=None)
    marks = json.loads(kai.sub_path(tmp_path, "marks").read_text(encoding="utf-8"))
    assert [(m["cap"], m["cutTo"], m["cut"]) for m in marks] == [(0, 2, True)]
    book = json.loads((tmp_path / auto.DECIDED).read_text(encoding="utf-8"))
    assert "撮り直す前" in book["カット"] and book["要確認の字幕"].startswith("1 枚")
    (tmp_path / kai.CHAPTER_DRAFT).write_text("# 案\n0:00 オープニング\n1:00 揮毫\n", encoding="utf-8")
    with pytest.raises(auto.Stop, match="2 つしか"):
        auto.advance(tmp_path, "chapters_fill", out="", version="v1", music=None)


def test_remake_は入力をそろえて比べ_名前の無い結果と決まった終了コードを返す(tmp_path, monkeypatch, capsys):
    from backend.program_package import remake
    f, out = tmp_path / "回", tmp_path / "結果"
    (f / "out").mkdir(parents=True)
    (f / "episode.json").write_text(json.dumps({"recording": "R1"}), encoding="utf-8")
    (f / "out" / "R1_remake.mp4").write_bytes(b"x")
    data = {"files": {}, "ref": "ref.mp4", "music": "曲"}

    def diff(made, ref, spec):
        return {"made": "山田さん.mp4", "counts": {"要確認": level, "幅の中": 1, "決めた変更": 0}, "numbers": [],
                "picture": [{"from": 1.0, "to": 2.0, "worst": 30.0, "worst_at": 1.5, "where": "左の上", "level": "要確認",
                             "part": "本編", "why": "山田さんの帯"}], "sound": []}
    kw = {"make": lambda *a: {"checks": [{"ok": True}, {"ok": False}]}, "compare": diff, "gather_": lambda a, b: data}
    level = 1
    assert remake.run(f, out, {}, **kw) == 1
    level = 0
    assert remake.run(f, out, {}, **kw) == 1   # 違いが無くても、門を1つでも通らなければ合格にしない
    text = (out / "比較.json").read_text(encoding="utf-8") + (out / "まとめ.md").read_text(encoding="utf-8")
    assert "山田" not in text and json.loads((out / "比較.json").read_text(encoding="utf-8"))["gates_ok"] == 1
    # 公開の後に増えた点検に掛かっても止まらず、点検の名前を残す
    from backend.program_package import kai
    tries = []

    def strict(*a):
        tries.append(1)
        if len(tries) == 1:
            rows = [{"check": "題名", "text": "題名が長い（60 字）", "why": ""}]
            (f / "out" / kai.RULES_NAME).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            raise kai.KaiError("人が決めること")
        return {"checks": [{"ok": True}]}
    assert remake.run(f, out, {}, **{**kw, "make": strict}) == 0
    assert json.loads((out / "比較.json").read_text(encoding="utf-8"))["late_checks"] == ["題名"]
    monkeypatch.delenv(remake.INPUTS_ENV, raising=False)
    assert remake.main([str(tmp_path / "空"), str(out)]) == 2
    assert remake.INPUTS_ENV in capsys.readouterr().err


def test_remake_は足りない入力だけを取り_回のフォルダの外には置かない(tmp_path, monkeypatch):
    from backend import raw_source
    from backend.program_package import remake
    f = tmp_path / "回"
    f.mkdir()
    (f / "raw.mp4").write_bytes(b"x")
    (f / "episode.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(raw_source, "_list_files", lambda *a: [{"name": "入力.json", "id": "1"}, {"name": "v.mp4", "id": "2"}])
    places = {"episode.json": "episode.json", "ref/v.mp4": "v.mp4"}
    got = []

    def fetch(service, rows, name, dest):
        got.append(name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps({"files": places, "ref": "ref/v.mp4"}) if name == "入力.json" else "v", encoding="utf-8")
    env = {remake.INPUTS_ENV: "id"}
    assert remake.gather(f, env, drive=lambda: None, fetch=fetch)["ref"] == "ref/v.mp4"
    assert got == ["入力.json", "v.mp4"]
    places = {"../外.mp4": "v.mp4"}
    (f / "入力.json").unlink()
    with pytest.raises(remake.InputError, match="外"):
        remake.gather(f, env, drive=lambda: None, fetch=fetch)


def test_揮毫の途中のカットを戻し_短い声の字幕を消す():
    from backend.program_package import kigou
    side = {"ranges": [[0.0, 30.0], [35.0, 80.0]], "segments": [
        {"start": 1.0, "end": 4.0, "text": "書いていただきたいと思います"}, {"start": 20.0, "end": 21.0, "text": "あっ"},
        {"start": 28.0, "end": 32.0, "text": "この線は"}, {"start": 40.0, "end": 42.0, "text": "書きました"}],
        "gone": [{"start": 41.0, "end": 41.2, "text": "書きました"}]}
    assert {x["kind"] for x in kigou.check(side)["ng"]} == {"cut", "voice"}
    new, said = kigou.mend(side)
    assert kigou.check(new)["ng"] == [] and new["ranges"] == [[0.0, 80.0]] and len(said) == 2
    assert [(s["start"], s["end"]) for s in new["segments"]] == [(1.0, 4.0), (28.0, 37.0), (45.0, 47.0)]
    assert side["segments"][3]["start"] == 40.0
    assert new["gone"][0]["start"] == 46.0 and side["gone"][0]["start"] == 41.0   # 外した字幕の控えも同じだけずらす


def test_章と要約の案は_話していない言葉と近すぎる章を落とす(tmp_path):
    import types as t

    from backend.program_package import auto, kai, write_up
    texts = ["はい、みなさんこんにちは", "道具の話を聞かせてください", "筆は二十本あります", "次は旅の話です", "北海道へ行きました", "最後に"]
    segs = [{"start": k * 60.0, "end": k * 60.0 + 20, "text": x} for k, x in enumerate(texts)]
    answer = {"chapters": [{"i": 1, "title": "二十本の筆と道具の話"}, {"i": 3, "title": "旅で行った北海道"},
                           {"i": 3, "title": "旅の話をもう一度"}, {"i": 4, "title": "ニューヨークの個展"}, {"i": 99, "title": "外"}],
              "summary": ["道具と旅の話です", "パリで賞を取りました"], "line1": "筆は", "line2": "二十本"}
    client = t.SimpleNamespace(models=t.SimpleNamespace(
        generate_content=lambda **kw: t.SimpleNamespace(text=json.dumps(answer, ensure_ascii=False), model_version="m")))
    got = write_up.draft(segs, [(0.0, "オープニング・ゲスト紹介")], {}, tmp_path / "案.json", client=client)
    assert [x for _, x in got["chapters"]] == ["オープニング・ゲスト紹介", "二十本の筆と道具の話", "旅で行った北海道"]
    assert got["summary"] == "道具と旅の話です" and (got["line1"], got["line2"]) == ("筆は", "二十本") and len(got["dropped"]) == 3
    # auto は控えの案を読み、空いている所にだけ入れる
    (tmp_path / kai.SUB_DIR).mkdir()
    (tmp_path / "案.json").rename(tmp_path / kai.SUB_DIR / write_up.CACHE)
    (tmp_path / kai.NAMES["lock"]).write_text(json.dumps({"segments": segs}), encoding="utf-8")
    (tmp_path / kai.SPEC_NAME).write_text(json.dumps({"post": {"summary": "人が書いた"}, "title": {"tag": "見出し"}}), encoding="utf-8")
    (tmp_path / kai.CHAPTER_DRAFT).write_text("# 案\n0:00 オープニング・ゲスト紹介\n", encoding="utf-8")
    auto.advance(tmp_path, "chapters_fill", out="", version="v1", music=None)
    spec = json.loads((tmp_path / kai.SPEC_NAME).read_text(encoding="utf-8"))
    assert spec["post"]["summary"] == "人が書いた" and spec["thumb_text"] == {"tag": "見出し", "line1": "筆は", "line2": "二十本"}
    assert "2:00" not in (tmp_path / "chapters.txt").read_text() and "3:00 旅で行った北海道" in (tmp_path / "chapters.txt").read_text()


def test_auto_は点検で残った字幕の警告を見直す所に並べて進む(tmp_path):
    from backend.program_package import auto, kai
    (tmp_path / "out").mkdir()
    (tmp_path / kai.SPEC_NAME).write_text("{}", encoding="utf-8")
    rows = [{"check": "台本の言葉", "text": "「揮毫」が出てこない", "why": ""}, {"check": "音", "text": "割れている", "why": ""}]
    (tmp_path / "out" / kai.RULES_NAME).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    assert [x["text"] for x in auto.excuse(tmp_path)] == ["「揮毫」が出てこない"]
    spec = json.loads((tmp_path / kai.SPEC_NAME).read_text(encoding="utf-8"))
    assert [x["check"] for x in spec["rules_ok"]] == ["台本の言葉"]
    assert "揮毫" in json.loads((tmp_path / auto.DECIDED).read_text(encoding="utf-8"))["見直す所"]


def test_黒い縁の広い場面を_ふだんの枠にそろえる指定を作る():
    from pathlib import Path

    from backend.program_package import scene_frame as sf
    usual, small = [100, 0, 1180, 720], [24, 73, 1165, 645]

    def boxes(video, start, seconds, fps):   # 素材の 30 秒までは小さい絵、1 秒で溶けて替わる。50〜55 秒は手元の大きい絵
        def at(t):
            if t < 30:
                return small
            if t < 31:
                return [40, 0, 1180, 720]
            return [0, 0, 1280, 720] if 50 <= t < 55 else usual
        return [(start + k / fps, at(start + k / fps)) for k in range(int(seconds * fps))]
    got, left = sf.find(Path("raw.mp4"), [[10.0, 40.0], [45.0, 100.0]], boxes=boxes)
    assert left == [] and len(got) == 1 and got[0]["place"] == usual
    p = got[0]
    assert p["from"] == 0.0 and 19.8 < p["to"] < 20.0 and 1.0 < p["fade"] < 1.4
    a, b, c, d = p["crop"]
    assert small[0] < a and small[1] < b and c < small[2] and d < small[3] and abs((c - a) / (d - b) - 1.5) < 0.01
    assert sf.find(Path("raw.mp4"), [[60.0, 100.0]], boxes=boxes) == ([], [])


def test_ショートの場面の案は_長さとキャッチを確かめ_強い場面を1本に1つずつ配る(tmp_path):
    from backend.program_package import write_up
    segs = [{"start": k * 10.0, "end": k * 10.0 + 9, "text": x} for k, x in enumerate(["筆の話です", "竹で作ります", "旅の話", "海へ行った"] * 5)]
    scenes = [{"from": k, "to": k + 1, "hook": "格言", "catch": ["筆の話", "竹で作ります"] if k % 4 == 0 else ["旅の話", "海へ行った"],
               "title": "竹で作る筆の話"} for k in range(0, 18, 2)]
    scenes += [{"from": 0, "to": 9, "catch": ["筆", "竹"]}, {"from": 1, "to": 3, "catch": ["宇宙旅行", "竹"]}, {"from": "x"}]
    (tmp_path / "案.json").write_text(json.dumps({"scenes": scenes}), encoding="utf-8")
    got, dropped = write_up.scenes(segs, {}, tmp_path / "案.json")
    assert [len(s["candidates"]) for s in got["shorts"]] == [3, 3, 3]
    assert [s["candidates"][0]["parts"][0][0] for s in got["shorts"]] == [0.0, 20.0, 40.0]
    assert got["shorts"][0]["candidates"][0]["titles"] == ["竹で作る筆の話"] and len(dropped) == 2


def test_絵の枠の直しが変わったら_焼いた本編を作り直す(tmp_path):
    from backend.program_package import kai
    (tmp_path / kai.NAMES["source"]).write_bytes(b"x")
    lock = {"segments": [{"start": 0, "end": 1, "text": "あ"}], "ranges": [[0, 1]]}
    kai._stamp(tmp_path, lock)
    assert kai._stale(tmp_path, lock) == ""
    assert kai._stale(tmp_path, {**lock, "picture": [{"from": 0, "to": 1}]}) == "ranges"


def test_auto_は足りない物があって止まった投稿の表を_もう一度打つと確かめ直す(tmp_path, monkeypatch):
    from backend.program_package import auto, kai
    monkeypatch.setattr(kai, "next_step", lambda f, v: {"step": "done", "why": "済み", "command": ""})
    monkeypatch.setattr(kai, "planned_at", lambda f: None)
    lacks = ["post.title が書いていない", "ショートがまだありません（後で）"]
    monkeypatch.setattr(kai, "package", lambda *a: {"problems": lacks})
    with pytest.raises(auto.Stop, match="post.title"):
        auto.go(tmp_path, say=lambda x: None)
    lacks.pop(0)
    assert auto.go(tmp_path, say=lambda x: None) == ["package"]


def test_プレゼントの説明が無ければ_落ちずに書く所を言う():
    from backend.program_package import kai
    assert any("gift_lines" in x for x in kai.ending_spec({"ending": {"gift_title": "作品", "publish_date": "2027-01-01"}})[1])




def test_auto_は字幕の読み残しがあれば書き出す前に止まり_次は残りだけ読んで進む(tmp_path, monkeypatch):
    from backend.program_package import auto, kai
    (tmp_path / "字幕").mkdir()
    left = [[[0, 5]], []]

    def read(folder):
        log = {"edits": {"1": "あ"}, "pending": left.pop(0)}
        kai.sub_path(folder, "read_log").write_text(json.dumps(log), encoding="utf-8")
    monkeypatch.setattr(kai, "read_through", read)
    with pytest.raises(auto.Stop, match="17:00"):
        auto.advance(tmp_path, "reading", out="", version="v1", music=None)
    assert not kai.sub_path(tmp_path, "reading").is_file()
    auto.advance(tmp_path, "reading", out="", version="v1", music=None)
    assert kai.sub_path(tmp_path, "reading").is_file() and not left


def test_声があるのに字幕が無い所に_書き出す前に聞き取った字を足す(tmp_path, monkeypatch):
    import numpy as np
    from subtitle_engine import aligner, final_reader, video_hash

    from backend.program_package import auto, compare, kai
    monkeypatch.setattr(video_hash, "content_digest", lambda p: "0123456789")
    rng = np.random.default_rng(1)
    monkeypatch.setattr(compare, "pcm", lambda *a, **k: rng.normal(0, 0.1, 30 * compare.RATE).astype(np.float32))
    d = tmp_path / kai.SUB_DIR
    (d / kai.READ_CACHE).mkdir(parents=True)
    (d / "_align_rz_01234567.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(aligner, "cached_tokens", lambda p: [(c, 10.5 + k / 2) for k, c in enumerate("手術もしていました")])
    lock = {"version": 1, "ranges": [[0.0, 30.0]], "approved": {"sha256": "x"}, "segments": [
        {"start": 0.1, "end": 10.0, "text": "毎朝早くから準備をして"}, {"start": 16.0, "end": 29.9, "text": "そのあと学校で教えました"}]}
    path = tmp_path / kai.NAMES["lock"]
    path.write_text(json.dumps(lock), encoding="utf-8")
    auto._voices(tmp_path)
    assert [s["text"] for s in json.loads(path.read_text(encoding="utf-8"))["segments"]][1] == "手術もしていました"   # 耳の控えが無ければ音声認識
    path.write_text(json.dumps(lock), encoding="utf-8")
    ear = "毎朝早くから準備をして、ずっと手術もしていました。そのあと学校で教えました"
    (d / kai.READ_CACHE / final_reader.EAR_CACHE).write_text(json.dumps({"0.00+30.00": ear}), encoding="utf-8")
    auto._voices(tmp_path)
    got = json.loads(path.read_text(encoding="utf-8"))
    assert got["segments"][1]["text"].replace("\n", "") == "ずっと手術もしていました" and len(got["segments"]) == 3
    assert "聞き直しが要る" in json.loads((tmp_path / auto.DECIDED).read_text(encoding="utf-8"))["足した字幕"]
    auto._voices(tmp_path)   # もう字幕があれば足さない
    assert len(json.loads(path.read_text(encoding="utf-8"))["segments"]) == 3
    assert final_reader.between("前の話", "後の話", "関係の無い文") == ""


def test_auto_は差し支えない決まりを見直す所に残して進み_壊れる決まりでは止まる(tmp_path, monkeypatch):
    from backend.program_package import auto, kai
    (tmp_path / kai.SUB_DIR).mkdir()
    log, reading = kai.sub_path(tmp_path, "pre_log"), kai.sub_path(tmp_path, "reading")
    reading.write_text('{"items": [], "cuts": []}', encoding="utf-8")
    log.write_text('{"standards_failed": ["S08", "S15"]}', encoding="utf-8")
    monkeypatch.setattr(kai, "pre", lambda f: log.write_text('{"standards_failed": []}', encoding="utf-8"))
    monkeypatch.setattr(kai, "next_step", lambda f, v: {"step": "pre_fix" if json.loads(log.read_text())["standards_failed"] else "ending",
                                                        "why": "残った", "command": ""})
    with pytest.raises(auto.Stop) as e:
        auto.go(tmp_path, say=lambda x: None)
    assert e.value.step == "pre_fix"
    log.write_text('{"standards_failed": ["S15"]}', encoding="utf-8")
    with pytest.raises(auto.Stop) as e:
        auto.go(tmp_path, say=lambda x: None)
    assert e.value.step == "ending"
    assert "見直す" in json.loads(reading.read_text(encoding="utf-8"))["standards_ok"]["S15"]
    assert "S15" in json.loads((tmp_path / auto.DECIDED).read_text(encoding="utf-8"))["見直す決まり"]


def test_プレゼントの回は_公開日が空でも番組の決まりで入るので止まらない(tmp_path):
    from backend.program_package import kai
    f = _kai_folder(tmp_path)
    spec = json.loads((f / kai.SPEC_NAME).read_text(encoding="utf-8"))
    spec["ending"].update(gift_title="「心」の作品をプレゼント", gift_lines=["山田先生が書いた"], publish_date=None)
    (f / kai.SPEC_NAME).write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    assert kai.next_step(f, "v1")["step"] != "ending"
    spec["ending"]["gift_lines"] = []
    (f / kai.SPEC_NAME).write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    assert kai.next_step(f, "v1")["step"] == "ending"


def test_字幕の抜けは_聞き取りの時刻が数秒ずれただけの文を数えない():
    from backend.program_package import qc_rules
    segs = [{"start": 0.0, "end": 3.0, "text": "はじめの話をします"}, {"start": 17.2, "end": 18.8, "text": "平気でしたね"},
            {"start": 28.0, "end": 30.0, "text": "おわりの話でした"}]
    heard = [{"start": 0.0, "end": 3.0, "text": "はじめの話をします"}, {"start": 11.3, "end": 11.6, "text": "平気でしたね"},
             {"start": 20.0, "end": 22.0, "text": "絵筆と硯を買いました"}, {"start": 28.0, "end": 30.0, "text": "おわりの話でした"}]
    got = qc_rules.lost_captions(qc_rules.Material(lock={"segments": segs, "estimated": heard, "ranges": [[0, 30]]}))
    assert len(got) == 1 and "絵筆" in got[0]


def test_夢を描く_作品を見るは触らず_字を書く_患者を診るだけ直す():
    from subtitle_engine import tidy

    def after(*rows):
        segs = [{"start": k, "end": k + 1, "text": x} for k, x in enumerate(rows)]
        tidy.spelling(segs, [], medical=True)
        return [s["text"] for s in segs]
    for keep in ("思い描いていた夢", "将来を描ける", "作品を見ていただいて", "こちらを見てください"):
        assert after(keep) == [keep]
    assert after("病院の話でした", "YouTubeを見てくれて")[1] == "YouTubeを見てくれて"
    assert after("この字を描いてください") == ["この字を書いてください"]
    assert after("困った時に見てもらい", "たい病院に")[0] == "困った時に診てもらい"
    assert tidy.right_name("今日は山田太先生です", "山田太郎", "山田") == "今日は山田太郎先生です"
    assert tidy.right_name("山田太朗先生", "山田太郎", "山田") == "山田太郎先生"


def test_auto_は固定の手当ての途中で止まっても_次に打つとやり直す(tmp_path, monkeypatch):
    from backend.program_package import auto, kai
    lock, calls = tmp_path / kai.NAMES["lock"], []
    monkeypatch.setattr(kai, "lock", lambda f: lock.write_text("{}", encoding="utf-8"))
    monkeypatch.setattr(auto, "_voices", lambda f: calls.append("声") or (_ for _ in ()).throw(OSError("切れた")) if not calls else calls.append("声"))
    monkeypatch.setattr(auto, "_frames", lambda f: calls.append("縁"))
    monkeypatch.setattr(kai, "next_step", lambda f, v: {"step": "ending" if lock.is_file() else "lock", "why": "固定", "command": ""})
    with pytest.raises(OSError, match="切れた"):
        auto.go(tmp_path, say=lambda x: None)
    with pytest.raises(auto.Stop):
        auto.go(tmp_path, say=lambda x: None)
    assert calls == ["声", "声", "縁"] and not (tmp_path / auto.LOCKING).exists()
    with pytest.raises(auto.Stop):
        auto.go(tmp_path, say=lambda x: None)
    assert len(calls) == 3   # 済んだ固定には、もう手を付けない


def _rows(change, seconds=30.0):
    """冒頭の1人の場面の見え方: change=(替わり始めの秒, 替わる秒の長さ)。"""
    at, long = change

    def faces(a, b, fps):
        for i in range(round((b - a) * fps)):
            t = a + i / fps
            yield t, 1 if t < at + long / 2 else 2, 0.01 if at - 1e-6 <= t < at + long - 1e-6 else 0.001
    return faces


def test_顔の直しは冒頭で1人で話す場面の終わりを切り替えでも溶け替わりでも見つける():
    from backend.program_package import face
    lock = {"ranges": [[0.0, 300.0]]}
    assert face.opening(lock, _rows((18.0, 1 / 30))) == {"from": 0.0, "to": 18.0, "fade": 0.0}
    assert face.opening(lock, _rows((37.0, 1.0))) == {"from": 0.0, "to": 37.0, "fade": 1.0}
    framed = {**lock, "picture": [{"from": 0.0, "to": 18.933, "fade": 0.967}]}   # 絵の枠の直しで測ってあれば、それを使う
    assert face.opening(framed, _rows((18.9, 1.0))) == {"from": 0.0, "to": 18.933, "fade": 0.967}
    assert face.opening(lock, lambda a, b, fps: iter([(0.0, 2, 0), (0.5, 2, 0), (1.0, 2, 0)])) is None


def test_顔の補正が途中で切れた所と急に変わる所を見つける():
    """第1回は頭の 2.2 秒と最後の 1 秒に補正が無く、顔が急に細くなる所が公開版に残った。"""
    from backend.program_package import face
    good = [0.037 + 0.002 * (i % 3 - 1) for i in range(600)]
    got = face.judge(good)
    assert got["usual"] == 0.037 and not got["jumps"] and not got["off"]
    late = [0.0] * 66 + good[:500] + [0.0] * 28
    got = face.judge(late)
    assert [a for a, _ in got["jumps"]] == [65, 565] or len(got["jumps"]) == 2
    assert got["off"][0][0] == 0 and abs(got["off"][0][1] - 65) <= 1 and got["off"][1][1] == 593
    # 横を向くと頬の片側が隠れ、効きがなだらかに下がって戻る（第2回の実物は 5.6% → 2.1% → 4.4%）。抜けではない
    turn = [0.05] * 300 + [0.05 - 0.029 * (1 - abs(i - 20) / 20) for i in range(41)] + [0.05] * 30
    assert not face.judge(turn)["off"] and not face.judge(turn)["jumps"]
    fade = [0.05] * 300 + [0.05 - 0.05 * i / 40 for i in range(41)] + [0.0] * 30   # なだらかでも、無くなれば抜け
    assert face.judge(fade)["off"]
    assert not face.judge([0.0] * 300)["off"]   # 光だけの直しは、顔の幅が変わらない


def _wall(n, seed=1):
    """動く模様（顔の代わりの絵。人の写真は使わない）。"""
    import numpy as np
    rng = np.random.default_rng(seed)
    base = np.repeat(np.repeat(rng.integers(40, 215, (34, 60, 3), np.uint8), 8, 0), 8, 1)
    return [np.roll(base, 3 * i, axis=1) for i in range(n)]


def test_戻った動画は頭のずれをそろえ短い物と小さい物は入れない(tmp_path, monkeypatch):
    import numpy as np
    from backend.program_package import face
    monkeypatch.setattr(face, "SIZE", (480, 272))
    monkeypatch.setattr(face, "SMALL", (480, 272))
    f = _wall(120)
    size = (480, 272)
    src = tmp_path / "元.mp4"
    face.write(iter(f), src, size)
    boxes = np.tile([180.0, 60, 300, 220] + [0.0] * 10, (120, 1))
    late, short, slip = (tmp_path / f"{n}.mp4" for n in ("late", "short", "slip"))
    face.write(iter([f[0], f[0], *f]), late, size)
    got = face.inspect(src, late, boxes)
    assert got["offset"] == 2 and got["problems"] == []
    face.write(iter(f[:100]), short, size)
    assert "長さが足りない" in face.inspect(src, short, boxes)["problems"][0]
    face.write(iter([*f[:70], *f[72:], *_wall(4, 2)]), slip, size)
    assert "途中でコマがずれる" in face.inspect(src, slip, boxes)["problems"][0]
    small = tmp_path / "small.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf", "scale=240:136", str(small)], check=True)
    assert "1080p" in face.inspect(src, small, boxes)["problems"][0]


def test_光の補正は明るさだけを変え顔の外と画素の位置は動かさない():
    import numpy as np
    from backend.program_package import face
    img = np.full((540, 960, 3), (120, 90, 110), np.uint8)
    img[120:420, 380:600] = (214, 170, 148)
    img[230:240, 420:460] = img[230:240, 520:560] = (60, 40, 40)
    at = np.array([380, 120, 600, 420, 440, 235, 540, 235, 490, 290, 450, 345, 530, 345], np.float32)
    change = []
    for name in ("弱め", "強め", "とても強め"):
        new = face.light(img, at, face.LEVELS[name])
        d = np.abs(new.astype(int) - img).max(2)
        assert d[:, :150].max() == d[:, 830:].max() == d[:20].max() == 0
        assert (new[232:238, 425:455].mean() < 90) and d[120:420, 380:600].max() < 90   # 目は目の所に残る
        change.append(d[120:420, 380:600].mean())
    assert change[0] < change[1] < change[2]


def test_顔の直しは人の補正を待つ間も進み戻った物が不合格なら止まる(tmp_path, monkeypatch):
    from backend.program_package import face, kai
    f = _kai_folder(tmp_path)
    lock = json.loads((f / "lock.json").read_text(encoding="utf-8"))
    spec = {"face": {"light": "なし", "hand": True}, "title": {"episode": "第3回"}}
    monkeypatch.setattr(face, "shape", lambda p: {"frames": 540})
    tools = {"faces": _rows((18.0, 1 / 30)), "clean": lambda lock, raw, a, b, out, size: Path(out).write_bytes(b"v")}
    put, notes = face.prepare(f, spec, lock, f / "raw.mp4", **tools)
    assert put is None and "人の補正はまだ" in notes[0]
    assert "リシェイプ" in (f / face.DIR / face.STEPS).read_text(encoding="utf-8")
    (f / face.DIR / "直した.mp4").write_bytes(b"w")
    monkeypatch.setattr(face, "inspect", lambda a, b: {"problems": ["顔の幅が急に変わる: 2.20 秒"], "notes": []})
    with pytest.raises(face.FaceError, match="急に変わる"):
        face.prepare(f, spec, lock, f / "raw.mp4", **tools)
    assert kai.init("r", "第3回", "山田太郎", [], "")["face"] == {"light": "強め", "hand": True}


def test_使った補正の場所と測った顔の幅は次の回の手順の目安に出る(tmp_path, monkeypatch):
    from backend.program_package import face
    f = _kai_folder(tmp_path)
    book = tmp_path / "records.json"
    monkeypatch.setattr(face, "check", lambda folder: {"narrow": 0.049})
    face.record(f, "スリム補正", "美麗さん", path=book)
    face.record(f, "リシェイプ", "美麗さん", path=book)   # 同じ回は書き直す
    assert len(json.loads(book.read_text(encoding="utf-8"))["records"]) == 1
    text = face.steps({"seconds": 19.0}, face.last_record(book))
    assert "「リシェイプ」" in text and "第3回は顔の幅が約 5% 細い" in text
    assert "顔を細くする補正" in face.steps({"seconds": 19.0}, None)
