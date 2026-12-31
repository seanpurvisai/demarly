"""Agent adapter contract: how Demarly sends a handoff to an agent it does not run.

Ported in spirit from Paperclip's `ServerAdapterModule` (packages/adapter-utils/src/types.ts) and
trimmed. Three ideas are kept exactly:

* One `dispatch` call is one attempt. Progress flows through `on_event` / `on_usage`; cancellation
  through `ctx.cancel`.
* Capabilities are declared, so the UI and router degrade honestly when an adapter cannot wake,
  stream, cancel, report cost, keep a session or ask a question.
* Events are normalised: Paperclip's `TranscriptEntry` kinds plus `state` for lifecycle changes.

    @register_adapter
    class MailboxAdapter:
        type = "mailbox"
        capabilities = AdapterCapabilities(can_wake=True, can_stream=False, can_cancel=False,
                                           reports_cost=False, keeps_session=False, can_ask=True)
        def config_schema(self) -> list[ConfigField]: ...
        async def test(self, ctx: AdapterTestContext) -> AdapterTestResult: ...
        async def dispatch(self, ctx: DispatchContext) -> DispatchResult: ...
        async def stop(self, ctx: StopContext) -> StopResult: ...

Concrete adapters live in `demarly/adapters/<type>.py`; `main.py` imports every module in this
package at startup. Asking for a type that is not registered raises: there is no fallback adapter.
Outbound HTTP goes through `demarly.net.safe_client()`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID

ADAPTER_TYPES: tuple[str, ...] = ("mailbox", "runs_http", "openclaw_gateway", "bridge")

# Paperclip TranscriptEntry kinds used on the wire, plus `state`.
EVENT_KINDS: tuple[str, ...] = (
    "assistant",  # {"text": str, "delta": bool?}
    "thinking",  # {"text": str, "delta": bool?}
    "tool_call",  # {"name": str, "input": any, "tool_use_id": str?}
    "tool_result",  # {"tool_use_id": str, "content": str, "is_error": bool}
    "result",  # {"text": str, "is_error": bool, ...}
    "system",  # {"text": str}
    "stderr",  # {"text": str}
    "state",  # {"state": <handoff state>, "reason": str?}
)

CostStatus = Literal["reported", "estimated", "unknown"]
DispatchOutcome = Literal["sent", "done", "failed", "cancelled"]
FieldType = Literal["text", "url", "secret", "textarea", "number", "toggle", "select"]


@dataclass(frozen=True)
class AdapterCapabilities:
    can_wake: bool  # can nudge the agent (webhook, API call) rather than wait for it to poll
    can_stream: bool  # emits events while the agent works
    can_cancel: bool  # stop() can actually stop the remote run
    reports_cost: bool  # reports usage or cost
    keeps_session: bool  # follow-ups continue the same remote conversation
    can_ask: bool  # the agent can ask the user a question mid-handoff

    def to_dict(self) -> dict[str, bool]:
        return asdict(self)


@dataclass(frozen=True)
class ConfigOption:
    value: str
    label: str


@dataclass(frozen=True)
class ConfigField:
    """One field of the connect form. `secret=True` values are stored with `demarly.secrets`
    under `agent/<agent id>/<key>` and reach the adapter in `ctx.secrets[key]`; every other value
    is stored in `agents.adapter_config[key]`."""

    key: str
    label: str
    type: FieldType = "text"
    required: bool = False
    secret: bool = False
    default: Any = None
    hint: str = ""
    placeholder: str = ""
    options: tuple[ConfigOption, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Usage:
    """What an adapter learned about spend. Missing values stay None; missing is not zero."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    cost_usd: Decimal | None = None
    cost_status: CostStatus = "unknown"
    model: str | None = None
    provider: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


OnEvent = Callable[[str, dict[str, Any]], Awaitable[None]]
OnUsage = Callable[[Usage], Awaitable[None]]


class AnswerQuestion(Protocol):
    async def __call__(self, question: str, *, gate: str, request_id: str | None) -> str | bool | None: ...


async def _ignore_event(kind: str, data: dict[str, Any]) -> None:
    return None


async def _ignore_usage(usage: Usage) -> None:
    return None


@dataclass
class AdapterTestContext:
    tenant_id: UUID
    config: dict[str, Any]
    secrets: dict[str, str] = field(default_factory=dict)
    agent: dict[str, Any] | None = None  # None while the connect form is still open
    link: dict[str, Any] | None = None


@dataclass(frozen=True)
class AdapterCheck:
    name: str
    ok: bool
    message: str = ""


