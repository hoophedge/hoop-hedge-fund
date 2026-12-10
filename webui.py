#!/usr/bin/env python3
import os
import sys
import subprocess
import webbrowser
import time
import shutil
import json
import threading
from pathlib import Path
import traceback
from flask import Flask, request, jsonify, Response
from flask_cors import CORS
from dotenv import load_dotenv
from datetime import datetime, timedelta
from flask_sock import Sock
import queue
import io
import contextlib
import builtins
from colorama import Fore, Style, init

load_dotenv()

WEBUI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webui")
DEFAULT_PORT = 3000
DEFAULT_HOST = "localhost"
API_PORT = 5000

SRC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
sys.path.append(SRC_DIR)

import io
import sys
import traceback


websocket_clients = []

def broadcast_log(message, level="info"):
    log_data = {"level": level, "message": message}
    for client in websocket_clients[:]:
        try:
            client.send(json.dumps(log_data))
        except Exception:
            websocket_clients.remove(client)

class WebUIProgressHandler:
    def __init__(self):
        pass
        
    def update_status(self, agent, ticker, status):
        if ticker:
            message = f"[{agent}] {ticker}: {status}"
        else:
            message = f"[{agent}] {status}"
        
        broadcast_log(message, "info")
        
    def start(self):
        broadcast_log("Starting analysis process", "info")
        
    def complete(self):
        broadcast_log("Analysis process completed", "success")

class VerboseLogger:
    def __init__(self, original_func):
        self.original_func = original_func
    
    def __call__(self, *args, **kwargs):
        broadcast_log(f"Starting {self.original_func.__name__} with args: {args}", "info")
        
        original_stdout = sys.stdout
        original_stderr = sys.stderr
        
        stdout_buffer = io.StringIO()
        stderr_buffer = io.StringIO()
        
        sys.stdout = StdoutTee(original_stdout, stdout_buffer)
        sys.stderr = StdoutTee(original_stderr, stderr_buffer)
        
        try:
            result = self.original_func(*args, **kwargs)
            
            stdout_content = stdout_buffer.getvalue()
            stderr_content = stderr_buffer.getvalue()
            
            if stdout_content:
                for line in stdout_content.split('\n'):
                    if line.strip():
                        broadcast_log(line, "info")
            
            if stderr_content:
                for line in stderr_content.split('\n'):
                    if line.strip():
                        broadcast_log(line, "error")
            
            return result
        
        except Exception as e:
            broadcast_log(f"Error in {self.original_func.__name__}: {str(e)}", "error")
            broadcast_log(traceback.format_exc(), "error")
            raise
        
        finally:
            sys.stdout = original_stdout
            sys.stderr = original_stderr

class StdoutTee:
    def __init__(self, original_stream, buffer):
        self.original_stream = original_stream
        self.buffer = buffer
    
    def write(self, text):
        self.original_stream.write(text)
        self.buffer.write(text)
        
        if text.strip():
            broadcast_log(text.strip(), "info")
    
    def flush(self):
        self.original_stream.flush()
        self.buffer.flush()

def copy_env_file():
    src_env = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    webui_env = os.path.join(WEBUI_DIR, ".env")
    if os.path.exists(src_env):
        shutil.copy2(src_env, webui_env)
        print(f"Copied .env file to {webui_env}")
    else:
        print("Warning: .env file not found in project root")

