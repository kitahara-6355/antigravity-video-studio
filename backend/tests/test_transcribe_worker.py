import os
import json
import asyncio
import pytest
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from agents.pipeline_types import PipelineContext, StageResult
from agents.workers.transcribe_worker import TranscribeWorker


def test_transcribe_worker_metadata():
    worker = TranscribeWorker()
    assert worker.name == "\u6587\u5b57\u8d77\u3053\u3057"
    assert worker.get_definition_of_done() == "\u5b57\u5e55\u30bb\u30b0\u30e1\u30f3\u30c8\u304c1\u4ef6\u4ee5\u4e0a\u751f\u6210\u3055\u308c\u3001\u5404\u30bb\u30b0\u30e1\u30f3\u30c8\u306b\u30bf\u30a4\u30e0\u30b9\u30bf\u30f3\u30d7\u304c\u4ed8\u4e0e\u3055\u308c\u3066\u3044\u308b\u3053\u3068"
    
    res_ok = StageResult(stage_name="\u6587\u5b57\u8d77\u3053\u3057", success=True, data={"segment_count": 5})
    res_fail = StageResult(stage_name="\u6587\u5b57\u8d77\u3053\u3057", success=False, data={"segment_count": 5})
    res_zero = StageResult(stage_name="\u6587\u5b57\u8d77\u3053\u3057", success=True, data={"segment_count": 0})
    
    assert worker.verify(res_ok) is True
    assert worker.verify(res_fail) is False
    assert worker.verify(res_zero) is False


def test_load_segments_from_checkpoint(tmp_path):
    worker = TranscribeWorker()
    # 存在しないパス
    assert worker._load_segments_from_checkpoint(tmp_path / "not_exist.jsonl") == []
    
    # 正常なデータ
    cp_file = tmp_path / "chk.jsonl"
    segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 1.0, "end": 2.0, "text": "World"}
    ]
    with open(cp_file, "w", encoding="utf-8") as f:
        for seg in segments:
            f.write(json.dumps(seg) + "\n")
            
    loaded = worker._load_segments_from_checkpoint(cp_file)
    assert loaded == segments


def test_read_stdout_worker():
    worker = TranscribeWorker()
    
    # 正常なJSONのパース
    proc = MagicMock()
    proc.stdout = [
        '{"progress": 50}\n',
        '{"status": "completed", "device": "cuda", "model": "small"}\n',
        '\n',  # 空行
        'invalid json\n'  # パースエラー
    ]
    state = {"last_result": None, "thread_exception": None}
    worker._read_stdout_worker(proc, state)
    
    assert state["last_result"] == {"status": "completed", "device": "cuda", "model": "small"}
    assert state["thread_exception"] is None


def test_read_stdout_worker_io_error():
    worker = TranscribeWorker()
    
    # ValueError, OSError の例外発生テスト (スレッド内で安全にキャッチされること)
    class ErrorIterator:
        def __iter__(self):
            return self
        def __next__(self):
            raise OSError("mocked os error")
            
    proc = MagicMock()
    proc.stdout = ErrorIterator()
    state = {"last_result": None, "thread_exception": None}
    
    worker._read_stdout_worker(proc, state)
    assert state["thread_exception"] is None


def test_read_stdout_worker_unexpected_exception():
    worker = TranscribeWorker()
    
    # 予期しない例外のテスト (state["thread_exception"] に格納されること)
    class UnexpectedErrorIterator:
        def __iter__(self):
            return self
        def __next__(self):
            raise RuntimeError("unexpected error")
            
    proc = MagicMock()
    proc.stdout = UnexpectedErrorIterator()
    state = {"last_result": None, "thread_exception": None}
    
    worker._read_stdout_worker(proc, state)
    assert isinstance(state["thread_exception"], RuntimeError)


