"""
Subtitle Engine: Phase 18 Architecture
faster-whisper + Gemini Proofreading Integration

中の部品（文字起こしなど）は使うときに読み込む。本編の書き出し（edit_lock）だけを使うときに、
faster_whisper などの重い部品が入っていなくても止まらないようにする（2026-12-18。それまでは
回ごとに空の箱を作る run_light.py を手で使っていた）。
"""

import importlib

_LAZY = {"WhisperTranscriber": ".whisper_transcriber", "proofread_segments": ".ai_proofreader",
         "SubtitleFormatter": ".formatter"}

__all__ = ["SubtitleFormatter", "WhisperTranscriber", "proofread_segments"]


def __getattr__(name):
    if name in _LAZY:
        value = getattr(importlib.import_module(_LAZY[name], __name__), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
