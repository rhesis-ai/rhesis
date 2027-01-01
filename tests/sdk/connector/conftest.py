"""Pytest configuration for connector tests."""

import asyncio

import pytest

from rhesis.sdk.connector import run_sync


@pytest.fixture(autouse=True)
def set_connector_env_vars(monkeypatch):
    """Set environment variables for connector tests."""
    monkeypatch.setenv("RHESIS_API_KEY", "rh-test-token")
    monkeypatch.setenv("RHESIS_PROJECT_ID", "test-project-id")
    monkeypatch.setenv("RHESIS_ENVIRONMENT", "test")


class Framework:
    """An agent framework: async ``run``, and ``run_sync`` on the event loop of its thread."""

    def __init__(self, work):
        self.work = work

    async def run(self, message):
        return await self.work(message)

    def run_sync(self, message):
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        return loop.run_until_complete(self.run(message))


@pytest.fixture
def framework(monkeypatch):
    monkeypatch.setattr(run_sync, "_FRAMEWORKS", ((__name__, "Framework"),))
    monkeypatch.setattr(Framework, "run_sync", Framework.run_sync)  # restored afterwards
