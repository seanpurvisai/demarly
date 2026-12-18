"""override_service and the service locator used for cross-feature calls."""

from __future__ import annotations

import sys
import types
from uuid import uuid4

import pytest

from demarly.core import services
from demarly.testing import make_link_context, make_mcp_context, override_service

PATH = "demarly.features.knowledge_not_built.service.search"


async def test_missing_service_is_reported_clearly():
    assert services.available(PATH) is False
    with pytest.raises(services.ServiceUnavailable, match="does not exist in this build"):
        services.resolve(PATH)
    with pytest.raises(services.ServiceUnavailable):
        await services.call(PATH, uuid4(), "q")
    with pytest.raises(ValueError):
        services.resolve("nodots")


async def test_override_works_before_the_real_module_exists():
    calls = []

    async def fake_search(tenant_id, query, *, limit=8):
        calls.append((tenant_id, query, limit))
        return [{"citation_id": "SRC-01-P01"}]

    tenant = uuid4()
    with override_service(PATH, fake_search) as registered:
        assert registered is fake_search and services.available(PATH)
        assert await services.call(PATH, tenant, "refunds", limit=3) == [{"citation_id": "SRC-01-P01"}]
    assert calls == [(tenant, "refunds", 3)]
    assert services.available(PATH) is False  # restored


async def test_override_patches_an_existing_module_and_restores_it(monkeypatch):
    module = types.ModuleType("demarly.features.fake_real_service")

    async def real(tenant_id):
        return "real"

    module.get_agent = real
    monkeypatch.setitem(sys.modules, module.__name__, module)
    path = f"{module.__name__}.get_agent"
    assert await services.call(path, uuid4()) == "real"

    async def fake(tenant_id):
        return "fake"

    with override_service(path, fake):
        assert await services.call(path, uuid4()) == "fake"
        assert await module.get_agent(uuid4()) == "fake"  # module-attribute callers see it too
        with override_service(path, real):  # nesting restores in order
            assert await services.call(path, uuid4()) == "real"
        assert await services.call(path, uuid4()) == "fake"
    assert module.get_agent is real and await services.call(path, uuid4()) == "real"

    with pytest.raises(services.ServiceUnavailable, match="has no attribute"):
        services.resolve(f"{module.__name__}.missing_function")
    with override_service(f"{module.__name__}.missing_function", fake):
        assert module.missing_function is fake
    assert not hasattr(module, "missing_function")


def test_context_factories():
    tenant, link = uuid4(), uuid4()
    ctx = make_mcp_context(tenant, link_id=link, scopes=["kb:read"], kind="hermes")
    assert (ctx.tenant_id, ctx.link_id, ctx.link.kind, ctx.request_id) == (tenant, link, "hermes", "req_test")
    assert ctx.link.scopes == {"kb:read"} and ctx.link.token_id is None
    assert make_link_context(tenant).link_id != make_link_context(tenant).link_id
