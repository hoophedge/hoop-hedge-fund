"""Offline checks for the data layer: point-in-time valuation, the cache, crypto metrics and API key handling."""

import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

PAST = "2024-03-15"
SECRET = "SECRETKEY123"
PERIODS = [pd.Timestamp("2025-12-31"), pd.Timestamp("2023-12-31"), pd.Timestamp("2022-12-31")]


def frame(rows: dict) -> pd.DataFrame:
    return pd.DataFrame(rows, index=PERIODS).T


class FakeTicker:
    """Yahoo as it looks today: the snapshot and the 2025 statement are both in the future of PAST."""

    info = {"marketCap": 999_999.0, "sharesOutstanding": 40, "trailingPE": 99.0, "returnOnAssets": 0.99}
    quarterly_balance_sheet = pd.DataFrame()
    balance_sheet = frame(
        {
            "Ordinary Shares Number": [40.0, 50.0, 60.0],
            "Total Assets": [2000.0, 2000.0, 2000.0],
            "Total Liabilities Net Minority Interest": [1200.0, 1200.0, 1200.0],
            "Total Debt": [400.0, 400.0, 400.0],
            "Stockholders Equity": [800.0, 800.0, 800.0],
        }
    )
    financials = income_stmt = frame(
        {
            "Net Income": [100.0, 100.0, 100.0],
            "Total Revenue": [1000.0, 1000.0, 1000.0],
            "Operating Income": [200.0, 200.0, 200.0],
            "Tax Provision": [25.0, 25.0, 25.0],
            "Pretax Income": [100.0, 100.0, 100.0],
        }
    )
    cashflow = pd.DataFrame()

    def __init__(self, ticker):
        pass


@pytest.fixture
def api(monkeypatch):
    from data.models import Price
    from tools import api

    closes = [Price(open=9, close=9, high=9, low=9, volume=1, time="2024-03-13")]
    closes.append(Price(open=10, close=10, high=10, low=10, volume=1, time="2024-03-14"))
    monkeypatch.setattr(api.yf, "Ticker", FakeTicker)
    monkeypatch.setattr(api, "get_prices", lambda ticker, start, end: closes)
    return api


def test_past_market_cap_is_the_share_count_then_times_the_close_then(api):
    assert api.get_market_cap("PAST1", PAST) == pytest.approx(50 * 10)


def test_past_market_cap_is_none_before_the_first_statement(api):
    assert api.get_market_cap("PAST2", "2022-06-30") is None


def test_past_market_cap_is_none_without_a_price(api, monkeypatch):
    monkeypatch.setattr(api, "get_prices", lambda ticker, start, end: [])

    assert api.get_market_cap("PAST3", PAST) is None


def test_current_market_cap_is_the_snapshot(api):
    assert api.get_market_cap("NOW1", datetime.now().strftime("%Y-%m-%d")) == 999_999.0


def test_past_metrics_are_valued_point_in_time(api):
    latest, older = api.get_financial_metrics("PAST4", PAST)

    assert latest.report_period == "2023-12-31"
    assert latest.market_cap == pytest.approx(500)
    assert latest.price_to_earnings_ratio == pytest.approx(5)
    assert latest.price_to_book_ratio == pytest.approx(0.625)
    assert latest.price_to_sales_ratio == pytest.approx(0.5)
    assert latest.earnings_per_share == pytest.approx(2)
    assert older.market_cap is None and older.price_to_earnings_ratio is None
    assert older.earnings_per_share == pytest.approx(100 / 60)


def test_roic_is_after_tax_operating_income_over_debt_plus_equity(api):
    latest = api.get_financial_metrics("ROIC1", PAST)[0]

    assert latest.return_on_invested_capital == pytest.approx(200 * 0.75 / 1200)


def test_past_line_items_carry_the_share_count_of_their_period(api):
    items = api.search_line_items("PAST5", ["outstanding_shares"], PAST)

    assert [item.outstanding_shares for item in items] == [50.0, 60.0]


