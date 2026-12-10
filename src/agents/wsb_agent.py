from langchain_core.prompts import ChatPromptTemplate
from langchain_core.messages import HumanMessage
from graph.state import AgentState, show_agent_reasoning
from pydantic import BaseModel, Field
import json
from typing_extensions import Literal
from utils.progress import progress
from utils.llm import call_llm
import praw
from datetime import datetime, timedelta
import os

from tools.api import get_financial_metrics, get_market_cap, search_line_items, get_company_news, get_short_interest, get_options_snapshot


class WSBSignal(BaseModel):
    signal: Literal["bullish", "bearish", "neutral"]
    confidence: float
    reasoning: str


class RedditPost(BaseModel):
    title: str
    score: int
    upvote_ratio: float
    num_comments: int
    created_utc: float
    url: str
    text: str = ""
    sentiment: str = "neutral"


def wsb_agent(state: AgentState):
    """
    Analyzes stocks using WallStreetBets-style metrics:
    1. Meme potential and social media hype
    2. Short squeeze candidates
    3. Options chain analysis for YOLO potential
    4. Contrarian plays against institutional perspectives
    5. Momentum-based technical indicators
    """
    data = state["data"]
    end_date = data["end_date"]
    start_date = data.get("start_date")
    tickers = data["tickers"]
    
    analysis_data = {}
    wsb_analysis = {}
    
    for ticker in tickers:
        progress.update_status("wsb_agent", ticker, "Fetching financial metrics")
        metrics = get_financial_metrics(ticker, end_date, period="annual", limit=5)
        
        progress.update_status("wsb_agent", ticker, "Gathering financial line items")
        financial_line_items = search_line_items(
            ticker,
            [
                "revenue", 
                "net_income",
                "outstanding_shares",
                "cash_and_equivalents",
                "total_debt",
                "research_and_development",
            ],
            end_date,
            period="annual",
            limit=5,
        )
        
        progress.update_status("wsb_agent", ticker, "Getting market cap")
        market_cap = get_market_cap(ticker, end_date)
        
        progress.update_status("wsb_agent", ticker, "Fetching Reddit WSB posts")
        print(f"\n--- FETCHING TOP RECENT WSB POSTS FOR ${ticker} ---\n")
        reddit_posts = get_reddit_posts(ticker, start_date, end_date, limit=10)
        
        progress.update_status("wsb_agent", ticker, "Analyzing social media hype")
        company_news = get_company_news(ticker, end_date, limit=100)
        
        progress.update_status("wsb_agent", ticker, "Analyzing meme potential")
        meme_analysis = analyze_meme_potential(company_news, ticker, market_cap, reddit_posts)
        
        progress.update_status("wsb_agent", ticker, "Identifying short squeeze potential")
        squeeze_analysis = analyze_short_squeeze_potential(get_short_interest(ticker, end_date))
        
        progress.update_status("wsb_agent", ticker, "Analyzing YOLO options potential")
        options_analysis = analyze_options_potential(get_options_snapshot(ticker, end_date))
        
        total_score = (
            meme_analysis["score"] + 
            squeeze_analysis["score"] + 
            options_analysis["score"]
        )
        # A reading with no data is left out of the total, so missing data cannot look bearish.
        max_possible_score = 5 * sum(analysis.get("available", True) for analysis in (meme_analysis, squeeze_analysis, options_analysis))
        
        if total_score >= 0.6 * max_possible_score:
            signal = "bullish"
        elif total_score <= 0.3 * max_possible_score:
            signal = "bearish"
        else:
            signal = "neutral"
        
        analysis_data[ticker] = {
            "signal": signal,
            "score": total_score,
            "max_score": max_possible_score,
            "meme_analysis": meme_analysis,
            "squeeze_analysis": squeeze_analysis,
            "options_analysis": options_analysis,
            "market_cap": market_cap,
            "reddit_data": {
                "post_count": len(reddit_posts),
                "top_posts": [post.model_dump() for post in reddit_posts[:5]] if reddit_posts else []
            }
        }
        
        progress.update_status("wsb_agent", ticker, "Generating WSB-style analysis")
        wsb_output = generate_wsb_output(
            ticker=ticker,
            analysis_data=analysis_data,
            model_name=state["metadata"]["model_name"],
            model_provider=state["metadata"]["model_provider"],
        )
        
        wsb_analysis[ticker] = {
            "signal": wsb_output.signal,
            "confidence": wsb_output.confidence,
            "reasoning": wsb_output.reasoning,
        }
        
        progress.update_status("wsb_agent", ticker, "Done")
        
        if reddit_posts:
            bullish_count = sum(1 for post in reddit_posts if post.sentiment == "bullish")
            bearish_count = sum(1 for post in reddit_posts if post.sentiment == "bearish")
            neutral_count = len(reddit_posts) - bullish_count - bearish_count
            
            print(f"\nWSB Stats for {ticker}: {len(reddit_posts)} posts found.")
            print(f"Sentiment: {bullish_count} bullish, {bearish_count} bearish, {neutral_count} neutral\n")
    
    message = HumanMessage(
        content=json.dumps(wsb_analysis),
        name="wsb_agent"
    )
    
    if state["metadata"]["show_reasoning"]:
        show_agent_reasoning(wsb_analysis, "WallStreetBets Agent")
    
    state["data"]["analyst_signals"]["wsb_agent"] = wsb_analysis
    
    return {
        "messages": [message],
        "data": state["data"]
    }


