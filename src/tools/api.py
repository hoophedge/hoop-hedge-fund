import os
import pandas as pd
import numpy as np
import yfinance as yf
import requests
from datetime import datetime, timedelta
import json
import re
from typing import List, Dict, Any, Optional
from functools import lru_cache

from data.cache import get_cache
from tools.edgar import is_public
from data.models import (
    CompanyNews,
    CompanyNewsResponse,
    FinancialMetrics,
    FinancialMetricsResponse,
    Price,
    PriceResponse,
    LineItem,
    LineItemResponse,
    InsiderTrade,
    InsiderTradeResponse,
)

_cache = get_cache()

CACHE_EDGE_SLACK_DAYS = 5
OUTFLOW_LINE_ITEMS = ("capital_expenditure", "dividends_and_other_cash_distributions")
SNAPSHOT_MAX_AGE_DAYS = 7
OPTION_EXPIRIES_READ = 4
REQUEST_TIMEOUT_SECONDS = 30
PRICE_LOOKBACK_DAYS = 10
SHARE_COUNT_ROW = "Ordinary Shares Number"
POSITIVE_HEADLINE_WORDS = frozenset(
    "beat beats surge surges soar soars jump jumps rally rallies gain gains rise rises record upgrade upgraded "
    "upgrades outperform bullish growth profit profits strong boost boosts wins win approval approved raises raised".split()
)
NEGATIVE_HEADLINE_WORDS = frozenset(
    "miss misses plunge plunges slump slumps drop drops fall falls sink sinks tumble tumbles downgrade downgraded "
    "downgrades underperform bearish loss losses weak cut cuts lawsuit probe investigation recall fraud layoffs warning "
    "warns bankruptcy decline declines".split()
)


def score_headline(title: str) -> str:
    """Label a headline positive, negative or neutral."""
    # shortcut: counts words, blind to negation and sarcasm; replace with a model-scored label when one is affordable per headline.
    words = set(re.findall(r"[a-z]+", title.lower()))
    balance = len(words & POSITIVE_HEADLINE_WORDS) - len(words & NEGATIVE_HEADLINE_WORDS)
    return "positive" if balance > 0 else "negative" if balance < 0 else "neutral"


def _growth(current: float | None, previous: float | None) -> float | None:
    """Change from the previous period as a fraction, or None when it cannot be measured from a positive base."""
    if current is None or previous is None or previous <= 0:
        return None
    return current / previous - 1


def _is_current(end_date: str) -> bool:
    return (datetime.now() - datetime.strptime(end_date, "%Y-%m-%d")).days <= SNAPSHOT_MAX_AGE_DAYS


def _close_at(ticker: str, end_date: str) -> float | None:
    """The last close on or before end_date, or None."""
    start = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=PRICE_LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    # shortcut: these closes are dividend-adjusted, so a payer's past market cap reads a little low; read raw closes if that matters.
    prices = [price for price in get_prices(ticker, start, end_date) if price.time[:10] <= end_date]
    return max(prices, key=lambda price: price.time).close if prices else None


def _filed_by(ticker: str, dates: list, end_date: str) -> list:
    """Statement dates up to end_date. For a past date, statements the SEC had not yet received are left out."""
    dates = [d for d in dates if d.strftime("%Y-%m-%d") <= end_date]
    if _is_current(end_date):
        return dates
    # Unknown filing dates (not an SEC filer, SEC unreachable) keep the period-end rule.
    return [d for d in dates if is_public(ticker, d.strftime("%Y-%m-%d"), end_date) is not False]


def _market_cap_at(yf_ticker, ticker: str, end_date: str) -> float | None:
    """Market cap as of a past date: the share count last reported by then times the close, or None."""
    # Yahoo restates statement share counts for later splits, the same way it restates prices.
    counts = [
        (date, shares)
        for sheet in (yf_ticker.quarterly_balance_sheet, yf_ticker.balance_sheet)
        if sheet is not None and not sheet.empty
        for date in _filed_by(ticker, list(sheet.columns), end_date)
        if (shares := get_value_from_df(sheet, SHARE_COUNT_ROW, date))
    ]
    close = _close_at(ticker, end_date) if counts else None
    return max(counts)[1] * close if close else None


def _trailing_year(df, field_name: str, dates: list, period: str) -> float | None:
    """A row's total over the year ending at dates[0]: one yearly statement, or four quarterly ones summed."""
    needed = 4 if period == "quarterly" else 1
    values = [get_value_from_df(df, field_name, date) for date in dates[:needed]]
    return sum(values) if len(values) == needed and None not in values else None


def get_short_interest(ticker: str, end_date: str) -> dict | None:
    """Short interest as last reported by Yahoo, or None.

    Yahoo keeps no history, so a past end_date returns None instead of today's figure.
    """
    if not _is_current(end_date):
        return None
    try:
        info = yf.Ticker(ticker).info
    except Exception as e:
        print(f"Error fetching short interest for {ticker}: {str(e)}")
        return None
    if info.get("shortPercentOfFloat") is None:
        return None
    return {
        "short_percent_of_float": info["shortPercentOfFloat"],
        "days_to_cover": info.get("shortRatio"),
        "shares_short": info.get("sharesShort"),
        "shares_short_prior_month": info.get("sharesShortPriorMonth"),
        "float_shares": info.get("floatShares"),
    }


