"""The handoff state machine and its clocks. No I/O here."""

from __future__ import annotations

from datetime import timedelta

QUEUED = "queued"
SENT = "sent"
ACCEPTED = "accepted"
WORKING = "working"
NEEDS_INPUT = "needs_input"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"
STOP_REQUESTED = "stop_requested"
EXPIRED = "expired"

STATES: tuple[str, ...] = (
    QUEUED,
    SENT,
    ACCEPTED,
    WORKING,
    NEEDS_INPUT,
    DONE,
    FAILED,
    CANCELLED,
    STOP_REQUESTED,
    EXPIRED,
)
TERMINAL_STATES: frozenset[str] = frozenset({DONE, FAILED, CANCELLED, EXPIRED})
OPEN_STATES: frozenset[str] = frozenset(STATES) - TERMINAL_STATES
# States that occupy one of the agent's slots. A remote run may also hold its transport
# while a stop is pending (see dispatch._occupying and vps_connector.runs.poll).
ACTIVE_STATES: frozenset[str] = frozenset({SENT, ACCEPTED, WORKING, NEEDS_INPUT})
# States in which the agent is holding the work (for the agent's `working` status).
HELD_STATES: frozenset[str] = frozenset({ACCEPTED, WORKING})

# Every legal move. Anything else is rejected. Terminal states have no way out.
TRANSITIONS: dict[str, frozenset[str]] = {
    QUEUED: frozenset({SENT, FAILED, CANCELLED, STOP_REQUESTED}),
    SENT: frozenset({ACCEPTED, QUEUED, FAILED, CANCELLED, STOP_REQUESTED, EXPIRED}),
    ACCEPTED: frozenset({WORKING, NEEDS_INPUT, DONE, FAILED, STOP_REQUESTED, EXPIRED}),
    WORKING: frozenset({NEEDS_INPUT, DONE, FAILED, STOP_REQUESTED, EXPIRED}),
    NEEDS_INPUT: frozenset({WORKING, DONE, FAILED, STOP_REQUESTED, EXPIRED}),
    STOP_REQUESTED: frozenset({CANCELLED}),
    DONE: frozenset(),
    FAILED: frozenset(),
    CANCELLED: frozenset(),
    EXPIRED: frozenset(),
}

# The forward path an agent's own calls walk; `advance` moves along it one legal step at a time.
FORWARD_CHAIN: tuple[str, ...] = (QUEUED, SENT, ACCEPTED, WORKING)

# Mailbox specification (docs/ARCHITECTURE.md).
ACCEPT_WINDOW = timedelta(minutes=10)  # sent -> must be accepted, else requeued once, then expired
LEASE_DURATION = timedelta(hours=2)  # held by an accepted handoff, renewed by progress
LEASE_CAP = timedelta(hours=24)  # renewals stop here
STOP_ACK_WINDOW = timedelta(minutes=10)  # stop_requested -> cancelled when the agent stays silent
MAX_REQUEUES = 1
DISPATCH_STALE_AFTER = timedelta(minutes=5)  # a dispatch claim with no live job behind it
MAX_DISPATCH_ATTEMPTS = 3  # retries happen only when it is certain nothing reached the agent
DEFAULT_MAX_ACTIVE = 1  # handoffs an agent works on at once; agents.adapter_config.max_active_handoffs

# handoff_events.kind. The first group is what adapters emit (Paperclip's TranscriptEntry kinds);
# `state` is written by the engine for every transition; the rest are engine-side records.
ADAPTER_EVENT_KINDS: frozenset[str] = frozenset(
    {"assistant", "thinking", "tool_call", "tool_result", "result", "system", "stderr"}
)
ENGINE_EVENT_KINDS: frozenset[str] = frozenset({"state", "question", "answer", "follow_up", "usage", "note"})
EVENT_KINDS: frozenset[str] = ADAPTER_EVENT_KINDS | ENGINE_EVENT_KINDS | {"approval"}


def is_legal(from_state: str, to_state: str) -> bool:
    return to_state in TRANSITIONS.get(from_state, frozenset())
