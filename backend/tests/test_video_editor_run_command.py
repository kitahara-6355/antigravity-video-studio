import pytest
from unittest.mock import patch
import subprocess
from pathlib import Path
import sys

# バックエンドルートをパスに追加
sys.path.insert(0, str(Path(__file__).parent.parent))

from video_editor_engine import FFmpegEditor

def test_run_command_os_error():
    """OSError が発生した際に run_command が False とエラー内容を返すこと"""
    editor = FFmpegEditor()
    editor.ffmpeg_path = "dummy_ffmpeg"
    
    with patch("subprocess.run", side_effect=OSError("OS error mock")):
        success, msg = editor.run_command(["args"])
        assert not success
        assert "OS error mock" in msg

def test_run_command_value_error():
    """ValueError が発生した際に run_command が False とエラー内容を返すこと"""
    editor = FFmpegEditor()
    editor.ffmpeg_path = "dummy_ffmpeg"
    
    with patch("subprocess.run", side_effect=ValueError("Value error mock")):
        success, msg = editor.run_command(["args"])
        assert not success
        assert "Value error mock" in msg

def test_run_command_other_exceptions_propagate():
    """OSError/ValueError 以外の例外が発生した際はキャッチせずに伝播すること（修正後の挙動を保証）"""
    editor = FFmpegEditor()
    editor.ffmpeg_path = "dummy_ffmpeg"
    
    with patch("subprocess.run", side_effect=RuntimeError("Runtime error mock")):
        with pytest.raises(RuntimeError) as exc_info:
            editor.run_command(["args"])
        assert "Runtime error mock" in str(exc_info.value)


@pytest.fixture
def quiet_head(tmp_path):
    """頭 1.5 秒と 4〜5.5 秒が無音の、8 秒の動画。"""
    out = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=8",
                    "-f", "lavfi", "-i", "sine=f=440:d=8", "-filter_complex",
                    "[1:a]volume='if(between(t,0,1.5)+between(t,4,5.5),0,1)':eval=frame[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", str(out)], check=True)
    return out


def test_silence_is_found_from_the_ffmpeg_log(quiet_head):
    """silencedetect の結果は stderr に出る。stdout だけ見ると無音がいつも 0 件になる。"""
    from video_editor_engine import VideoEditorEngine

    starts, ends = VideoEditorEngine()._detect_silence_segments(quiet_head, -40, 1.0)
    assert starts == pytest.approx([0.0, 4.0], abs=0.1) and ends == pytest.approx([1.5, 5.5], abs=0.1)


@pytest.mark.parametrize("text", ["開始 10:30", "it's", "50%引き", "a\\b, [c]; d"])
def test_telop_text_does_not_break_the_filter(quiet_head, tmp_path, text):
    editor = FFmpegEditor()
    assert editor.add_telop(quiet_head, tmp_path / "one.mp4", text)
    assert editor.apply_batch_telops(quiet_head, tmp_path / "many.mp4", [{"text": text, "start": 0, "end": 2}])


def test_silence_that_starts_before_zero_keeps_its_pair():
    """話者分けの無音: 負の始まりを読み飛ばすと、始まりと終わりの組が1つずつずれる。"""
    from subtitle_engine.speaker_diarizer import SpeakerDiarizer

    log = "silence_start: -0.00133\nsilence_end: 1.5 | x\nsilence_start: 4\nsilence_end: 5.5 | x"
    got = SpeakerDiarizer.__new__(SpeakerDiarizer)._parse_silence_detect(log)
    assert got == [(0.0, 1.5), (4.0, 5.5)]


def test_subtitle_time_is_rounded_before_it_is_split():
    from subtitle_engine.formatter import SubtitleFormatter

    assert SubtitleFormatter._format_time_vtt(59.9996) == "00:01:00.000"
    assert SubtitleFormatter._format_time_srt(3599.9996) == "01:00:00,000"
    assert SubtitleFormatter._format_time_vtt(3661.5) == "01:01:01.500"


def _still(video, at, out):
    from PIL import Image
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(at), "-i", str(video), "-frames:v", "1", str(out)],
                   check=True)
    return Image.open(out).convert("RGB")


@pytest.fixture
def two_scenes(tmp_path):
    """前半 3 秒が青、後半 3 秒が緑の動画と、赤いロゴ。"""
    video, logo = tmp_path / "in.mp4", tmp_path / "logo.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=blue:s=1280x720:r=10:d=3", "-f", "lavfi",
                    "-i", "color=green:s=1280x720:r=10:d=3", "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                    "-map", "[v]", "-pix_fmt", "yuv420p", str(video)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=120x60", "-frames:v", "1",
                    str(logo)], check=True)
    return video, logo


def test_the_preview_shows_the_asked_moment(two_scenes, tmp_path):
    video, logo = two_scenes
    out = tmp_path / "p.png"
    from logo_overlay import LogoOverlay

    LogoOverlay().generate_preview_image(str(video), str(logo), str(out), time_offset=5.0)
    from PIL import Image
    r, g, b = Image.open(out).convert("RGB").getpixel((640, 500))
    assert g > 90 and b < 60


def test_the_fading_logo_appears(two_scenes, tmp_path):
    """ロゴを1コマだけ読むと、フェードの最初（透明）のまま最後まで見えない。"""
    video, logo = two_scenes
    out = tmp_path / "f.mp4"
    from logo_overlay import LogoOverlay

    LogoOverlay().apply_logo_with_fade(str(video), str(logo), str(out), opacity=1.0, fade_duration=1.0)
    r, g, b = _still(out, 2.0, tmp_path / "s.png").getpixel((40, 40))
    assert r > 180 and b < 80
    seconds = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    str(out)], capture_output=True, text=True, check=True).stdout)
    assert seconds == pytest.approx(6.0, abs=0.2)
