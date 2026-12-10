"""Offline checks for SEC filing dates, the credit risk regime and its effect on the position limit."""

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

SUBMISSIONS = {
    "filings": {
        "recent": {
            "form": ["8-K", "10-Q/A", "10-Q", "10-K", "4"],
            "reportDate": ["2024-05-02", "2024-03-30", "2024-03-30", "2023-09-30", ""],
            "filingDate": ["2024-05-02", "2024-06-20", "2024-05-03", "2023-11-03", "2023-10-01"],
        },
        "files": [{"name": "CIK0000000042-submissions-001.json", "filingTo": "2999-01-01"}],
    }
}
OLDER_PAGE = {
    "form": ["10-Q", "10-Q"],
    "reportDate": ["2023-07-01", "2023-07-01"],
    "filingDate": ["2023-08-09", "2023-08-04"],
}
AS_OF = "2024-06-28"


class FakeResponse:
    def __init__(self, payload=None, text="", status_code=200):
        self.payload, self.text, self.status_code = payload, text, status_code

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")


@pytest.fixture
def edgar(monkeypatch, tmp_path):
    from tools import edgar

    def fake_get(url, params=None, headers=None, timeout=None):
        assert timeout == edgar.REQUEST_TIMEOUT_SECONDS and headers["User-Agent"] == edgar.DEFAULT_USER_AGENT
        if url == edgar.TICKERS_URL:
            return FakeResponse({"0": {"cik_str": 42, "ticker": "ACME", "title": "Acme"}})
        if url.endswith("CIK0000000042.json"):
            return FakeResponse(SUBMISSIONS)
        if url.endswith("CIK0000000042-submissions-001.json"):
            return FakeResponse(OLDER_PAGE)
        pytest.fail(f"unexpected request {url}")

    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(edgar, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(edgar, "REQUEST_PAUSE_SECONDS", 0)
    monkeypatch.setattr(edgar.requests, "get", fake_get)
    edgar._filing_dates.cache_clear()
    yield edgar
    edgar._filing_dates.cache_clear()


def test_filing_dates_map_each_period_end_to_its_first_statement_filing(edgar):
    assert edgar.get_filing_dates("acme") == {
        "2023-07-01": "2023-08-04",
        "2023-09-30": "2023-11-03",
        "2024-03-30": "2024-05-03",
    }


def test_filing_dates_are_read_from_the_cache_file_without_a_request(edgar, monkeypatch):
    first = edgar.get_filing_dates("ACME")
    edgar._filing_dates.cache_clear()
    monkeypatch.setattr(edgar.requests, "get", lambda url, **kwargs: pytest.fail("no request expected"))

    assert edgar.get_filing_dates("ACME") == first


def test_statement_is_public_from_its_filing_date(edgar):
    assert edgar.is_public("ACME", "2024-03-30", "2024-05-03") is True
    assert edgar.is_public("ACME", "2024-03-30", "2024-05-02") is False


def test_period_end_matches_within_the_day_tolerance(edgar):
    assert edgar.is_public("ACME", "2024-03-31", "2024-06-30") is True
    assert edgar.is_public("ACME", "2024-04-06", "2024-06-30") is True
    assert edgar.is_public("ACME", "2024-04-07", "2024-06-30") is None


def test_is_public_is_unknown_for_a_ticker_the_sec_does_not_list(edgar, monkeypatch):
    monkeypatch.setattr(edgar.requests, "get", lambda url, **kwargs: FakeResponse({}))

    assert edgar.is_public("NOPE", "2024-03-30", "2024-06-30") is None


def test_ticker_lookup_falls_back_to_the_search_box_when_the_ticker_file_is_refused(edgar, monkeypatch):
    hit = {"_id": "42", "_source": {"tickers": "ACME-A, ACME"}}

    def fake_get(url, params=None, **kwargs):
        if url == edgar.TICKERS_URL:
            return FakeResponse(status_code=403)
        if url == edgar.SEARCH_URL:
            return FakeResponse({"hits": {"hits": [{"_id": "7", "_source": {"tickers": None}}, hit]}})
        return FakeResponse({"filings": {"recent": OLDER_PAGE}})

    monkeypatch.setattr(edgar.requests, "get", fake_get)

    assert edgar.get_filing_dates("ACME") == {"2023-07-01": "2023-08-04"}


def test_network_failure_is_unknown_with_a_hint_and_is_not_cached(edgar, monkeypatch, tmp_path, capsys):
    def failing_get(url, **kwargs):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(edgar.requests, "get", failing_get)

    assert edgar.get_filing_dates("ACME") == {}
    assert edgar.is_public("ACME", "2024-03-30", "2024-06-30") is None
    assert "SEC_USER_AGENT" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


def series_csv(values: list[float], last_day: str = AS_OF) -> str:
    end = date.fromisoformat(last_day)
    days = [end - timedelta(days=len(values) - 1 - offset) for offset in range(len(values))]
    return "observation_date,VALUE\n" + "\n".join(f"{day},{value}" for day, value in zip(days, values)) + "\n"


@pytest.fixture
def macro(monkeypatch, tmp_path):
    from tools import macro

    monkeypatch.setattr(macro, "CACHE_DIR", tmp_path)
    macro._load_series.cache_clear()
    yield macro
    macro._load_series.cache_clear()


def serve_fred(monkeypatch, macro, spread: list[float], curve: float = 1.0, later: str = ""):
    """Make FRED return a credit spread history ending on AS_OF, plus optional rows dated after it."""

    def fake_get(url, params=None, headers=None, timeout=None):
        assert url == macro.FRED_URL and timeout == macro.REQUEST_TIMEOUT_SECONDS
        if params["id"] == macro.YIELD_CURVE_SERIES:
            return FakeResponse(text=series_csv([curve, curve]) + "2024-06-29,\n")
        return FakeResponse(text=series_csv(spread) + later)

    monkeypatch.setattr(macro.requests, "get", fake_get)


CALM = [3.0, 3.2, 3.4, 3.2] * 100


def test_regime_scale_is_one_in_calm_credit_markets(macro, monkeypatch):
    serve_fred(monkeypatch, macro, CALM + [3.1])

    regime = macro.get_risk_regime(AS_OF)

    assert regime["position_scale"] == 1.0
    assert regime["credit_spread"] == 3.1
    assert regime["credit_spread_percentile"] == pytest.approx(100 / 401, abs=0.001)
    assert regime["credit_spread_series"] == "BAA10Y"
    assert regime["yield_curve_inverted"] is False


def test_regime_scale_drops_a_quarter_when_the_spread_is_in_the_top_fifth(macro, monkeypatch):
    serve_fred(monkeypatch, macro, CALM + [3.4] * 30 + [3.5], curve=-0.5)

    regime = macro.get_risk_regime(AS_OF)

    assert regime["position_scale"] == 0.75
    assert regime["yield_curve_inverted"] is True


def test_regime_scale_halves_when_the_spread_is_high_and_rising_fast(macro, monkeypatch):
    serve_fred(monkeypatch, macro, CALM + [9.0])

    regime = macro.get_risk_regime(AS_OF)

    assert regime["position_scale"] == 0.5
    assert "rising fast" in regime["reason"]


def test_regime_ignores_observations_dated_after_as_of(macro, monkeypatch):
    serve_fred(monkeypatch, macro, CALM + [3.1], later="2024-06-29,9.0\n2024-07-01,9.5\n")

    regime = macro.get_risk_regime(AS_OF)

    assert regime["position_scale"] == 1.0
    assert regime["credit_spread"] == 3.1 and regime["credit_spread_date"] == AS_OF


def test_regime_is_neutral_with_a_reason_when_the_network_fails(macro, monkeypatch, tmp_path):
    def failing_get(url, **kwargs):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(macro.requests, "get", failing_get)

    regime = macro.get_risk_regime(AS_OF)

    assert regime["position_scale"] == 1.0
    assert "unavailable" in regime["reason"]
    assert list(tmp_path.iterdir()) == []


def test_regime_is_neutral_before_the_history_starts(macro, monkeypatch):
    serve_fred(monkeypatch, macro, CALM + [9.0])

    assert macro.get_risk_regime("2020-01-01")["position_scale"] == 1.0
    assert "unavailable" in macro.get_risk_regime("2020-01-01")["reason"]


def test_risk_manager_scales_the_position_limit_once_per_run(monkeypatch):
    from agents import risk_manager
    from data.models import Price

    regime_calls = []

    def fake_regime(as_of):
        regime_calls.append(as_of)
        return {"position_scale": 0.5, "reason": "credit spread rising fast"}

    price = Price(open=10, close=10, high=10, low=10, volume=1, time="2024-06-28")
    monkeypatch.setattr(risk_manager, "get_prices", lambda ticker, start_date, end_date: [price])
    monkeypatch.setattr(risk_manager, "get_risk_regime", fake_regime)
    state = {
        "messages": [],
        "metadata": {"show_reasoning": False},
        "data": {
            "tickers": ["AAA", "BBB"],
            "start_date": "2024-06-01",
            "end_date": AS_OF,
            "portfolio": {"cash": 1000.0, "positions": {}},
            "analyst_signals": {},
        },
    }

    risk_manager.risk_management_agent(state)
    analysis = state["data"]["analyst_signals"]["risk_management_agent"]

    assert regime_calls == [AS_OF]
    for ticker in ("AAA", "BBB"):
        assert analysis[ticker]["remaining_position_limit"] == pytest.approx(1000.0 * 0.20 * 0.5)
        assert analysis[ticker]["reasoning"]["position_limit"] == pytest.approx(100.0)
        assert analysis[ticker]["reasoning"]["risk_regime"]["position_scale"] == 0.5
