"""The dates on which companies filed their financial statements with the SEC.

Source: the SEC's free EDGAR JSON APIs (https://www.sec.gov/search-filings/edgar-application-programming-interfaces).
A statement for a quarter is public only from its filing date, weeks after the quarter ends, so a
backtest should ask is_public() before it uses one.

The SEC asks for a User-Agent that identifies the caller. Set SEC_USER_AGENT to your own value;
without contact details in it www.sec.gov refuses requests, and the ticker lookup falls back to the
EDGAR search box.
"""

import json
import os
import re
import time
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import requests

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"
SUBMISSIONS_URL = "https://data.sec.gov/submissions"
CACHE_DIR = Path.home() / ".cache" / "hoop-hedge-fund" / "edgar"
DEFAULT_USER_AGENT = "hoop-hedge-fund"
REQUEST_TIMEOUT_SECONDS = 30
REQUEST_PAUSE_SECONDS = 0.15  # the SEC allows 10 requests a second
CACHE_MAX_AGE = timedelta(days=3)
HISTORY_YEARS = 6
PERIOD_MATCH_TOLERANCE_DAYS = 7  # Yahoo rounds a 52-week fiscal period end to the month end
STATEMENT_FORMS = {"10-K", "10-Q", "20-F", "40-F"}
TICKER_PATTERN = re.compile(r"[A-Z0-9.\-]+")


def _get_json(url: str, params: dict | None = None) -> dict:
    time.sleep(REQUEST_PAUSE_SECONDS)
    headers = {"User-Agent": os.environ.get("SEC_USER_AGENT", DEFAULT_USER_AGENT)}
    response = requests.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.json()


def _find_cik(ticker: str) -> str | None:
    try:
        companies = _get_json(TICKERS_URL).values()
        return next((str(company["cik_str"]) for company in companies if company["ticker"] == ticker), None)
    except requests.RequestException:
        pass
    hits = _get_json(SEARCH_URL, {"keysTyped": ticker})["hits"]["hits"]
    for hit in hits:
        if ticker in [symbol.strip() for symbol in (hit["_source"].get("tickers") or "").split(",")]:
            return hit["_id"]
    return None


def _fetch_filing_dates(ticker: str) -> dict[str, str]:
    cik = _find_cik(ticker)
    if cik is None:
        return {}
    filings = _get_json(f"{SUBMISSIONS_URL}/CIK{int(cik):010d}.json")["filings"]
    # Only the latest 1,000 filings are inline, which is a few months for a bank that files daily.
    oldest_needed = (date.today() - timedelta(days=365 * HISTORY_YEARS)).isoformat()
    pages = [filings["recent"]] + [
        _get_json(f"{SUBMISSIONS_URL}/{page['name']}")
        for page in filings.get("files", [])
        if page["filingTo"] >= oldest_needed
    ]
    filing_dates = {}
    for page in pages:
        for form, period_end, filed in zip(page["form"], page["reportDate"], page["filingDate"]):
            if form in STATEMENT_FORMS and period_end:
                filing_dates[period_end] = min(filed, filing_dates.get(period_end, filed))
    return dict(sorted(filing_dates.items()))


# The day in the key makes one attempt per ticker per day, so a backtest offline does not retry on every date.
@lru_cache(maxsize=None)
def _filing_dates(ticker: str, today: str) -> dict[str, str]:
    if not TICKER_PATTERN.fullmatch(ticker):
        return {}
    cache_file = CACHE_DIR / f"{ticker}.json"
    cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else None
    if cache and datetime.now() - datetime.fromisoformat(cache["checked_at"]) < CACHE_MAX_AGE:
        return cache["filing_dates"]

    try:
        filing_dates = _fetch_filing_dates(ticker)
    except Exception as error:
        print(f"Could not read SEC filing dates for {ticker} ({error}). If the SEC refused it, set SEC_USER_AGENT.")
        return cache["filing_dates"] if cache else {}

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps({"checked_at": datetime.now().isoformat(), "filing_dates": filing_dates}), encoding="utf-8"
    )
    return filing_dates


def get_filing_dates(ticker: str) -> dict[str, str]:
    """Map each fiscal period end (YYYY-MM-DD) to the day its 10-K, 10-Q, 20-F or 40-F was first filed.

    Empty when the ticker is not an SEC filer or the SEC could not be reached.
    """
    return _filing_dates(ticker.upper(), date.today().isoformat())


def is_public(ticker: str, period_end: str, as_of: str) -> bool | None:
    """Whether the statement for the period ending period_end had been filed by as_of. None when unknown."""
    target = date.fromisoformat(str(period_end)[:10])
    matches = [
        (abs((date.fromisoformat(reported) - target).days), filed)
        for reported, filed in get_filing_dates(ticker).items()
    ]
    gap, filed = min(matches, default=(None, None))
    if gap is None or gap > PERIOD_MATCH_TOLERANCE_DAYS:
        return None
    return filed <= str(as_of)[:10]