def get_reddit_posts(ticker: str, start_date: str = None, end_date: str = None, limit: int = 10) -> list[RedditPost]:
    """
    Fetch a small number of recent, high-quality Reddit posts from r/wallstreetbets about a specific ticker.
    
    Args:
        ticker: Stock ticker to search for
        start_date: Not used (kept for API compatibility)
        end_date: Not used (kept for API compatibility)
        limit: Maximum number of posts to fetch (default: 10)
        
    Returns:
        List of RedditPost objects, prioritizing recent posts with good engagement
    """
    try:
        reddit_client_id = os.environ.get("REDDIT_CLIENT_ID")
        reddit_client_secret = os.environ.get("REDDIT_CLIENT_SECRET")
        reddit_user_agent = os.environ.get("REDDIT_USER_AGENT", "wsb_agent:v1.0")
        
        if not reddit_client_id or not reddit_client_secret:
            print("Reddit API credentials not found. Set REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET in environment")
            return []
        
        reddit = praw.Reddit(
            client_id=reddit_client_id,
            client_secret=reddit_client_secret,
            user_agent=reddit_user_agent
        )
        
        subreddit = reddit.subreddit("wallstreetbets")
        all_posts = []
        
        search_terms = [f"${ticker}", ticker]
        initial_fetch_limit = 20
        
        for term in search_terms:
            new_results = subreddit.search(
                term,
                sort="new",
                time_filter="day",
                limit=initial_fetch_limit//len(search_terms)
            )
            
            for post in new_results:
                if post.score >= 10:
                    reddit_post = create_reddit_post(post)
                    all_posts.append(reddit_post)
                    print(f"NEW: {post.title} - {reddit_post.url} (↑{post.score}, {post.num_comments} comments)")
        
        if len(all_posts) < limit:
            hot_results = subreddit.search(
                term,
                sort="hot",
                time_filter="week",
                limit=initial_fetch_limit//len(search_terms)
            )
            
            for post in hot_results:
                if any(p.url == f"https://reddit.com{post.permalink}" for p in all_posts):
                    continue
                    
                reddit_post = create_reddit_post(post)
                all_posts.append(reddit_post)
                print(f"HOT: {post.title} - {reddit_post.url} (↑{post.score}, {post.num_comments} comments)")
                
                if len(all_posts) >= limit:
                    break
        
        one_day_ago = datetime.now().timestamp() - 86400
        all_posts.sort(key=lambda x: (
            (2 if x.created_utc > one_day_ago else 1) * 0.7 +
            (min(x.score, 1000) / 1000) * 0.3
        ), reverse=True)
        
        return all_posts[:limit]
    
    except Exception as e:
        print(f"Error fetching Reddit data: {str(e)}")
        return []