def test_cache_keeps_distinct_records_from_the_same_day():
    from data.cache import Cache

    cache = Cache()
    first = {"ticker": "X", "title": "One", "date": "2026-01-05", "sentiment": None}
    second = {"ticker": "X", "title": "Two", "date": "2026-01-05", "sentiment": None}

    cache.set_company_news("X", [first])
    cache.set_company_news("X", [dict(first), second])
    cache.set_insider_trades("X", [{"name": "A", "filing_date": "2026-01-05"}])
    cache.set_insider_trades(
        "X", [{"name": "B", "filing_date": "2026-01-05"}, {"name": "A", "filing_date": "2026-01-05"}]
    )

    assert cache.get_company_news("X") == [first, second]
    assert [trade["name"] for trade in cache.get_insider_trades("X")] == ["A", "B"]


def test_cache_keeps_one_price_per_date():
    from data.cache import Cache

    cache = Cache()
    cache.set_prices("X", [{"time": "2026-01-05", "close": 1.0}])
    cache.set_prices("X", [{"time": "2026-01-05", "close": 2.0}, {"time": "2026-01-06", "close": 3.0}])

    assert [price["time"] for price in cache.get_prices("X")] == ["2026-01-05", "2026-01-06"]


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def test_crypto_price_moves_are_not_reported_as_growth(monkeypatch):
    from tools import api

    market_data = {"market_cap": {"usd": 5.0}, "price_change_percentage_30d": 12.5, "price_change_percentage_1y": 80.0}
    monkeypatch.setattr(api.requests, "get", lambda url, **kwargs: FakeResponse({"market_data": market_data}))

    metrics = api.get_crypto_metrics("coin-now", datetime.now().strftime("%Y-%m-%d"))[0]

    assert metrics.market_cap == 5.0
    assert metrics.revenue_growth is None and metrics.earnings_growth is None


def test_crypto_metrics_for_a_past_date_do_not_use_todays_snapshot(monkeypatch):
    from tools import api

    monkeypatch.setattr(api.requests, "get", lambda url, **kwargs: pytest.fail("no request expected"))

    assert api.get_crypto_metrics("coin-past", PAST)[0].market_cap is None


def test_api_keys_stay_out_of_urls_and_error_text(monkeypatch, capsys):
    from tools import api

    calls = []

    def failing_get(url, params=None, timeout=None, **kwargs):
        calls.append((url, params, timeout))
        raise requests.ConnectionError(f"Max retries exceeded with url: {url}?apikey={SECRET}")

    def no_yahoo(ticker):
        raise RuntimeError("offline")

    monkeypatch.setenv("STOCKDATA_API_KEY", SECRET)
    monkeypatch.setenv("ALPHA_VANTAGE_API_KEY", SECRET)
    monkeypatch.setattr(api.yf, "Ticker", no_yahoo)
    monkeypatch.setattr(api.requests, "get", failing_get)

    assert api.get_prices("KEY1", "2026-01-01", "2026-01-31") == []
    assert api.get_insider_trades("KEY1", "2026-01-31") == []

    assert len(calls) == 3
    for url, params, timeout in calls:
        assert SECRET not in url
        assert SECRET in params.values()
        assert timeout == api.REQUEST_TIMEOUT_SECONDS
    assert SECRET not in capsys.readouterr().out


def test_statement_not_yet_filed_is_left_out_for_a_past_date(monkeypatch):
    import pandas as pd
    from tools import api

    filed = {"2024-03-31": "2024-05-02", "2023-12-31": "2024-02-01"}
    monkeypatch.setattr(api, "is_public", lambda ticker, period_end, as_of: filed[period_end] <= as_of)
    dates = [pd.Timestamp("2024-03-31"), pd.Timestamp("2023-12-31"), pd.Timestamp("2024-06-30")]

    assert api._filed_by("AAPL", dates, "2024-04-15") == [pd.Timestamp("2023-12-31")]