@dataclass(frozen=True)
class AdapterTestResult:
    ok: bool
    message: str
    checks: tuple[AdapterCheck, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class DispatchContext:
    tenant_id: UUID
    handoff: dict[str, Any]  # the handoffs row
    agent: dict[str, Any]  # the agents row
    link: dict[str, Any] | None  # the agent_links row, when the agent sits behind a link
    config: dict[str, Any]  # agents.adapter_config
    secrets: dict[str, str] = field(default_factory=dict)  # decrypted adapter secrets
    session_id: str | None = None  # remote session from the previous handoff in this thread
    on_event: OnEvent = _ignore_event  # await ctx.on_event("assistant", {"text": "..."})
    on_usage: OnUsage = _ignore_usage
    cancel: asyncio.Event = field(default_factory=asyncio.Event)  # set when the user asks to stop
    attempt: int = 1
    answer_question: AnswerQuestion | None = None  # wait for the answer to the last needs_input event
    # True when the endpoint owns the stop, False when dispatch must send it, None once settled.
    stop_in_progress: Callable[[], Awaitable[bool | None]] | None = None


@dataclass(frozen=True)
class DispatchResult:
    """Outcome of one attempt.

    * `sent`: handed over; the result arrives later through the MCP endpoint (mailbox). `delivered`
      says whether a wake was confirmed (True), refused (False) or unknown (None). Unknown sends
      are never replayed automatically.
    * `done` / `failed` / `cancelled`: for direct runs, `delivered=False` means the run was
      definitively never submitted or accepted. A missing run ID alone is inconclusive.
    """

    outcome: DispatchOutcome
    output: dict[str, Any] | None = None  # final result, e.g. {"text": "..."}
    error: str | None = None
    error_code: str | None = None
    retryable: bool = False  # True only when it is certain nothing reached the agent
    delivered: bool | None = None
    remote_id: str | None = None  # the remote run id, if any
    session_id: str | None = None  # store for follow-ups when the adapter keeps sessions
    usage: Usage | None = None
    remote_ended: bool = False  # terminal status observed, even when cancellation was not confirmed


@dataclass
class StopContext:
    tenant_id: UUID
    handoff: dict[str, Any]
    agent: dict[str, Any]
    link: dict[str, Any] | None
    config: dict[str, Any]
    secrets: dict[str, str] = field(default_factory=dict)
    session_id: str | None = None
    remote_id: str | None = None


@dataclass(frozen=True)
class StopResult:
    confirmed: bool  # True only when the remote side acknowledged the stop
    message: str = ""
    remote_ended: bool = False  # separate from whether a stop caused the run to end


@runtime_checkable
class AgentAdapter(Protocol):
    type: str
    capabilities: AdapterCapabilities

    def config_schema(self) -> list[ConfigField]: ...  # drives the connect form

    async def test(self, ctx: AdapterTestContext) -> AdapterTestResult: ...

    async def dispatch(self, ctx: DispatchContext) -> DispatchResult: ...  # one call = one attempt

    async def stop(self, ctx: StopContext) -> StopResult: ...  # best effort; result says confirmed or not


class UnknownAdapterError(LookupError):
    def __init__(self, adapter_type: str) -> None:
        known = ", ".join(sorted(_ADAPTERS)) or "none"
        super().__init__(f"No adapter is registered for type {adapter_type!r} (registered: {known}).")
        self.adapter_type = adapter_type


_ADAPTERS: dict[str, AgentAdapter] = {}


def register_adapter[T](adapter: T) -> T:
    """Register an adapter. Use as a class decorator (the class is instantiated with no arguments)
    or call it with an instance. Returns what it was given."""
    instance = adapter() if isinstance(adapter, type) else adapter
    adapter_type = getattr(instance, "type", None)
    if not isinstance(adapter_type, str) or not adapter_type:
        raise TypeError("an adapter needs a non-empty string attribute `type`")
    if not isinstance(getattr(instance, "capabilities", None), AdapterCapabilities):
        raise TypeError(f"adapter {adapter_type!r} needs `capabilities: AdapterCapabilities`")
    for method in ("config_schema", "test", "dispatch", "stop"):
        if not callable(getattr(instance, method, None)):
            raise TypeError(f"adapter {adapter_type!r} is missing `{method}`")
    existing = _ADAPTERS.get(adapter_type)
    if existing is not None and (type(existing).__module__, type(existing).__qualname__) != (
        type(instance).__module__,
        type(instance).__qualname__,
    ):
        raise ValueError(f"adapter type {adapter_type!r} is already registered by {type(existing).__qualname__}")
    _ADAPTERS[adapter_type] = instance
    return adapter


def get_adapter(adapter_type: str) -> AgentAdapter:
    """The adapter for a type. Raises `UnknownAdapterError`; never falls back to another adapter."""
    try:
        return _ADAPTERS[adapter_type]
    except KeyError:
        raise UnknownAdapterError(adapter_type) from None


def registered_adapters() -> dict[str, AgentAdapter]:
    return dict(_ADAPTERS)


def adapter_capabilities(adapter_type: str) -> AdapterCapabilities | None:
    """Capabilities for an agent card; None when the adapter is not installed in this build."""
    adapter = _ADAPTERS.get(adapter_type)
    return adapter.capabilities if adapter is not None else None