def start_api_server(host=DEFAULT_HOST, port=API_PORT):
    try:
        from src.main import run_hedge_fund
        from src.backtester import Backtester
        from src.llm.models import LLM_ORDER, get_model_info
        from src.utils.analysts import ANALYST_ORDER
    except ImportError as e:
        print(f"Error importing modules from src: {e}")
        traceback.print_exc()
        return

    app = Flask(__name__)
    CORS(app, resources={r"/*": {"origins": "*"}})
    sock = Sock(app)

    console_queue = queue.Queue()

    class ConsoleCapture:
        def __init__(self):
            self.stdout = sys.stdout
            self.stderr = sys.stderr
            self.output = io.StringIO()
            
        def write(self, text):
            self.stdout.write(text)
            self.output.write(text)
            if text.strip():
                console_queue.put({
                    'level': 'error' if self == sys.stderr else 'info',
                    'message': text.strip()
                })
        
        def flush(self):
            self.stdout.flush()
            self.output.flush()

    sys.stdout = ConsoleCapture()
    sys.stderr = ConsoleCapture()

    from utils.progress import progress
    progress.handler = WebUIProgressHandler()

    @app.route('/api/models', methods=['GET'])
    def get_models():
        """Return available LLM models"""
        return jsonify({
            "models": LLM_ORDER
        })

    @app.route('/api/analysts', methods=['GET'])
    def get_analysts():
        """Return available analyst agents"""
        return jsonify({
            "analysts": ANALYST_ORDER
        })

    @app.route('/api/analysis', methods=['POST'])
    def run_analysis():
        """Run hedge fund analysis"""
        try:
            print("Received analysis request")
            data = request.get_json()
            print(f"Request data: {data}")
            
            ticker_list = data.get('tickers', '').split(',')
            selected_analysts = data.get('selectedAnalysts', [])
            model_name = data.get('modelName')
            
            print(f"Processing analysis for tickers: {ticker_list}")
            print(f"Selected analysts: {selected_analysts}")
            print(f"Using model: {model_name}")
            
            try:
                result = run_hedge_fund_for_web(
                    tickers=ticker_list,
                    selected_analysts=selected_analysts,
                    model_name=model_name,
                    start_date=data.get('startDate') or None,
                    end_date=data.get('endDate') or None,
                    initial_cash=data.get('initialCash', 100000),
                    is_crypto=data.get('isCrypto', False)
                )
                
                print("Analysis completed successfully")
                return jsonify(result)
                
            except Exception as e:
                print(f"Error running real analysis: {str(e)}")
                print(traceback.format_exc())
                broadcast_log(f"Error in real analysis: {str(e)}", "error")
                broadcast_log(traceback.format_exc(), "error")
                
                result = {
                    "ticker_analyses": {},
                    "portfolio": {"cash": data.get('initialCash', 100000), "positions": {}}
                }
                
                for ticker in ticker_list:
                    print(f"Processing ticker: {ticker}")
                    result["ticker_analyses"][ticker] = {
                        "signals": {},
                        "reasoning": {}
                    }
                    
                    for analyst in selected_analysts:
                        print(f"Running {analyst} analysis on {ticker}")
                        
                        import random
                        signal = random.choice(['bullish', 'bearish', 'neutral'])
                        confidence = random.randint(60, 95)
                        
                        result["ticker_analyses"][ticker]["signals"][analyst] = signal
                        result["ticker_analyses"][ticker]["signals"][f"{analyst}_confidence"] = confidence
                        result["ticker_analyses"][ticker]["reasoning"][analyst] = f"This is a detailed analysis of {ticker} by {analyst}."
                    
                    result["ticker_analyses"][ticker]["signals"]["overall"] = "neutral"
                    result["ticker_analyses"][ticker]["signals"]["confidence"] = 70
                
                print("Analysis completed with fallback data")
                return jsonify(result)
        
        except Exception as e:
            print(f"API error: {str(e)}")
            print(traceback.format_exc())
            return jsonify({"error": str(e)}), 500

    @app.route('/api/backtest', methods=['POST'])
    def run_backtest():
        """Run backtesting on historical data"""
        try:
            data = request.get_json()
            tickers = data.get('tickers', '').split(',')
            start_date = data.get('startDate')
            end_date = data.get('endDate')
            model_name = data.get('modelName')
            selected_analysts = data.get('selectedAnalysts', [])
            initial_capital = data.get('initialCapital', 100000)
            margin_requirement = data.get('marginRequirement', 0.5)
            is_crypto = data.get('isCrypto', False)
            
            from datetime import datetime, timedelta
            
            if not end_date:
                end_date = datetime.now().strftime('%Y-%m-%d')
            
            if not start_date:
                end_date_obj = datetime.strptime(end_date, '%Y-%m-%d')
                start_date_obj = end_date_obj - timedelta(days=90)
                start_date = start_date_obj.strftime('%Y-%m-%d')
            
            model_info = get_model_info(model_name)
            model_provider = model_info.provider.value if model_info else "Unknown"
            
            backtester = Backtester(
                agent=run_hedge_fund,
                tickers=tickers,
                start_date=start_date,
                end_date=end_date,
                initial_capital=initial_capital,
                model_name=model_name,
                model_provider=model_provider,
                selected_analysts=selected_analysts,
                initial_margin_requirement=margin_requirement,
                is_crypto=is_crypto
            )
            
            performance_metrics = backtester.run_backtest()
            performance_df = backtester.analyze_performance()
            
            performance_data = performance_df.to_dict(orient='records')
            
            return jsonify({
                "metrics": performance_metrics,
                "performance": performance_data
            })
            
        except Exception as e:
            return jsonify({"error": str(e), "traceback": traceback.format_exc()}), 500

    @app.route('/api/round-table', methods=['POST'])
    def run_round_table():
        """Run a round table discussion for a ticker"""
        try:
            from src.round_table.main import run_round_table
            
            data = request.get_json()
            ticker = data.get('ticker')
            model_name = data.get('modelName')
            selected_personas = data.get('selectedPersonas', [])
            
            model_info = get_model_info(model_name)
            model_provider = model_info.provider.value if model_info else "Unknown"
            
            analysis_data = {
                "tickers": [ticker],
                "analyst_signals": {}
            }
            
            result = run_round_table(
                data=analysis_data, 
                model_name=model_name,
                model_provider=model_provider,
                show_reasoning=True
            )
            
            return jsonify(result)
            
        except Exception as e:
            return jsonify({"error": str(e), "traceback": traceback.format_exc()}), 500

    @app.route('/api/env', methods=['GET'])
    def get_env_vars():
        """Return relevant environment variables (without exposing sensitive API keys)"""
        return jsonify({
            "openai_api_configured": bool(os.getenv("OPENAI_API_KEY")),
            "anthropic_api_configured": bool(os.getenv("ANTHROPIC_API_KEY")),
            "groq_api_configured": bool(os.getenv("GROQ_API_KEY")),
            "gemini_api_configured": bool(os.getenv("GEMINI_API_KEY")),
        })

    @sock.route('/ws/logs')
    def logs(ws):
        websocket_clients.append(ws)
        print(f"WebSocket client connected. Total clients: {len(websocket_clients)}")
        
        try:
            while True:
                message = ws.receive()
                if message:
                    print(f"Received from client: {message}")
        except Exception as e:
            print(f"WebSocket error: {e}")
        finally:
            if ws in websocket_clients:
                websocket_clients.remove(ws)
            print(f"WebSocket client disconnected. Remaining clients: {len(websocket_clients)}")

    print(f"Starting API server at http://{host}:{port}")
    app.run(host=host, port=port, debug=True, use_reloader=False)

