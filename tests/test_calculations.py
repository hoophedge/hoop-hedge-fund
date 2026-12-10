"""Known-answer checks for the calculations the backtest and analysts rely on."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]


def make_backtester(cash: float = 1000.0):
    from backtester import Backtester

    return Backtester(
        agent=None,
        tickers=["X"],
        start_date="2026-01-01",
        end_date="2026-01-31",
        initial_capital=cash,
        initial_margin_requirement=0.5,
    )


def test_opening_a_short_does_not_change_portfolio_value():
    backtester = make_backtester()

    backtester.execute_trade("X", "short", 5, 100.0)

    assert backtester.calculate_portfolio_value({"X": 100.0}) == pytest.approx(1000.0)


def test_short_loses_value_when_price_rises():
    backtester = make_backtester()
    backtester.execute_trade("X", "short", 5, 100.0)

    assert backtester.calculate_portfolio_value({"X": 120.0}) == pytest.approx(900.0)


def test_round_trip_long_trade_is_counted_once():
    backtester = make_backtester()

    backtester.execute_trade("X", "buy", 5, 100.0)
    backtester.execute_trade("X", "sell", 5, 120.0)

    assert backtester.calculate_portfolio_value({"X": 120.0}) == pytest.approx(1100.0)


def test_short_size_is_capped_by_margin():
    backtester = make_backtester()

    filled = backtester.execute_trade("X", "short", 1_000_000, 100.0)

    assert filled == 20


def test_flat_owner_earnings_match_the_perpetuity_formula():
    from agents.valuation import calculate_owner_earnings_value

    value = calculate_owner_earnings_value(
        net_income=100.0,
        depreciation=0.0,
        capex=0.0,
        working_capital_change=0.0,
        growth_rate=0.0,
        required_return=0.10,
        margin_of_safety=0.0,
        num_years=5,
    )

    assert value == pytest.approx(1000.0)


def test_hurst_exponent_of_a_random_walk_is_near_one_half():
    from agents.technicals import calculate_hurst_exponent

    rng = np.random.default_rng(7)
    dates = pd.date_range("2024-01-01", periods=2000, freq="D")
    random_walk = pd.Series(100 + rng.normal(0, 1, len(dates)).cumsum(), index=dates)

    assert calculate_hurst_exponent(random_walk) == pytest.approx(0.5, abs=0.1)