def get_options_snapshot(ticker: str, end_date: str) -> dict | None:
    """Today's option activity over the nearest expiries, or None.

    Yahoo serves the live chain only, so a past end_date returns None.
    """
    if not _is_current(end_date):
        return None
    try:
        yf_ticker = yf.Ticker(ticker)
        expiries = yf_ticker.options[:OPTION_EXPIRIES_READ]
        if not expiries:
            return None
        share_price = yf_ticker.fast_info["last_price"]
        chains = [yf_ticker.option_chain(expiry) for expiry in expiries]
    except Exception as e:
        print(f"Error fetching options for {ticker}: {str(e)}")
        return None

    call_volume = sum(float(chain.calls["volume"].fillna(0).sum()) for chain in chains)
    put_volume = sum(float(chain.puts["volume"].fillna(0).sum()) for chain in chains)
    open_interest = sum(
        float(chain.calls["openInterest"].fillna(0).sum() + chain.puts["openInterest"].fillna(0).sum())
        for chain in chains
    )

    nearest = chains[0]
    at_the_money = [
        float(side.loc[(side["strike"] - share_price).abs().idxmin(), "impliedVolatility"])
        for side in (nearest.calls, nearest.puts)
        if not side.empty
    ]
    return {
        "share_price": share_price,
        "call_volume": call_volume,
        "put_volume": put_volume,
        "open_interest": open_interest,
        "call_put_volume_ratio": call_volume / put_volume if put_volume else None,
        "implied_volatility": sum(at_the_money) / len(at_the_money) if at_the_money else None,
    }


def _insider_trades_from_yahoo(ticker: str) -> list[InsiderTrade]:
    """Open-market insider purchases and sales from Yahoo. Grants, gifts and option exercises are left out."""
    table = yf.Ticker(ticker).insider_transactions
    if table is None or table.empty:
        return []

    trades = []
    for _, row in table.iterrows():
        text = str(row.get("Text") or "")
        if not text.startswith(("Sale", "Purchase")) or pd.isna(row.get("Start Date")):
            continue
        shares = float(row.get("Shares") or 0)
        value = float(row.get("Value") or 0) if not pd.isna(row.get("Value")) else 0.0
        date = pd.Timestamp(row["Start Date"]).strftime("%Y-%m-%d")
        title = str(row.get("Position") or "")
        trades.append(
            InsiderTrade(
                ticker=ticker,
                issuer=ticker,
                name=str(row.get("Insider") or ""),
                title=title,
                is_board_director="Director" in title,
                transaction_date=date,
                transaction_shares=shares if text.startswith("Purchase") else -shares,
                transaction_price_per_share=value / shares if shares else None,
                transaction_value=value,
                shares_owned_before_transaction=None,
                shares_owned_after_transaction=None,
                security_title="Common Stock",
                filing_date=date,
            )
        )
    return trades


@lru_cache(maxsize=256)
def _earnings_history(ticker: str) -> tuple[dict, ...]:
    """Every announced quarter Yahoo lists for a ticker, newest first."""
    # shortcut: Yahoo's default page is about 12 quarters, so runs dated further back get no earnings; ask for more rows if backtests go that far.
    table = yf.Ticker(ticker).earnings_dates
    if table is None or table.empty:
        return ()

    history = []
    for announced, row in table.sort_index(ascending=False).iterrows():
        estimate, reported, surprise = row.get("EPS Estimate"), row.get("Reported EPS"), row.get("Surprise(%)")
        if pd.isna(reported):
            continue
        # Yahoo leaves the surprise blank on an exact match with the estimate.
        if pd.isna(surprise) and not pd.isna(estimate) and estimate != 0:
            surprise = (reported - estimate) / abs(estimate) * 100
        history.append(
            {
                "date": announced.strftime("%Y-%m-%d"),
                "eps_estimate": None if pd.isna(estimate) else float(estimate),
                "reported_eps": float(reported),
                "surprise_percent": None if pd.isna(surprise) else float(surprise),
            }
        )
    return tuple(history)


def get_earnings_surprises(ticker: str, end_date: str) -> list[dict]:
    """Earnings announcements with a reported EPS dated on or before end_date, newest first."""
    try:
        history = _earnings_history(ticker)
    except Exception as e:
        print(f"Error fetching earnings dates for {ticker}: {type(e).__name__}")
        return []
    return [announcement for announcement in history if announcement["date"] <= end_date]


def get_api_keys():
    """Get all available API keys with fallback options."""
    return {
        "alpha_vantage": os.environ.get("ALPHA_VANTAGE_API_KEY"),
        "stockdata": os.environ.get("STOCKDATA_API_KEY"),
        "finnhub": os.environ.get("FINNHUB_API_KEY"),
        "eodhd": os.environ.get("EODHD_API_KEY"),
        "coingecko": os.environ.get("COINGECKO_API_KEY"),
        "cryptocompare": os.environ.get("CRYPTOCOMPARE_API_KEY"),
    }


