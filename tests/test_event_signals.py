"""Offline checks of how insider trades and earnings surprises turn into signals."""

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

END_DATE = "2026-06-30"


def days_before_end(days: int) -> str:
    return (datetime.strptime(END_DATE, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")


def trade(name: str, shares: float):
    from data.models import InsiderTrade

    return InsiderTrade(
        ticker="TEST",
        issuer="TEST",
        name=name,
        title="Officer",
        is_board_director=False,
        transaction_date=days_before_end(5),
        transaction_shares=shares,
        transaction_price_per_share=10.0,
        transaction_value=abs(shares) * 10.0,
        shares_owned_before_transaction=None,
        shares_owned_after_transaction=None,
        security_title="Common Stock",
        filing_date=days_before_end(5),
    )


def earnings(days_ago: int, surprise_percent: float) -> dict:
    return {
        "date": days_before_end(days_ago),
        "eps_estimate": 1.0,
        "reported_eps": 1.0 + surprise_percent / 100,
        "surprise_percent": surprise_percent,
    }


def new_state(is_crypto: bool = False) -> dict:
    return {
        "messages": [],
        "data": {"tickers": ["TEST"], "end_date": END_DATE, "analyst_signals": {}, "is_crypto": is_crypto},
        "metadata": {"show_reasoning": False},
    }


def run_sentiment(monkeypatch, trades: list) -> dict:
    from agents import sentiment

    monkeypatch.setattr(sentiment, "get_insider_trades", lambda **kwargs: trades)
    monkeypatch.setattr(sentiment, "get_company_news", lambda *args, **kwargs: [])
    state = new_state()
    sentiment.sentiment_agent(state)
    return state["data"]["analyst_signals"]["sentiment_agent"]["TEST"]


def run_event_signals(monkeypatch, trades: list = (), announcements: list = (), is_crypto: bool = False) -> dict:
    from agents import event_signals

    monkeypatch.setattr(event_signals, "get_insider_trades", lambda **kwargs: list(trades))
    monkeypatch.setattr(event_signals, "get_earnings_surprises", lambda ticker, end_date: list(announcements))
    state = new_state(is_crypto)
    event_signals.event_signals_agent(state)
    return state["data"]["analyst_signals"]["event_signals_agent"]["TEST"]


def test_sentiment_gives_one_ordinary_sale_no_vote(monkeypatch):
    result = run_sentiment(monkeypatch, [trade("Seller One", -100)])

    assert result["signal"] == "neutral"
    assert result["confidence"] == 0
    assert "0 purchases, 1 sales by 1 distinct sellers" in result["reasoning"]


def test_sentiment_gives_repeated_sales_by_one_insider_no_vote(monkeypatch):
    result = run_sentiment(monkeypatch, [trade("Seller One", -100)] * 5)

    assert result["signal"] == "neutral"


def test_sentiment_reads_several_sellers_and_no_buyers_as_bearish(monkeypatch):
    result = run_sentiment(monkeypatch, [trade(name, -100) for name in ("Seller One", "Seller Two", "Seller Three")])

    assert result["signal"] == "bearish"
    assert "3 distinct sellers" in result["reasoning"]


def test_sentiment_ignores_several_sellers_when_someone_bought(monkeypatch):
    sellers = [trade(name, -100) for name in ("Seller One", "Seller Two", "Seller Three")]

    result = run_sentiment(monkeypatch, sellers + [trade("Buyer One", 100)])

    assert result["signal"] == "bullish"


def test_sentiment_reads_a_purchase_as_bullish(monkeypatch):
    result = run_sentiment(monkeypatch, [trade("Buyer One", 100)])

    assert result["signal"] == "bullish"
    assert "1 purchases, 0 sales" in result["reasoning"]


def test_three_distinct_buyers_are_a_bullish_cluster(monkeypatch):
    result = run_event_signals(
        monkeypatch, trades=[trade(name, 100) for name in ("Buyer One", "Buyer Two", "Buyer Three")]
    )

    assert result["signal"] == "bullish"
    assert result["confidence"] > 0
    assert "3 distinct insiders bought $3,000" in result["reasoning"]


def test_two_buyers_are_no_view_even_with_many_purchases(monkeypatch):
    result = run_event_signals(monkeypatch, trades=[trade("Buyer One", 100)] * 3 + [trade("Buyer Two", 100)])

    assert result["signal"] == "neutral"
    assert result["confidence"] == 0
    assert "No recent event" in result["reasoning"]


def test_sellers_never_make_a_cluster(monkeypatch):
    result = run_event_signals(monkeypatch, trades=[trade(name, -100) for name in ("One", "Two", "Three")])

    assert result["signal"] == "neutral"


def test_recent_positive_surprise_is_bullish(monkeypatch):
    result = run_event_signals(monkeypatch, announcements=[earnings(10, 8.0)])

    assert result["signal"] == "bullish"
    assert result["confidence"] == 40


def test_recent_negative_surprise_is_bearish(monkeypatch):
    result = run_event_signals(monkeypatch, announcements=[earnings(10, -8.0)])

    assert result["signal"] == "bearish"
    assert result["confidence"] == 40


def test_huge_surprise_confidence_is_capped(monkeypatch):
    from agents.event_signals import DRIFT_CONFIDENCE_CAP

    result = run_event_signals(monkeypatch, announcements=[earnings(10, 300.0)])

    assert result["confidence"] == DRIFT_CONFIDENCE_CAP


def test_old_surprise_is_no_view(monkeypatch):
    result = run_event_signals(monkeypatch, announcements=[earnings(90, 8.0)])

    assert result["signal"] == "neutral"
    assert result["confidence"] == 0
    assert "No recent event" in result["reasoning"]


def test_cluster_buying_against_a_negative_surprise_is_neutral(monkeypatch):
    buyers = [trade(name, 100) for name in ("Buyer One", "Buyer Two", "Buyer Three")]

    result = run_event_signals(monkeypatch, trades=buyers, announcements=[earnings(10, -8.0)])

    assert result["signal"] == "neutral"
    assert "disagree" in result["reasoning"]


def test_announcement_after_end_date_is_ignored(monkeypatch):
    result = run_event_signals(monkeypatch, announcements=[earnings(-3, 50.0), earnings(90, -8.0)])

    assert result["signal"] == "neutral"
    assert result["confidence"] == 0


def test_crypto_gets_no_view(monkeypatch):
    buyers = [trade(name, 100) for name in ("Buyer One", "Buyer Two", "Buyer Three")]

    result = run_event_signals(monkeypatch, trades=buyers, announcements=[earnings(10, 8.0)], is_crypto=True)

    assert result["signal"] == "neutral"
    assert result["confidence"] == 0


def test_earnings_fetch_drops_future_and_unreported_quarters(monkeypatch):
    import pandas as pd

    from tools import api

    table = pd.DataFrame(
        {"EPS Estimate": [2.0, 1.0, 0.5], "Reported EPS": [None, 1.1, 0.5], "Surprise(%)": [None, 10.0, None]},
        index=pd.DatetimeIndex(["2026-08-01 16:00", "2026-05-01 16:00", "2026-02-01 16:00"], tz="America/New_York"),
    )
    monkeypatch.setattr(api.yf, "Ticker", lambda ticker: type("FakeTicker", (), {"earnings_dates": table}))
    api._earnings_history.cache_clear()

    try:
        assert [a["date"] for a in api.get_earnings_surprises("TEST", "2026-06-30")] == ["2026-05-01", "2026-02-01"]
        assert api.get_earnings_surprises("TEST", "2026-06-30")[1]["surprise_percent"] == 0
        assert [a["date"] for a in api.get_earnings_surprises("TEST", "2026-03-01")] == ["2026-02-01"]
    finally:
        api._earnings_history.cache_clear()


def test_new_analyst_is_registered():
    from utils.analysts import ANALYST_ORDER, get_analyst_nodes

    assert ("Event Signals", "event_signals") in ANALYST_ORDER
    assert get_analyst_nodes()["event_signals"][0] == "event_signals_agent"
