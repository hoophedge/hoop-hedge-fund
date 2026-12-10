import sys

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from langgraph.graph import END, StateGraph
from colorama import Fore, Back, Style, init
import questionary
from agents.ben_graham import ben_graham_agent
from agents.bill_ackman import bill_ackman_agent
from agents.fundamentals import fundamentals_agent
from agents.portfolio_manager import portfolio_management_agent
from agents.technicals import technical_analyst_agent
from agents.risk_manager import risk_management_agent
from agents.sentiment import sentiment_agent
from agents.warren_buffett import warren_buffett_agent
from graph.state import AgentState
from agents.valuation import valuation_agent
from utils.display import print_trading_output
from utils.analysts import ANALYST_ORDER, get_analyst_nodes
from utils.progress import progress
from llm.models import LLM_ORDER, get_model_info
from scorecard import is_live, log_forecasts
from tools.data_quality import check_inputs
from tools.snapshots import save_snapshot

import argparse
from datetime import datetime
from dateutil.relativedelta import relativedelta
from tabulate import tabulate
from utils.visualize import save_graph_as_png
import json

load_dotenv()

init(autoreset=True)


def parse_hedge_fund_response(response):
    import json

    try:
        return json.loads(response)
    except (json.JSONDecodeError, TypeError) as e:
        print(f"Error parsing response ({e}): {response}")
        return None


def run_hedge_fund(
    tickers: list[str],
    start_date: str,
    end_date: str,
    portfolio: dict,
    show_reasoning: bool = False,
    selected_analysts: list[str] = [],
    model_name: str = "gpt-6-sol",
    model_provider: str = "OpenAI",
    is_crypto: bool = False,
):
    progress.start()

    try:
        workflow = create_workflow(selected_analysts)

        print(f"\n{Fore.CYAN}Selected analysts for workflow: {selected_analysts}{Style.RESET_ALL}\n")

        app = workflow.compile()

        initial_state = {
            "messages": [],
            "data": {
                "tickers": tickers,
                "start_date": start_date,
                "end_date": end_date,
                "portfolio": portfolio,
                "analyst_signals": {},
                "is_crypto": is_crypto,
            },
            "metadata": {
                "show_reasoning": show_reasoning,
                "model_name": model_name,
                "model_provider": model_provider,
                "is_crypto": is_crypto,
            },
        }

        result = app.invoke(initial_state)

        progress.stop()

        if "portfolio_decision" in result["data"]:
            portfolio_decision = result["data"]["portfolio_decision"]
        else:
            for message in reversed(result["messages"]):
                if hasattr(message, "name") and message.name == "portfolio_management_agent":
                    try:
                        portfolio_decision = json.loads(message.content)
                        break
                    except (json.JSONDecodeError, TypeError) as e:
                        print(f"{Fore.YELLOW}Skipping unreadable portfolio manager message: {e}{Style.RESET_ALL}")
            else:
                portfolio_decision = {}
                print(f"{Fore.RED}Warning: Could not find portfolio decisions in output{Style.RESET_ALL}")

        output = {
            "decisions": portfolio_decision,
            "analyst_signals": result["data"]["analyst_signals"],
        }
        record_run(output, tickers, start_date, end_date, model_name, is_crypto)
        return output
    except Exception as e:
        progress.stop()
        print(f"Error running hedge fund: {e}")
        import traceback

        traceback.print_exc()
        raise


_printed_findings = {}


def record_run(output: dict, tickers: list[str], start_date: str, end_date: str, model_name: str, is_crypto: bool):
    """Log the run's forecasts, report inputs that came back empty, and save today's snapshots. Never raises."""
    try:
        log_forecasts(output, end_date, model_name)
    except Exception as e:
        print(f"{Fore.YELLOW}Warning: could not log forecasts: {e}{Style.RESET_ALL}")

    # The stock fetchers have nothing for crypto, so every check would fire.
    if is_crypto:
        return

    for ticker in tickers:
        try:
            findings = check_inputs(ticker, end_date, start_date)
            # A backtest calls this once a day; the same findings are printed once, not every day.
            if findings and _printed_findings.get(ticker) != findings:
                print(f"\n{Fore.YELLOW}Data check for {ticker} as of {end_date}:{Style.RESET_ALL}")
                for finding in findings:
                    print(f"  - {finding}")
            _printed_findings[ticker] = findings
        except Exception as e:
            print(f"{Fore.YELLOW}Warning: data check failed for {ticker}: {e}{Style.RESET_ALL}")

        if is_live(end_date):
            try:
                save_snapshot(ticker)
            except Exception as e:
                print(f"{Fore.YELLOW}Warning: could not save snapshot for {ticker}: {e}{Style.RESET_ALL}")


