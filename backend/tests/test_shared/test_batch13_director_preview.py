"""
Batch 13: director_engine残り + interactive_preview残り
M2.6 カバレッジ 63% → 70% (Batch 13/14)

合計: ~55テスト
"""
import sys
import json
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock
from datetime import datetime

_backend_dir = str(Path(__file__).resolve().parent.parent.parent)
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)


# ============================================================
# Part 1: director_engine 残り (30 tests)
# ============================================================

class TestDirectorBrainRouting:
    """DirectorBrain — route_to_agents, consult, chat_session"""

    @pytest.fixture
    def mock_brain(self):
        mock_client = MagicMock()
        mock_resp = MagicMock()
        mock_resp.text = '{"intent":"test","agents":["Director"],"confidence":0.9,"rationale":"test"}'
        mock_client.models.generate_content.return_value = mock_resp
        mock_chat = MagicMock()
        mock_chat.send_message.return_value = mock_resp
        mock_client.chats.create.return_value = mock_chat

        with patch("director_engine.get_gemini_client", return_value=mock_client):
            with patch("director_engine.get_model", return_value="gemini-2.5-flash"):
                with patch("director_engine.branding_manager") as mock_bm:
                    mock_bm.constitution = {"channel_name": "Test", "brand_personality": {"tone": "f"}, "visual_identity": {"style_prompt": "s"}}
                    mock_bm.user_model = {"ranks": {"biz_rank": {"level": "Novice"}, "tech_rank": {"level": "Novice"}}, "automation_settings": {"auto_pilot_ratio": 0.9}}
                    mock_bm.get_context_block.return_value = "context"
                    mock_bm.get_deep_context.return_value = "deep"
                    from director_engine import DirectorBrain
                    brain = DirectorBrain()
                    return brain

    def test_de_01_route_to_agents_director(self, mock_brain):
        result = mock_brain.route_to_agents("もっとエモくして")
        assert "dispatch" in result
        assert "responses" in result

    def test_de_02_route_to_agents_strategist(self, mock_brain):
        mock_brain.client.models.generate_content.return_value.text = json.dumps({
            "intent": "収益化", "agents": ["Strategist"], "confidence": 0.9, "rationale": "biz"
        })
        result = mock_brain.route_to_agents("数字伸ばしたい")
        assert "Strategist" in result["responses"]

    def test_de_03_route_to_agents_analyst(self, mock_brain):
        mock_brain.client.models.generate_content.return_value.text = json.dumps({
            "intent": "分析", "agents": ["Analyst"], "confidence": 0.8, "rationale": "data"
        })
        result = mock_brain.route_to_agents("品質チェックして")
        assert "Analyst" in result["responses"]

    def test_de_04_route_to_agents_all(self, mock_brain):
        mock_brain.client.models.generate_content.return_value.text = json.dumps({
            "intent": "曖昧", "agents": ["Strategist", "Director", "Analyst"], "confidence": 0.5, "rationale": "all"
        })
        result = mock_brain.route_to_agents("なんかイマイチ")
        assert len(result["responses"]) == 3

    def test_de_05_get_analyst_response(self, mock_brain):
        mock_brain.client.models.generate_content.return_value.text = "分析結果テスト"
        result = mock_brain._get_analyst_response("品質はどう？")
        assert isinstance(result, str)

    def test_de_06_get_analyst_error(self, mock_brain):
        mock_brain.client.models.generate_content.side_effect = Exception("API err")
        result = mock_brain._get_analyst_response("test")
        assert "分析エラー" in result
        mock_brain.client.models.generate_content.side_effect = None

    def test_de_07_consult(self, mock_brain):
        result = mock_brain.consult([], "戦略を教えて")
        assert isinstance(result, str)

    def test_de_08_consult_error(self, mock_brain):
        mock_brain.client.chats.create.side_effect = Exception("chat err")
        result = mock_brain.consult([], "test")
        assert "Error" in result
        mock_brain.client.chats.create.side_effect = None

    def test_de_09_chat_session(self, mock_brain):
        result = mock_brain.chat_session([], "演出提案して")
        assert isinstance(result, str)

    def test_de_10_chat_session_error(self, mock_brain):
        mock_brain.client.chats.create.side_effect = Exception("chat err")
        result = mock_brain.chat_session([], "test")
        assert "Error" in result
        mock_brain.client.chats.create.side_effect = None

    def test_de_11_system_instruction_consult(self, mock_brain):
        inst = mock_brain._get_system_instruction(mode="consult")
        assert "左脳" in inst or "戦略" in inst or "AUTO-PILOT" in inst

    def test_de_12_system_instruction_director(self, mock_brain):
        inst = mock_brain._get_system_instruction(mode="director")
        assert "右脳" in inst or "技術" in inst or "AUTO-PILOT" in inst


