import pytest
import sys
import json
import os
import importlib
from unittest.mock import MagicMock, patch

# パス追加
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

# モック用 Event クラス定義
class MockPart:
    def __init__(self, text):
        self.text = text

class MockContent:
    def __init__(self, text):
        self.parts = [MockPart(text)]

class MockEvent:
    def __init__(self, text):
        self.content = MockContent(text)

    def is_final_response(self):
        return True

# テストクラス
class TestADKAgents:

    @pytest.fixture(autouse=True)
    def setup_method(self):
        # 魂メモリがテスト実行ごとに disk に保存されて汚染されないように、_save_soul をモック化する
        self.patcher_save_soul = patch("agents.agent_base.Agent._save_soul")
        self.mock_save_soul = self.patcher_save_soul.start()
        yield
        self.patcher_save_soul.stop()

    def test_import_error_coverage(self):
        # agent_base.py の ImportError 分岐を網羅するための reload テスト
        import sys
        import importlib
        
        # google.adk 関連のモジュールを一時的に sys.modules から退避させてインポート不能にする
        original_modules = {}
        for key in list(sys.modules.keys()):
            if "google.adk" in key or "google.adk.agents" in key or "google.adk.runners" in key:
                original_modules[key] = sys.modules[key]
                sys.modules[key] = None
        
        try:
            import agents.agent_base as agent_base
            importlib.reload(agent_base)
            assert agent_base.HAS_ADK is False
        finally:
            # 元の状態に戻す
            for key, val in original_modules.items():
                if val is None:
                    if key in sys.modules:
                        del sys.modules[key]
                else:
                    sys.modules[key] = val
            import agents.agent_base as agent_base
            importlib.reload(agent_base)



    def test_has_adk_true_analyst_success(self):
        # Analyst が ADK 経由で正常にレスポンスを返すテスト
        from agents.analyst import Analyst
        
        mock_runner = MagicMock()
        
        # モックのADK出力（JSON markdown ブロックを模擬）
        mock_adk_output = "```json\n{\"stance\": \"AGREE\", \"summary\": \"予測CTR: 6.2%\", \"detail\": \"良好な予測値です。\", \"data\": {\"predicted_ctr\": 6.2}}\n```"
        mock_runner.run.return_value = [MockEvent(mock_adk_output)]
        
        with patch("agents.agent_base.HAS_ADK", True), \
             patch("agents.analyst.HAS_ADK", True), \
             patch("google.adk.runners.InMemoryRunner", return_value=mock_runner):
             
            agent = Analyst()
            res = agent.process({"text": "AI coding tools tutorial", "mode": "pre_production"}, {})
            
            assert res["stance"] == "AGREE"
            assert "6.2" in res["summary"]
            assert mock_runner.auto_create_session is True

    def test_has_adk_true_analyst_non_dict_fallback(self):
        # Analyst ADKが辞書以外のJSON（例えばリスト）を返した場合のフォールバック動作
        from agents.analyst import Analyst
        
        mock_runner = MagicMock()
        mock_runner.run.return_value = [MockEvent("[\"item1\", \"item2\"]")]
        
        with patch("agents.agent_base.HAS_ADK", True), \
             patch("agents.analyst.HAS_ADK", True), \
             patch("google.adk.runners.InMemoryRunner", return_value=mock_runner):
             
            agent = Analyst()
            res = agent.process({"text": "AI coding tools tutorial", "mode": "pre_production"}, {})
            assert "予測CTR" in res["summary"]

    def test_has_adk_true_analyst_exception_fallback(self):
        # Analyst 内で ADK 実行時にパースエラーが発生した場合のフォールバックテスト
        from agents.analyst import Analyst
        
        mock_runner = MagicMock()
        mock_runner.run.return_value = [MockEvent("invalid-json-response")]
        
        with patch("agents.agent_base.HAS_ADK", True), \
             patch("agents.analyst.HAS_ADK", True), \
             patch("google.adk.runners.InMemoryRunner", return_value=mock_runner):
             
            agent = Analyst()
            res = agent.process({"text": "AI coding tools tutorial", "mode": "pre_production"}, {})
            
            assert res["stance"] in ["AGREE", "DISAGREE", "NEUTRAL"]
            assert "予測CTR" in res["summary"]



    def test_has_adk_false_analyst_fallback(self):
        # HAS_ADK=False 時の Analyst フォールバックテスト (ルールベース)
        from agents.analyst import Analyst
        
        with patch("agents.agent_base.HAS_ADK", False), \
             patch("agents.analyst.HAS_ADK", False):
             
            agent = Analyst()
            # pre_production モードのテスト
            res_pre = agent.process({"text": "テスト動画コンセプト", "mode": "pre_production"}, {})
            assert "予測CTR" in res_pre["summary"]
            
            # post_production モードのテスト
            res_post = agent.process({"text": "", "mode": "post_production"}, {})
            assert "データ分析完了" in res_post["summary"]