def test_handle_timeout(tmp_path):
    worker = TranscribeWorker()
    proc = MagicMock()
    
    # ケース1: チェックポイントファイルが存在しないか、サイズが小さい場合 -> RuntimeError
    checkpoint_path = tmp_path / "small_chk.jsonl"
    checkpoint_path.write_text("a" * 100)  # 500バイト未満
    
    with pytest.raises(RuntimeError) as excinfo:
        worker._handle_timeout(proc, str(checkpoint_path), "small", 600)
    assert "\u30bf\u30a4\u30e0\u30a2\u30a6\u30c8" in str(excinfo.value)
    proc.kill.assert_called_once()
    proc.wait.assert_called_once_with(timeout=10)

    # ケース2: proc.wait が TimeoutExpired をスローする場合 (ハング防止の検証)
    proc_timeout = MagicMock()
    proc_timeout.wait.side_effect = subprocess.TimeoutExpired(cmd="whisper", timeout=10)
    checkpoint_path_timeout = tmp_path / "small_chk_timeout.jsonl"
    checkpoint_path_timeout.write_text("a" * 100)
    with pytest.raises(RuntimeError):
        worker._handle_timeout(proc_timeout, str(checkpoint_path_timeout), "small", 600)
        
    # ケース3: チェックポイントファイルが十分大きい場合 -> 部分結果で続行
    checkpoint_path_ok = tmp_path / "large_chk.jsonl"
    checkpoint_path_ok.write_text("a" * 600)  # 500バイトより大きい
    
    proc_ok = MagicMock()
    result = worker._handle_timeout(proc_ok, str(checkpoint_path_ok), "small", 600)
    assert result == {"status": "completed", "device": "timeout_partial", "model": "small"}


def _fake_whisper(tmp_path, monkeypatch, body: str, limit: int):
    """本物の子プロセスを、短い偽のスクリプトと短い上限（limit 秒）で動かす。"""
    import sys as _sys
    import agents.workers.transcribe_worker as tw
    script = tmp_path / "fake_whisper.py"
    script.write_text(body, encoding="utf-8")
    real, real_wait = subprocess.Popen, subprocess.Popen.wait
    monkeypatch.setattr(real, "wait", lambda self, timeout=None: real_wait(self, limit if timeout == 3600 else timeout))
    monkeypatch.setattr(tw.subprocess, "Popen",
                        lambda cmd, **kw: real([_sys.executable, str(script), *cmd[2:]], **kw))
    return tw


def test_時間切れなら終わるのを待たずに止める(tmp_path, monkeypatch):
    """止める前に stderr を読み切ろうとして、子が終わるまで戻らなかった（60分の上限が効かない）。"""
    import time as _time
    tw = _fake_whisper(tmp_path, monkeypatch, "import time\ntime.sleep(20)\n", limit=1)
    t0 = _time.time()
    with pytest.raises(RuntimeError, match="タイムアウト"):
        tw.TranscribeWorker()._run_whisper_subprocess("in.mp4", str(tmp_path / "cp.jsonl"), "small")
    assert _time.time() - t0 < 10


def test_子の記録が多くても止まらない(tmp_path, monkeypatch):
    """stderr を読まないとパイプが埋まり、子が書き込みで止まっていた。"""
    tw = _fake_whisper(tmp_path, monkeypatch,
                       "import json, sys\n"
                       "sys.stderr.write('x' * 300_000)\n"
                       "sys.stderr.flush()\n"
                       "print(json.dumps({'status': 'completed', 'device': 'cpu'}))\n", limit=8)
    r = tw.TranscribeWorker()._run_whisper_subprocess("in.mp4", str(tmp_path / "cp.jsonl"), "small")
    assert r["status"] == "completed"