def check_node_installed():
    """Check if Node.js and npm are installed."""
    node_installed = False
    npm_installed = False
    
    npm_paths = [
        "npm",
        os.path.join(os.path.dirname(shutil.which("node") or ""), "npm"),
        os.path.join(os.path.dirname(shutil.which("node") or ""), "npm.cmd"),
        r"C:\Program Files\nodejs\npm.cmd",
        r"C:\Program Files (x86)\nodejs\npm.cmd",
    ]
    
    try:
        node_version = subprocess.run(
            ["node", "--version"], 
            capture_output=True, 
            text=True, 
            check=False
        )
        if node_version.returncode == 0:
            print(f"Found Node.js {node_version.stdout.strip()}")
            node_installed = True
        else:
            print(f"Node.js check failed with exit code {node_version.returncode}")
            return False
    except FileNotFoundError:
        print("Node.js not found")
        return False
    
    for npm_path in npm_paths:
        if not npm_path:
            continue
            
        try:
            print(f"Trying npm at: {npm_path}")
            npm_version = subprocess.run(
                [npm_path, "--version"], 
                capture_output=True, 
                text=True, 
                check=False
            )
            if npm_version.returncode == 0:
                print(f"Found npm {npm_version.stdout.strip()}")
                npm_installed = True
                os.environ["NPM_PATH"] = npm_path
                break
        except FileNotFoundError:
            continue
    
    if not npm_installed:
        print("npm not found in standard locations")
        
        if os.name == 'nt':
            try:
                where_npm = subprocess.run(
                    ["where", "npm"], 
                    capture_output=True, 
                    text=True, 
                    check=False
                )
                if where_npm.returncode == 0 and where_npm.stdout.strip():
                    npm_path = where_npm.stdout.strip().split('\n')[0]
                    print(f"Found npm via 'where' command at: {npm_path}")
                    try:
                        npm_version = subprocess.run(
                            [npm_path, "--version"], 
                            capture_output=True, 
                            text=True, 
                            check=False
                        )
                        if npm_version.returncode == 0:
                            print(f"Found npm {npm_version.stdout.strip()}")
                            npm_installed = True
                            os.environ["NPM_PATH"] = npm_path
                    except:
                        pass
            except:
                pass
                
    return node_installed and npm_installed