class TestDirectorBrainGeneration:
    """DirectorBrain — image/storyboard/batch generation"""

    @pytest.fixture
    def mock_brain(self):
        mock_client = MagicMock()
        mock_resp = MagicMock()
        mock_resp.text = "test response"
        mock_client.models.generate_content.return_value = mock_resp

        with patch("director_engine.get_gemini_client", return_value=mock_client):
            with patch("director_engine.get_model", return_value="gemini-2.5-flash"):
                with patch("director_engine.branding_manager") as mock_bm:
                    mock_bm.constitution = {"visual_identity": {"style_prompt": "modern"}}
                    mock_bm.user_model = {"ranks": {"biz_rank": {"level": "Novice"}, "tech_rank": {"level": "Novice"}}, "automation_settings": {"auto_pilot_ratio": 0.9}}
                    mock_bm.get_context_block.return_value = "ctx"
                    mock_bm.get_deep_context.return_value = "deep"
                    from director_engine import DirectorBrain
                    return DirectorBrain()

    def test_de_13_generate_image_success(self, mock_brain):
        mock_img = MagicMock()
        mock_img.image.image_bytes = b"img_data"
        mock_brain.client.models.generate_images.return_value = MagicMock(generated_images=[mock_img])
        result = mock_brain.generate_image("test prompt")
        assert len(result) > 0

    def test_de_14_generate_image_error(self, mock_brain):
        mock_brain.client.models.generate_images.side_effect = Exception("API err")
        result = mock_brain.generate_image("test")
        assert result == []
        mock_brain.client.models.generate_images.side_effect = None

    def test_de_15_process_image_task_success(self, mock_brain):
        from director_engine import task_manager
        tid = task_manager.create_task()
        mock_img = MagicMock()
        mock_img.image.image_bytes = b"PNG"
        mock_brain.client.models.generate_images.return_value = MagicMock(generated_images=[mock_img])
        mock_brain.process_image_task(tid, "test prompt")
        assert task_manager.get_task(tid)["status"] == "completed"

    def test_de_16_process_image_task_no_images(self, mock_brain):
        from director_engine import task_manager
        tid = task_manager.create_task()
        mock_brain.client.models.generate_images.return_value = MagicMock(generated_images=[])
        mock_brain.process_image_task(tid, "test")
        assert task_manager.get_task(tid)["status"] == "failed"

    def test_de_17_process_image_task_exception(self, mock_brain):
        from director_engine import task_manager
        tid = task_manager.create_task()
        mock_brain.client.models.generate_images.side_effect = Exception("boom")
        mock_brain.process_image_task(tid, "test")
        assert task_manager.get_task(tid)["status"] == "failed"
        mock_brain.client.models.generate_images.side_effect = None

    def test_de_18_generate_storyboard_plan(self, mock_brain):
        mock_brain.client.models.generate_content.return_value.text = json.dumps([
            {"index": 0, "source_type": "AI", "rationale": "test", "visual_prompt": "p", "asset_suggestion": None}
        ])
        result = mock_brain.generate_storyboard_plan("script", [{"name": "s1", "description": "d"}], {"name": "style", "visual_prompt": "vp", "description": "desc"})
        assert isinstance(result, str)

    def test_de_19_generate_storyboard_error(self, mock_brain):
        mock_brain.client.models.generate_content.side_effect = Exception("err")
        result = mock_brain.generate_storyboard_plan("script", [{"name": "s1", "description": "d"}], {"name": "s", "visual_prompt": "v", "description": "d"})
        data = json.loads(result)
        assert data[0]["source_type"] == "AI"
        mock_brain.client.models.generate_content.side_effect = None

    def test_de_20_process_batch_image_task(self, mock_brain):
        from director_engine import task_manager
        tid = task_manager.create_task()
        mock_img = MagicMock()
        mock_img.image.image_bytes = b"PNG"
        mock_brain.client.models.generate_images.return_value = MagicMock(generated_images=[mock_img])
        with patch("director_engine.time.sleep"):
            mock_brain.process_batch_image_task(tid, [{"name": "s1", "description": "d"}], "style")
        assert task_manager.get_task(tid)["status"] == "completed"

    def test_de_21_process_batch_image_task_error(self, mock_brain):
        """generate_imageが内部でexceptionをcatchし空リスト返却→ループは正常完了"""
        from director_engine import task_manager
        tid = task_manager.create_task()
        mock_brain.client.models.generate_images.side_effect = Exception("batch err")
        with patch("director_engine.time.sleep"):
            mock_brain.process_batch_image_task(tid, [{"name": "s1", "description": "d"}], "style")
        # generate_image catches the exception internally → returns [] → loop completes
        assert task_manager.get_task(tid)["status"] == "completed"
        mock_brain.client.models.generate_images.side_effect = None

    def test_de_22_generate_production_report(self, mock_brain):
        mock_brain.client.models.generate_content.return_value.text = json.dumps({
            "summary": "ok", "success_factor": "f", "issue_detected": "i", "xp_grant": 50
        })
        result = mock_brain.generate_production_report([], {}, "Novice")
        assert isinstance(result, str)

    def test_de_23_generate_production_report_error(self, mock_brain):
        mock_brain.client.models.generate_content.side_effect = Exception("err")
        result = mock_brain.generate_production_report([], {})
        data = json.loads(result)
        # **分析が落ちたら実績 XP を出さない**（R1.5-C4・18周目 反例1）。
        assert data["xp_grant"] == 0
        assert data["is_real"] is False
        mock_brain.client.models.generate_content.side_effect = None

    def test_de_24_verify_production_quality(self, mock_brain):
        mock_brain.client.models.generate_content.return_value.text = json.dumps({
            "is_ready": True, "score": 90, "critical_issues": [], "suggestions": [], "final_verdict": "OK"
        })
        result = mock_brain.verify_production_quality("text", [{"name": "s1", "source_type": "AI"}], [{"text": "t"}])
        assert isinstance(result, str)

    def test_de_25_verify_production_quality_error(self, mock_brain):
        mock_brain.client.models.generate_content.side_effect = Exception("err")
        result = mock_brain.verify_production_quality("text", [], [])
        data = json.loads(result)
        # **検査が落ちたら「進行可能」と言わない**（R1.5-C4）。旧 `is_ready: True` を置換
        assert data["is_ready"] is False
        assert data["score"] is None
        mock_brain.client.models.generate_content.side_effect = None

    def test_de_26_analyze_resource_needs(self, mock_brain):
        mock_brain.client.models.generate_content.return_value.text = json.dumps([
            {"id": "a1", "name": "Logo", "category": "Logo", "reason": "test"}
        ])
        result = mock_brain.analyze_resource_needs("script mentioning Uniqlo")
        assert isinstance(result, str)

    def test_de_27_analyze_resource_needs_error(self, mock_brain):
        mock_brain.client.models.generate_content.side_effect = Exception("err")
        result = mock_brain.analyze_resource_needs("test")
        assert json.loads(result) == []
        mock_brain.client.models.generate_content.side_effect = None

    def test_de_28_calculate_quality_score(self, mock_brain):
        mock_brain.client.models.generate_content.return_value.text = json.dumps({
            "score": 85, "rank": "A", "comment": "good", "advice": "none", "is_acceptable": True
        })
        result = mock_brain.calculate_quality_score([], "Novice")
        assert isinstance(result, str)

    def test_de_29_calculate_quality_score_error(self, mock_brain):
        mock_brain.client.models.generate_content.side_effect = Exception("err")
        result = mock_brain.calculate_quality_score([])
        data = json.loads(result)
        # **採点が落ちたら点も合格も名乗らない**（R1.5-C4）。旧 `rank: "C"` を置換
        assert data["rank"] is None
        assert data["is_acceptable"] is False
        mock_brain.client.models.generate_content.side_effect = None

    def test_de_30_analyze_script_fallback(self, mock_brain):
        mock_brain.client.models.generate_content.side_effect = Exception("err")
        result = mock_brain.analyze_script("test script")
        data = json.loads(result)
        assert len(data) == 3
        assert data[0]["id"] == "style_a"
        mock_brain.client.models.generate_content.side_effect = None


# ============================================================
# Part 2: interactive_preview 残り (25 tests)
# ============================================================