def get_prices(ticker: str, start_date: str, end_date: str, is_crypto: bool = False) -> list[Price]:
    """Fetch price data with multi-source fallback strategy."""
    cache_key = f"crypto_{ticker}" if is_crypto else ticker
    if cached_data := _cache.get_prices(cache_key):
        filtered_data = [Price(**price) for price in cached_data if start_date <= price["time"] <= end_date]
        if filtered_data and _covers(filtered_data, start_date, end_date):
            return filtered_data

    if is_crypto:
        return get_crypto_prices(ticker, start_date, end_date)

    try:
        yf_ticker = yf.Ticker(ticker)
        df = yf_ticker.history(start=start_date, end=end_date)

        if not df.empty:
            prices = []
            for index, row in df.iterrows():
                date_str = index.strftime("%Y-%m-%d")
                price = Price(
                    open=float(row["Open"]),
                    close=float(row["Close"]),
                    high=float(row["High"]),
                    low=float(row["Low"]),
                    volume=int(row["Volume"]),
                    time=date_str,
                )
                prices.append(price)

            _cache.set_prices(cache_key, [p.model_dump() for p in prices])
            return prices
    except Exception as e:
        print(f"Yahoo Finance error for {ticker}: {str(e)}")

    # A requests error carries the full URL, key included, so the keyed calls below print only its type.
    try:
        api_keys = get_api_keys()
        if api_key := api_keys.get("stockdata"):
            response = requests.get(
                "https://api.stockdata.org/v1/data/eod",
                params={"symbols": ticker, "date_from": start_date, "date_to": end_date, "api_key": api_key},
                timeout=REQUEST_TIMEOUT_SECONDS,
            )

            if response.status_code == 200:
                data = response.json()
                if "data" in data and data["data"]:
                    prices = []
                    for item in data["data"]:
                        price = Price(
                            open=float(item["open"]),
                            close=float(item["close"]),
                            high=float(item["high"]),
                            low=float(item["low"]),
                            volume=int(item["volume"]),
                            time=item["date"],
                        )
                        prices.append(price)

                    _cache.set_prices(cache_key, [p.model_dump() for p in prices])
                    return prices
    except Exception as e:
        print(f"StockData.org error for {ticker}: {type(e).__name__}")

    try:
        api_keys = get_api_keys()
        if api_key := api_keys.get("alpha_vantage"):
            response = requests.get(
                "https://www.alphavantage.co/query",
                params={
                    "function": "TIME_SERIES_DAILY_ADJUSTED",
                    "symbol": ticker,
                    "outputsize": "full",
                    "apikey": api_key,
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
            )

            if response.status_code == 200:
                data = response.json()
                if "Time Series (Daily)" in data:
                    time_series = data["Time Series (Daily)"]
                    prices = []

                    for date, values in time_series.items():
                        if start_date <= date <= end_date:
                            price = Price(
                                open=float(values["1. open"]),
                                close=float(values["4. close"]),
                                high=float(values["2. high"]),
                                low=float(values["3. low"]),
                                volume=int(values["6. volume"]),
                                time=date,
                            )
                            prices.append(price)

                    prices.sort(key=lambda x: x.time, reverse=True)

                    _cache.set_prices(cache_key, [p.model_dump() for p in prices])
                    return prices
    except Exception as e:
        print(f"Alpha Vantage error for {ticker}: {type(e).__name__}")

    return []


def _covers(prices: list[Price], start_date: str, end_date: str) -> bool:
    """True when cached prices reach both ends of the range, allowing for weekends and holidays."""
    slack = timedelta(days=CACHE_EDGE_SLACK_DAYS)
    first = datetime.strptime(min(p.time for p in prices)[:10], "%Y-%m-%d")
    last = datetime.strptime(max(p.time for p in prices)[:10], "%Y-%m-%d")
    return (
        first <= datetime.strptime(start_date, "%Y-%m-%d") + slack
        and last >= datetime.strptime(end_date, "%Y-%m-%d") - slack
    )


def get_crypto_prices(ticker: str, start_date: str, end_date: str) -> list[Price]:
    """Fetch cryptocurrency daily prices from Yahoo Finance."""
    # CoinCap v2 (the old source) was shut down; Yahoo serves crypto as "BTC-USD" style tickers.
    symbol = ticker.upper().replace("/", "-")
    if "-" not in symbol:
        symbol += "-USD"
    return get_prices(symbol, start_date, end_date)


def get_financial_metrics(
    ticker: str, end_date: str, period: str = "ttm", limit: int = 10, is_crypto: bool = False
) -> list[FinancialMetrics]:
    """Fetch financial metrics from cache or APIs."""
    if is_crypto:
        return get_crypto_metrics(ticker, end_date, period, limit)

    # Valuation is priced as of end_date, so each date (and statement period) gets its own cache entry.
    cache_key = f"{ticker}_{period}_{end_date}"
    if cached_data := _cache.get_financial_metrics(cache_key):
        filtered_data = [FinancialMetrics(**metric) for metric in cached_data if metric["report_period"] <= end_date]
        filtered_data.sort(key=lambda x: x.report_period, reverse=True)
        if filtered_data:
            return filtered_data[:limit]

    try:
        yf_ticker = yf.Ticker(ticker)

        info = yf_ticker.info
        # Read one set of statements. Mixing yearly and quarterly dates left every other period empty.
        # shortcut: "ttm" reads the yearly statements, not a rolling four quarters; build the sum when an analyst needs it.
        if period == "quarterly":
            financial_data = yf_ticker.quarterly_financials
            balance_sheet = yf_ticker.quarterly_balance_sheet
            cash_flow = yf_ticker.quarterly_cashflow
        else:
            financial_data = yf_ticker.financials
            balance_sheet = yf_ticker.balance_sheet
            cash_flow = yf_ticker.cashflow

        all_dates = set()
        for df in [financial_data, balance_sheet, cash_flow]:
            if not df.empty:
                all_dates.update(df.columns)

        sorted_dates = sorted(all_dates, reverse=True)

        financial_metrics = []
        sorted_dates = _filed_by(ticker, sorted_dates, end_date)
        is_current = _is_current(end_date)
        past_market_cap = None if is_current else _market_cap_at(yf_ticker, ticker, end_date)
        for i, date in enumerate(sorted_dates):
            if i >= limit:
                break

            report_date = date.strftime("%Y-%m-%d")

            try:
                net_income = get_value_from_df(financial_data, "Net Income", date)
                total_revenue = get_value_from_df(financial_data, "Total Revenue", date)

                total_assets = get_value_from_df(balance_sheet, "Total Assets", date)
                total_liabilities = get_value_from_df(balance_sheet, "Total Liabilities Net Minority Interest", date)
                total_equity = total_assets - total_liabilities if total_assets and total_liabilities else None

                if is_current:
                    market_cap = info.get("marketCap")
                    enterprise_value = info.get("enterpriseValue")
                    pe_ratio = info.get("trailingPE")
                    pb_ratio = info.get("priceToBook")
                    ps_ratio = info.get("priceToSalesTrailing12Months")
                    shares_outstanding = info.get("sharesOutstanding")
                else:
                    # Yahoo's snapshot is today's. A past date prices its latest period as of end_date and leaves the rest empty.
                    market_cap = past_market_cap if i == 0 else None
                    enterprise_value = None
                    earnings = _trailing_year(financial_data, "Net Income", sorted_dates[i:], period)
                    sales = _trailing_year(financial_data, "Total Revenue", sorted_dates[i:], period)
                    pe_ratio = market_cap / earnings if market_cap and earnings and earnings > 0 else None
                    book_equity = total_equity or get_value_from_df(balance_sheet, "Stockholders Equity", date)
                    pb_ratio = market_cap / book_equity if market_cap and book_equity and book_equity > 0 else None
                    ps_ratio = market_cap / sales if market_cap and sales else None
                    shares_outstanding = get_value_from_df(balance_sheet, SHARE_COUNT_ROW, date)

                operating_cash_flow = get_value_from_df(cash_flow, "Operating Cash Flow", date)
                capital_expenditure = get_value_from_df(cash_flow, "Capital Expenditure", date)
                free_cash_flow = (
                    operating_cash_flow + capital_expenditure if operating_cash_flow and capital_expenditure else None
                )

                gross_profit = get_value_from_df(financial_data, "Gross Profit", date)
                gross_margin = gross_profit / total_revenue if gross_profit is not None and total_revenue else None
                operating_income = get_value_from_df(financial_data, "Operating Income", date)
                operating_margin = (
                    operating_income / total_revenue if operating_income is not None and total_revenue else None
                )
                net_margin = net_income / total_revenue if net_income and total_revenue else None

                return_on_equity = net_income / total_equity if net_income and total_equity else None
                return_on_assets = net_income / total_assets if net_income and total_assets else None

                current_assets = get_value_from_df(balance_sheet, "Current Assets", date)
                current_liabilities = get_value_from_df(balance_sheet, "Current Liabilities", date)
                current_ratio = current_assets / current_liabilities if current_assets and current_liabilities else None

                debt_to_equity = total_liabilities / total_equity if total_liabilities and total_equity else None

                tax_provision = get_value_from_df(financial_data, "Tax Provision", date)
                pretax_income = get_value_from_df(financial_data, "Pretax Income", date)
                invested_capital = (get_value_from_df(balance_sheet, "Total Debt", date) or 0) + (
                    get_value_from_df(balance_sheet, "Stockholders Equity", date) or 0
                )
                return_on_invested_capital = (
                    operating_income * (1 - tax_provision / pretax_income) / invested_capital
                    if operating_income is not None
                    and tax_provision is not None
                    and pretax_income
                    and pretax_income > 0
                    and invested_capital > 0
                    else None
                )

                prev_date = sorted_dates[i + 1] if i + 1 < len(sorted_dates) else None
                if prev_date:
                    prev_revenue = get_value_from_df(financial_data, "Total Revenue", prev_date)
                    prev_net_income = get_value_from_df(financial_data, "Net Income", prev_date)

                    prev_assets = get_value_from_df(balance_sheet, "Total Assets", prev_date)
                    prev_liabilities = get_value_from_df(
                        balance_sheet, "Total Liabilities Net Minority Interest", prev_date
                    )
                    prev_equity = prev_assets - prev_liabilities if prev_assets and prev_liabilities else None
                    prev_ocf = get_value_from_df(cash_flow, "Operating Cash Flow", prev_date)
                    prev_capex = get_value_from_df(cash_flow, "Capital Expenditure", prev_date)
                    prev_fcf = prev_ocf + prev_capex if prev_ocf and prev_capex else None

                    revenue_growth = _growth(total_revenue, prev_revenue)
                    earnings_growth = _growth(net_income, prev_net_income)
                    book_value_growth = _growth(total_equity, prev_equity)
                    free_cash_flow_growth = _growth(free_cash_flow, prev_fcf)
                    operating_income_growth = _growth(
                        operating_income, get_value_from_df(financial_data, "Operating Income", prev_date)
                    )
                    ebitda_growth = _growth(
                        get_value_from_df(financial_data, "EBITDA", date),
                        get_value_from_df(financial_data, "EBITDA", prev_date),
                    )
                else:
                    revenue_growth = earnings_growth = book_value_growth = None
                    free_cash_flow_growth = operating_income_growth = ebitda_growth = None

                if shares_outstanding:
                    earnings_per_share = net_income / shares_outstanding if net_income else None
                    book_value_per_share = total_equity / shares_outstanding if total_equity else None
                    free_cash_flow_per_share = free_cash_flow / shares_outstanding if free_cash_flow else None
                else:
                    earnings_per_share = info.get("trailingEps") if is_current else None
                    book_value_per_share = None
                    free_cash_flow_per_share = None

                metrics = FinancialMetrics(
                    ticker=ticker,
                    report_period=report_date,
                    period=period,
                    currency=info.get("currency", "USD"),
                    market_cap=market_cap,
                    enterprise_value=enterprise_value,
                    price_to_earnings_ratio=pe_ratio,
                    price_to_book_ratio=pb_ratio,
                    price_to_sales_ratio=ps_ratio,
                    enterprise_value_to_ebitda_ratio=info.get("enterpriseToEbitda") if is_current else None,
                    enterprise_value_to_revenue_ratio=(
                        enterprise_value / total_revenue if enterprise_value and total_revenue else None
                    ),
                    free_cash_flow_yield=free_cash_flow / market_cap if free_cash_flow and market_cap else None,
                    peg_ratio=info.get("trailingPegRatio") if is_current else None,
                    gross_margin=gross_margin,
                    operating_margin=operating_margin,
                    net_margin=net_margin,
                    return_on_equity=return_on_equity,
                    return_on_assets=return_on_assets,
                    return_on_invested_capital=return_on_invested_capital,
                    asset_turnover=total_revenue / total_assets if total_revenue and total_assets else None,
                    inventory_turnover=None,
                    receivables_turnover=None,
                    days_sales_outstanding=None,
                    operating_cycle=None,
                    working_capital_turnover=None,
                    current_ratio=current_ratio,
                    quick_ratio=None,
                    cash_ratio=None,
                    operating_cash_flow_ratio=(
                        operating_cash_flow / current_liabilities
                        if operating_cash_flow and current_liabilities
                        else None
                    ),
                    debt_to_equity=debt_to_equity,
                    debt_to_assets=total_liabilities / total_assets if total_liabilities and total_assets else None,
                    interest_coverage=None,
                    revenue_growth=revenue_growth,
                    earnings_growth=earnings_growth,
                    book_value_growth=book_value_growth,
                    # Per-share figures use today's share count for every period, so this equals earnings growth.
                    earnings_per_share_growth=earnings_growth,
                    free_cash_flow_growth=free_cash_flow_growth,
                    operating_income_growth=operating_income_growth,
                    ebitda_growth=ebitda_growth,
                    payout_ratio=info.get("payoutRatio") if is_current else None,
                    earnings_per_share=earnings_per_share,
                    book_value_per_share=book_value_per_share,
                    free_cash_flow_per_share=free_cash_flow_per_share,
                )

                financial_metrics.append(metrics)

            except Exception as e:
                print(f"Error processing metrics for {ticker} on {report_date}: {str(e)}")
                continue

        if financial_metrics:
            _cache.set_financial_metrics(cache_key, [m.model_dump() for m in financial_metrics])

        return financial_metrics

    except Exception as e:
        print(f"Error fetching financial metrics for {ticker}: {str(e)}")
        return []


def get_crypto_metrics(ticker: str, end_date: str, period: str = "ttm", limit: int = 10) -> list[FinancialMetrics]:
    """Fetch cryptocurrency metrics from CoinGecko or other sources."""
    cache_key = f"crypto_{ticker}"
    if cached_data := _cache.get_financial_metrics(cache_key):
        filtered_data = [FinancialMetrics(**metric) for metric in cached_data if metric["report_period"] <= end_date]
        filtered_data.sort(key=lambda x: x.report_period, reverse=True)
        if filtered_data:
            return filtered_data[:limit]

    empty_metrics = FinancialMetrics(
        **dict.fromkeys(FinancialMetrics.model_fields)
        | {"ticker": ticker, "report_period": datetime.now().strftime("%Y-%m-%d"), "period": "ttm", "currency": "USD"}
    )
    # CoinGecko serves today's snapshot only, so a past end_date gets no figures instead of today's.
    if not _is_current(end_date):
        return [empty_metrics]

    coin_id = ticker.lower().replace("-usd", "").replace("/usd", "")

    try:
        url = f"https://api.coingecko.com/api/v3/coins/{coin_id}"
        params = {
            "localization": "false",
            "tickers": "false",
            "market_data": "true",
            "community_data": "true",
            "developer_data": "true",
        }

        api_keys = get_api_keys()
        if api_key := api_keys.get("coingecko"):
            params["x_cg_pro_api_key"] = api_key

        response = requests.get(url, params=params, timeout=REQUEST_TIMEOUT_SECONDS)

        if response.status_code == 200:
            data = response.json()
            market_data = data.get("market_data", {})

            report_date = datetime.now().strftime("%Y-%m-%d")

            metrics = FinancialMetrics(
                ticker=ticker,
                report_period=report_date,
                period="ttm",
                currency="USD",
                market_cap=market_data.get("market_cap", {}).get("usd"),
                enterprise_value=market_data.get("market_cap", {}).get("usd"),
                price_to_earnings_ratio=None,
                price_to_book_ratio=None,
                price_to_sales_ratio=None,
                enterprise_value_to_ebitda_ratio=None,
                enterprise_value_to_revenue_ratio=None,
                free_cash_flow_yield=None,
                peg_ratio=None,
                gross_margin=None,
                operating_margin=None,
                net_margin=None,
                return_on_equity=None,
                return_on_assets=None,
                return_on_invested_capital=None,
                asset_turnover=None,
                inventory_turnover=None,
                receivables_turnover=None,
                days_sales_outstanding=None,
                operating_cycle=None,
                working_capital_turnover=None,
                current_ratio=None,
                quick_ratio=None,
                cash_ratio=None,
                operating_cash_flow_ratio=None,
                debt_to_equity=None,
                debt_to_assets=None,
                interest_coverage=None,
                revenue_growth=None,
                earnings_growth=None,
                book_value_growth=None,
                earnings_per_share_growth=None,
                free_cash_flow_growth=None,
                operating_income_growth=None,
                ebitda_growth=None,
                payout_ratio=None,
                earnings_per_share=None,
                book_value_per_share=None,
                free_cash_flow_per_share=None,
            )

            _cache.set_financial_metrics(cache_key, [metrics.model_dump()])

            return [metrics]
    except Exception as e:
        print(f"CoinGecko metrics error for {ticker}: {type(e).__name__}")

    return [empty_metrics]


def search_line_items(
    ticker: str, line_items: list[str], end_date: str, period: str = "ttm", limit: int = 10, is_crypto: bool = False
) -> list[LineItem]:
    """Search financial line items for a ticker."""
    if is_crypto:
        return search_crypto_line_items(ticker, line_items, end_date, period, limit)

    try:
        yf_ticker = yf.Ticker(ticker)

        if period == "quarterly":
            income_stmt = yf_ticker.quarterly_income_stmt
            balance_sheet = yf_ticker.quarterly_balance_sheet
            cash_flow = yf_ticker.quarterly_cashflow
        else:
            income_stmt = yf_ticker.income_stmt
            balance_sheet = yf_ticker.balance_sheet
            cash_flow = yf_ticker.cashflow

        info = yf_ticker.info

        all_dates = set()
        for df in [income_stmt, balance_sheet, cash_flow]:
            if hasattr(df, "columns"):
                all_dates.update(df.columns)

        sorted_dates = sorted(all_dates, reverse=True)

        result_items = []
        sorted_dates = _filed_by(ticker, sorted_dates, end_date)
        for i, date in enumerate(sorted_dates):
            if i >= limit:
                break

            report_date = date.strftime("%Y-%m-%d")

            line_item_data = {
                "ticker": ticker,
                "report_period": report_date,
                "period": period,
                "currency": info.get("currency", "USD"),
            }

            line_item_mapping = {
                "revenue": ("Total Revenue", income_stmt),
                "net_income": ("Net Income", income_stmt),
                "operating_income": ("Operating Income", income_stmt),
                "gross_margin": (None, None),
                "operating_margin": (None, None),
                "return_on_invested_capital": (None, None),
                "free_cash_flow": (None, None),
                "cash_and_equivalents": ("Cash And Cash Equivalents", balance_sheet),
                "total_debt": ("Total Debt", balance_sheet),
                "total_assets": ("Total Assets", balance_sheet),
                "total_liabilities": ("Total Liabilities Net Minority Interest", balance_sheet),
                "shareholders_equity": ("Stockholders Equity", balance_sheet),
                "working_capital": (None, None),
                "capital_expenditure": ("Capital Expenditure", cash_flow),
                "depreciation_and_amortization": ("Depreciation And Amortization", cash_flow),
                "research_and_development": ("Research And Development", income_stmt),
                "goodwill_and_intangible_assets": (None, None),
                "outstanding_shares": (None, None),
                "dividends_and_other_cash_distributions": ("Dividends Paid", cash_flow),
            }

            for item in line_items:
                if item in line_item_mapping:
                    field_name, source_df = line_item_mapping[item]

                    if field_name and source_df is not None:
                        value = get_value_from_df(source_df, field_name, date)
                        # Yahoo reports cash paid out as a negative number. Analysts get the amount spent, as a positive number.
                        if item in OUTFLOW_LINE_ITEMS and value is not None:
                            value = abs(value)
                        line_item_data[item] = value

                    elif item == "gross_margin":
                        gross_profit = get_value_from_df(income_stmt, "Gross Profit", date)
                        revenue = get_value_from_df(income_stmt, "Total Revenue", date)
                        if gross_profit and revenue:
                            line_item_data[item] = gross_profit / revenue

                    elif item == "operating_margin":
                        op_income = get_value_from_df(income_stmt, "Operating Income", date)
                        revenue = get_value_from_df(income_stmt, "Total Revenue", date)
                        if op_income and revenue:
                            line_item_data[item] = op_income / revenue

                    elif item == "free_cash_flow":
                        ocf = get_value_from_df(cash_flow, "Operating Cash Flow", date)
                        capex = get_value_from_df(cash_flow, "Capital Expenditure", date)
                        if ocf and capex:
                            line_item_data[item] = ocf + capex

                    elif item == "working_capital":
                        current_assets = get_value_from_df(balance_sheet, "Current Assets", date)
                        current_liabilities = get_value_from_df(balance_sheet, "Current Liabilities", date)
                        if current_assets and current_liabilities:
                            line_item_data[item] = current_assets - current_liabilities

                    elif item == "goodwill_and_intangible_assets":
                        goodwill = get_value_from_df(balance_sheet, "Goodwill", date)
                        intangibles = get_value_from_df(balance_sheet, "Intangible Assets", date)
                        if goodwill or intangibles:
                            line_item_data[item] = (goodwill or 0) + (intangibles or 0)

                    elif item == "outstanding_shares":
                        # The count reported for that period, so buybacks show and a backtest sees no future count.
                        line_item_data[item] = get_value_from_df(balance_sheet, SHARE_COUNT_ROW, date) or (
                            info.get("sharesOutstanding") if _is_current(end_date) else None
                        )

                    elif item == "return_on_invested_capital":
                        net_income = get_value_from_df(income_stmt, "Net Income", date)
                        total_equity = get_value_from_df(balance_sheet, "Stockholders Equity", date)
                        total_debt = get_value_from_df(balance_sheet, "Total Debt", date)
                        if net_income and (total_equity or total_debt):
                            invested_capital = (total_equity or 0) + (total_debt or 0)
                            if invested_capital > 0:
                                line_item_data[item] = net_income / invested_capital

                    elif item == "debt_to_equity":
                        total_debt = get_value_from_df(balance_sheet, "Total Debt", date)
                        total_equity = get_value_from_df(balance_sheet, "Stockholders Equity", date)
                        if total_debt and total_equity and total_equity > 0:
                            line_item_data[item] = total_debt / total_equity

            result_items.append(LineItem(**line_item_data))

        return result_items

    except Exception as e:
        print(f"Error fetching line items for {ticker}: {str(e)}")
        return []


def search_crypto_line_items(
    ticker: str, line_items: list[str], end_date: str, period: str = "ttm", limit: int = 10
) -> list[LineItem]:
    """Create appropriate line items for cryptocurrencies."""
    coin_id = ticker.lower().replace("-usd", "").replace("/usd", "")

    try:
        url = f"https://api.coingecko.com/api/v3/coins/{coin_id}"
        params = {
            "localization": "false",
            "tickers": "false",
            "market_data": "true",
            "community_data": "true",
            "developer_data": "true",
        }

        api_keys = get_api_keys()
        if api_key := api_keys.get("coingecko"):
            params["x_cg_pro_api_key"] = api_key

        response = requests.get(url, params=params, timeout=REQUEST_TIMEOUT_SECONDS)

        if response.status_code == 200:
            data = response.json()
            market_data = data.get("market_data", {})

            result = LineItem(
                ticker=ticker, report_period=datetime.now().strftime("%Y-%m-%d"), period=period, currency="USD"
            )

            for item in line_items:
                if item == "revenue":
                    result.revenue = market_data.get("total_volume", {}).get("usd")

                elif item == "net_income":
                    price_change_24h = market_data.get("price_change_24h", 0)
                    circulating_supply = market_data.get("circulating_supply", 0)
                    if price_change_24h and circulating_supply:
                        result.net_income = price_change_24h * circulating_supply

                elif item == "outstanding_shares":
                    result.outstanding_shares = market_data.get("circulating_supply")

                elif item == "total_assets":
                    result.total_assets = market_data.get("market_cap", {}).get("usd")

                elif item == "free_cash_flow":
                    result.free_cash_flow = None

                elif item == "capital_expenditure":
                    result.capital_expenditure = None

                elif item == "working_capital":
                    result.working_capital = None

                elif item == "research_and_development":
                    result.research_and_development = None

                elif item == "total_liabilities":
                    result.total_liabilities = None

                elif item == "current_assets":
                    result.current_assets = None

                elif item == "current_liabilities":
                    result.current_liabilities = None

                elif item == "depreciation_and_amortization":
                    result.depreciation_and_amortization = None

                elif item == "dividends_and_other_cash_distributions":
                    result.dividends_and_other_cash_distributions = None

                elif item == "book_value_per_share":
                    result.book_value_per_share = None

                elif item == "goodwill_and_intangible_assets":
                    result.goodwill_and_intangible_assets = None

            return [result]
    except Exception as e:
        print(f"Error getting crypto line items for {ticker}: {type(e).__name__}")

    result = LineItem(ticker=ticker, report_period=datetime.now().strftime("%Y-%m-%d"), period=period, currency="USD")

    return [result]


def get_insider_trades(
    ticker: str,
    end_date: str,
    start_date: str | None = None,
    limit: int = 1000,
) -> list[InsiderTrade]:
    """Fetch insider trades from SEC API or Alpha Vantage."""
    if cached_data := _cache.get_insider_trades(ticker):
        filtered_data = [
            InsiderTrade(**trade)
            for trade in cached_data
            if (start_date is None or (trade.get("transaction_date") or trade["filing_date"]) >= start_date)
            and (trade.get("transaction_date") or trade["filing_date"]) <= end_date
        ]
        filtered_data.sort(key=lambda x: x.transaction_date or x.filing_date, reverse=True)
        if filtered_data:
            return filtered_data

    try:
        alpha_vantage_key = os.environ.get("ALPHA_VANTAGE_API_KEY")

        if not alpha_vantage_key:
            all_trades = _insider_trades_from_yahoo(ticker)
            # Cache the whole table, not this call's window: the cache is read back for any other window.
            if all_trades:
                _cache.set_insider_trades(ticker, [trade.model_dump() for trade in all_trades])
            insider_trades = [
                trade
                for trade in all_trades
                if (start_date is None or trade.transaction_date >= start_date) and trade.transaction_date <= end_date
            ]
            insider_trades.sort(key=lambda x: x.transaction_date, reverse=True)
            return insider_trades[:limit]

        response = requests.get(
            "https://www.alphavantage.co/query",
            params={"function": "INSIDER_TRANSACTIONS", "symbol": ticker, "apikey": alpha_vantage_key},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        if response.status_code != 200:
            print(f"Error fetching insider data from Alpha Vantage: {response.status_code}")
            return []

        data = response.json()

        insider_trades = []
        if "transactions" in data:
            for trade in data["transactions"]:
                filing_date = trade.get("filingDate", "")
                transaction_date = trade.get("transactionDate", "")

                if start_date and transaction_date < start_date:
                    continue
                if end_date and transaction_date > end_date:
                    continue

                try:
                    shares_str = trade.get("numberOfShares", "0").replace(",", "")
                    shares = float(shares_str) if shares_str else 0

                    price_str = trade.get("transactionPrice", "0").replace("$", "").replace(",", "")
                    price = float(price_str) if price_str else 0

                    transaction_value = shares * price
                except (ValueError, TypeError):
                    shares = 0
                    price = 0
                    transaction_value = 0

                transaction_type = "Buy" if "P - Purchase" in trade.get("transactionType", "") else "Sale"

                insider_trade = InsiderTrade(
                    ticker=ticker,
                    issuer=data.get("symbol", ticker),
                    name=trade.get("reportingName", ""),
                    title=trade.get("reportingPerson", {}).get("title", ""),
                    is_board_director="Director" in trade.get("reportingPerson", {}).get("title", ""),
                    transaction_date=transaction_date,
                    transaction_shares=shares * (1 if transaction_type == "Buy" else -1),
                    transaction_price_per_share=price,
                    transaction_value=transaction_value,
                    shares_owned_before_transaction=None,
                    shares_owned_after_transaction=None,
                    security_title=trade.get("securityTitle", ""),
                    filing_date=filing_date,
                )

                insider_trades.append(insider_trade)

        insider_trades.sort(key=lambda x: x.transaction_date or "", reverse=True)

        insider_trades = insider_trades[:limit]

        if insider_trades:
            _cache.set_insider_trades(ticker, [trade.model_dump() for trade in insider_trades])

        return insider_trades

    except Exception as e:
        print(f"Error fetching insider trades for {ticker}: {type(e).__name__}")

        return []


def get_company_news(
    ticker: str, end_date: str, start_date: str | None = None, limit: int = 100, is_crypto: bool = False
) -> list[CompanyNews]:
    """Fetch news articles for a ticker."""
    if is_crypto:
        return get_crypto_news(ticker, end_date, start_date, limit)

    if cached_data := _cache.get_company_news(ticker):
        filtered_data = [
            CompanyNews(**news)
            for news in cached_data
            if (start_date is None or news["date"] >= start_date) and news["date"] <= end_date
        ]
        filtered_data.sort(key=lambda x: x.date, reverse=True)
        if filtered_data:
            return filtered_data

    try:
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
        start_dt = datetime.strptime(start_date, "%Y-%m-%d") if start_date else end_dt - timedelta(days=90)

        yf_ticker = yf.Ticker(ticker)
        news_data = yf_ticker.news

        news_items = []
        for news in news_data:
            news = news.get("content") or {}
            if not news.get("pubDate"):
                continue
            news_date = datetime.strptime(news["pubDate"][:10], "%Y-%m-%d")
            date_str = news_date.strftime("%Y-%m-%d")

            if news_date < start_dt or news_date > end_dt:
                continue

            publisher = (news.get("provider") or {}).get("displayName", "")
            author = publisher

            sentiment = score_headline(news.get("title", ""))

            news_item = CompanyNews(
                ticker=ticker,
                title=news.get("title", ""),
                author=author,
                source=publisher,
                date=date_str,
                url=(news.get("canonicalUrl") or {}).get("url", ""),
                sentiment=sentiment,
            )

            news_items.append(news_item)

            if len(news_items) >= limit:
                break

        news_items.sort(key=lambda x: x.date, reverse=True)

        if news_items:
            _cache.set_company_news(ticker, [news.model_dump() for news in news_items])

        return news_items

    except Exception as e:
        print(f"Error fetching company news for {ticker}: {str(e)}")
        return []


def get_crypto_news(ticker: str, end_date: str, start_date: str | None = None, limit: int = 100) -> list[CompanyNews]:
    """Fetch news articles for a cryptocurrency."""
    coin_id = ticker.lower().replace("-usd", "").replace("/usd", "")

    if not start_date:
        end_date_dt = datetime.strptime(end_date, "%Y-%m-%d")
        start_date = (end_date_dt - timedelta(days=30)).strftime("%Y-%m-%d")

    try:
        url = "https://min-api.cryptocompare.com/data/v2/news/"
        params = {"categories": coin_id, "lang": "EN"}

        api_keys = get_api_keys()
        if api_key := api_keys.get("cryptocompare"):
            params["api_key"] = api_key

        response = requests.get(url, params=params, timeout=REQUEST_TIMEOUT_SECONDS)

        if response.status_code == 200:
            data = response.json()
            if "Data" in data:
                news_list = []

                for article in data["Data"]:
                    published_date = datetime.fromtimestamp(article["published_on"]).strftime("%Y-%m-%d")

                    if start_date <= published_date <= end_date:
                        title_lower = article["title"].lower()
                        if any(word in title_lower for word in ["surge", "soar", "jump", "rally", "bullish", "high"]):
                            sentiment = "positive"
                        elif any(word in title_lower for word in ["drop", "fall", "crash", "bearish", "low", "down"]):
                            sentiment = "negative"
                        else:
                            sentiment = "neutral"

                        news = CompanyNews(
                            ticker=ticker,
                            title=article["title"],
                            author=article.get("author", "Unknown"),
                            source=article.get("source", "CryptoCompare"),
                            date=published_date,
                            url=article["url"],
                            sentiment=sentiment,
                        )

                        news_list.append(news)

                        if len(news_list) >= limit:
                            break

                return news_list
    except Exception as e:
        print(f"CryptoCompare news error for {ticker}: {type(e).__name__}")

    return []


def get_market_cap(
    ticker: str,
    end_date: str,
) -> float | None:
    """Market cap as of end_date: Yahoo's snapshot when end_date is current, else share count times the close then."""
    try:
        yf_ticker = yf.Ticker(ticker)
        if not _is_current(end_date):
            return _market_cap_at(yf_ticker, ticker, end_date)

        info = yf_ticker.info

        market_cap = info.get("marketCap")

        if market_cap:
            return float(market_cap)

        prev_close = info.get("previousClose")
        shares_outstanding = info.get("sharesOutstanding")

        if prev_close and shares_outstanding:
            return float(prev_close * shares_outstanding)

        return None

    except Exception as e:
        print(f"Error fetching market cap for {ticker}: {str(e)}")

        financial_metrics = get_financial_metrics(ticker, end_date)
        if financial_metrics and financial_metrics[0].market_cap:
            return financial_metrics[0].market_cap

        return None


def prices_to_df(prices: list[Price]) -> pd.DataFrame:
    """Convert prices to a DataFrame."""
    df = pd.DataFrame([p.model_dump() for p in prices])
    df["Date"] = pd.to_datetime(df["time"])
    df.set_index("Date", inplace=True)
    numeric_cols = ["open", "close", "high", "low", "volume"]
    for col in numeric_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df.sort_index(inplace=True)
    return df


def get_price_data(ticker: str, start_date: str, end_date: str) -> pd.DataFrame:
    """Get price data as a DataFrame."""
    prices = get_prices(ticker, start_date, end_date)
    return prices_to_df(prices)


ROW_ALIASES = {
    "Total Revenue": ("Operating Revenue",),
    "EBITDA": ("Normalized EBITDA",),
    "Dividends Paid": ("Cash Dividends Paid", "Common Stock Dividend Paid"),
}


def get_value_from_df(df, field_name, date):
    """Safely extract a value from a dataframe if it exists."""
    if df is None or df.empty:
        return None
    if field_name not in df.index:
        # Yahoo does not label every company's rows the same way.
        field_name = next((name for name in ROW_ALIASES.get(field_name, ()) if name in df.index), None)
        if field_name is None:
            return None

    try:
        value = df.loc[field_name, date]
        return float(value) if not pd.isna(value) else None
    except (KeyError, ValueError, TypeError):
        return None
