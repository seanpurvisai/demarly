"""Fixtures for the Desk tests. They live in tests/handoffs/fixtures.py; pytest finds them here by name."""

from __future__ import annotations

import pytest

from demarly.core import services
from tests.handoffs.fixtures import (  # noqa: F401
    agent,
    hub,
    link,
    mailbox_adapter,
    new_agent,
    status_calls,
    thread,
)


@pytest.fixture(autouse=True)
def without_optional_router(monkeypatch):
    """Exercise the built-in fallback unless a test explicitly supplies a routing hook."""
    module_exists = services._module_exists
    monkeypatch.setattr(
        services, "_module_exists", lambda path: path != "demarly.features.desk.routing" and module_exists(path)
    )
