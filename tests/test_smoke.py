"""Offline checks that survive a dependency bump: everything imports, and the agent graph compiles."""

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

MODULES = sorted(
    ".".join(path.relative_to(ROOT / "src").with_suffix("").parts)
    for path in (ROOT / "src").rglob("*.py")
    if path.name != "__init__.py"
)


@pytest.mark.parametrize("module", MODULES + ["webui"])
def test_module_imports(module):
    importlib.import_module(module)


def test_agent_graph_compiles():
    from main import create_workflow

    create_workflow(["technical_analyst", "warren_buffett"]).compile()


def test_crypto_ticker_is_normalised_for_yahoo(monkeypatch):
    from tools import api

    seen = []
    monkeypatch.setattr(api, "get_prices", lambda symbol, start, end: seen.append(symbol) or [])

    for ticker in ("btc", "BTC-USD", "eth/usd"):
        api.get_crypto_prices(ticker, "2026-01-01", "2026-01-31")

    assert seen == ["BTC-USD", "BTC-USD", "ETH-USD"]


def test_every_listed_model_has_a_known_provider():
    from llm.models import AVAILABLE_MODELS, ModelProvider

    assert AVAILABLE_MODELS
    assert all(isinstance(model.provider, ModelProvider) for model in AVAILABLE_MODELS)