def test_起こせない区間がある結果は知らせて控えを残さない(tmp_path, monkeypatch):
    import asyncio
    import agents.workers.transcribe_worker as tw
    from agents.pipeline_types import PipelineContext
    from subtitle_engine.video_hash import get_checkpoint_path
    video = tmp_path / "in.mp4"
    video.write_bytes(b"0" * 100)
    cp = get_checkpoint_path(str(video))
    monkeypatch.setattr(tw, "transcribe_engine", lambda: "whisper")

    def fake_run(self, video_path, checkpoint_path, model_size):
        with open(checkpoint_path, "w", encoding="utf-8") as f:
            for i in range(40):
                f.write('{"start": %d, "end": %d, "text": "あいうえお"}\n' % (i, i + 1))
        return {"status": "completed", "device": "cpu", "failed_ranges": [[300.0, 600.0]]}

    monkeypatch.setattr(tw.TranscribeWorker, "_run_whisper_subprocess", fake_run)
    ctx = PipelineContext(video_path=str(video))
    r = asyncio.run(tw.TranscribeWorker().execute(ctx))
    assert r.success and len(ctx.segments) == 40
    assert any("5:00〜10:00" in w for w in ctx.warnings)
    from pathlib import Path as _P
    assert not _P(cp).exists()


def test_途中で止まった音声ファイルを使い回さない(tmp_path, monkeypatch):
    from subtitle_engine import whisper_subprocess as ws
    video = tmp_path / "in.mp4"
    video.write_bytes(b"0" * 100)

    def cut_off(cmd, **kw):
        with open(cmd[-1], "wb") as f:
            f.write(b"0" * 5000)
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(subprocess, "run", cut_off)
    with pytest.raises(subprocess.TimeoutExpired):
        ws.extract_audio_wav(str(video), str(tmp_path))
    assert not list(tmp_path.glob("*.wav"))


def test_落ちたチャンクと声の無いチャンクを分ける():
    from subtitle_engine.whisper_subprocess import transcribe_chunk
    quiet, broken = MagicMock(), MagicMock()
    quiet.transcribe.return_value = (iter([]), None)
    broken.transcribe.side_effect = RuntimeError("GPU")
    failed = []
    assert transcribe_chunk(quiet, "a.wav", 0.0, "ja", 0, 2, failed=failed) == [] and failed == []
    assert transcribe_chunk(broken, "b.wav", 0.0, "ja", 1, 2, failed=failed) == [] and failed == [1]


@patch("agents.workers.transcribe_worker.subprocess.Popen")
def test_run_whisper_subprocess_success(mock_popen, tmp_path):
    worker = TranscribeWorker()
    
    # 正常終了のモック
    proc = MagicMock()
    proc.returncode = 0
    proc.stdout = MagicMock()
    proc.stdout.__iter__.return_value = ['{"status": "completed", "device": "cuda", "model": "small"}']
    proc.stderr = MagicMock()
    mock_popen.return_value = proc
    
    checkpoint_path = tmp_path / "dummy.jsonl"
    result = worker._run_whisper_subprocess("dummy.mp4", str(checkpoint_path), "small")
    
    assert result == {"status": "completed", "device": "cuda", "model": "small"}
    proc.stdout.close.assert_called_once()
    proc.stderr.close.assert_called_once()


@patch("agents.workers.transcribe_worker.subprocess.Popen")
def test_run_whisper_subprocess_timeout(mock_popen, tmp_path):
    worker = TranscribeWorker()
    
    # タイムアウトのモック
    proc = MagicMock()
    proc.wait.side_effect = subprocess.TimeoutExpired(cmd="whisper", timeout=600)
    proc.stdout = MagicMock()
    proc.stdout.__iter__.return_value = []
    proc.stderr = MagicMock()
    mock_popen.return_value = proc
    
    checkpoint_path = tmp_path / "dummy_timeout.jsonl"
    checkpoint_path.write_text("a" * 600)  # 部分結果がある状態
    
    result = worker._run_whisper_subprocess("dummy.mp4", str(checkpoint_path), "small")
    assert result == {"status": "completed", "device": "timeout_partial", "model": "small"}


@patch("agents.workers.transcribe_worker.subprocess.Popen")
def test_run_whisper_subprocess_thread_exception(mock_popen, tmp_path):
    worker = TranscribeWorker()
    
    # スレッド例外のモック
    class BuggyStdout:
        def __iter__(self):
            return self
        def __next__(self):
            raise RuntimeError("thread dead")
            
    proc = MagicMock()
    proc.returncode = 0
    proc.stdout = BuggyStdout()
    proc.stderr = MagicMock()
    mock_popen.return_value = proc
    
    checkpoint_path = tmp_path / "dummy_thread_error.jsonl"
    
    with pytest.raises(RuntimeError) as excinfo:
        worker._run_whisper_subprocess("dummy.mp4", str(checkpoint_path), "small")
    assert "stdout" in str(excinfo.value)