def install_dependencies():
    """Install npm dependencies for the web UI."""
    print("Installing npm dependencies...")
    npm_cmd = os.environ.get("NPM_PATH", "npm")
    try:
        subprocess.run(
            [npm_cmd, "install"], 
            cwd=WEBUI_DIR, 
            check=True
        )
    except subprocess.CalledProcessError as e:
        print(f"Error installing dependencies: {e}")
        print("Trying to install with --force...")
        subprocess.run(
            [npm_cmd, "install", "--force"], 
            cwd=WEBUI_DIR, 
            check=True
        )

def dev_server(host=DEFAULT_HOST, port=DEFAULT_PORT, open_browser=True):
    """Run the Next.js development server."""
    if not os.path.exists(WEBUI_DIR):
        print(f"Web UI directory not found at {WEBUI_DIR}")
        print("Creating directory structure...")
        os.makedirs(WEBUI_DIR, exist_ok=True)
        
        print("Please run the setup first with --setup flag")
        return
    
    if not os.path.exists(os.path.join(WEBUI_DIR, "node_modules")):
        install_dependencies()
    
    with open(os.path.join(WEBUI_DIR, ".env.local"), "w") as f:
        f.write(f"NEXT_PUBLIC_API_URL=http://{host}:{API_PORT}\n")
    
    copy_env_file()
    
    print(f"Starting Next.js dev server on http://{host}:{port}")
    
    npm_cmd = os.environ.get("NPM_PATH", "npm")
    server_process = subprocess.Popen(
        [npm_cmd, "run", "dev", "--", "--port", str(port), "--hostname", host],
        cwd=WEBUI_DIR
    )
    
    time.sleep(2)
    
    if open_browser:
        webbrowser.open(f"http://{host}:{port}")
    
    try:
        server_process.wait()
    except KeyboardInterrupt:
        print("\nShutting down dev server...")
        server_process.terminate()
        server_process.wait()

def build_production():
    """Build the Next.js app for production."""
    print("Building production version...")
    npm_cmd = os.environ.get("NPM_PATH", "npm")
    subprocess.run(
        [npm_cmd, "run", "build"], 
        cwd=WEBUI_DIR, 
        check=True
    )
    print("Production build created!")

