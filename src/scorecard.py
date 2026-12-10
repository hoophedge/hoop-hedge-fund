"""Forecast log and scorecard: every run's calls are written down, then graded against SPY once enough time has passed.

Run `poetry run python src/scorecard.py [--horizon 21] [--all]`.
"""

import argparse
import csv
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from tabulate import tabulate

from tools.api import get_prices

BENCHMARK = "SPY"
LIVE_WINDOW_DAYS = 3
MIN_GRADED_CALLS = 30
PRICE_LOOKBACK_DAYS = 10
SIGNALS = ("bullish", "bearish", "neutral")
ACTION_SIGNALS = {"buy": "bullish", "cover": "bullish", "sell": "bearish", "short": "bearish", "hold": "neutral"}
FORECAST_COLUMNS = ["logged_at", "as_of", "ticker", "source", "signal", "confidence", "model", "live"]


def home_dir() -> Path:
    """Where the forecast log and snapshots are kept."""
    return Path(os.environ.get("HOOP_HEDGE_FUND_HOME") or Path.home() / ".hoop-hedge-fund")


def is_live(as_of: str) -> bool:
    """True when as_of is close enough to today that the model cannot already know what happened next."""
    return abs((date.today() - date.fromisoformat(as_of)).days) <= LIVE_WINDOW_DAYS


def append_rows(path: Path, columns: list[str], rows: list[dict]) -> None:
    """Append rows to a CSV file, writing the header when the file is new."""
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        if is_new:
            writer.writeheader()
        writer.writerows(rows)


def log_forecasts(result: dict, end_date: str, model_name: str) -> int:
    """Append one row per ticker and analyst, and one per portfolio decision. Returns the number of rows written."""
    calls = [
        (ticker, source, str(call.get("signal", "")).lower(), call.get("confidence"))
        for source, by_ticker in (result.get("analyst_signals") or {}).items()
        if isinstance(by_ticker, dict)
        for ticker, call in by_ticker.items()
        if isinstance(call, dict)
    ] + [
        (
            ticker,
            "portfolio_manager",
            ACTION_SIGNALS.get(str(decision.get("action", "")).lower()),
            decision.get("confidence"),
        )
        for ticker, decision in (result.get("decisions") or {}).items()
        if isinstance(decision, dict)
    ]
    logged_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    live = "true" if is_live(end_date) else "false"
    rows = [
        {
            "logged_at": logged_at,
            "as_of": end_date,
            "ticker": ticker,
            "source": source,
            "signal": signal,
            "confidence": confidence,
            "model": model_name,
            "live": live,
        }
        # The risk manager sets position limits and gives no signal, so it has nothing to grade.
        for ticker, source, signal, confidence in calls
        if signal in SIGNALS
    ]
    append_rows(home_dir() / "forecasts.csv", FORECAST_COLUMNS, rows)
    return len(rows)


def _is_crypto(ticker: str) -> bool:
    return ticker.upper().endswith(("-USD", "/USD"))


def _forward_return(closes: list[tuple[str, float]], as_of: str, horizon_days: int) -> float | None:
    """Return from the last close on or before as_of to the close horizon_days trading days later, or None."""
    entry = max((i for i, (day, _) in enumerate(closes) if day <= as_of), default=None)
    if entry is None or entry + horizon_days >= len(closes):
        return None
    return closes[entry + horizon_days][1] / closes[entry][1] - 1


def score(horizon_days: int = 63, live_only: bool = True) -> dict[str, dict]:
    """Grade logged calls against SPY over horizon_days trading days. Returns the figures for each source."""
    path = home_dir() / "forecasts.csv"
    if not path.exists():
        return {}
    rows = pd.read_csv(path, dtype=str).sort_values("logged_at", kind="stable")
    if live_only:
        rows = rows[rows["live"] == "true"]
    rows = rows.drop_duplicates(["as_of", "ticker", "source"], keep="first")
    if rows.empty:
        return {}

    today = date.today().isoformat()
    first_as_of = date.fromisoformat(rows["as_of"].min()) - timedelta(days=PRICE_LOOKBACK_DAYS)
    closes = {}

    def forward_return(ticker: str, as_of: str) -> float | None:
        if ticker not in closes:
            prices = get_prices(ticker, first_as_of.isoformat(), today)
            closes[ticker] = sorted((price.time[:10], price.close) for price in prices)
        return _forward_return(closes[ticker], as_of, horizon_days)

    report = {}
    for source, calls in rows.groupby("source"):
        excess = {"bullish": [], "bearish": []}
        counts = {"neutral": 0, "pending": 0, "crypto": 0}
        for call in calls.itertuples():
            if call.signal == "neutral":
                counts["neutral"] += 1
                continue
            # Crypto trades every day, so its 63 sessions are not SPY's 63, and a stock index is not its benchmark.
            if _is_crypto(call.ticker):
                counts["crypto"] += 1
                continue
            ticker_return = forward_return(call.ticker, call.as_of)
            benchmark_return = forward_return(BENCHMARK, call.as_of)
            # shortcut: a ticker with no prices (delisted) stays pending for ever, which flatters the hit rate; grade it as a total loss if that starts to matter.
            if ticker_return is None or benchmark_return is None:
                counts["pending"] += 1
                continue
            excess[call.signal].append(ticker_return - benchmark_return)

        hits = sum(value > 0 for value in excess["bullish"]) + sum(value < 0 for value in excess["bearish"])
        graded = len(excess["bullish"]) + len(excess["bearish"])
        report[source] = {
            "graded": graded,
            "hit_rate": hits / graded if graded else None,
            "avg_excess_bullish": sum(excess["bullish"]) / len(excess["bullish"]) if excess["bullish"] else None,
            "avg_excess_bearish": sum(excess["bearish"]) / len(excess["bearish"]) if excess["bearish"] else None,
            **counts,
        }
    return report


def print_scorecard(horizon_days: int = 63, live_only: bool = True) -> None:
    report = score(horizon_days, live_only)
    scope = "live calls only" if live_only else "all calls, including runs on past dates the model may remember"
    print(f"Scorecard: excess return over {BENCHMARK}, {horizon_days} trading days after each call ({scope})")
    if not report:
        print(f"No calls logged in {home_dir() / 'forecasts.csv'}" + (" from live runs." if live_only else "."))
        return

    def percent(value: float | None) -> str:
        return "n/a" if value is None else f"{value:+.1%}"

    for source, figures in report.items():
        print(f"\n{source}")
        table = [
            ["Calls graded", figures["graded"]],
            ["Hit rate", "n/a" if figures["hit_rate"] is None else f"{figures['hit_rate']:.0%}"],
            ["Avg excess return, bullish calls", percent(figures["avg_excess_bullish"])],
            ["Avg excess return, bearish calls", percent(figures["avg_excess_bearish"])],
            ["Pending (too recent)", figures["pending"]],
            ["Neutral (not graded)", figures["neutral"]],
        ]
        if figures["crypto"]:
            table.append(["Crypto (not graded)", figures["crypto"]])
        print(tabulate(table, tablefmt="simple"))
        if figures["graded"] < MIN_GRADED_CALLS:
            print(f"Fewer than {MIN_GRADED_CALLS} graded calls: this sample is too small to mean anything.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Grade logged forecasts against SPY")
    parser.add_argument("--horizon", type=int, default=63, help="Trading days after each call. Defaults to 63")
    parser.add_argument("--all", action="store_true", help="Include runs on past dates, which the model may remember")
    args = parser.parse_args()
    print_scorecard(args.horizon, live_only=not args.all)
