from langchain_core.messages import HumanMessage
from graph.state import AgentState, show_agent_reasoning
from utils.progress import progress
import json
from datetime import datetime, timedelta

from tools.api import get_insider_trades, get_earnings_surprises

CLUSTER_WINDOW_DAYS = 90
CLUSTER_MIN_BUYERS = 3
CLUSTER_CONFIDENCE = 70
DRIFT_WINDOW_DAYS = 60
DRIFT_CONFIDENCE_PER_SURPRISE_POINT = 5
DRIFT_CONFIDENCE_CAP = 80


def insider_cluster_view(ticker: str, end_date: str) -> tuple[str | None, float, str]:
    """Bullish when several distinct insiders bought on the open market lately; otherwise no view."""
    start_date = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=CLUSTER_WINDOW_DAYS)).strftime("%Y-%m-%d")
    trades = get_insider_trades(ticker=ticker, end_date=end_date, start_date=start_date, limit=1000)
    purchases = [trade for trade in trades if (trade.transaction_shares or 0) > 0]
    buyers = {trade.name for trade in purchases}
    total_value = sum(trade.transaction_value or 0 for trade in purchases)
    details = (
        f"{len(buyers)} distinct insiders bought ${total_value:,.0f} of stock in the last {CLUSTER_WINDOW_DAYS} days"
    )
    if len(buyers) >= CLUSTER_MIN_BUYERS:
        return "bullish", CLUSTER_CONFIDENCE, f"Insider cluster buying: {details}"
    return None, 0, f"No insider cluster: {details}"


def earnings_drift_view(ticker: str, end_date: str) -> tuple[str | None, float, str]:
    """The direction of the latest earnings surprise while it is recent enough to still drift; otherwise no view."""
    announcements = [a for a in get_earnings_surprises(ticker, end_date) if a["date"] <= end_date]
    if not announcements:
        return None, 0, "No earnings announcement found"

    latest = max(announcements, key=lambda a: a["date"])
    age_days = (datetime.strptime(end_date, "%Y-%m-%d") - datetime.strptime(latest["date"], "%Y-%m-%d")).days
    surprise = latest["surprise_percent"]
    if age_days > DRIFT_WINDOW_DAYS:
        return None, 0, f"No recent earnings: last announced {latest['date']}, {age_days} days ago"
    if not surprise:
        return None, 0, f"Earnings on {latest['date']} carried no surprise"

    confidence = min(abs(surprise) * DRIFT_CONFIDENCE_PER_SURPRISE_POINT, DRIFT_CONFIDENCE_CAP)
    details = f"Earnings on {latest['date']} ({age_days} days ago) surprised by {surprise:+.1f}%"
    return ("bullish" if surprise > 0 else "bearish"), confidence, details


def event_signals_agent(state: AgentState):
    """Signals from insider cluster buying and post-earnings drift, using only what was known by end_date."""
    data = state["data"]
    end_date = data["end_date"]
    tickers = data["tickers"]

    event_analysis = {}

    for ticker in tickers:
        if data.get("is_crypto"):
            event_analysis[ticker] = {
                "signal": "neutral",
                "confidence": 0,
                "reasoning": "No view: crypto has no insiders or earnings",
            }
            continue

        progress.update_status("event_signals_agent", ticker, "Checking insider purchases")
        cluster_signal, cluster_confidence, cluster_details = insider_cluster_view(ticker, end_date)

        progress.update_status("event_signals_agent", ticker, "Checking earnings surprise")
        drift_signal, drift_confidence, drift_details = earnings_drift_view(ticker, end_date)

        views = {signal for signal in (cluster_signal, drift_signal) if signal}
        if len(views) == 1:
            signal, confidence, summary = views.pop(), max(cluster_confidence, drift_confidence), ""
        elif views:
            signal, confidence, summary = "neutral", 0, "The two events disagree. "
        else:
            signal, confidence, summary = "neutral", 0, "No recent event. "

        event_analysis[ticker] = {
            "signal": signal,
            "confidence": confidence,
            "reasoning": f"{summary}{cluster_details}. {drift_details}.",
        }

        progress.update_status("event_signals_agent", ticker, "Done")

    message = HumanMessage(
        content=json.dumps(event_analysis),
        name="event_signals_agent",
    )

    if state["metadata"]["show_reasoning"]:
        show_agent_reasoning(event_analysis, "Event Signals Agent")

    state["data"]["analyst_signals"]["event_signals_agent"] = event_analysis

    return {
        "messages": [message],
        "data": data,
    }