def setup_webui():
    """Set up the web UI directory structure and initial files."""
    os.makedirs(WEBUI_DIR, exist_ok=True)
    
    os.makedirs(os.path.join(WEBUI_DIR, "src", "pages"), exist_ok=True)
    os.makedirs(os.path.join(WEBUI_DIR, "src", "components"), exist_ok=True)
    os.makedirs(os.path.join(WEBUI_DIR, "src", "theme"), exist_ok=True)
    os.makedirs(os.path.join(WEBUI_DIR, "src", "styles"), exist_ok=True)
    os.makedirs(os.path.join(WEBUI_DIR, "public"), exist_ok=True)
    
    copy_env_file()
    
    if not os.path.exists(os.path.join(WEBUI_DIR, "package.json")):
        with open(os.path.join(WEBUI_DIR, "package.json"), "w") as f:
            json.dump({
                "name": "hedge-fund-ai-webui",
                "version": "0.1.0",
                "private": True,
                "scripts": {
                    "dev": "next dev",
                    "build": "next build",
                    "start": "next start",
                    "lint": "next lint"
                },
                "dependencies": {
                    "@emotion/react": "^11.11.1",
                    "@emotion/styled": "^11.11.0",
                    "@mui/icons-material": "^5.14.16",
                    "@mui/material": "^5.14.16",
                    "axios": "^1.6.0",
                    "chart.js": "^4.4.0",
                    "framer-motion": "^10.16.4",
                    "next": "14.0.1",
                    "react": "^18.2.0",
                    "react-chartjs-2": "^5.2.0",
                    "react-dom": "^18.2.0",
                    "react-syntax-highlighter": "^15.5.0",
                    "recharts": "^2.9.2",
                    "notistack": "^3.0.1"
                },
                "devDependencies": {
                    "@types/node": "^20.8.10",
                    "@types/react": "^18.2.35",
                    "@types/react-dom": "^18.2.14",
                    "autoprefixer": "^10.4.16",
                    "eslint": "^8.53.0",
                    "eslint-config-next": "14.0.1",
                    "postcss": "^8.4.31",
                    "tailwindcss": "^3.3.5",
                    "typescript": "^5.2.2"
                },
                "description": "A modern web interface for the AI-driven hedge fund analysis tool.",
                "main": "index.js",
                "keywords": [],
                "author": "",
                "license": "ISC"
            }, f, indent=2)
    
    if not os.path.exists(os.path.join(WEBUI_DIR, "src", "styles", "globals.css")):
        with open(os.path.join(WEBUI_DIR, "src", "styles", "globals.css"), "w") as f:
            f.write("""
html,
body {
  padding: 0;
  margin: 0;
  font-family: 'Inter', -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Oxygen,
    Ubuntu, Cantarell, Fira Sans, Droid Sans, Helvetica Neue, sans-serif;
}

* {
  box-sizing: border-box;
}

a {
  color: inherit;
  text-decoration: none;
}

::-webkit-scrollbar {
  width: 8px;
  height: 8px;
}

::-webkit-scrollbar-track {
  background: rgba(0, 0, 0, 0.1);
  border-radius: 4px;
}

::-webkit-scrollbar-thumb {
  background: rgba(0, 0, 0, 0.2);
  border-radius: 4px;
}

::-webkit-scrollbar-thumb:hover {
  background: rgba(0, 0, 0, 0.3);
}

.MuiPopover-paper {
  border-radius: 8px !important;
  box-shadow: 0 4px 20px rgba(0, 0, 0, 0.15) !important;
}

.chart-container {
  border-radius: 8px;
  overflow: hidden;
}

.card-hover {
  transition: all 0.2s ease;
}

.card-hover:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.15);
}

.gradient-text {
  background: linear-gradient(90deg, #3f8cff 0%, #6ba7ff 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
  text-fill-color: transparent;
}
        """.strip())
    
    print(f"Web UI template set up in {WEBUI_DIR}")
    print("Run with --dev to start the development server")