def create_reddit_post(post) -> RedditPost:
    """Helper function to create a RedditPost from a PRAW post object"""
    reddit_post = RedditPost(
        title=post.title,
        score=post.score,
        upvote_ratio=post.upvote_ratio,
        num_comments=post.num_comments,
        created_utc=post.created_utc,
        url=f"https://reddit.com{post.permalink}",
        text=post.selftext if hasattr(post, "selftext") else ""
    )
    
    text = (post.title + " " + post.selftext).lower()
    bullish_words = ["bull", "buy", "calls", "moon", "rocket", "yolo", "tendies", "gain", "long"]
    bearish_words = ["bear", "put", "short", "drill", "crash", "tank", "loss", "guh", "dump"]
    
    bullish_count = sum(1 for word in bullish_words if word in text)
    bearish_count = sum(1 for word in bearish_words if word in text)
    
    if bullish_count > bearish_count:
        reddit_post.sentiment = "bullish"
    elif bearish_count > bullish_count:
        reddit_post.sentiment = "bearish"
    
    return reddit_post


def analyze_meme_potential(company_news: list, ticker: str, market_cap: float, reddit_posts: list[RedditPost] = None) -> dict:
    """
    Analyze a stock's potential as a meme stock.
    
    Factors:
    - Social media buzz/mentions
    - Stock price volatility
    - Brand recognition and story potential
    - Market cap (small to mid-cap preferred)
    - Narrative potential (disruption, short squeeze, etc.)
    - Reddit activity (post volume, sentiment, engagement)
    """
    score = 0
    details = []
    
    social_keywords = [
        'reddit', 'twitter', 'wallstreetbets', 'wsb', 'social media', 'viral',
        'meme', 'trending', 'retail investors', 'robinhood', 'tiktok', 'hype',
        'discord', 'influencer', 'short sellers', 'squeeze'
    ]
    
    social_mentions = 0
    for news in company_news:
        title_lower = news.title.lower()
        for keyword in social_keywords:
            if keyword in title_lower:
                social_mentions += 1
                break
    
    if social_mentions > 10:
        score += 5
        details.append(f"Major social media buzz: {social_mentions} mentions - peak meme potential")
    elif social_mentions > 5:
        score += 3
        details.append(f"Moderate social media presence: {social_mentions} mentions - gaining traction")
    elif social_mentions > 2:
        score += 1
        details.append(f"Some social media activity: {social_mentions} mentions - on the radar")
    else:
        details.append("Limited social media mentions - no meme buzz detected")
    
    if reddit_posts:
        bullish_posts = sum(1 for post in reddit_posts if post.sentiment == "bullish")
        bearish_posts = sum(1 for post in reddit_posts if post.sentiment == "bearish")
        
        total_engagement = sum(post.score + post.num_comments for post in reddit_posts)
        avg_engagement = total_engagement / len(reddit_posts) if reddit_posts else 0
        
        reddit_score = 0
        
        if len(reddit_posts) > 20:
            reddit_score += 2
            details.append(f"Massive Reddit activity: {len(reddit_posts)} recent posts - viral meme status")
        elif len(reddit_posts) > 10:
            reddit_score += 1.5
            details.append(f"Strong Reddit activity: {len(reddit_posts)} recent posts - high meme potential")
        elif len(reddit_posts) > 5:
            reddit_score += 1
            details.append(f"Moderate Reddit activity: {len(reddit_posts)} recent posts - growing meme interest")
        elif len(reddit_posts) > 0:
            reddit_score += 0.5
            details.append(f"Some Reddit activity: {len(reddit_posts)} recent posts - on WSB radar")
        
        sentiment_ratio = bullish_posts / len(reddit_posts) if reddit_posts else 0
        if sentiment_ratio > 0.8:
            reddit_score += 1.5
            details.append(f"Overwhelmingly bullish Reddit sentiment: {sentiment_ratio:.0%} positive posts - rocket emoji territory")
        elif sentiment_ratio > 0.6:
            reddit_score += 1
            details.append(f"Bullish Reddit sentiment: {sentiment_ratio:.0%} positive posts - gaining ape followers")
        
        if avg_engagement > 1000:
            reddit_score += 1.5
            details.append(f"Massive Reddit engagement: {avg_engagement:.0f} avg upvotes+comments - peak meme energy")
        elif avg_engagement > 500:
            reddit_score += 1
            details.append(f"High Reddit engagement: {avg_engagement:.0f} avg upvotes+comments - strong meme potential")
        elif avg_engagement > 100:
            reddit_score += 0.5
            details.append(f"Decent Reddit engagement: {avg_engagement:.0f} avg upvotes+comments - respectable attention")
        
        score += min(reddit_score, 5)
    
    if market_cap:
        if 100_000_000 <= market_cap <= 10_000_000_000:
            score += 3
            details.append(f"Perfect market cap for memes: ${market_cap/1_000_000_000:.1f}B - small enough to move")
        elif market_cap < 100_000_000:
            score += 2
            details.append(f"Micro-cap: ${market_cap/1_000_000:.1f}M - moonshot potential but super risky")
        elif market_cap <= 50_000_000_000:
            score += 1
            details.append(f"Mid-cap: ${market_cap/1_000_000_000:.1f}B - still movable with enough retail interest")
        else:
            details.append(f"Too large: ${market_cap/1_000_000_000:.1f}B - hard for retail to influence")
    
    if len(ticker) <= 3:
        score += 2
        details.append(f"Short, catchy ticker: ${ticker} - perfect for memes")
    elif len(ticker) == 4:
        score += 1
        details.append(f"Decent ticker length: ${ticker} - workable for memes")
    
    brand_score = 0
    
    if ticker in ["GME", "AMC", "BB", "PLTR", "TSLA", "HOOD", "BBBY", "NOK", "WISH", "CLOV"]:
        brand_score = 5
        details.append(f"Classic meme stock: ${ticker} - proven retail favorite")
    else:
        company_names = set([news.title.split(':')[0] for news in company_news[:5] if ':' in news.title])
        
        if len(company_names) > 0:
            brand_score = min(3, len(company_names))
            details.append(f"Some brand recognition: mentioned across {len(company_names)} sources")
    
    score += brand_score
    
    reddit_stats = {
        "post_count": len(reddit_posts) if reddit_posts else 0,
        "bullish_count": bullish_posts if 'bullish_posts' in locals() else 0,
        "bearish_count": bearish_posts if 'bearish_posts' in locals() else 0,
        "avg_engagement": avg_engagement if 'avg_engagement' in locals() else 0
    }
    
    return {
        "score": min(score, 10) / 2,
        "details": "; ".join(details),
        "social_mentions": social_mentions,
        "brand_score": brand_score,
        "reddit_stats": reddit_stats
    }