def start(state: AgentState):
    """Initialize the workflow with the input message."""
    return state


def create_workflow(selected_analysts=None):
    """Create the workflow with selected analysts."""
    workflow = StateGraph(AgentState)
    workflow.add_node("start_node", start)

    analyst_nodes = get_analyst_nodes()

    print(f"\n{Fore.YELLOW}Creating workflow with analysts: {selected_analysts}{Style.RESET_ALL}")

    if selected_analysts is None:
        selected_analysts = list(analyst_nodes.keys())
        print(f"{Fore.RED}No analysts specified, defaulting to all: {selected_analysts}{Style.RESET_ALL}")

    for analyst_key in selected_analysts:
        if analyst_key in analyst_nodes:
            node_name, node_func = analyst_nodes[analyst_key]
            workflow.add_node(node_name, node_func)
            workflow.add_edge("start_node", node_name)
        else:
            print(f"{Fore.RED}Warning: Analyst {analyst_key} not found in configuration{Style.RESET_ALL}")

    workflow.add_node("risk_management_agent", risk_management_agent)
    workflow.add_node("portfolio_management_agent", portfolio_management_agent)

    for analyst_key in selected_analysts:
        if analyst_key in analyst_nodes:
            node_name = analyst_nodes[analyst_key][0]
            workflow.add_edge(node_name, "risk_management_agent")

    workflow.add_edge("risk_management_agent", "portfolio_management_agent")
    workflow.add_edge("portfolio_management_agent", END)

    workflow.set_entry_point("start_node")
    return workflow


