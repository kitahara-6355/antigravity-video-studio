import pytest
import sys
import os
import argparse
import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch, call
from pydantic import ValidationError

# テスト対象モジュールのディレクトリをパスに追加
backend_dir = Path(__file__).parent.parent.parent
if str(backend_dir) not in sys.path:  # pragma: no cover
    sys.path.insert(0, str(backend_dir))  # pragma: no cover

from services.soul_feedback import SoulFeedbackParams, SoulFeedbackProcessor


@pytest.fixture
def mock_ffmpeg():
    with patch("subprocess.run") as mock_run:
        yield mock_run





def test_apply_guardrails_exceptions_and_types():
    """
    SoulFeedbackProcessor.apply_guardrails において、データ型が異なる場合の
    例外安全とデフォルト値フォールバック処理を徹底検証する。
    """
    processor = SoulFeedbackProcessor()
    
    # 1. 完全に型が壊れている場合 (辞書やリスト等)
    params = processor.apply_guardrails({
        "tempo_multiplier": [1.5],
        "telop_color": {"color": "#FF0000"},
        "subtitle_font_size": None,
        "volume_multiplier": "invalid_float"
    })
    
    assert params.tempo_multiplier == 1.0
    assert params.telop_color == "#FFFFFF"
    assert params.subtitle_font_size == 24
    assert params.volume_multiplier == 1.0

    # 2. PydanticのValidationErrorが発生した場合の安全フォールバック
    with patch("services.soul_feedback.SoulFeedbackParams") as mock_params_class:
        from pydantic import ValidationError
        validation_err = ValidationError.from_exception_data(
            title="SoulFeedbackParams", 
            line_errors=[]
        )
        original_class = SoulFeedbackParams
        def side_effect(*args, **kwargs):
            if args or kwargs:
                raise validation_err
            return original_class()
        mock_params_class.side_effect = side_effect
        params_fallback = processor.apply_guardrails({"tempo_multiplier": 1.0})
        # クラス呼び出し時の ValidationError がキャッチされ、デフォルトが返される
        assert params_fallback.tempo_multiplier == 1.0
        assert params_fallback.telop_color == "#FFFFFF"

@pytest.mark.asyncio
async def test_parse_qualitative_feedback_llm_json_decode_error():
    """
    JSONデコードエラー、および例外発生時にデフォルトへフォールバックされることを検証。
    """
    processor = SoulFeedbackProcessor()
    
    # 無効なJSON文字列を返すLLMモック
    with patch.object(processor, "_call_llm", return_value="invalid plain text response"):
        params = await processor.parse_qualitative_feedback("テンポ早く")
        assert params.tempo_multiplier == 1.0
        assert params.telop_color == "#FFFFFF"
        assert params.subtitle_font_size == 24
        assert params.volume_multiplier == 1.0