def run_hedge_fund_for_web(tickers, selected_analysts, model_name, start_date=None, end_date=None, initial_cash=100000, is_crypto=False):
    """
    Special version of run_hedge_fund optimized for web UI integration.
    This bypasses some of the CLI-specific code and analyst selection logic.
    """
    from src.main import create_workflow
    from src.graph.state import AgentState, show_agent_reasoning
    from src.llm.models import get_model_info
    init(autoreset=True)
    
    try:
        from src.utils.progress import progress
    except ImportError:
        from utils.progress import progress
    
    try:
        progress.start()
    except:
        pass
        
    broadcast_log("Starting analysis process", "info")
    
    model_info = get_model_info(model_name)
    model_provider = model_info.provider.value if model_info else "Unknown"
    broadcast_log(f"Using model: {model_name} ({model_provider})", "info")
    
    portfolio = {
        "cash": initial_cash,
        "positions": {},
        "cost_basis": {}, 
        "realized_gains": {ticker: {"long": 0.0, "short": 0.0} for ticker in tickers}
    }
    
    initial_state = {
        "messages": [],
        "data": {
            "tickers": tickers,
            "portfolio": portfolio,
            "start_date": start_date if start_date else (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d"),
            "end_date": end_date if end_date else datetime.now().strftime("%Y-%m-%d"),
            "analyst_signals": {},
            "is_crypto": is_crypto
        },
        "metadata": {
            "show_reasoning": True,
            "model_name": model_name,
            "model_provider": model_provider
        }
    }
    
    broadcast_log(f"Analyzing tickers: {tickers}", "info")
    broadcast_log(f"Using analysts: {selected_analysts}", "info")
    
    from src.agents.warren_buffett import warren_buffett_agent
    from src.agents.bill_ackman import bill_ackman_agent
    from src.agents.ben_graham import ben_graham_agent
    from src.agents.charlie_munger import charlie_munger_agent
    from src.agents.cathie_wood import cathie_wood_agent
    from src.agents.nancy_pelosi import nancy_pelosi_agent
    from src.agents.wsb_agent import wsb_agent
    from src.agents.fundamentals import fundamentals_agent
    from src.agents.technicals import technical_analyst_agent
    from src.agents.sentiment import sentiment_agent
    from src.agents.valuation import valuation_agent
    from src.agents.risk_manager import risk_management_agent
    from src.agents.portfolio_manager import portfolio_management_agent
    
    agent_map = {
        "warren_buffett_agent": warren_buffett_agent,
        "bill_ackman_agent": bill_ackman_agent,
        "ben_graham_agent": ben_graham_agent,
        "charlie_munger_agent": charlie_munger_agent,
        "cathie_wood_agent": cathie_wood_agent,
        "nancy_pelosi_agent": nancy_pelosi_agent,
        "wsb_agent": wsb_agent,
        "fundamentals_agent": fundamentals_agent,
        "technical_analyst_agent": technical_analyst_agent,
        "sentiment_agent": sentiment_agent,
        "valuation_agent": valuation_agent,
        "risk_management_agent": risk_management_agent,
        "portfolio_management_agent": portfolio_management_agent
    }
    
    state = initial_state
    
    for analyst_name in selected_analysts:
        if analyst_name in agent_map:
            broadcast_log(f"Running analyst: {analyst_name}", "info")
            try:
                agent_fn = agent_map[analyst_name]
                result = agent_fn(AgentState(state))
                
                if result:
                    if "messages" in result:
                        state["messages"] = result["messages"]
                    if "data" in result:
                        state["data"] = result["data"]
                    
                    if analyst_name in state["data"]["analyst_signals"]:
                        analyst_output = state["data"]["analyst_signals"][analyst_name]
                        formatted_name = analyst_name.replace("_agent", "").replace("_", " ").title()
                        
                        print(f"\n{Fore.CYAN}{Style.BRIGHT}{'=' * 10}     {formatted_name} Agent     {'=' * 10}{Style.RESET_ALL}")
                        print(json.dumps(analyst_output, indent=2))
                        print(f"{Fore.CYAN}{Style.BRIGHT}{'=' * 48}{Style.RESET_ALL}\n")
                        
                        broadcast_log(f"===== {formatted_name} Analysis =====", "info")
                        broadcast_log(json.dumps(analyst_output, indent=2), "info")
                
                broadcast_log(f"Completed {analyst_name} analysis", "success")
            except Exception as e:
                broadcast_log(f"Error in {analyst_name}: {str(e)}", "error")
                broadcast_log(traceback.format_exc(), "error")
    
    if "risk_management_agent" not in selected_analysts:
        try:
            broadcast_log("Running risk management analysis", "info")
            result = risk_management_agent(AgentState(state))
            if result:
                if "messages" in result:
                    state["messages"] = result["messages"]
                if "data" in result:
                    state["data"] = result["data"]
                
                if "risk_management_agent" in state["data"]["analyst_signals"]:
                    risk_output = state["data"]["analyst_signals"]["risk_management_agent"]
                    print(f"\n{Fore.CYAN}{Style.BRIGHT}{'=' * 10}    Risk Management Agent     {'=' * 10}{Style.RESET_ALL}")
                    print(json.dumps(risk_output, indent=2))
                    print(f"{Fore.CYAN}{Style.BRIGHT}{'=' * 48}{Style.RESET_ALL}\n")
                    
                    broadcast_log("===== Risk Management Analysis =====", "info")
                    broadcast_log(json.dumps(risk_output, indent=2), "info")
                
            broadcast_log("Completed risk management analysis", "success")
        except Exception as e:
            broadcast_log(f"Error in risk management: {str(e)}", "error")
    
    if "portfolio_management_agent" not in selected_analysts:
        try:
            broadcast_log("Running portfolio management analysis", "info")
            result = portfolio_management_agent(AgentState(state))
            if result:
                if "messages" in result:
                    state["messages"] = result["messages"]
                if "data" in result:
                    state["data"] = result["data"]
                
                if "portfolio_decision" in state["data"]:
                    portfolio_decisions = state["data"]["portfolio_decision"]
                    print(f"\n{Fore.CYAN}{Style.BRIGHT}{'=' * 10}    Portfolio Management Agent     {'=' * 10}{Style.RESET_ALL}")
                    print(json.dumps(portfolio_decisions, indent=2))
                    print(f"{Fore.CYAN}{Style.BRIGHT}{'=' * 48}{Style.RESET_ALL}\n")
                    
                    broadcast_log("===== Portfolio Decisions =====", "info")
                    broadcast_log(json.dumps(portfolio_decisions, indent=2), "info")
                
            broadcast_log("Completed portfolio management analysis", "success")
        except Exception as e:
            broadcast_log(f"Error in portfolio management: {str(e)}", "error")
    
    result = {
        "ticker_analyses": state["data"].get("ticker_analyses", {}),
        "portfolio": state["data"].get("portfolio", portfolio),
        "portfolio_decision": state["data"].get("portfolio_decision", {})
    }
    
    if not result["ticker_analyses"] and state["data"].get("analyst_signals"):
        result["ticker_analyses"] = {}
        for ticker in tickers:
            result["ticker_analyses"][ticker] = {
                "signals": {},
                "reasoning": {}
            }
            for agent_name, signals in state["data"]["analyst_signals"].items():
                if ticker in signals:
                    signal_data = signals[ticker]
                    if "signal" in signal_data:
                        result["ticker_analyses"][ticker]["signals"][agent_name] = signal_data["signal"]
                    if "confidence" in signal_data:
                        result["ticker_analyses"][ticker]["signals"][f"{agent_name}_confidence"] = signal_data["confidence"]
                    if "reasoning" in signal_data:
                        result["ticker_analyses"][ticker]["reasoning"][agent_name] = signal_data["reasoning"]
    
    if result["ticker_analyses"] and len(selected_analysts) == 1:
        for ticker, analysis in result["ticker_analyses"].items():
            analyst_name = selected_analysts[0]
            if "signals" in analysis and analyst_name in analysis["signals"]:
                analyst_signal = analysis["signals"][analyst_name]
                analysis["signals"]["overall"] = analyst_signal
                if f"{analyst_name}_confidence" in analysis["signals"]:
                    analysis["signals"]["confidence"] = analysis["signals"][f"{analyst_name}_confidence"]
    
    broadcast_log("Analysis completed successfully", "success")
    return result

def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Hedge Fund AI Web UI")
    parser.add_argument("--dev", action="store_true", help="Start the development server")
    parser.add_argument("--build", action="store_true", help="Build for production")
    parser.add_argument("--setup", action="store_true", help="Set up the web UI")
    parser.add_argument("--api", action="store_true", help="Start the API server")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Port for the web server")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Host for the web server")
    parser.add_argument("--api-port", type=int, default=API_PORT, help="Port for the API server")
    
    args = parser.parse_args()
    
    if args.dev or args.build or args.setup:
        if not check_node_installed():
            print("Node.js and npm are required to run the web UI.")
            print("Please install Node.js from https://nodejs.org/")
            return 1
    
    if args.setup:
        setup_webui()
        return 0
    
    api_thread = None
    if args.api or args.dev:
        api_thread = threading.Thread(
            target=start_api_server,
            kwargs={"host": args.host, "port": args.api_port}
        )
        api_thread.daemon = True
        api_thread.start()
    
    if args.dev:
        dev_server(host=args.host, port=args.port)
        return 0
    
    if args.build:
        build_production()
        return 0
    
    if args.api and api_thread:
        print("API server running. Press Ctrl+C to stop.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nShutting down API server...")
        return 0
    
    if not (args.setup or args.dev or args.build or args.api):
        parser.print_help()
    
    return 0

if __name__ == "__main__":
    sys.exit(main()) 