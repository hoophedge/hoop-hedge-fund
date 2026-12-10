"""A risk-on / risk-off reading of credit markets, used to scale position size. It picks no stocks.

Source: FRED's keyless CSV download (https://fred.stlouisfed.org).

shortcut: FRED serves only the last three years of the high-yield spread, so earlier dates fall back
to the Moody's Baa spread, which goes back to 1986. Replace it when a keyless high-yield history exists.
"""

import csv
import io
import json
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import requests

FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
CACHE_DIR = Path.home() / ".cache" / "hoop-hedge-fund" / "macro"
REQUEST_TIMEOUT_SECONDS = 60  # a full series takes about ten seconds
CACHE_MAX_AGE = timedelta(days=1)

# Moody's Baa yield minus the 10-year Treasury. FRED serves the high-yield spread (BAMLH0A0HYM2) for only
# the last three years, which is too short for a five-year percentile.
CREDIT_SPREAD_SERIES = ("BAA10Y",)
YIELD_CURVE_SERIES = "T10Y3M"

LOOKBACK_YEARS = 5
MIN_OBSERVATIONS = 250  # about one year of trading days
MAX_STALENESS_DAYS = 10
ELEVATED_PERCENTILE = 0.80
RISING_FAST_DAYS = 21  # about one month of trading days
RISING_FAST_RATIO = 1.25
SCALE_CUT_PER_SIGNAL = 0.25


# The day in the key makes one attempt per series per day, so a backtest offline does not retry on every date.
@lru_cache(maxsize=None)
def _load_series(series_id: str, today: str) -> list[list]:
    """Return [date, value] pairs, oldest first. Empty when FRED cannot be reached and nothing is cached."""
    cache_file = CACHE_DIR / f"{series_id}.json"
    cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else None
    if cache and datetime.now() - datetime.fromisoformat(cache["checked_at"]) < CACHE_MAX_AGE:
        return cache["observations"]

    try:
        # No User-Agent of our own: FRED leaves requests with an unfamiliar one unanswered.
        response = requests.get(FRED_URL, params={"id": series_id}, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        rows = list(csv.reader(io.StringIO(response.text)))[1:]
        # Holidays come as an empty value or a dot.
        observations = [[row[0], float(row[1])] for row in rows if len(row) == 2 and row[1] not in ("", ".")]
        if not observations:
            raise ValueError("no observations in the response")
    except Exception as error:
        print(f"Could not read FRED series {series_id}: {error}")
        return cache["observations"] if cache else []

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps({"checked_at": datetime.now().isoformat(), "observations": observations}), encoding="utf-8"
    )
    return observations


def get_risk_regime(as_of: str) -> dict:
    """Describe credit conditions as of a date, using only observations dated on or before it.

    position_scale starts at 1.0 and loses 0.25 for each of these that is true, so it is 1.0, 0.75 or 0.5:
    - the credit spread is in the top fifth of its last five years (80% or more of those days were lower)
    - the credit spread is at least 25% higher than it was 21 trading days earlier

    The yield curve is reported but does not change the scale. When the data cannot be read the scale
    is 1.0 and reason says so.
    """
    try:
        today = date.today().isoformat()
        end = date.fromisoformat(as_of)
        window_start = (end - timedelta(days=365 * LOOKBACK_YEARS)).isoformat()
        freshest_allowed = (end - timedelta(days=MAX_STALENESS_DAYS)).isoformat()

        for series_id in CREDIT_SPREAD_SERIES:
            window = [row for row in _load_series(series_id, today) if window_start <= row[0] <= as_of]
            if len(window) >= MIN_OBSERVATIONS and window[-1][0] >= freshest_allowed:
                break
        else:
            raise ValueError(f"no credit spread history for {as_of}")

        values = [value for _, value in window]
        latest = values[-1]
        percentile = sum(value < latest for value in values) / len(values)
        is_elevated = percentile >= ELEVATED_PERCENTILE
        is_rising_fast = latest >= values[-1 - RISING_FAST_DAYS] * RISING_FAST_RATIO
        curve = [value for day, value in _load_series(YIELD_CURVE_SERIES, today) if day <= as_of]

        reasons = ["credit spread in the top fifth of its range"] * is_elevated
        reasons += ["credit spread rising fast"] * is_rising_fast
        return {
            "position_scale": 1.0 - SCALE_CUT_PER_SIGNAL * (is_elevated + is_rising_fast),
            "reason": " and ".join(reasons) or "normal credit conditions",
            "credit_spread": latest,
            "credit_spread_percentile": round(percentile, 3),
            "credit_spread_series": series_id,
            "credit_spread_date": window[-1][0],
            "history_start": window[0][0],
            "yield_curve_inverted": curve[-1] < 0 if curve else None,
        }
    except Exception as error:
        return {"position_scale": 1.0, "reason": f"risk regime data unavailable: {error}"}
