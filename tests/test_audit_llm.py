"""Offline checks that a failed model call or a thin price history never looks like a real signal."""

import sys
from pathlib import Path
from typing import Literal

import pandas as pd
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]


def test_default_trade_action_is_hold_not_buy():
    from utils.llm import create_default_response

    class Decision(BaseModel):
        action: Literal["buy", "sell", "short", "cover", "hold"]
        quantity: int

    assert create_default_response(Decision).action == "hold"


def test_default_analyst_signal_is_neutral():
    from utils.llm import create_default_response

    class Signal(BaseModel):
        signal: Literal["bullish", "bearish", "neutral"]
        confidence: float

    assert create_default_response(Signal).signal == "neutral"


def run_technical_analyst(monkeypatch, rows: int) -> dict:
    from agents import technicals
    from data.models import Price

    prices = [
        Price(open=100 + day, close=100.5 + day, high=101 + day, low=99 + day, volume=1000 + day, time=str(date.date()))
        for day, date in enumerate(pd.bdate_range("2026-01-01", periods=rows))
    ]
    monkeypatch.setattr(technicals, "get_prices", lambda **kwargs: prices)

    state = {
        "messages": [],
        "data": {"tickers": ["NEW"], "start_date": "2026-01-01", "end_date": "2026-06-30", "analyst_signals": {}},
        "metadata": {"show_reasoning": False},
    }
    technicals.technical_analyst_agent(state)
    return state["data"]["analyst_signals"]["technical_analyst_agent"]["NEW"]


def test_technical_analyst_with_too_few_rows_reports_insufficient_data(monkeypatch):
    result = run_technical_analyst(monkeypatch, rows=10)

    assert result["signal"] == "neutral"
    assert result["confidence"] == 0
    assert "Insufficient price data" in result["reasoning"]
    assert {strategy["signal"] for strategy in result["strategy_signals"].values()} == {"unavailable"}


def test_technical_analyst_leaves_out_only_the_strategies_without_data(monkeypatch):
    result = run_technical_analyst(monkeypatch, rows=60)

    assert result["strategy_signals"]["trend_following"]["signal"] == "bullish"
    assert result["strategy_signals"]["momentum"]["signal"] == "unavailable"
    assert result["signal"] == "bullish"
    assert "reasoning" not in result


def test_round_table_matches_analysts_to_their_signals():
    from round_table.engine import select_primary_debaters, setup_analysts

    signals = {
        "warren_buffett_agent": {"signal": "bullish", "confidence": 80},
        "ben_graham_agent": {"signal": "bearish", "confidence": 60},
    }
    analysts = setup_analysts(signals)

    assert [a.agent_key for a in analysts] == list(signals)
    assert len(select_primary_debaters(signals, analysts)) == 2