@patch("agents.workers.transcribe_worker.subprocess.Popen")
def test_run_whisper_subprocess_fallback(mock_popen, tmp_path):
    worker = TranscribeWorker()
    
    # last_result が completed でないが、returncode=0 でチェックポイントが存在する（フォールバック）
    proc = MagicMock()
    proc.returncode = 0
    proc.stdout = MagicMock()
    proc.stdout.__iter__.return_value = ['{"status": "unknown"}']  # completed ではない
    proc.stderr = MagicMock()
    mock_popen.return_value = proc
    
    checkpoint_path = tmp_path / "fallback.jsonl"
    checkpoint_path.write_text("a" * 1100)  # > 1000 バイト
    
    result = worker._run_whisper_subprocess("dummy.mp4", str(checkpoint_path), "small")
    assert result == {"status": "completed", "device": "unknown", "model": "small"}


@patch("agents.workers.transcribe_worker.subprocess.Popen")
def test_run_whisper_subprocess_failure(mock_popen, tmp_path):
    worker = TranscribeWorker()
    
    # 完全に失敗するケース (returncode != 0 かつ checkpointなし)
    proc = MagicMock()
    proc.returncode = 1
    proc.stdout = MagicMock()
    proc.stdout.__iter__.return_value = []
    proc.stderr = MagicMock()
    proc.stderr.read.return_value = "Whisper CUDA Error!"
    mock_popen.return_value = proc
    
    checkpoint_path = tmp_path / "failed.jsonl"
    
    with pytest.raises(RuntimeError) as excinfo:
        worker._run_whisper_subprocess("dummy.mp4", str(checkpoint_path), "small")
    assert "Whisper\u30b5\u30d6\u30d7\u30ed\u30bb\u30b9\u5931\u6557" in str(excinfo.value)
    assert "Whisper CUDA Error!" in str(excinfo.value)


@patch("agents.workers.transcribe_worker.subprocess.Popen")
def test_run_whisper_subprocess_close_exceptions(mock_popen, tmp_path):
    worker = TranscribeWorker()
    
    proc = MagicMock()
    proc.returncode = 0
    proc.stdout = MagicMock()
    proc.stdout.__iter__.return_value = ['{"status": "completed", "device": "cuda", "model": "small"}']
    # close() 時に例外を発生させる
    proc.stdout.close.side_effect = OSError("stdout close error")
    
    proc.stderr = MagicMock()
    proc.stderr.close.side_effect = OSError("stderr close error")
    
    mock_popen.return_value = proc
    
    checkpoint_path = tmp_path / "close_err.jsonl"
    result = worker._run_whisper_subprocess("dummy.mp4", str(checkpoint_path), "small")
    
    # 例外が握りつぶされ、正常に結果が返ることを確認
    assert result == {"status": "completed", "device": "cuda", "model": "small"}
    proc.stdout.close.assert_called_once()
    proc.stderr.close.assert_called_once()


@pytest.mark.asyncio
async def test_execute_cached(tmp_path):
    # すでにチェックポイント（キャッシュ）が存在する場合
    worker = TranscribeWorker()
    
    video_path = tmp_path / "dummy.mp4"
    video_path.write_text("dummy video content")
    
    from subtitle_engine.video_hash import get_checkpoint_path, OLD_CHECKPOINT_NAME
    checkpoint_path = Path(get_checkpoint_path(video_path))
    
    # 旧形式キャッシュファイルも配置して、警告ログが出力されるルートを通す
    old_checkpoint = video_path.parent / OLD_CHECKPOINT_NAME
    old_checkpoint.write_text("old cache content")
    
    # 有効なチェックポイントファイル（> 1000 バイト）
    segments = [{"start": 0.0, "end": 2.0, "text": "Cached Hello"}]
    with open(checkpoint_path, "w", encoding="utf-8") as f:
        for seg in segments:
            f.write(json.dumps(seg) + "\n")
    # サイズを1000バイトより大きくするためパディングを足す
    checkpoint_path.write_text(checkpoint_path.read_text() + " " * 1100)
    
    ctx = PipelineContext(video_path=str(video_path))
    
    result = await worker.execute(ctx)
    assert result.success is True
    assert "\u30bb\u30b0\u30e1\u30f3\u30c8\u691c\u51fa (\u30ad\u30e3\u30c3\u30b7\u30e5)" in result.detail
    assert len(ctx.segments) == len(segments)
    assert ctx.segments[0]["start"] == segments[0]["start"]


