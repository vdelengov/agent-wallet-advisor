import pytest

from agent_wallet_advisor import rewards


@pytest.fixture(autouse=True)
def no_pinned_today(monkeypatch):
    """A shell that sets AGENT_WALLET_TODAY must not change test results."""
    monkeypatch.delenv(rewards.TODAY_ENV, raising=False)
