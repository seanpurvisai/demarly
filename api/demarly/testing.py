"""Helpers for tests. Import from test code only.

    with override_service("demarly.features.knowledge.service.search", fake_search):
        ...                                   # services.call(...) and module attribute access see the fake

    ctx = make_mcp_context(tenant_id, link_id=link["id"], scopes=["kb:read"])
    result = await kb_search(ctx, KbSearchArgs(query="pricing"))

    with override_adapter("mailbox", FakeAdapter()): ...
    with isolated_registries(): ...           # tools, jobs, recurring tasks and adapters registered inside vanish after

The pytest fixtures (`db`, `app`, `client`, `tenant`, `other_tenant`, `make_link`, `make_token`, ...)
live in `api/tests/conftest.py`.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID, uuid4

from demarly import jobs
from demarly.adapters import base as adapters_base
from demarly.core import services
from demarly.core.links import LinkContext
from demarly.mcp import registry as mcp_registry
from demarly.mcp.registry import McpContext

_MISSING = object()


@contextmanager
def override_service(path: str, fake: Any) -> Iterator[Any]:
    """Replace a cross-feature function for the duration of the block.

    Works whether or not the real module exists yet. Code that reaches the function through
    `demarly.core.services` or through its module (`service.search(...)`) sees the fake. Code that
    did `from module import search` at import time holds its own reference and does not; use one of
    the first two styles for cross-feature calls.
    """
    module_path, _, attribute = path.rpartition(".")
    if not module_path or not attribute:
        raise ValueError(f"not a dotted path to a function: {path!r}")
    previous_override = services._OVERRIDES.get(path, _MISSING)
    services._OVERRIDES[path] = fake

    module = sys.modules.get(module_path)
    if module is None and services._module_exists(module_path):
        module = importlib.import_module(module_path)
    previous_attr = getattr(module, attribute, _MISSING) if module is not None else _MISSING
    if module is not None:
        setattr(module, attribute, fake)
    try:
        yield fake
    finally:
        if previous_override is _MISSING:
            services._OVERRIDES.pop(path, None)
        else:
            services._OVERRIDES[path] = previous_override
        if module is not None:
            if previous_attr is _MISSING:
                delattr(module, attribute)
            else:
                setattr(module, attribute, previous_attr)


@contextmanager
def override_adapter(adapter_type: str, adapter: Any) -> Iterator[Any]:
    """Register `adapter` under `adapter_type` for the block, replacing any real one."""
    previous = adapters_base._ADAPTERS.get(adapter_type, _MISSING)
    adapters_base._ADAPTERS[adapter_type] = adapter
    try:
        yield adapter
    finally:
        if previous is _MISSING:
            adapters_base._ADAPTERS.pop(adapter_type, None)
        else:
            adapters_base._ADAPTERS[adapter_type] = previous


@contextmanager
def isolated_registries() -> Iterator[None]:
    """Snapshot the tool, job, recurring-task and adapter registries; restore them on exit."""
    registries: list[dict[Any, Any]] = [
        mcp_registry._TOOLS,
        jobs._HANDLERS,
        jobs._RECURRING,
        adapters_base._ADAPTERS,
    ]
    snapshots = [dict(r) for r in registries]
    try:
        yield
    finally:
        for registry, snapshot in zip(registries, snapshots, strict=True):
            registry.clear()
            registry.update(snapshot)


def make_link_context(
    tenant_id: UUID,
    *,
    link_id: UUID | None = None,
    scopes: Iterable[str] = (),
    public_id: str = "lnk_test",
    kind: str = "custom",
    token_id: UUID | None = None,
) -> LinkContext:
    """A `LinkContext` without touching the database. For rows that reference the link, create a
    real one with the `make_link` fixture and pass its id."""
    return LinkContext(
        tenant_id=tenant_id,
        link_id=link_id or uuid4(),
        public_id=public_id,
        kind=kind,
        scopes=frozenset(scopes),
        token_id=token_id,
    )


def make_mcp_context(tenant_id: UUID, *, request_id: str = "req_test", **link_fields: Any) -> McpContext:
    """An `McpContext` for calling tool handlers directly. Keyword arguments as `make_link_context`."""
    return McpContext(link=make_link_context(tenant_id, **link_fields), request_id=request_id)
