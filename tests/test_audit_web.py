"""Offline checks for the web API: the backtest and round table endpoints, with the model calls replaced."""

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

DATES = pd.date_range("2026-01-05", periods=3, freq="B")


def strict_json(response):
    """Parse the body the way a browser does: Infinity and NaN are errors."""

    def reject(constant):
        raise AssertionError(f"{constant} is not valid JSON")

    return json.loads(response.get_data(as_text=True), parse_constant=reject)


def test_backtest_endpoint_returns_valid_json_for_inf_and_nan(monkeypatch):
    import backtester
    import webui

    class FakeBacktester:
        def __init__(self, **kwargs):
            pass

        def run_backtest(self):
            return {"sharpe_ratio": 1.5, "sortino_ratio": float("inf"), "max_drawdown": float("nan")}

        def analyze_performance(self, show_plot=True):
            assert show_plot is False
            rows = {
                "Portfolio Value": [100000.0, 101000.0, 99000.0],
                "Long/Short Ratio": [float("nan"), float("inf"), 2.0],
            }
            return pd.DataFrame(rows, index=pd.Index(DATES, name="Date"))

    monkeypatch.setattr(backtester, "Backtester", FakeBacktester)

    response = webui.create_app().test_client().post("/api/backtest", json={"tickers": "AAPL", "modelName": "x"})

    assert response.status_code == 200
    body = strict_json(response)
    assert body["metrics"] == {"sharpe_ratio": 1.5, "sortino_ratio": None, "max_drawdown": None}
    assert [row["Long/Short Ratio"] for row in body["performance"]] == [None, None, 2.0]
    assert body["performance"][0]["Date"].startswith("2026-01-05")


def test_analyze_performance_without_plot_opens_no_window(monkeypatch):
    import backtester

    def no_plot(*args, **kwargs):
        raise AssertionError("a plot was drawn")

    monkeypatch.setattr(backtester.plt, "figure", no_plot)
    monkeypatch.setattr(backtester.plt, "show", no_plot)

    bt = backtester.Backtester(
        agent=None, tickers=["AAPL"], start_date="2026-01-05", end_date="2026-01-07", initial_capital=100000
    )
    bt.portfolio_values = [
        {"Date": date, "Portfolio Value": value} for date, value in zip(DATES, (100000.0, 101000.0, 99000.0))
    ]

    assert len(bt.analyze_performance(show_plot=False)) == 3
    with pytest.raises(AssertionError, match="a plot was drawn"):
        bt.analyze_performance()


def test_round_table_endpoint_discusses_the_selected_analysts_signals(monkeypatch):
    import main
    import webui
    from round_table import main as round_table_main

    seen = {}

    def fake_run_hedge_fund(**kwargs):
        seen["analysts"] = kwargs["selected_analysts"]
        return {"decisions": {}, "analyst_signals": {"warren_buffett_agent": {"AAPL": {"signal": "bullish"}}}}

    def fake_run_round_table(data, **kwargs):
        seen["signals"] = data["analyst_signals"]
        return {"AAPL": {"signal": "bullish", "confidence": 70.0}}

    monkeypatch.setattr(main, "run_hedge_fund", fake_run_hedge_fund)
    monkeypatch.setattr(round_table_main, "run_round_table", fake_run_round_table)

    request = {"ticker": "AAPL", "modelName": "x", "selectedPersonas": ["warren_buffett", "wsb"]}
    response = webui.create_app().test_client().post("/api/round-table", json=request)

    assert strict_json(response) == {"AAPL": {"signal": "bullish", "confidence": 70.0}}
    assert seen["analysts"] == ["warren_buffett", "wsb"]
    assert "warren_buffett_agent" in seen["signals"]