def run_all_analysts_with_round_table(
    tickers, start_date, end_date, portfolio, show_reasoning, model_name, model_provider, is_crypto=False
):
    """
    Run all available analysts and then conduct a round table discussion without user selection.
    This is a simplified workflow for when the user specifies the --round-table flag.
    """
    analyst_nodes = get_analyst_nodes()
    all_analysts = [key for key in analyst_nodes.keys() if key != "master"]

    print(f"\n{Fore.YELLOW}Running all analysts for Round Table discussion:{Style.RESET_ALL}")
    for analyst in all_analysts:
        print(f"  {analyst_nodes[analyst][0].replace('_agent', '').replace('_', ' ').title()}")
    print("")

    result = run_hedge_fund(
        tickers=tickers,
        start_date=start_date,
        end_date=end_date,
        portfolio=portfolio,
        show_reasoning=show_reasoning,
        selected_analysts=all_analysts,
        model_name=model_name,
        model_provider=model_provider,
        is_crypto=is_crypto,
    )

    from round_table.main import run_round_table

    round_table_results = run_round_table(
        data={"tickers": tickers, "analyst_signals": result["analyst_signals"]},
        model_name=model_name,
        model_provider=model_provider,
        show_reasoning=show_reasoning,
    )

    result["analyst_signals"]["round_table"] = round_table_results

    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the hedge fund trading system")
    parser.add_argument(
        "--initial-cash", type=float, default=100000.0, help="Initial cash position. Defaults to 100000.0)"
    )
    parser.add_argument(
        "--margin-requirement", type=float, default=0.5, help="Initial margin requirement. Defaults to 0.5"
    )
    parser.add_argument("--tickers", type=str, required=True, help="Comma-separated list of stock ticker symbols")
    parser.add_argument(
        "--start-date",
        type=str,
        help="Start date (YYYY-MM-DD). Defaults to 3 months before end date",
    )
    parser.add_argument("--end-date", type=str, help="End date (YYYY-MM-DD). Defaults to today")
    parser.add_argument("--show-reasoning", action="store_true", help="Show reasoning from each agent")
    parser.add_argument("--show-agent-graph", action="store_true", help="Show the agent graph")
    parser.add_argument(
        "--round-table",
        action="store_true",
        help="Run an investment round table discussion after individual analyst evaluations",
    )
    parser.add_argument(
        "--crypto", action="store_true", help="Analyze cryptocurrency instead of stocks (append -USD to ticker symbols)"
    )

    args = parser.parse_args()

    tickers = [ticker.strip() for ticker in args.tickers.split(",")]

    if args.crypto:
        tickers = [
            ticker if ("-USD" in ticker.upper() or "/USD" in ticker.upper()) else f"{ticker}-USD" for ticker in tickers
        ]

    model_choice = questionary.select(
        "Select your LLM model:",
        choices=[questionary.Choice(display, value=value) for display, value, _ in LLM_ORDER],
        style=questionary.Style(
            [
                ("selected", "fg:green bold"),
                ("pointer", "fg:green bold"),
                ("highlighted", "fg:green"),
                ("answer", "fg:green bold"),
            ]
        ),
    ).ask()

    if not model_choice:
        print("\n\nInterrupt received. Exiting...")
        sys.exit(0)
    else:
        model_info = get_model_info(model_choice)
        if model_info:
            model_provider = model_info.provider.value
            print(
                f"\nSelected {Fore.CYAN}{model_provider}{Style.RESET_ALL} model: {Fore.GREEN + Style.BRIGHT}{model_choice}{Style.RESET_ALL}\n"
            )
        else:
            model_provider = "Unknown"
            print(f"\nSelected model: {Fore.GREEN + Style.BRIGHT}{model_choice}{Style.RESET_ALL}\n")

    if args.start_date:
        try:
            datetime.strptime(args.start_date, "%Y-%m-%d")
        except ValueError:
            raise ValueError("Start date must be in YYYY-MM-DD format")

    if args.end_date:
        try:
            datetime.strptime(args.end_date, "%Y-%m-%d")
        except ValueError:
            raise ValueError("End date must be in YYYY-MM-DD format")

    end_date = args.end_date or datetime.now().strftime("%Y-%m-%d")
    if not args.start_date:
        end_date_obj = datetime.strptime(end_date, "%Y-%m-%d")
        start_date = (end_date_obj - relativedelta(months=3)).strftime("%Y-%m-%d")
    else:
        start_date = args.start_date

    portfolio = {
        "cash": args.initial_cash,
        "margin_requirement": args.margin_requirement,
        "positions": {
            ticker: {
                "long": 0,
                "short": 0,
                "long_cost_basis": 0.0,
                "short_cost_basis": 0.0,
            }
            for ticker in tickers
        },
        "realized_gains": {
            ticker: {
                "long": 0.0,
                "short": 0.0,
            }
            for ticker in tickers
        },
    }

    if args.round_table:
        result = run_all_analysts_with_round_table(
            tickers=tickers,
            start_date=start_date,
            end_date=end_date,
            portfolio=portfolio,
            show_reasoning=args.show_reasoning,
            model_name=model_choice,
            model_provider=model_provider,
            is_crypto=args.crypto,
        )
        print_trading_output(result)
    else:
        selected_analysts = None
        choices = questionary.checkbox(
            "Select your AI analysts.",
            choices=[questionary.Choice(display, value=value) for display, value in ANALYST_ORDER],
            instruction="\n\nInstructions: \n1. Press Space to select/unselect analysts.\n2. Press 'a' to select/unselect all.\n3. Press Enter when done to run the hedge fund.\n",
            validate=lambda x: len(x) > 0 or "You must select at least one analyst.",
            style=questionary.Style(
                [
                    ("checkbox-selected", "fg:green"),
                    ("selected", "fg:green noinherit"),
                    ("highlighted", "noinherit"),
                    ("pointer", "noinherit"),
                ]
            ),
        ).ask()

        if not choices:
            print("\n\nInterrupt received. Exiting...")
            sys.exit(0)
        else:
            selected_analysts = choices
            print(
                f"\nSelected analysts: {', '.join(Fore.GREEN + choice.title().replace('_', ' ') + Style.RESET_ALL for choice in choices)}\n"
            )

        if args.show_agent_graph:
            workflow = create_workflow(selected_analysts)
            app = workflow.compile()

            file_path = ""
            for selected_analyst in selected_analysts:
                file_path += selected_analyst + "_"
            file_path += "graph.png"
            save_graph_as_png(app, file_path)

        result = run_hedge_fund(
            tickers=tickers,
            start_date=start_date,
            end_date=end_date,
            portfolio=portfolio,
            show_reasoning=args.show_reasoning,
            selected_analysts=selected_analysts,
            model_name=model_choice,
            model_provider=model_provider,
            is_crypto=args.crypto,
        )
        print_trading_output(result)