@pytest.mark.asyncio
@patch("agents.workers.transcribe_worker.TranscribeWorker._run_whisper_subprocess")
async def test_execute_run_subprocess(mock_run_sub, tmp_path):
    # キャッシュが存在しないため、サブプロセスを実行するケース
    worker = TranscribeWorker()
    
    video_path = tmp_path / "dummy.mp4"
    video_path.write_text("dummy video content")
    
    from subtitle_engine.video_hash import get_checkpoint_path
    checkpoint_path = Path(get_checkpoint_path(video_path))
    
    # サブプロセスが完了した後にチェックポイントファイルが書かれるので、
    # _run_whisper_subprocess の side_effect としてチェックポイントファイルを書き出すようにする
    segments = [{"start": 0.0, "end": 3.0, "text": "Subprocess Hello"}]
    
    def side_effect(vid, cp, model):
        with open(cp, "w", encoding="utf-8") as f:
            for seg in segments:
                f.write(json.dumps(seg) + "\n")
        return {"status": "completed", "device": "cuda", "model": "small"}
        
    mock_run_sub.side_effect = side_effect
    
    ctx = PipelineContext(video_path=str(video_path))
    
    result = await worker.execute(ctx)
    assert result.success is True
    assert len(ctx.segments) == len(segments)
    assert ctx.segments[0]["start"] == segments[0]["start"]
    assert result.data["device"] == "cuda"
    assert result.data["model"] == "small"


@pytest.mark.asyncio
async def test_execute_exception(tmp_path):
    # 例外が発生した場合のテスト
    worker = TranscribeWorker()
    
    # 存在しない動画ファイルを設定すると、compute_video_hash で FileNotFoundError が発生する
    ctx = PipelineContext(video_path=str(tmp_path / "non_existent.mp4"))
    
    result = await worker.execute(ctx)
    assert result.success is False
    assert "\u52d5\u753b\u30d5\u30a1\u30a4\u30eb\u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093" in result.detail


def test_load_segments_from_checkpoint_parse_error(tmp_path):
    worker = TranscribeWorker()
    cp_file = tmp_path / "chk_bad.jsonl"
    
    with open(cp_file, "w", encoding="utf-8") as f:
        f.write('{"start": 0.0, "end": 1.0, "text": "Hello"}\n')
        f.write('invalid_json_here\n')
        f.write('\n')
        
    loaded = worker._load_segments_from_checkpoint(cp_file)
    assert len(loaded) == 1
    assert loaded[0]["text"] == "Hello"


@patch("agents.workers.transcribe_worker.subprocess.Popen")
def test_run_whisper_subprocess_still_running_normal(mock_popen, safe_popen_mock, tmp_path):
    worker = TranscribeWorker()
    
    proc = safe_popen_mock(returncode=0)
    proc.poll.return_value = None  # まだ実行中と判定させる
    proc.stdout.__iter__.return_value = []
    mock_popen.return_value = proc
    
    checkpoint_path = tmp_path / "still_running_ok.jsonl"
    checkpoint_path.write_text("a" * 1100)
    
    result = worker._run_whisper_subprocess("dummy.mp4", str(checkpoint_path), "small")
    assert result == {"status": "completed", "device": "unknown", "model": "small"}
    proc.kill.assert_called_once()
    proc.wait.assert_called_with(timeout=5)


