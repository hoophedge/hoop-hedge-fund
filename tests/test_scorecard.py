"""Offline checks for the forecast log, the scorecard, the data-quality check and the daily snapshots."""

import csv
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from data.models import Price

DAYS = [day.strftime("%Y-%m-%d") for day in pd.bdate_range("2026-01-01", periods=80)]
DAILY_CHANGE = {"SPY": 0.0, "WIN": 1.0, "LAG": -1.0}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOOP_HEDGE_FUND_HOME", str(tmp_path))
    return tmp_path


def read_rows(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def fake_prices(ticker, start_date, end_date):
    closes = [100 + DAILY_CHANGE[ticker] * i for i in range(len(DAYS))]
    return [
        Price(open=close, close=close, high=close, low=close, volume=1, time=day) for day, close in zip(DAYS, closes)
    ]


def forecast(as_of, ticker, signal, source="analyst", live="true", logged_at="2026-01-05T00:00:00+00:00"):
    return {
        "logged_at": logged_at,
        "as_of": as_of,
        "ticker": ticker,
        "source": source,
        "signal": signal,
        "confidence": 80,
        "model": "test-model",
        "live": live,
    }


def test_log_maps_actions_to_signals_and_flags_live_runs(home):
    import scorecard

    result = {
        "decisions": {
            "AAPL": {"action": "buy", "quantity": 10, "confidence": 70.0},
            "MSFT": {"action": "short", "quantity": 5, "confidence": 60.0},
            "NVDA": {"action": "hold", "quantity": 0, "confidence": 50.0},
        },
        "analyst_signals": {
            "warren_buffett_agent": {"AAPL": {"signal": "bearish", "confidence": 85.0}},
            "risk_management_agent": {"AAPL": {"remaining_position_limit": 1000.0}},
        },
    }

    scorecard.log_forecasts(result, date.today().isoformat(), "test-model")
    scorecard.log_forecasts(result, "2020-01-02", "test-model")

    rows = read_rows(home / "forecasts.csv")
    assert list(rows[0]) == scorecard.FORECAST_COLUMNS
    assert [(row["ticker"], row["source"], row["signal"], row["confidence"]) for row in rows[:4]] == [
        ("AAPL", "warren_buffett_agent", "bearish", "85.0"),
        ("AAPL", "portfolio_manager", "bullish", "70.0"),
        ("MSFT", "portfolio_manager", "bearish", "60.0"),
        ("NVDA", "portfolio_manager", "neutral", "50.0"),
    ]
    assert [row["live"] for row in rows] == ["true"] * 4 + ["false"] * 4
    assert rows[4]["as_of"] == "2020-01-02" and rows[4]["model"] == "test-model"


def test_score_grades_against_the_benchmark(home, monkeypatch):
    import scorecard

    monkeypatch.setattr(scorecard, "get_prices", fake_prices)
    scorecard.append_rows(
        home / "forecasts.csv",
        scorecard.FORECAST_COLUMNS,
        [
            forecast(DAYS[2], "WIN", "bullish"),
            forecast(DAYS[2], "WIN", "bearish", logged_at="2026-01-06T00:00:00+00:00"),  # repeat: first one counts
            forecast(DAYS[2], "LAG", "bullish"),
            forecast(DAYS[3], "LAG", "bearish"),
            forecast(DAYS[3], "SPY", "neutral"),
            forecast(DAYS[-5], "WIN", "bullish"),
            forecast(DAYS[2], "BTC-USD", "bullish"),
            forecast(DAYS[2], "WIN", "bullish", source="past_run", live="false"),
        ],
    )

    report = scorecard.score(horizon_days=21)

    assert list(report) == ["analyst"]
    figures = report["analyst"]
    assert (figures["graded"], figures["pending"], figures["neutral"], figures["crypto"]) == (3, 1, 1, 1)
    assert figures["hit_rate"] == pytest.approx(2 / 3)
    assert figures["avg_excess_bullish"] == pytest.approx((21 / 102 - 21 / 98) / 2)
    assert figures["avg_excess_bearish"] == pytest.approx(-21 / 97)

    everything = scorecard.score(horizon_days=21, live_only=False)
    assert everything["past_run"]["graded"] == 1 and everything["past_run"]["hit_rate"] == 1


def test_scorecard_says_when_the_sample_is_too_small(home, monkeypatch, capsys):
    import scorecard

    monkeypatch.setattr(scorecard, "get_prices", fake_prices)
    scorecard.append_rows(home / "forecasts.csv", scorecard.FORECAST_COLUMNS, [forecast(DAYS[2], "WIN", "bullish")])

    scorecard.print_scorecard(horizon_days=21)

    assert "too small to mean anything" in capsys.readouterr().out


def patch_inputs(monkeypatch, tmp_path, **overrides):
    from data.models import CompanyNews
    from tools import data_quality

    def article(sentiment):
        return CompanyNews(
            ticker="X", title="t", author="a", source="s", date="2026-01-05", url="u", sentiment=sentiment
        )

    class Metrics:
        price_to_earnings_ratio = 20.0
        return_on_equity = net_margin = revenue_growth = debt_to_equity = None

    for year in (2025, 2026):
        (tmp_path / f"{year}.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(data_quality.congress, "CACHE_DIR", tmp_path)
    fakes = {
        "get_prices": [object()] * data_quality.MIN_PRICE_ROWS,
        "get_financial_metrics": [Metrics()],
        "get_company_news": [article("positive"), article("negative")],
        "get_insider_trades": ["trade"],
        "get_short_interest": {"short_percent_of_float": 0.01},
        "get_options_snapshot": {"implied_volatility": 0.3},
        "_is_current": True,
        "get_congressional_trades": ["trade"],
        **overrides,
    }
    for name, value in fakes.items():
        target = data_quality.congress if name == "get_congressional_trades" else data_quality
        monkeypatch.setattr(target, name, lambda *args, value=value, **kwargs: value)
    return data_quality.check_inputs


def test_check_inputs_is_quiet_when_everything_is_present(monkeypatch, tmp_path):
    check_inputs = patch_inputs(monkeypatch, tmp_path)

    assert check_inputs("X", "2026-01-05", "2025-10-05") == []


def test_check_inputs_reports_empty_and_constant_inputs(monkeypatch, tmp_path):
    from data.models import CompanyNews

    same = CompanyNews(ticker="X", title="t", author="a", source="s", date="2026-01-05", url="u", sentiment="neutral")
    check_inputs = patch_inputs(
        monkeypatch,
        tmp_path,
        get_prices=[],
        get_company_news=[same, same],
        get_short_interest=None,
        get_congressional_trades=[],
    )

    assert check_inputs("X", "2026-01-05", "2025-10-05") == [
        "No price history.",
        "All 2 headlines are labelled neutral, so news sentiment says nothing.",
        "No short interest.",
        "No House trades disclosed in the past year.",
    ]


def test_check_inputs_does_not_download_house_trades_the_run_did_not_fetch(monkeypatch, tmp_path):
    check_inputs = patch_inputs(monkeypatch, tmp_path, get_congressional_trades=[])
    (tmp_path / "2025.json").unlink()

    assert check_inputs("X", "2026-01-05", "2025-10-05") == []


def test_snapshot_writes_one_row_per_ticker_per_day(home, monkeypatch):
    from tools import snapshots

    class FakeTicker:
        def __init__(self, ticker):
            self.earnings_estimate = pd.DataFrame(
                {"avg": [2.9, 2.1, 9.4, 10.6], "numberOfAnalysts": [25, 22, 40, 36]}, index=["0q", "+1q", "0y", "+1y"]
            )

    options = {"share_price": 200.0, "call_put_volume_ratio": 1.5, "implied_volatility": 0.3}
    monkeypatch.setattr(snapshots.yf, "Ticker", FakeTicker)
    monkeypatch.setattr(snapshots, "get_options_snapshot", lambda ticker, end_date: options)

    assert [snapshots.save_snapshot(ticker) for ticker in ("AAPL", "AAPL", "MSFT")] == [True, False, True]

    rows = read_rows(home / "snapshots.csv")
    assert [(row["date"], row["ticker"]) for row in rows] == [(date.today().isoformat(), t) for t in ("AAPL", "MSFT")]
    assert (rows[0]["eps_current_year"], rows[0]["eps_next_year"]) == ("9.4", "10.6")
    assert (rows[0]["analysts_current_year"], rows[0]["analysts_next_year"]) == ("40", "36")
    assert (rows[0]["call_put_volume_ratio"], rows[0]["implied_volatility"]) == ("1.5", "0.3")


def test_a_failing_log_or_check_does_not_break_the_run(home, monkeypatch, capsys):
    import main

    def fail(*args, **kwargs):
        raise OSError("disk full")

    for name in ("log_forecasts", "check_inputs", "save_snapshot"):
        monkeypatch.setattr(main, name, fail)

    main.record_run(
        {"decisions": {}, "analyst_signals": {}}, ["AAPL"], "2026-01-01", date.today().isoformat(), "m", False
    )

    assert capsys.readouterr().out.count("disk full") == 3
