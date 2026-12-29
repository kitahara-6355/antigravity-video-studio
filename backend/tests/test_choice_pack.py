"""美麗さんが選ぶ画面に渡す問いと選ぶもの（choice_pack）。"""
import json
import shutil
import subprocess

import pytest
from subtitle_engine import choice_pack as cp


def _spec(tmp_path):
    for n in ("a.png", "b.png", "s1.wav", "s2.wav"):
        (tmp_path / n).write_bytes(b"x")
    return {"title": "上野さんの回", "due": "2026-12-20", "questions": [
        {"id": "thumb", "kind": "image", "title": "サムネはどれにしますか",
         "options": [{"key": "a", "label": "笑顔", "path": "a.png"}, {"key": "b", "label": "書く手", "path": "b.png"}]},
        {"id": "music", "kind": "audio", "title": "曲はどれにしますか",
         "options": [{"key": "a", "label": "明るい", "path": "s1.wav", "start": 12, "seconds": 30},
                     {"key": "b", "label": "静か", "path": "s2.wav"}]},
        {"id": "scenes", "kind": "scenes", "title": "直したい場面はありますか"}]}


def _fake_run(cmd):
    with open(cmd[-1], "wb") as fh:
        fh.write(b"ok")


def test_make_writes_choices_without_local_paths(tmp_path):
    out = tmp_path / "out"
    calls = []
    p = cp.make(_spec(tmp_path), out, base=tmp_path, run=lambda c: (calls.append(c), _fake_run(c)))
    doc = json.loads(p.read_text(encoding="utf-8"))
    assert doc["kind"] == cp.KIND and doc["due"] == "2026-12-20"
    thumb, music, scenes = doc["questions"]
    assert [o["file"] for o in thumb["options"]] == ["choice_thumb_a.jpg", "choice_thumb_b.jpg"]
    assert music["options"][0]["mime"] == "audio/mp4"
    assert "options" not in scenes
    assert "path" not in json.dumps(doc)  # 手元のパスは Drive に出さない
    # 曲は start・seconds で切る
    a = calls[2]
    assert a[a.index("-ss") + 1] == "12.000" and a[a.index("-t") + 1] == "30.000"


@pytest.mark.parametrize("bad, msg", [
    ({"questions": []}, "問いがありません"),
    ({"questions": [{"id": "Thumb", "kind": "image", "title": "x"}]}, "英小文字"),
    ({"questions": [{"id": "t", "kind": "video", "title": "x"}]}, "kind"),
    ({"questions": [{"id": "t", "kind": "image", "title": "x", "options": [{"key": "a", "label": "a", "path": "a"}]}]},
     "2つ以上"),
    ({"questions": [{"id": "t", "kind": "image", "title": "x",
                     "options": [{"key": "a", "label": "a", "path": "a"}, {"key": "a", "label": "b", "path": "b"}]}]},
     "重なって"),
    ({"questions": [{"id": "s", "kind": "scenes", "title": "x", "options": [{"key": "a"}]}]}, "要りません"),
])
def test_check_refuses_what_the_page_cannot_read(bad, msg):
    with pytest.raises(ValueError, match=msg):
        cp.check(bad)


def test_missing_source_stops(tmp_path):
    spec = _spec(tmp_path)
    (tmp_path / "b.png").unlink()
    with pytest.raises(ValueError, match="元のファイルがありません"):
        cp.make(spec, tmp_path / "out", base=tmp_path, run=_fake_run)


def test_too_big_asset_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "MAX_ASSET_BYTES", 1)
    with pytest.raises(ValueError, match="大きすぎます"):
        cp.make(_spec(tmp_path), tmp_path / "out", base=tmp_path, run=_fake_run)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg が要る")
def test_real_ffmpeg_makes_small_files(tmp_path):
    ff = shutil.which("ffmpeg")
    spec = _spec(tmp_path)  # 先に置き場を作り、本物の絵と音で上書きする
    for n, color in (("a.png", "pink"), ("b.png", "gold")):
        subprocess.run([ff, "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color={color}:s=1920x1080",
                        "-frames:v", "1", str(tmp_path / n)], check=True)
    for n, hz in (("s1.wav", 440), ("s2.wav", 660)):
        subprocess.run([ff, "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration=60",
                        str(tmp_path / n)], check=True)
    p = cp.make(spec, tmp_path / "out", base=tmp_path)
    out = p.parent
    assert (out / "choice_thumb_a.jpg").stat().st_size < cp.MAX_ASSET_BYTES
    probe = shutil.which("ffprobe")
    if probe:
        dur = float(subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    str(out / "choice_music_a.m4a")], capture_output=True, text=True, check=True).stdout)
        assert 29 < dur < 31
        w = subprocess.run([probe, "-v", "error", "-select_streams", "v", "-show_entries", "stream=width",
                            "-of", "csv=p=0", str(out / "choice_thumb_a.jpg")], capture_output=True, text=True, check=True).stdout
        assert int(w) == 1280


def test_upload_replaces_by_name_through_the_official_cli(tmp_path, monkeypatch):
    """公式の CLI 越しでも、同じ名前は中身だけ差し替え（id は変えない）、無ければ作る。直接の API の鍵は取らない。"""
    from backend.services import gws_drive

    (tmp_path / "a.jpg").write_bytes(b"new")
    (tmp_path / cp.CHOICES).write_text(json.dumps({"questions": [{"options": [
        {"key": "a", "file": "a.jpg", "mime": "image/jpeg"}, {"key": "b"}]}]}), encoding="utf-8")
    log = []

    class Files:
        def _r(self, value):
            return type("R", (), {"execute": staticmethod(lambda: value)})

        def list(self, q):
            return self._r({"files": [{"id": "OLD"}] if "'a.jpg'" in q else []})

        def update(self, fileId, media_body):
            log.append(("update", fileId, media_body.mimetype()))
            return self._r({"id": fileId})

        def create(self, body, media_body):
            log.append(("create", body, media_body.mimetype()))
            return self._r({"id": "NEW"})

    monkeypatch.setenv(gws_drive.VIA_ENV, "cli")
    monkeypatch.setattr(cp.rp, "access_token", lambda: pytest.fail("直接の API の鍵を取った"))
    monkeypatch.setattr(gws_drive, "build_drive", lambda scopes: type("D", (), {"files": lambda self: Files()})())
    assert cp.upload(tmp_path, "PACK") == "?pack=PACK&ui=pick"
    assert log == [("update", "OLD", "image/jpeg"),
                   ("create", {"name": cp.CHOICES, "parents": ["PACK"]}, "application/json")]
    assert json.loads((tmp_path / cp.CHOICES).read_text(encoding="utf-8"))["questions"][0]["options"][0]["id"] == "OLD"