@patch("agents.workers.transcribe_worker.subprocess.Popen")
def test_run_whisper_subprocess_still_running_oserror(mock_popen, safe_popen_mock, tmp_path):
    worker = TranscribeWorker()
    
    proc = safe_popen_mock(returncode=0)
    proc.poll.return_value = None  # まだ実行中と判定させる
    proc.kill.side_effect = OSError("mocked os error during kill")
    proc.stdout.__iter__.return_value = []
    mock_popen.return_value = proc
    
    checkpoint_path = tmp_path / "still_running_err.jsonl"
    checkpoint_path.write_text("a" * 1100)
    
    result = worker._run_whisper_subprocess("dummy.mp4", str(checkpoint_path), "small")
    assert result == {"status": "completed", "device": "unknown", "model": "small"}
    proc.kill.assert_called_once()


@patch("agents.workers.transcribe_worker.subprocess.Popen")
def test_run_whisper_subprocess_stderr_read_exception(mock_popen, tmp_path):
    worker = TranscribeWorker()
    
    # proc.stderr.read() 呼び出し時に OSError が発生するケース
    proc = MagicMock()
    proc.returncode = 1
    proc.stdout = MagicMock()
    proc.stdout.__iter__.return_value = []
    proc.stderr = MagicMock()
    proc.stderr.read.side_effect = OSError("read error")
    mock_popen.return_value = proc
    
    checkpoint_path = tmp_path / "read_failed.jsonl"
    
    with pytest.raises(RuntimeError) as excinfo:
        worker._run_whisper_subprocess("dummy.mp4", str(checkpoint_path), "small")
    assert "Whisperサブプロセス失敗" in str(excinfo.value)


# --- エンジンの切り替え（R2.5-C4: 主は Gemini、従は Whisper）--------------------------


def _video(tmp_path):
    v = tmp_path / "v.mp4"
    v.write_bytes(b"\x00" * 2048)
    return v


def test_gemini_engine_fills_segments_and_names_the_engine(tmp_path, monkeypatch):
    from subtitle_engine import gemini_transcriber
    monkeypatch.setenv("AVS_TRANSCRIBE_ENGINE", "gemini")
    segs = [{"start": 0.0, "end": 1.0, "text": "あ" * 300, "sourceStart": 0.0, "sourceEnd": 1.0, "words": []}]
    monkeypatch.setattr(gemini_transcriber, "transcribe", lambda path, **kw: gemini_transcriber.TranscribeResult(
        segments=segs, model="gemini-3.6-flash", chunks=1, models_used=["gemini-3.6-flash"]))
    ctx = PipelineContext(video_path=str(_video(tmp_path)))

    result = asyncio.run(TranscribeWorker().execute(ctx))

    assert result.success
    assert result.data["engine"] == "gemini"
    assert ctx.segments == segs
    assert list(tmp_path.glob("_gemini_*.jsonl")), "Gemini の結果を再開用に残す"


def test_a_failed_gemini_switches_to_whisper_and_says_so(tmp_path, monkeypatch):
    from subtitle_engine import gemini_transcriber
    monkeypatch.setenv("AVS_TRANSCRIBE_ENGINE", "gemini")

    def boom(path, **kw):
        raise gemini_transcriber.TranscriptionError("チャンク 2/3 を起こせません")
    monkeypatch.setattr(gemini_transcriber, "transcribe", boom)
    worker = TranscribeWorker()

    def fake_whisper(video, checkpoint, model):
        Path(checkpoint).write_text(json.dumps({"start": 0, "end": 1, "text": "w" * 1200}) + "\n", encoding="utf-8")
        return {"status": "completed", "device": "cpu"}
    monkeypatch.setattr(worker, "_run_whisper_subprocess", fake_whisper)
    ctx = PipelineContext(video_path=str(_video(tmp_path)))

    result = asyncio.run(worker.execute(ctx))

    assert result.success and result.data.get("engine") != "gemini"
    assert any("Whisper に切り替え" in w for w in ctx.warnings)