def analyze_short_squeeze_potential(short_interest: dict | None) -> dict:
    """
    Score short squeeze potential, 0 to 5, from reported short interest.

    Factors: share of the float sold short, days to cover, float size, and whether shorts are adding.
    """
    if not short_interest:
        return {"score": 0, "available": False, "details": "Short interest not available (Yahoo reports it for the current date only)"}

    score = 0
    details = []

    percent_of_float = short_interest["short_percent_of_float"]
    if percent_of_float >= 0.20:
        score += 3
    elif percent_of_float >= 0.10:
        score += 2
    elif percent_of_float >= 0.05:
        score += 1
    details.append(f"{percent_of_float:.1%} of the float is sold short")

    days_to_cover = short_interest.get("days_to_cover")
    if days_to_cover is not None:
        if days_to_cover >= 5:
            score += 1
        details.append(f"{days_to_cover:.1f} days to cover")

    float_shares = short_interest.get("float_shares")
    if float_shares:
        if float_shares < 50_000_000:
            score += 1
        details.append(f"float of {float_shares / 1_000_000:.0f}M shares")

    shares_short, prior = short_interest.get("shares_short"), short_interest.get("shares_short_prior_month")
    if shares_short and prior:
        change = shares_short / prior - 1
        details.append(f"shares short {'up' if change >= 0 else 'down'} {abs(change):.0%} from last month")

    return {
        "score": min(score, 5),
        "available": True,
        "details": "; ".join(details),
        "short_percent_of_float": percent_of_float,
        "days_to_cover": days_to_cover,
    }


