from langchain_core.messages import HumanMessage
from graph.state import AgentState, show_agent_reasoning
from utils.progress import progress
import pandas as pd
import numpy as np
import json
from datetime import datetime, timedelta

from tools.api import get_insider_trades, get_company_news

INSIDER_WINDOW_DAYS = 90
HEAVY_SELLING_MIN_SELLERS = 3


def sentiment_agent(state: AgentState):
    """Analyzes market sentiment and generates trading signals for multiple tickers."""
    data = state.get("data", {})
    end_date = data.get("end_date")
    tickers = data.get("tickers")

    sentiment_analysis = {}

    for ticker in tickers:
        progress.update_status("sentiment_agent", ticker, "Fetching insider trades")

        window_start = datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=INSIDER_WINDOW_DAYS)
        insider_trades = get_insider_trades(
            ticker=ticker,
            end_date=end_date,
            start_date=window_start.strftime("%Y-%m-%d"),
            limit=1000,
        )

        progress.update_status("sentiment_agent", ticker, "Analyzing trading patterns")

        # Insiders sell for taxes, diversification and on pre-arranged plans, so a sale is no vote
        # unless several of them sell and nobody buys. A purchase is always a vote.
        purchases = [t for t in insider_trades if (t.transaction_shares or 0) > 0]
        sales = [t for t in insider_trades if (t.transaction_shares or 0) < 0]
        sellers = {t.name for t in sales}
        is_heavy_selling = len(sellers) >= HEAVY_SELLING_MIN_SELLERS and not purchases
        insider_signals = ["bullish"] * len(purchases) + ["bearish"] * (len(sellers) if is_heavy_selling else 0)

        progress.update_status("sentiment_agent", ticker, "Fetching company news")

        company_news = get_company_news(ticker, end_date, limit=100)

        sentiment = pd.Series([n.sentiment for n in company_news]).dropna()
        news_signals = np.where(
            sentiment == "negative", "bearish", np.where(sentiment == "positive", "bullish", "neutral")
        ).tolist()

        progress.update_status("sentiment_agent", ticker, "Combining signals")
        insider_weight = 0.3
        news_weight = 0.7

        bullish_signals = (
            insider_signals.count("bullish") * insider_weight + news_signals.count("bullish") * news_weight
        )
        bearish_signals = (
            insider_signals.count("bearish") * insider_weight + news_signals.count("bearish") * news_weight
        )

        if bullish_signals > bearish_signals:
            overall_signal = "bullish"
        elif bearish_signals > bullish_signals:
            overall_signal = "bearish"
        else:
            overall_signal = "neutral"

        total_weighted_signals = len(insider_signals) * insider_weight + len(news_signals) * news_weight
        confidence = 0
        if total_weighted_signals > 0:
            confidence = round(max(bullish_signals, bearish_signals) / total_weighted_signals, 2) * 100
        reasoning = (
            f"Weighted Bullish signals: {bullish_signals:.1f}, Weighted Bearish signals: {bearish_signals:.1f}. "
            f"Insiders, last {INSIDER_WINDOW_DAYS} days: {len(purchases)} purchases, {len(sales)} sales by "
            f"{len(sellers)} distinct sellers, "
            f"{'counted as heavy selling' if is_heavy_selling else 'sales counted as no vote'}"
        )

        sentiment_analysis[ticker] = {
            "signal": overall_signal,
            "confidence": confidence,
            "reasoning": reasoning,
        }

        progress.update_status("sentiment_agent", ticker, "Done")

    message = HumanMessage(
        content=json.dumps(sentiment_analysis),
        name="sentiment_agent",
    )

    if state["metadata"]["show_reasoning"]:
        show_agent_reasoning(sentiment_analysis, "Sentiment Analysis Agent")

    state["data"]["analyst_signals"]["sentiment_agent"] = sentiment_analysis

    return {
        "messages": [message],
        "data": data,
    }