def test_an_unknown_engine_fails_the_stage(tmp_path, monkeypatch):
    monkeypatch.setenv("AVS_TRANSCRIBE_ENGINE", "whisperx")
    ctx = PipelineContext(video_path=str(_video(tmp_path)))

    result = asyncio.run(TranscribeWorker().execute(ctx))

    assert not result.success
    assert "AVS_TRANSCRIBE_ENGINE" in result.detail


def test_a_failed_gemini_uses_the_local_listener_when_it_is_ready(tmp_path, monkeypatch):
    from subtitle_engine import aligner, gemini_transcriber
    monkeypatch.setenv("AVS_TRANSCRIBE_ENGINE", "gemini")

    def boom(path, **kw):
        raise gemini_transcriber.TranscriptionError("枠切れ")
    monkeypatch.setattr(gemini_transcriber, "transcribe", boom)
    monkeypatch.setattr(aligner, "available", lambda: True)
    monkeypatch.setattr(aligner, "tokens_for", lambda media: [("あ", 1.0), ("い", 1.2), ("う", 4.0)])
    ctx = PipelineContext(video_path=str(_video(tmp_path)))

    result = asyncio.run(TranscribeWorker().execute(ctx))

    assert result.success and result.data["engine"] == "local"
    assert [s["text"] for s in ctx.segments] == ["あい", "う"]
    assert any("手元の音声認識で起こしました" in w and "枠切れ" in w for w in ctx.warnings)


# --- お客さまの素材（customer_mode・local_listeners）------------------------------------


@pytest.fixture
def customer(monkeypatch):
    """お客さま用にする。鍵は本物の形の値を入れておき、外れることも見る。"""
    import http.client

    import httpx
    import requests

    from backend import customer_mode
    monkeypatch.setenv("GOOGLE_API_KEY", "not-a-dummy")
    monkeypatch.setenv(customer_mode.ENV, "1")
    for owner, name in ((http.client.HTTPConnection, "putrequest"), (httpx.Client, "send"),
                        (httpx.AsyncClient, "send"), (requests.Session, "send")):
        monkeypatch.setattr(owner, name, getattr(owner, name))   # 終わったら見張りを外す
    customer_mode.enter()
    return customer_mode


class _Heard:
    """区間の番号を字にして返す、手元の聞き取りの代わり。"""

    def __init__(self, key):
        self.key, self.n = key, 0

    def create_stream(self):
        import types
        return types.SimpleNamespace(accept_waveform=lambda *a: None, result=types.SimpleNamespace(text=""))

    def decode_stream(self, stream):
        stream.result.text = f"こんにちは皆さんお元気ですか{self.n}番です"
        self.n += 1


def _listen(monkeypatch, seconds=20):
    import numpy as np
    from subtitle_engine import aligner, local_listeners
    pcm = np.ones(16000 * seconds, dtype=np.float32) * 0.1
    pcm[16000 * 10 - 4000:16000 * 10 + 4000] = 0    # 10 秒の所で2つに切れる
    monkeypatch.setattr(aligner, "_read_pcm", lambda m: pcm)
    monkeypatch.setattr(local_listeners, "missing", lambda: [])
    monkeypatch.setattr(local_listeners.listen, "__kwdefaults__", {"recognizer": _Heard, "pcm": None})
    return local_listeners


def test_customer_material_never_reaches_gemini_and_waits_for_the_reading(tmp_path, monkeypatch, customer):
    from subtitle_engine import gemini_transcriber
    monkeypatch.setenv("AVS_TRANSCRIBE_ENGINE", "gemini")   # 指定があっても、お客さま用が勝つ
    monkeypatch.setattr(gemini_transcriber, "transcribe", lambda *a, **k: pytest.fail("Gemini を呼んだ"))
    local = _listen(monkeypatch)
    video = _video(tmp_path)

    first = asyncio.run(TranscribeWorker().execute(PipelineContext(video_path=str(video))))
    assert not first.success and "Claude が読んで" in first.detail

    page = next(tmp_path.glob("_local_sheet_*.md"))
    assert page.read_text(encoding="utf-8").count("- whisper: ") == 2
    local._cache(video, "reading").write_text(json.dumps(
        {"rows": {"0": "はい、皆さんこんにちは。／お元気ですか。", "1": "ありがとうございます。"}}), encoding="utf-8")
    ctx = PipelineContext(video_path=str(video))
    second = asyncio.run(TranscribeWorker().execute(ctx))
    assert second.success and second.data["engine"] == "local"
    assert [s["text"] for s in ctx.segments] == ["はい、皆さんこんにちは。", "お元気ですか。", "ありがとうございます。"]
    assert ctx.segments[0]["start"] == 0 and ctx.segments[-1]["end"] == pytest.approx(20, abs=0.1)


