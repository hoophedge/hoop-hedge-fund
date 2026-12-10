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


def test_house_report_text_yields_each_stock_trade():
    from tools.congress import parse_report_text

    text = (
        "Amazon.com, Inc. - Common Stock\n(AMZN) [ST]\nS (partial) 03/16/2026 03/16/2026 $1,001 - $15,000\n"
        "NVIDIA Corporation (NVDA) [OP] P 04/01/2026 04/20/2026 $15,001 -\n$50,000\n"
        "US Treasury Note (91282CGJ4) [GS] P 03/24/2026 04/08/2026 $15,001 - $50,000"
    )

    trades = parse_report_text(text)

    assert [(t["ticker"], t["transaction"], t["asset_type"], t["transaction_date"]) for t in trades] == [
        ("AMZN", "sale", "stock", "2026-03-16"),
        ("NVDA", "purchase", "option", "2026-04-01"),
    ]


def test_congress_score_counts_members_not_trades():
    from agents.nancy_pelosi import analyze_congressional_trading
    from tools.congress import CongressTrade

    def trade(member, transaction):
        return CongressTrade(
            member=member,
            district="XX01",
            ticker="ABC",
            transaction=transaction,
            asset_type="stock",
            transaction_date="2026-01-01",
            filing_date="2026-01-15",
            amount="$1,001 - $15,000",
            doc_id="1",
        )

    one_busy_seller = [trade("A", "sale")] * 20 + [trade(m, "purchase") for m in "BCDE"]

    assert analyze_congressional_trading([])["score"] == 5.0
    assert analyze_congressional_trading(one_busy_seller)["score"] == 8.0


def test_missing_short_interest_is_marked_unavailable_not_bearish():
    from agents.wsb_agent import analyze_options_potential, analyze_short_squeeze_potential

    assert analyze_short_squeeze_potential(None)["available"] is False
    assert analyze_options_potential(None)["available"] is False
    heavy = {"short_percent_of_float": 0.25, "days_to_cover": 6, "float_shares": 40_000_000}
    assert analyze_short_squeeze_potential(heavy)["score"] == 5


def test_headline_scoring():
    from tools.api import score_headline

    assert score_headline("Stock surges to record after earnings beat") == "positive"
    assert score_headline("Shares plunge on fraud probe") == "negative"
    assert score_headline("Company holds annual meeting") == "neutral"


def test_json_is_found_in_a_model_reply():
    from round_table.engine import extract_json_object

    keys = ["signal", "confidence"]
    assert extract_json_object('Here you go:\n```json\n{"signal": "bullish", "confidence": 80}\n```', keys) == {
        "signal": "bullish",
        "confidence": 80,
    }
    assert extract_json_object("Sure. {'signal': 'bearish', 'confidence': 40} Done.", keys) == {
        "signal": "bearish",
        "confidence": 40,
    }
    assert extract_json_object('"signal": "neutral", and then "confidence": 55 roughly', keys) == {
        "signal": "neutral",
        "confidence": 55.0,
    }
    assert extract_json_object("I cannot answer.", keys) == {}


def test_capital_spending_is_subtracted_from_owner_earnings():
    from types import SimpleNamespace

    from agents.warren_buffett import calculate_owner_earnings

    latest = SimpleNamespace(net_income=100.0, depreciation_and_amortization=20.0, capital_expenditure=40.0)

    assert calculate_owner_earnings([latest, latest])["owner_earnings"] == 100.0 + 20.0 - 40.0 * 0.75


def test_backtest_loop_trades_and_tracks_value(monkeypatch):
    import backtester

    prices = {"2026-01-05": 10.0, "2026-01-06": 12.0}
    monkeypatch.setattr(backtester, "get_price_data", lambda ticker, start, end: pd.DataFrame({"close": [prices[end]]}))
    monkeypatch.setattr(backtester, "print_backtest_results", lambda rows: None)

    def agent(**kwargs):
        buying = kwargs["end_date"] == "2026-01-05"
        return {
            "decisions": {"X": {"action": "buy" if buying else "hold", "quantity": 50}},
            "analyst_signals": {"a": {"X": {"signal": "bullish"}}},
        }

    bt = make_backtester()
    bt.agent, bt.start_date, bt.end_date = agent, "2026-01-05", "2026-01-06"
    monkeypatch.setattr(bt, "prefetch_data", lambda: None)

    bt.run_backtest()

    assert bt.portfolio["positions"]["X"]["long"] == 50
    assert [row["Portfolio Value"] for row in bt.portfolio_values] == [1000.0, 1000.0, 1100.0]