def analyze_options_potential(options: dict | None) -> dict:
    """
    Score option activity, 0 to 5, from today's option chain.

    Factors: calls traded against puts, volume against open interest, and implied volatility.
    """
    if not options:
        return {"score": 0, "available": False, "details": "Option chain not available (Yahoo serves it for the current date only)"}

    score = 0
    details = []

    ratio = options.get("call_put_volume_ratio")
    if ratio is not None:
        if ratio >= 2:
            score += 2
        elif ratio >= 1.2:
            score += 1
        details.append(f"{ratio:.1f} calls traded per put")

    volume = options["call_volume"] + options["put_volume"]
    if options["open_interest"]:
        turnover = volume / options["open_interest"]
        if turnover >= 0.5:
            score += 1
        details.append(f"today's volume is {turnover:.0%} of open interest")

    implied_volatility = options.get("implied_volatility")
    if implied_volatility is not None:
        if implied_volatility >= 0.8:
            score += 2
        elif implied_volatility >= 0.5:
            score += 1
        details.append(f"at-the-money implied volatility {implied_volatility:.0%}")

    return {
        "score": min(score, 5),
        "available": True,
        "details": "; ".join(details),
        "price": options["share_price"],
        "call_put_volume_ratio": ratio,
        "implied_volatility": implied_volatility,
    }


def generate_wsb_output(
    ticker: str,
    analysis_data: dict[str, any],
    model_name: str,
    model_provider: str,
) -> WSBSignal:
    """Generate WallStreetBets style investment decision from LLM."""
    template = ChatPromptTemplate.from_messages([
        (
            "system",
            """You are a WallStreetBets trader analyzing stocks using the distinctive WSB approach and vocabulary:

            1. Look for moonshot opportunities with asymmetric risk/reward
            2. Identify potential short squeeze candidates and meme stock momentum
            3. Consider YOLO-worthy options plays (particularly weeklies with high leverage)
            4. Value social sentiment and Reddit activity over traditional fundamentals
            5. Use WSB terminology correctly in your analysis

            Key WSB terminology to incorporate:
            - "Tendies" (profits/money)
            - "Diamond hands" (holding despite volatility)
            - "Paper hands" (selling too early)
            - "YOLO" (all-in bets)
            - "FD" (risky weekly options)
            - "Autist" (someone who does thorough analysis)
            - "Smooth brain" (someone who makes poor decisions)
            - "Apes" (WSB community members)
            - "To the moon" (stock with huge upside potential)
            - "Drilling" (stock rapidly declining)
            
            Your analysis style:
            - Focus on potential asymmetric gains over conservative investments
            - Consider both long plays and short squeeze opportunities
            - Emphasize options strategies with high leverage potential
            - Be contrarian when institutional investors are overly bearish
            - Consider Reddit activity and sentiment as key indicators
            - Maintain factual analysis while incorporating WSB culture
            
            Provide a signal (bullish/bearish/neutral) with confidence level and clear reasoning using appropriate WSB terminology.
            """
        ),
        (
            "human",
            """Based on the following WSB-style analysis, create an investment signal:

            Analysis Data for {ticker}:
            {analysis_data}

            Return the trading signal in the following JSON format:
            {{
              "signal": "bullish/bearish/neutral",
              "confidence": float (0-100),
              "reasoning": "string"
            }}
            """
        )
    ])

    prompt = template.invoke({
        "analysis_data": json.dumps(analysis_data, indent=2),
        "ticker": ticker
    })

    def create_default_signal():
        return WSBSignal(signal="neutral", confidence=0.0, reasoning="Error in analysis, defaulting to neutral")

    return call_llm(
        prompt=prompt,
        model_name=model_name,
        model_provider=model_provider,
        pydantic_model=WSBSignal,
        agent_name="wsb_agent",
        default_factory=create_default_signal,
    ) 