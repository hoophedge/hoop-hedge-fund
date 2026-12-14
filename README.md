<div align="center">

<img src="webui/public/icon.svg" width="96" height="96" alt="hoop-hedge-fund icon">

# hoop-hedge-fund

**A panel of AI analysts argues about a stock, then a portfolio manager decides.**

Runs from the command line or a local web page. For research and learning, not for real trades.

[![checks](https://github.com/hoophedge/hoop-hedge-fund/actions/workflows/ci.yml/badge.svg)](https://github.com/hoophedge/hoop-hedge-fund/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12_to_3.15-1a7f37)
![Web UI](https://img.shields.io/badge/web_UI-Next.js_16-1a7f37)
![Prices](https://img.shields.io/badge/prices-Yahoo_Finance-1a7f37)
[![License: MIT](https://img.shields.io/badge/license-MIT-1a7f37)](LICENSE)

[Install](#install) · [Use](#use) · [API keys](#api-keys) · [Models](#models) · [Credits](#credits) · [MIT license](LICENSE)

</div>

---

hoop-hedge-fund sends one or more tickers to a set of analysts. Each analyst
reads the same market data and returns a signal with a confidence. A risk
manager sets position limits, and a portfolio manager turns the signals into a
buy, sell, short, cover or hold decision.

Seven of the analysts are language-model personas. Four are plain calculations
that need no model.

> [!WARNING]
> This project does not place trades and is not investment advice. The output
> is a model's opinion about public data.

## Contents

- [Analysts](#analysts)
- [Install](#install)
- [Use](#use)
- [API keys](#api-keys)
- [Models](#models)
- [Known limits](#known-limits)
- [Credits](#credits)

## Analysts

| Analyst | What it looks for | Uses a model |
| --- | --- | --- |
| **Warren Buffett** | Good businesses at a fair price. | Yes |
| **Charlie Munger** | Moats, management quality and predictable earnings. | Yes |
| **Ben Graham** | Stocks priced below their net assets, with a margin of safety. | Yes |
| **Bill Ackman** | High-quality businesses where an activist could add value. | Yes |
| **Cathie Wood** | Fast-growing companies with heavy research spending. | Yes |
| **Nancy Pelosi** | Stock trades that House members disclosed, plus trades by company insiders. | Yes |
| **WallStreetBets** | Reddit posts, reported short interest and option activity. | Yes |
| **Technical analyst** | Trend, momentum, mean reversion and volatility in the price history. | No |
| **Fundamentals analyst** | Profitability, growth and financial health ratios. | No |
| **Valuation analyst** | Intrinsic value from discounted cash flow and owner earnings. | No |
| **Sentiment analyst** | Insider purchases, heavy insider selling and news headlines. | No |
| **Event signals** | Several insiders buying within 90 days, and the drift after an earnings surprise. | No |

The **round table** option makes the analysts debate each other's signals
before the portfolio manager decides.

## Install

You need Python 3.12 or later (tested through 3.15), [Poetry](https://python-poetry.org/docs/#installation),
and an API key for one model provider. The web page also needs Node.js 18 or
later.

```bash
git clone https://github.com/hoophedge/hoop-hedge-fund.git
cd hoop-hedge-fund
poetry install --no-root
cp .env.example .env
```

Open `.env` and add a key for at least one model provider. See
[API keys](#api-keys).

## Use

### Command line

```bash
# Analyze three stocks over the last three months
poetry run python src/main.py --tickers AAPL,MSFT,NVDA

# Print each analyst's reasoning
poetry run python src/main.py --tickers AAPL --show-reasoning

# Add a round table debate
poetry run python src/main.py --tickers TSLA --round-table

# Analyze crypto
poetry run python src/main.py --tickers BTC,ETH --crypto

# Backtest over a date range
poetry run python src/backtester.py --tickers AAPL --start-date 2026-01-01 --end-date 2026-06-30
```

### Scorecard

Every run saves each analyst's signal and the portfolio manager's decision to
`forecasts.csv` in `~/.hoop-hedge-fund`. The scorecard grades those calls
against the S&P 500 once enough time has passed:

```bash
# Calls from live runs, graded 63 trading days later
poetry run python src/scorecard.py

# A shorter horizon, including runs on past dates
poetry run python src/scorecard.py --horizon 21 --all
```

Runs on past dates are left out by default, because the model may remember
what happened. Each live run also saves that day's analyst estimates and
option figures to `snapshots.csv`, since Yahoo keeps no history of them.
After a run, a "Data check" block lists any input that came back empty.

The program asks which analysts and which model to use. `--start-date` and
`--end-date` take `YYYY-MM-DD`. `--initial-cash` sets the starting cash for
`main.py`, and `--initial-capital` does the same for the backtester.

### Web page

Start the API server and the page in two terminals.

```bash
# Terminal 1
poetry run python webui.py --api

# Terminal 2
cd webui
npm install
npm run dev
```

Open http://localhost:3000. On Windows, `start-servers.bat` starts both.

The API has no sign-in and its endpoints spend model credits, so it listens on
127.0.0.1 only; do not expose it beyond your own machine.

## API keys

Set these in `.env`. Only one model provider key is required.

| Variable | Needed for | Required |
| --- | --- | --- |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY` or `GEMINI_API_KEY` | The model personas and the portfolio manager. | One of them |
| `ALPHA_VANTAGE_API_KEY` | News and insider trades for the sentiment analyst. | No |
| `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USER_AGENT` | The WallStreetBets analyst. | No |
| `STOCKDATA_API_KEY`, `FINNHUB_API_KEY`, `EODHD_API_KEY` | Backup price and news sources. | No |
| `COINGECKO_API_KEY`, `CRYPTOCOMPARE_API_KEY` | Crypto metrics and news. | No |
| `SEC_USER_AGENT` | The name sent to the SEC when looking up filing dates. Defaults to `hoop-hedge-fund`. | No |
| `HOOP_HEDGE_FUND_HOME` | Where the forecast log and snapshots are kept. Defaults to `~/.hoop-hedge-fund`. | No |

Prices and financial statements come from Yahoo Finance and need no key.
Without the Alpha Vantage key, news and insider trades come from Yahoo Finance.
Congressional trades come from the House Clerk's public archive and need no key.
The first run downloads a year of reports, which takes about a minute. Senate
trades are not included. Short interest and option activity exist for the
current date only, so backtests run without them.

For a past date, a financial statement is used only if the SEC had received
it by then (filing dates come from the SEC's public data, no key). The risk
manager lowers the position limit when credit spreads from FRED are high or
rising fast (no key).

## Models

| Provider | Models |
| --- | --- |
| Anthropic | `claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5` |
| OpenAI | `gpt-6-sol`, `gpt-6-astra` |
| Groq | `openai/gpt-oss-120b` |
| Gemini | `gemini-3.8-flash` |

The list is in `src/llm/models.py`. Providers retire model names, so update
that file when a name stops working.

## Known limits

- The backtester calls the model once per analyst per trading day, so a long
  date range costs real money.
- A model call that fails three times is replaced by a neutral default signal.
  The run finishes, but that analyst's opinion is missing.
- The crypto path reuses analysts written for company financials. Treat its
  output with more doubt than the stock path.

## Credits

hoop-hedge-fund is a fork of [ritadel](https://github.com/KRSHH/ritadel) by
KRSHH, which is a fork of [ai-hedge-fund](https://github.com/virattt/ai-hedge-fund)
by Virat Singh. Both are MIT licensed, and so is this fork.
