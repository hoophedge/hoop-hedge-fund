"""Plain-language findings about inputs that came back empty, None or constant, so a silent data gap is seen."""

from datetime import datetime, timedelta

from tools import congress
from tools.api import (
    _is_current,
    get_company_news,
    get_financial_metrics,
    get_insider_trades,
    get_options_snapshot,
    get_prices,
    get_short_interest,
)

# Both mirror agents/technicals.py: it reads 400 days, and six-month momentum needs 126 daily returns.
PRICE_HISTORY_DAYS = 400
MIN_PRICE_ROWS = 127
KEY_METRICS = ("price_to_earnings_ratio", "return_on_equity", "net_margin", "revenue_growth", "debt_to_equity")


def check_inputs(ticker: str, end_date: str, start_date: str) -> list[str]:
    """Return one finding per missing or constant input for a stock; an empty list means all were present."""
    findings = []
    end = datetime.strptime(end_date, "%Y-%m-%d")

    history_start = (end - timedelta(days=PRICE_HISTORY_DAYS)).strftime("%Y-%m-%d")
    prices = get_prices(ticker, min(start_date, history_start) if start_date else history_start, end_date)
    if not prices:
        findings.append("No price history.")
    elif len(prices) < MIN_PRICE_ROWS:
        findings.append(f"Only {len(prices)} days of prices; some technical indicators need {MIN_PRICE_ROWS}.")

    metrics = get_financial_metrics(ticker, end_date, period="ttm", limit=10)
    if not metrics:
        findings.append("No financial metrics.")
    elif all(getattr(metrics[0], field) is None for field in KEY_METRICS):
        findings.append(f"Financial metrics are blank for all of: {', '.join(KEY_METRICS)}.")

    news = get_company_news(ticker, end_date, limit=100)
    labels = {article.sentiment for article in news}
    if not news:
        findings.append("No news.")
    elif len(news) > 1 and len(labels) == 1:
        findings.append(f"All {len(news)} headlines are labelled {labels.pop()}, so news sentiment says nothing.")

    if not get_insider_trades(ticker, end_date, limit=1000):
        findings.append("No insider trades.")

    # Yahoo keeps no history of these two, so a past date has none by design and is not a finding.
    if _is_current(end_date):
        if get_short_interest(ticker, end_date) is None:
            findings.append("No short interest.")
        if get_options_snapshot(ticker, end_date) is None:
            findings.append("No options snapshot.")

    # Reading House trades can download a year of reports, which takes minutes, so this only looks when
    # this run already fetched both years the lookback covers and the read is served from disk.
    house_files = [congress.CACHE_DIR / f"{year}.json" for year in (end.year - 1, end.year)]
    oldest_allowed = (datetime.now() - congress.INDEX_MAX_AGE).timestamp()
    if all(file.exists() and file.stat().st_mtime > oldest_allowed for file in house_files):
        if not congress.get_congressional_trades(ticker, end_date):
            findings.append("No House trades disclosed in the past year.")

    return findings
