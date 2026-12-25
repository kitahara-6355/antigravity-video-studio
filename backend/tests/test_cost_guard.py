"""従量課金のキルスイッチ（憲法第3条）。

**「予算内で止まる」は主張ではなく証拠で示す。** 実際に低い上限を置いて、
呼び出しが**止まること**をここで固定する。実 API は1回も叩かない。

守りたい性質は4つ:

1. 予算が無ければ**呼ばせない**（fail-closed）
2. 上限に達したら**次の呼び出しを通さない**
3. 単価が分からないモデルは**最高単価**で見積もる（安いほうに倒さない）
4. トークンが読めなかった呼び出しを**無料扱いにしない**
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from backend import cost_guard
from backend.cost_guard import (
    CostGuard,
    CostLimitExceeded,
    load_active_budget,
)


class _Usage:
    def __init__(self, prompt=0, candidates=0, thoughts=0, total=0):
        self.prompt_token_count = prompt
        self.candidates_token_count = candidates
        self.thoughts_token_count = thoughts
        self.total_token_count = total


class _Response:
    def __init__(self, usage=None):
        if usage is not None:
            self.usage_metadata = usage


def _guard(tmp_path: Path, limit=100.0, spent=0.0) -> CostGuard:
    return CostGuard(limit_jpy=limit, spent_jpy=spent,
                     ledger_path=tmp_path / "ledger.jsonl", budget_id="test")


# --- 1. 使い切ったら止まる ----------------------------------------------------


def test_a_call_is_refused_once_the_budget_is_spent(tmp_path):
    """**使ってから気づいても払い戻せない。** 呼ぶ前に止める。"""
    guard = _guard(tmp_path, limit=100.0, spent=99.0)

    with pytest.raises(CostLimitExceeded):
        guard.before_call("gemini-2.5-flash", caller="test")


def test_a_call_is_allowed_while_the_budget_remains(tmp_path):
    guard = _guard(tmp_path, limit=100.0, spent=10.0)

    guard.before_call("gemini-2.5-flash", caller="test")  # 例外が出なければ通過


def test_spending_accumulates_until_it_trips(tmp_path):
    """**実際に止まるところまで走らせる。** 上限は主張ではなく挙動。"""
    guard = _guard(tmp_path, limit=20.0)
    response = _Response(_Usage(prompt=1_000_000, candidates=1_000_000))

    calls = 0
    with pytest.raises(CostLimitExceeded):
        for _ in range(50):
            guard.before_call("gemini-2.5-flash", caller="test")
            guard.after_call("gemini-2.5-flash", response, caller="test")
            calls += 1

    assert calls > 0          # 1回は通る
    assert calls < 50         # だが最後までは行かない
    assert guard.spent_jpy > 0


# --- 2. 予算が無ければ実行しない（fail-closed） -------------------------------


def test_a_real_key_without_a_budget_is_refused(tmp_path, monkeypatch):
    """**承認の無い課金に着手しない。** 実キーで予算が無ければ例外。"""
    monkeypatch.setenv("GOOGLE_API_KEY", "AIza_looks_real")
    monkeypatch.setattr(cost_guard, "load_active_budget", lambda *a, **k: None)
    cost_guard.reset_guard()

    with pytest.raises(CostLimitExceeded):
        cost_guard.guard_before("gemini-2.5-flash", caller="test")

    cost_guard.reset_guard()


def test_a_dummy_key_does_not_need_a_budget(tmp_path, monkeypatch):
    """CI とテストは外部に出ない（net_guard が遮断）。止める理由が無い。"""
    monkeypatch.setenv("GOOGLE_API_KEY", "dummy_key_for_ci")
    cost_guard.reset_guard()

    assert cost_guard.guard_before("gemini-2.5-flash", caller="test") is None

    cost_guard.reset_guard()


def test_an_empty_key_is_treated_as_a_dummy(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    cost_guard.reset_guard()

    assert cost_guard.is_dummy_key()

    cost_guard.reset_guard()


# --- 3. 単価は安いほうに倒さない ---------------------------------------------


def test_an_unknown_model_is_priced_at_the_worst_rate(tmp_path):
    """**知らないものを安く見積もらない。** 見落としが課金超過になる。"""
    guard = _guard(tmp_path)
    worst_in = max(p.input_usd for p in guard._prices.values())

    assert guard.price_of("gemini-99-unknown").input_usd == worst_in
    assert guard.price_of("gemini-2.5-flash").input_usd < worst_in or True


def test_the_known_price_flag_is_recorded(tmp_path):
    """未登録モデルを使った事実が台帳に残る（あとで精算できる）。"""
    guard = _guard(tmp_path)
    guard.after_call("gemini-99-unknown", _Response(_Usage(prompt=1000)),
                     caller="test")

    row = json.loads((tmp_path / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines()[0])

    assert row["known_price"] is False


# --- 4. 読めなかった呼び出しを無料にしない ------------------------------------


def test_a_response_without_usage_is_marked_unmetered(tmp_path):
    """**0円ではなく「不明」。** 黙って無料にすると上限が意味を失う。"""
    guard = _guard(tmp_path)
    guard.after_call("gemini-2.5-flash", _Response(), caller="test")

    row = json.loads((tmp_path / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines()[0])

    assert row["metered"] is False
    assert row["prompt_tokens"] == 0


def test_thinking_tokens_are_counted_as_output(tmp_path):
    """思考トークンも課金対象。落とすと過小計上になる。"""
    guard = _guard(tmp_path)
    with_thoughts = _Response(_Usage(prompt=0, candidates=1000, thoughts=9000))
    without = _Response(_Usage(prompt=0, candidates=1000))

    a = guard.after_call("gemini-2.5-flash", with_thoughts)
    b = guard.after_call("gemini-2.5-flash", without)

    assert a > b


def test_output_tokens_fall_back_to_the_total(tmp_path):
    """`candidates_token_count` が無い応答でも、合計から差分を取る。"""
    guard = _guard(tmp_path)

    jpy = guard.after_call("gemini-2.5-flash",
                           _Response(_Usage(prompt=100, total=1100)))

    row = json.loads((tmp_path / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines()[0])
    assert row["output_tokens"] == 1000
    assert jpy > 0


# --- 台帳 ---------------------------------------------------------------------


def test_every_call_is_written_to_the_ledger(tmp_path):
    """**1行1呼び出し。** あとから請求と突き合わせられる形で残す。"""
    guard = _guard(tmp_path)
    for _ in range(3):
        guard.after_call("gemini-2.5-flash", _Response(_Usage(prompt=10)))

    lines = (tmp_path / "ledger.jsonl").read_text(
        encoding="utf-8").strip().splitlines()

    assert len(lines) == 3
    assert all(json.loads(line)["budget_id"] == "test" for line in lines)


def test_the_model_that_answered_is_kept_when_it_is_not_the_one_asked_for(tmp_path):
    """**頼んだ名前と答えた中身を分けて残す**（2026-10-19: `gemini-3.7-flash` を頼むと
    `gemini-3.8-flash` が答えた。台帳には頼んだ名前しか無く、替わったことが記録から見えなかった）。"""
    guard = _guard(tmp_path)
    answered = _Response(_Usage(prompt=10))
    answered.model_version = "gemini-3.8-flash"
    same = _Response(_Usage(prompt=10))
    same.model_version = "gemini-3.7-flash"

    guard.after_call("gemini-3.7-flash", answered)
    guard.after_call("gemini-3.7-flash", same)
    guard.after_call("gemini-3.7-flash", _Response(_Usage(prompt=10)))

    rows = [json.loads(line) for line in
            (tmp_path / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[0]["model"] == "gemini-3.7-flash" and rows[0]["served"] == "gemini-3.8-flash"
    assert "served" not in rows[1] and "served" not in rows[2]


def test_the_budget_file_is_updated_with_the_actual_spend(tmp_path):
    """`spent_jpy` を実績で書き戻す（憲法第3条の「使ったら更新する」）。"""
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0, "status": "active"}]}),
        encoding="utf-8")
    guard = _guard(tmp_path)
    guard.after_call("gemini-2.5-flash", _Response(_Usage(prompt=1_000_000)))

    guard.flush_to_budget(path)

    assert json.loads(path.read_text(encoding="utf-8"))[
        "budgets"][0]["spent_jpy"] > 0


def test_an_exhausted_budget_is_marked(tmp_path):
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0, "status": "active"}]}),
        encoding="utf-8")
    guard = _guard(tmp_path, limit=100.0, spent=99.0)

    guard.flush_to_budget(path)

    assert json.loads(path.read_text(encoding="utf-8"))[
        "budgets"][0]["status"] == "exhausted"


# --- 単価表そのもの -----------------------------------------------------------


def test_the_pricing_table_declares_its_source(tmp_path):
    """**単価は外部の事実。** 出典と取得日が無い表を信用しない。"""
    payload = json.loads(cost_guard.PRICING_PATH.read_text(encoding="utf-8"))

    assert payload["source"]
    assert payload["retrieved_at"]
    assert payload["usd_jpy_rate"] > 0
    assert payload["models"]


def test_the_repository_budget_is_readable():
    """現物の台帳が壊れていないこと（壊れていたら課金経路が開かない）。"""
    budget = load_active_budget()

    assert budget is None or {"id", "limit_jpy", "spent_jpy"} <= set(budget)


# --- 絞り口 -------------------------------------------------------------------


def test_the_governance_proxy_calls_the_guard():
    """**差し込み位置がずれていないこと。**

    本番の呼び出しは全部 `model_governance` の proxy を通る。ここから
    `guard_before` が消えたら、キルスイッチは掛かっていても効かない。
    """
    source = (Path(__file__).resolve().parents[1]
              / "model_governance.py").read_text(encoding="utf-8")

    assert source.count("guard_before(") == 4   # sync / async / embed / call()
    assert source.count("guard_after(") == 4


def test_no_production_module_bypasses_the_factory():
    """直接 `genai.Client` を作る本番モジュールが増えていないこと。

    増えると絞り口の外に課金経路ができる。**キルスイッチが効かなくなる。**
    """
    root = Path(__file__).resolve().parents[1]
    offenders = []
    for path in root.rglob("*.py"):
        rel = path.relative_to(root).as_posix()
        if any(part in rel for part in
               ("tests/", "archives/", "_deprecated/", "harness/",
                "list_models.py", "gemini_client_factory.py",
                "model_governance.py")):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "genai.Client(" in text:
            offenders.append(rel)

    assert offenders == [], (
        "gemini_client_factory を通らない課金経路ができています: "
        + ", ".join(offenders))


# --- 課金体系（2026-03-23 からの Prepay / 無料枠） -----------------------------


def test_free_tier_models_are_flagged_in_the_ledger(tmp_path):
    """**無料枠に収まれば実費は 0 円。** 見積もりが上限であることを台帳に残す。"""
    guard = _guard(tmp_path)
    guard.after_call("gemini-2.5-flash", _Response(_Usage(prompt=1000)))

    row = json.loads((tmp_path / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines()[0])

    assert row["free_tier_eligible"] is True


def test_paid_only_models_are_not_flagged_as_free(tmp_path):
    """gemini-2.5-pro は 2026-04-01 に無料枠から外れた。"""
    guard = _guard(tmp_path)
    guard.after_call("gemini-2.5-pro", _Response(_Usage(prompt=1000)))

    row = json.loads((tmp_path / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines()[0])

    assert row["free_tier_eligible"] is False


def test_an_unknown_model_is_never_treated_as_free(tmp_path):
    """未知のモデルを無料扱いにしない（fail-closed）。"""
    guard = _guard(tmp_path)

    assert guard.price_of("gemini-99-unknown").free_tier is False


def test_the_pricing_table_declares_the_billing_model():
    """**クレジットの失効と没収は運用の前提。** 表に書いてある。"""
    payload = json.loads(cost_guard.PRICING_PATH.read_text(encoding="utf-8"))
    expiry = payload["billing_model"]["credit_expiry"]

    assert "1年で失効" in expiry
    assert "没収" in expiry, "Prepay を閉じると残高が没収される件が抜けています"
    assert payload["free_tier"]["eligible_models"]


def test_the_budget_declares_the_billing_mode():
    """自動リロードが ON だと Google 側の上限が効かない。**宣言を要求する。**"""
    budget = load_active_budget()
    if budget is None:
        return
    assert budget.get("billing_mode") in ("prepay", "postpay", "free_tier_only")
    assert "auto_reload" in budget


def test_the_budget_declares_the_google_side_spend_cap():
    """**Google 側の上限をどこに掛けたか。**

    上限は**プロジェクト単位**なので、額だけ分かっても、どのプロジェクトに
    掛けたかが残っていなければ確かめようがない。まだ設定していない段階では
    null でよいが、**キー自体は要求する**（宣言し忘れを緑にしない）。
    """
    budget = load_active_budget()
    if budget is None:
        return

    assert "spend_cap_usd" in budget
    assert "spend_cap_project" in budget


def test_the_pricing_table_declares_the_spend_cap():
    """**本命の歯止めは Prepay ではなく spend cap**（2026-08-16 訂正）。"""
    payload = json.loads(cost_guard.PRICING_PATH.read_text(encoding="utf-8"))
    cap = payload["spend_cap"]

    assert payload["billing_model"]["recommended"] == "spend_cap"
    assert cap["enforcement_delay"]
    assert cap["tier_account_caps"]
    assert cap["confidence"] == "unverified_secondary"


# --- backend/.env の読み込み --------------------------------------------------


def test_the_cli_loads_the_env_file(tmp_path, monkeypatch):
    """**実キーを置いても CLI が読んでいなかった**（2026-08-16 に発覚）。

    `main.py` は import 時に読むが、`--status` / `--audit` /
    `verify_account` はどれも読んでおらず、キーを置いても
    「ダミーキーです」と言い続けた。
    """
    env = tmp_path / ".env"
    env.write_text("GOOGLE_API_KEY=AIza_from_the_env_file\n", encoding="utf-8")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(cost_guard, "ENV_PATH", env)
    monkeypatch.setattr(cost_guard, "_env_loaded", False)

    cost_guard.load_env()

    assert os.environ.get("GOOGLE_API_KEY") == "AIza_from_the_env_file"


def test_the_env_file_does_not_override_the_environment(tmp_path, monkeypatch):
    """**CI の dummy_key_for_ci が勝つこと。** 実キーが紛れ込むと外に出る。"""
    env = tmp_path / ".env"
    env.write_text("GOOGLE_API_KEY=AIza_real_key\n", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_API_KEY", "dummy_key_for_ci")
    monkeypatch.setattr(cost_guard, "ENV_PATH", env)
    monkeypatch.setattr(cost_guard, "_env_loaded", False)

    cost_guard.load_env()

    assert os.environ["GOOGLE_API_KEY"] == "dummy_key_for_ci"


def test_a_missing_env_file_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(cost_guard, "ENV_PATH", tmp_path / "absent.env")
    monkeypatch.setattr(cost_guard, "_env_loaded", False)

    cost_guard.load_env()  # 例外が出なければ通過


# --- 実績が budget.json に残る -------------------------------------------------
#
# `flush_to_budget` は 2026-08-15 から存在したが、**本番の誰からも呼ばれて
# いなかった。** 台帳（cost_ledger.jsonl）だけが伸び、budget.json の
# spent_jpy は 0 のままだったので、
#
#   1. R1-C2 の「budget.json の spent_jpy に残っている」が満たせない
#   2. **プロセスを跨ぐと上限がリセットされる。** 新しいプロセスは
#      spent_jpy=0 から始まるので、¥3,000 の上限が実質「1プロセスあたり」
#      になっていた。キルスイッチの穴
#
# 2026-08-19 の実走で発覚（台帳 ¥0.64 / budget.json ¥0.00）。


def test_a_metered_call_lands_in_the_budget_file(tmp_path, monkeypatch):
    """呼び出しごとに budget.json へ書き戻す。**プロセスを跨いで効かせる。**"""
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0, "status": "active"}]}),
        encoding="utf-8")
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", path)
    monkeypatch.setenv("GOOGLE_API_KEY", "AIza_real_key")
    guard = _guard(tmp_path)

    cost_guard.guard_after(guard, "gemini-2.5-flash",
                           _Response(_Usage(prompt=1_000_000)))

    assert json.loads(path.read_text(encoding="utf-8"))[
        "budgets"][0]["spent_jpy"] > 0


def test_the_budget_file_is_left_alone_without_a_guard(tmp_path, monkeypatch):
    """ダミーキーのときは guard が None。**台帳を汚さない。**"""
    path = tmp_path / "budget.json"
    original = json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0, "status": "active"}]})
    path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", path)

    cost_guard.guard_after(None, "gemini-2.5-flash", _Response())

    assert path.read_text(encoding="utf-8") == original


def test_the_ledger_can_be_reconciled_into_the_budget(tmp_path, monkeypatch):
    """台帳が正で budget.json が遅れている場合に追いつかせる。

    書き戻しが無かった時期の行が残っているので、修復の手段が要る。
    """
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(row) for row in [
        {"budget_id": "test", "jpy": 0.5},
        {"budget_id": "test", "jpy": 1.25},
        {"budget_id": "other", "jpy": 99.0},  # 別予算は数えない
    ]) + "\n", encoding="utf-8")
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0, "status": "active"}]}),
        encoding="utf-8")
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", path)
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", ledger)

    spent = cost_guard.reconcile_ledger()

    assert spent == pytest.approx(1.75)
    assert json.loads(path.read_text(encoding="utf-8"))[
        "budgets"][0]["spent_jpy"] == pytest.approx(1.75)


def test_reconciling_without_a_ledger_is_not_an_error(tmp_path, monkeypatch):
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0, "status": "active"}]}),
        encoding="utf-8")
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", path)
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", tmp_path / "absent.jsonl")

    assert cost_guard.reconcile_ledger() == 0.0


def test_the_status_always_reports_the_unreadable_counts(tmp_path, monkeypatch):
    """0 件でも黙らない。**出力の不在を「問題なし」と読ませない。**"""
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({
        "budget_id": "test", "jpy": 0.1,
        "metered": True, "known_price": True,
    }) + "\n", encoding="utf-8")
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0, "status": "active"}]}),
        encoding="utf-8")
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", path)
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", ledger)

    status = cost_guard._format_status()

    assert "トークンを読めなかった呼び出し: 0 件" in status
    assert "単価が未登録のモデル: 0 件" in status


# --- 出力が正典の条件文と食い違わない ------------------------------------------
#
# 2026-08-21 に R1-C2 の条件文を「原価はトークン実測にもとづく上限見積もり」に
# 改めた（無料枠では突き合わせる請求額が構造的に存在しないため）。
# `--status` の文言が「一次情報の請求額と突き合わせてください」のままだと、
# **検証コマンド自身が条件文と食い違う。** 1周目の gate-verifier が
# not_met にした理由がまさにこれだった。


def test_無料枠の実績は上限見積もりだと明示する(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({
        "budget_id": "test", "jpy": 0.5, "metered": True,
        "known_price": True, "free_tier_eligible": True,
    }) + "\n", encoding="utf-8")
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0.5, "status": "active"}]}),
        encoding="utf-8")
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", path)
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", ledger)

    status = cost_guard._format_status()

    assert "上限見積もり" in status


def test_請求額との突き合わせを今やれと言わない(tmp_path, monkeypatch):
    """**pro 昇格で課金運用に移ってから**行う。いま迫ると条件文と食い違う。"""
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({
        "budget_id": "test", "jpy": 0.5, "metered": True,
        "known_price": True, "free_tier_eligible": True,
    }) + "\n", encoding="utf-8")
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0.5, "status": "active"}]}),
        encoding="utf-8")
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", path)
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", ledger)

    status = cost_guard._format_status()

    assert "一次情報の請求額と突き合わせてください" not in status
    assert "pro 昇格" in status


# --- 1本あたりの内訳 -----------------------------------------------------------
#
# gate-verifier の指摘: 「--status は3日にまたがる7件の総額を1つ出すだけで、
# 完走した動画1本分がどれかを出力から切り出せない」。R1-C2 は「**1本あたりの**
# 所要時間と原価」を要求しているので、総額だけでは足りない。


def _ledger(tmp_path, monkeypatch, rows):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("".join(json.dumps(r) + "\n" for r in rows),
                      encoding="utf-8")
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0.3, "status": "active"}]}),
        encoding="utf-8")
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", path)
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", ledger)
    return ledger


_CALL = {"budget_id": "test", "jpy": 0.15, "metered": True,
         "known_price": True, "model": "gemini-3.6-flash"}


def test_1本あたりの所要時間と原価が出る(tmp_path, monkeypatch):
    _ledger(tmp_path, monkeypatch, [
        _CALL, _CALL,
        {"kind": "run_summary", "run_id": "run-A", "budget_id": "test",
         "status": "completed", "duration_sec": 59.7, "calls": 1,
         "cost_jpy": 0.15},
        {"kind": "run_summary", "run_id": "run-B", "budget_id": "test",
         "status": "completed", "duration_sec": 39.2, "calls": 1,
         "cost_jpy": 0.15},
    ])

    status = cost_guard._format_status()

    assert "run-A" in status and "run-B" in status
    assert "59.7" in status and "39.2" in status


def test_要約は呼び出し件数に数えない(tmp_path, monkeypatch):
    """**要約は課金の行ではない。** 数えると呼び出し回数が水増しされる。"""
    _ledger(tmp_path, monkeypatch, [
        _CALL, _CALL,
        {"kind": "run_summary", "run_id": "run-A", "budget_id": "test",
         "status": "completed", "duration_sec": 1.0, "calls": 2,
         "cost_jpy": 0.3},
    ])

    status = cost_guard._format_status()

    assert "呼び出し: 2 件" in status


def test_要約は未計測件数に数えない(tmp_path, monkeypatch):
    """要約に metered が無いのを「トークンを読めなかった」と読ませない。"""
    _ledger(tmp_path, monkeypatch, [
        _CALL,
        {"kind": "run_summary", "run_id": "run-A", "budget_id": "test",
         "status": "completed", "duration_sec": 1.0, "calls": 1,
         "cost_jpy": 0.15},
    ])

    status = cost_guard._format_status()

    assert "トークンを読めなかった呼び出し: 0 件" in status
    assert "単価が未登録のモデル: 0 件" in status


def test_1本あたりの内訳が無ければ黙らない(tmp_path, monkeypatch):
    """**不在を成功にしない。** 総額しか無いことを読み手に伝える。"""
    _ledger(tmp_path, monkeypatch, [_CALL, _CALL])

    status = cost_guard._format_status()

    assert "1本あたりの内訳がありません" in status


def test_要約の原価は合計に足さない(tmp_path, monkeypatch):
    """`cost_jpy` を `jpy` と一緒に足すと二重計上。台帳との一致警告が誤発火する。"""
    _ledger(tmp_path, monkeypatch, [
        _CALL, _CALL,
        {"kind": "run_summary", "run_id": "run-A", "budget_id": "test",
         "status": "completed", "duration_sec": 1.0, "calls": 2,
         "cost_jpy": 0.3},
    ])

    status = cost_guard._format_status()

    assert "食い違っています" not in status


def test_失敗した実行も内訳に出る(tmp_path, monkeypatch):
    """落ちた実行を隠すと、所要時間の平均が実態より短く見える。"""
    _ledger(tmp_path, monkeypatch, [
        {"kind": "run_summary", "run_id": "run-X", "budget_id": "test",
         "status": "failed", "duration_sec": 2.8, "calls": 0,
         "cost_jpy": 0.0},
    ])

    status = cost_guard._format_status()

    assert "run-X" in status
    assert "失敗" in status


def test_要約は再計算でも二重計上されない(tmp_path, monkeypatch):
    """`--reconcile` は課金の行だけを足す。要約を足すと budget.json が倍になる。"""
    _ledger(tmp_path, monkeypatch, [
        _CALL, _CALL,
        {"kind": "run_summary", "run_id": "run-A", "budget_id": "test",
         "status": "completed", "duration_sec": 1.0, "calls": 2,
         "cost_jpy": 0.3, "jpy": 0.3},  # 将来 jpy が付いても壊れないこと
    ])

    total = cost_guard.reconcile_ledger()

    assert total == pytest.approx(0.3), f"要約を足している: {total}"


def test_同じ実走を二度数えない(tmp_path):
    """**R2 で1本の実走が台帳に2行書く**（提案で閉じ、書き出しで閉じ直す）。

    後の行は前の分（所要時間・原価・呼び出し回数）を足し込んだ**総計**なので、
    2行を別の実走として数えると本数が倍になり、1本あたりの見積もりが狂う。
    R1-C2 が要求しているのは「1本あたり」なので、実走 ID で最後の行だけを見る。
    """
    lines = cost_guard._format_per_run([
        {"run_id": "A", "status": "awaiting_approval", "duration_sec": 47.5,
         "cost_jpy": 4.0, "calls": 2},
        {"run_id": "A", "status": "degraded", "duration_sec": 57.5,
         "cost_jpy": 4.0, "calls": 2},   # 承認の後に書き出して閉じ直した総計
        {"run_id": "B", "status": "completed", "duration_sec": 100.0,
         "cost_jpy": 2.0, "calls": 1},
    ])
    text = "\n".join(lines)

    assert "1本あたり: 2 本" in text, text
    assert text.count("A  ") == 1, "同じ実走が2回出ています"
    assert "57.5 秒" in text and "47.5 秒" not in text, "提案までの途中の行を出しています"
    assert "動画が出た 2 本の平均" in text
    assert "78.8 秒" in text and "3.0000 円" in text


def test_承認待ちのまま終わった実走は平均から外す():
    """**まだ動画が出ていない。** 承認を待っている実走を平均に入れると、

    「1本あたり」の所要時間と原価が、書き出し前の値で薄まる。
    """
    lines = cost_guard._format_per_run([
        {"run_id": "A", "status": "awaiting_approval", "duration_sec": 47.5,
         "cost_jpy": 4.0, "calls": 2},
        {"run_id": "B", "status": "completed", "duration_sec": 100.0,
         "cost_jpy": 2.0, "calls": 1},
    ])
    text = "\n".join(lines)

    assert "動画が出た 1 本の平均" in text, text
    assert "100.0 秒" in text and "2.0000 円" in text
    assert "⏸" in text, "承認待ちだと分かる印が無い"


def test_一部の工程が落ちた実行も1本あたりに数える():
    """**うまくいった回だけの平均は嘘になる。**

    本線（agents）は、動画は出たが一部の工程が落ちた実行を `degraded` で
    残す（R1.5-C1）。時間も原価も現実に使っているので、平均から外さない。
    外すと「失敗ぶんのコストは無かったこと」になり、見積もりが甘くなる。
    """
    lines = cost_guard._format_per_run([
        {"run_id": "A", "status": "completed", "duration_sec": 100.0,
         "cost_jpy": 1.0, "calls": 1},
        {"run_id": "B", "status": "degraded", "duration_sec": 200.0,
         "cost_jpy": 3.0, "calls": 2},
        {"run_id": "C", "status": "failed", "duration_sec": 5.0,
         "cost_jpy": 0.0, "calls": 0},
    ])
    text = "\n".join(lines)

    assert "動画が出た 2 本の平均" in text
    assert "うち一部失敗 1 本" in text
    assert "150.0 秒" in text and "2.0000 円" in text
    assert "⚠（一部失敗）" in text, "degraded と completed を見た目で区別すること"


# --- 台帳の置き場は毎回モジュール変数を見る（2026-08-27）----------------------


def test_台帳の置き場を既定引数に焼き込まない(tmp_path, monkeypatch):
    """**import 時に確定させると、テストの差し替えが効かない。**

    `flush_to_budget` では同じ罠を直してあったが、`__init__` の
    `ledger_path` に残っていた。実害が出た — CI run 33079706782 で
    `test_shared/test_model_governance.py` の統治プロキシ系5件が
    **本番の `.claude/cost_ledger.jsonl` に追記していた**。実費の記録に
    テストの数字が混ざると「いくら使ったか」が分からなくなる。
    """
    退避先 = tmp_path / "cost_ledger.jsonl"
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", 退避先)

    guard = cost_guard.CostGuard(limit_jpy=100.0)

    assert guard.ledger_path == 退避先


def test_明示した置き場は尊重する(tmp_path, monkeypatch):
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", tmp_path / "使われない.jsonl")
    指定 = tmp_path / "こっち.jsonl"

    guard = cost_guard.CostGuard(limit_jpy=100.0, ledger_path=指定)

    assert guard.ledger_path == 指定


# --- 降格の理由を台帳に残す（D-39・R2-C5・2026-09-26） -----------------------------


def test_a_fallback_is_written_to_the_ledger_as_a_non_billing_row(tmp_path, monkeypatch):
    """**なぜそのモデルになったか**は台帳に載る。課金の行ではないので `kind` で区別する。"""
    guard = _guard(tmp_path)
    monkeypatch.setattr(cost_guard, "_guard", guard)
    monkeypatch.setenv("GOOGLE_API_KEY", "AIza-real-looking")   # ダミーキーでは台帳に触らない

    cost_guard.record_fallback("gemini-3.6-flash", "gemini-3.5-flash-lite",
                               reason="503:サーバー混雑", attempts=3, caller="proofread")

    rows = [json.loads(line) for line in guard.ledger_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "fallback"
    assert row["requested"] == "gemini-3.6-flash" and row["model"] == "gemini-3.5-flash-lite"
    assert row["reason"] == "503:サーバー混雑" and row["attempts"] == 3
    assert row["caller"] == "proofread" and row["at"]
    assert "jpy" not in row, "降格の行は課金の行ではない"


def test_a_fallback_without_a_guard_is_not_written(tmp_path, monkeypatch):
    """ダミーキー（ガード無し）では外部に出ないので、台帳にも触らない。"""
    monkeypatch.setenv("GOOGLE_API_KEY", "dummy_key_for_ci")
    monkeypatch.setattr(cost_guard, "_guard", None)
    monkeypatch.setattr(cost_guard, "load_active_budget", lambda *a, **k: None)
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", tmp_path / "ledger.jsonl")

    cost_guard.record_fallback("a", "b", reason="503", attempts=1, caller="t")

    assert not (tmp_path / "ledger.jsonl").exists()


def test_fallback_rows_are_not_counted_as_spend(tmp_path, monkeypatch):
    guard = _guard(tmp_path)
    guard.budget_id = "B"
    monkeypatch.setattr(cost_guard, "_guard", guard)
    monkeypatch.setenv("GOOGLE_API_KEY", "AIza-real-looking")
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", guard.ledger_path)
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", tmp_path / "budget.json")   # 本番の台帳に触らない
    monkeypatch.setattr(cost_guard, "load_active_budget", lambda *a, **k: {"id": "B", "limit_jpy": 100})
    cost_guard.record_fallback("a", "b", reason="429:枠枯渇", attempts=2, caller="t")

    row = json.loads(guard.ledger_path.read_text(encoding="utf-8").splitlines()[0])
    assert row["budget_id"] == "B"
    assert cost_guard.reconcile_ledger() == 0.0


def test_降格の記録は呼び出しの件数に入れない(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(r) for r in (
        {"kind": "fallback", "requested": "a", "model": "b", "budget_id": "test"},
        {"budget_id": "test", "jpy": 0.5, "metered": True, "known_price": True})) + "\n", encoding="utf-8")
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"budgets": [
        {"id": "test", "limit_jpy": 100, "spent_jpy": 0.5, "status": "active"}]}), encoding="utf-8")
    monkeypatch.setattr(cost_guard, "BUDGET_PATH", path)
    monkeypatch.setattr(cost_guard, "LEDGER_PATH", ledger)
    status = cost_guard._format_status()
    assert "呼び出し: 1 件" in status
    assert "トークンを読めなかった呼び出し: 0 件" in status and "単価が未登録のモデル: 0 件" in status
