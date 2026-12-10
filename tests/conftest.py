import pytest


@pytest.fixture(autouse=True)
def no_sec_lookups(monkeypatch):
    """Past-date statement fetches ask the SEC for filing dates; tests must stay offline."""
    import tools.api

    monkeypatch.setattr(tools.api, "is_public", lambda ticker, period_end, as_of: None)
