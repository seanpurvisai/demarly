"""Adapter contract and registry."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from demarly.adapters import base
from demarly.adapters.base import (
    AdapterCapabilities,
    AdapterTestContext,
    AdapterTestResult,
    AgentAdapter,
    ConfigField,
    DispatchContext,
    DispatchResult,
    StopContext,
    StopResult,
    UnknownAdapterError,
    Usage,
    get_adapter,
    register_adapter,
)
from demarly.testing import isolated_registries, override_adapter


@pytest.fixture(autouse=True)
def _isolated():
    with isolated_registries():
        yield


class EchoAdapter:
    type = "test_echo"
    capabilities = AdapterCapabilities(
        can_wake=True, can_stream=True, can_cancel=True, reports_cost=True, keeps_session=True, can_ask=False
    )

    def config_schema(self) -> list[ConfigField]:
        return [
            ConfigField(key="base_url", label="Gateway URL", type="url", required=True),
            ConfigField(key="api_key", label="API key", type="secret", secret=True),
        ]

    async def test(self, ctx: AdapterTestContext) -> AdapterTestResult:
        return AdapterTestResult(ok=bool(ctx.config.get("base_url")), message="checked")

    async def dispatch(self, ctx: DispatchContext) -> DispatchResult:
        await ctx.on_event("state", {"state": "working"})
        await ctx.on_event("assistant", {"text": f"echo: {ctx.handoff['brief']}"})
        usage = Usage(input_tokens=10, output_tokens=5, cost_status="reported")
        await ctx.on_usage(usage)
        if ctx.cancel.is_set():
            return DispatchResult(outcome="cancelled")
        return DispatchResult(outcome="done", output={"text": "ok"}, session_id="sess-1", usage=usage)

    async def stop(self, ctx: StopContext) -> StopResult:
        return StopResult(confirmed=True, message="stopped")


def test_unknown_adapter_type_raises_instead_of_falling_back():
    with pytest.raises(UnknownAdapterError, match="telepathy"):
        get_adapter("telepathy")
    assert issubclass(UnknownAdapterError, LookupError)
    assert base.adapter_capabilities("telepathy") is None


def test_register_as_class_decorator_and_lookup():
    returned = register_adapter(EchoAdapter)
    assert returned is EchoAdapter
    adapter = get_adapter(EchoAdapter.type)
    assert isinstance(adapter, EchoAdapter) and isinstance(adapter, AgentAdapter)
    assert base.adapter_capabilities(EchoAdapter.type).can_cancel is True
    assert adapter.capabilities.to_dict()["can_ask"] is False
    assert EchoAdapter.type in base.registered_adapters()
    register_adapter(EchoAdapter)  # same class again (module re-import): fine
    assert adapter.config_schema()[1].to_dict()["secret"] is True


def test_registration_validates_the_contract():
    class Other(EchoAdapter):
        pass

    register_adapter(EchoAdapter)
    with pytest.raises(ValueError, match="already registered"):
        register_adapter(Other)

    class NoType(EchoAdapter):
        type = ""

    class NoCapabilities(EchoAdapter):
        type = "bridge"
        capabilities = {"can_wake": True}

    class NoStop:
        type = "bridge"
        capabilities = EchoAdapter.capabilities
        config_schema = EchoAdapter.config_schema
        test = EchoAdapter.test
        dispatch = EchoAdapter.dispatch

    for broken in (NoType, NoCapabilities, NoStop):
        with pytest.raises(TypeError):
            register_adapter(broken)


async def test_dispatch_contract_end_to_end():
    register_adapter(EchoAdapter)
    events: list[tuple[str, dict]] = []
    usages: list[Usage] = []

    async def on_event(kind: str, data: dict) -> None:
        assert kind in base.EVENT_KINDS
        events.append((kind, data))

    async def on_usage(usage: Usage) -> None:
        usages.append(usage)

    ctx = DispatchContext(
        tenant_id=uuid4(),
        handoff={"id": uuid4(), "brief": "summarise Q3"},
        agent={"id": uuid4(), "name": "Hermes"},
        link=None,
        config={"base_url": "https://agent.example.com"},
        secrets={"api_key": "k"},
        on_event=on_event,
        on_usage=on_usage,
    )
    assert isinstance(ctx.cancel, asyncio.Event) and ctx.session_id is None and ctx.attempt == 1
    assert ctx.answer_question is None
    result = await get_adapter(EchoAdapter.type).dispatch(ctx)
    assert (result.outcome, result.output, result.session_id) == ("done", {"text": "ok"}, "sess-1")
    assert result.retryable is False and result.usage.cost_usd is None
    assert events == [("state", {"state": "working"}), ("assistant", {"text": "echo: summarise Q3"})]
    assert usages[0].input_tokens == 10

    ctx.cancel.set()
    assert (await get_adapter(EchoAdapter.type).dispatch(ctx)).outcome == "cancelled"

    # The callbacks default to no-ops, so a minimal context works.
    quiet = DispatchContext(tenant_id=uuid4(), handoff={"brief": "x"}, agent={}, link=None, config={})
    assert (await EchoAdapter().dispatch(quiet)).outcome == "done"
    test = await EchoAdapter().test(AdapterTestContext(tenant_id=uuid4(), config={}))
    assert test.ok is False
    stop = await EchoAdapter().stop(StopContext(tenant_id=uuid4(), handoff={}, agent={}, link=None, config={}))
    assert stop.confirmed is True


def test_override_adapter_swaps_and_restores():
    register_adapter(EchoAdapter)
    real = get_adapter(EchoAdapter.type)
    fake = object()
    with override_adapter(EchoAdapter.type, fake), override_adapter("test_temporary_adapter", fake):
        assert get_adapter(EchoAdapter.type) is fake and get_adapter("test_temporary_adapter") is fake
    assert get_adapter(EchoAdapter.type) is real
    with pytest.raises(UnknownAdapterError):
        get_adapter("test_temporary_adapter")


def test_vocabularies_match_the_spec():
    assert base.ADAPTER_TYPES == ("mailbox", "runs_http", "openclaw_gateway", "bridge")
    assert set(base.EVENT_KINDS) == {
        "assistant",
        "thinking",
        "tool_call",
        "tool_result",
        "result",
        "system",
        "stderr",
        "state",
    }
