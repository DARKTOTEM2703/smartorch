import json

import pytest

from smartorch.core import budget


def _use_tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(budget, "_data_dir", lambda: tmp_path)


def test_task_budget_warns_then_stops():
    b = budget.TaskBudget(limit=100, warn_pct=80)
    assert b.add(60, 0) is None
    assert b.add(30, 0) is not None          # 90 % → aviso
    with pytest.raises(budget.BudgetExceeded):
        b.add(20, 0)                          # 110 % → corte


def test_task_budget_unlimited():
    b = budget.TaskBudget(limit=0)
    assert b.add(10_000_000, 0) is None
    assert b.status()["pct"] == 0.0


def test_day_usage_and_limit(monkeypatch, tmp_path):
    _use_tmp_data(monkeypatch, tmp_path)
    monkeypatch.setattr(budget, "MAX_DAY", 100)
    budget.add_usage(40, 10)
    assert budget.today()["prompt_tokens"] == 40
    assert budget.today()["completion_tokens"] == 10
    ok, _ = budget.check_day()
    assert ok
    ok, reason = budget.check_day(60)
    assert not ok and "agotado" in reason


def test_day_resets_on_new_date(monkeypatch, tmp_path):
    _use_tmp_data(monkeypatch, tmp_path)
    budget._save({"date": "2000-01-01", "prompt_tokens": 999, "completion_tokens": 0, "calls": 1})
    data = budget.today()
    assert data["prompt_tokens"] == 0


def test_cost_estimate(monkeypatch, tmp_path):
    _use_tmp_data(monkeypatch, tmp_path)
    (tmp_path / "pricing.json").write_text(json.dumps({
        "deepseek-flash": {"input": 0.28, "cached_input": 0.028, "output": 0.42},
    }), encoding="utf-8")
    cost = budget.estimate_cost("deepseek-flash", 1_000_000, 500_000, 100_000)
    assert round(cost, 3) == 0.196
    assert budget.estimate_cost("modelo-sin-precio", 1_000, 0, 100) is None


def test_cost_without_pricing_file(monkeypatch, tmp_path):
    _use_tmp_data(monkeypatch, tmp_path)
    assert budget.estimate_cost("deepseek-flash", 1_000, 0, 100) is None