def test_a_reading_with_holes_or_invented_words_is_sent_back(tmp_path, monkeypatch):
    local = _listen(monkeypatch)
    got = local.listen(_video(tmp_path))
    assert local.problems({"0": "はい皆さんこんにちはお元気ですか"}, got) == ["1 番の答えが無い"]
    bad = local.problems({"0": "", "1": "聞いていない言葉" * 10}, got)
    assert "ほとんど無い" in bad[0] and "ずっと長い" in bad[1]


def test_audio_is_cut_at_quiet_places_without_gaps():
    import numpy as np
    from subtitle_engine import local_listeners
    pcm = np.ones(16000 * 30, dtype=np.float32) * 0.2
    pcm[16000 * 9:16000 * 9 + 8000] = 0
    spans = local_listeners.cut(pcm)
    assert 9 <= spans[0][1] <= 9.5
    assert all(b - a <= local_listeners.MAX_SEC for a, b in spans)
    assert [a for a, _ in spans[1:]] == [b for _, b in spans[:-1]] and spans[-1][1] == 30


def test_customer_mode_drops_the_key_and_blocks_other_hosts(customer):
    import importlib.util
    import urllib.request

    import httpx
    import requests
    assert "GOOGLE_API_KEY" not in os.environ
    os.environ["GOOGLE_API_KEY"] = "back-again"   # .env を読み直して鍵が戻っても渡さない
    # 他のテストが偽物に差し替えていることがあるので、本物をファイルから読む
    spec = importlib.util.spec_from_file_location(
        "factory_for_customer", Path(__file__).resolve().parents[1] / "gemini_client_factory.py")
    factory = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(factory)
    assert factory._get_raw_client() is None
    url = "https://generativelanguage.googleapis.com/v1beta/models"
    for send in (httpx.get, requests.get, urllib.request.urlopen):
        with pytest.raises(customer.SendBlocked):
            send(url)
    customer.check("www.googleapis.com")


def test_customer_mode_is_off_unless_the_episode_says_so(tmp_path, monkeypatch):
    from backend import customer_mode
    monkeypatch.delenv(customer_mode.ENV, raising=False)
    spec = tmp_path / "episode.json"
    assert customer_mode.enter_if(spec) is False
    spec.write_text("{}", encoding="utf-8")
    assert customer_mode.enter_if(spec) is False
    customer_mode.check("generativelanguage.googleapis.com")
    entered = []
    monkeypatch.setattr(customer_mode, "enter", lambda: entered.append(1))
    spec.write_text('{"customer": true}', encoding="utf-8")
    customer_mode.enter_if(spec)
    assert entered == [1]


def test_customer_run_record_names_no_outside_model(monkeypatch):
    from agents.pipeline_coordinator import PipelineCoordinator
    from agents.workers import ProofreadWorker

    from backend import customer_mode
    args = lambda w: PipelineCoordinator._stage_args(None, w, PipelineContext(video_path="x.mp4"))[1]  # noqa: E731
    monkeypatch.delenv(customer_mode.ENV, raising=False)
    assert args(ProofreadWorker())["task"] == "proofreader"
    monkeypatch.setenv(customer_mode.ENV, "1")
    for worker in (TranscribeWorker(), ProofreadWorker()):
        got = args(worker)
        assert "task" not in got and got["model"].startswith("local:")
