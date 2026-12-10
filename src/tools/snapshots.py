"""Daily snapshots of analyst estimates and option activity, which Yahoo serves for today only."""

import csv
from datetime import date

import yfinance as yf

from scorecard import append_rows, home_dir
from tools.api import get_options_snapshot

OPTION_FIELDS = [
    "share_price",
    "call_volume",
    "put_volume",
    "open_interest",
    "call_put_volume_ratio",
    "implied_volatility",
]
ESTIMATE_FIELDS = ["eps_current_year", "eps_next_year", "analysts_current_year", "analysts_next_year"]
SNAPSHOT_COLUMNS = ["date", "ticker"] + ESTIMATE_FIELDS + OPTION_FIELDS


def _estimates(ticker: str) -> dict:
    """Consensus EPS and analyst count for this year and next, or an empty dict."""
    try:
        table = yf.Ticker(ticker).earnings_estimate
    except Exception as e:
        print(f"Error fetching earnings estimates for {ticker}: {e}")
        return {}
    if table is None or table.empty:
        return {}
    periods = {"current_year": "0y", "next_year": "+1y"}
    return {
        f"{name}_{label}": table.loc[period, column]
        for name, column in (("eps", "avg"), ("analysts", "numberOfAnalysts"))
        for label, period in periods.items()
        if period in table.index and column in table.columns
    }


def save_snapshot(ticker: str) -> bool:
    """Append today's estimates and option activity for a ticker, once a day. Returns True when a row was written."""
    # Nothing reads this file yet: the history only becomes useful after months of daily rows.
    path = home_dir() / "snapshots.csv"
    today = date.today().isoformat()
    if path.exists():
        with path.open(newline="", encoding="utf-8") as file:
            if any(row["date"] == today and row["ticker"] == ticker for row in csv.DictReader(file)):
                return False

    values = {**_estimates(ticker), **(get_options_snapshot(ticker, today) or {})}
    if not values:
        return False
    append_rows(path, SNAPSHOT_COLUMNS, [{"date": today, "ticker": ticker, **values}])
    return True
