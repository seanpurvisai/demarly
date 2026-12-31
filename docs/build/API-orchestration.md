# Desk and orchestration API

REST paths are relative to `/api` and use the authenticated UI principal. `Id` means UUID and `Time` means ISO 8601 string. A handoff path accepts its UUID or `ho_…` public ID. Thread and agent paths and filters use UUIDs. Lists return arrays unless a wrapper is shown. Errors use `{error: {code, message, details?, request_id?}}`. A missing or foreign resource returns 404 and invalid request parameters return 422.

## Thread and handoff types

```ts
type Id = string;
type Time = string;
type JsonObject = Record<string, unknown>;
type Author = "user" | "orchestrator" | "agent" | "system";
type TerminalState = "done" | "failed" | "cancelled" | "expired";
type HandoffState = "queued" | "sent" | "accepted" | "working" | "needs_input" | "stop_requested" | TerminalState;
type CostStatus = "reported" | "estimated" | "unknown";
type Usage = {
  input_tokens: number | null; output_tokens: number | null; cached_tokens: number | null;
  model: string | null; provider: string | null;
};
interface Thread {
  id: Id; title: string; archived_at: Time | null;
  last_message_seq: number; last_message_at: Time | null; preview: string | null;
  open_handoffs: number; waiting_on_you: number; // waiting_on_you counts needs_input handoffs
  created_by: Id | null; created_at: Time; updated_at: Time;
}
interface Handoff {
  id: Id; public_id: string; number: number; display_id: string; // e.g. HO-0042
  thread_id: Id | null; agent_id: Id | null; agent_name: string | null; link_id: Id | null;
  title: string; brief: string; citations: string[];
  context: JsonObject & {thread_summary?: string; citations?: string[]; citation_titles?: Record<string, string>};
  state: HandoffState; state_version: number; open: boolean; status_note: string | null;
  progress: {text: string; at: Time} | null;
  question: {id: string; text: string; asked_at: Time; answer: string | null; answered_at: Time | null} | null;
  follow_up_count: number; pending_follow_ups: number;
  result: (JsonObject & {summary?: string; citations?: string[]}) | null; error: string | null;
  usage: Usage | null; cost_usd: number | null; cost_status: CostStatus;
  wake: "delivered" | "rejected" | "unknown" | "none" | null;
  lease_expires_at: Time | null; sent_at: Time | null; accepted_at: Time | null;
  finished_at: Time | null; stop_requested_at: Time | null; acknowledged_at: Time | null;
  created_by_type: Author; created_by_id: Id | null; last_event_seq: number;
  created_at: Time; updated_at: Time;
}
type HandoffRef = {handoff_id: Id; handoff: Handoff | null};
type ChoiceData = {reply_to: Id; original_message_id: Id; brief: string;
  candidates: {agent_id: Id; name: string; score: number | null; title: string; where: Agent["where"]; reason: string}[];
  reply_handoffs?: Record<Id, Id>; // agent id → handoff id, when the card asks which open handoff gets a reply
  resolved?: true; agent_id?: Id; handoff_id?: Id; handoff?: Handoff | null};
type ReviewSource = {agent: string; handoff: string; truncated: boolean; includes_brief?: true; brief_truncated?: boolean};
type ReviewRequest = {result_id: Id; agent_id: Id; request_id: Id; text: string; include_brief?: boolean};
type ReviewData = Omit<ReviewRequest, "text"> & {reviewer: string; source: ReviewSource};
type MessageData = {
  user: JsonObject | {review: ReviewData} | (HandoffRef & ({answer_to: string} | {follow_up: true}));
  orchestrator: JsonObject & {reply_to?: Id; notice?: string; citations?: string[];
    handoff_id?: Id; handoff?: Handoff | null};
  handoff: HandoffRef;
  result: HandoffRef & ({outcome: "done"; summary: string; citations: string[]} |
    {outcome: Exclude<TerminalState, "done">; error: string | null});
  question: HandoffRef & {question_id: string; question: string};
  approval: HandoffRef & ApprovalOutcome;
  choice: ChoiceData; // supplied by the installed router
  system: JsonObject & {reply_to?: Id; notice?: string};
};
type Message<K extends keyof MessageData = keyof MessageData> = K extends keyof MessageData ? {
  id: Id; thread_id: Id; seq: number; kind: K; author_type: Author; author_id: Id | null;
  body: string; data: MessageData[K]; created_at: Time;
} : never;
type AdapterEvent = "assistant" | "thinking" | "tool_call" | "tool_result" | "result" | "system" | "stderr";
type ApprovalOutcome = JsonObject & {approval_id?: Id; request_id?: string; kind?: string; status?: string;
  tool?: string | null; result?: unknown; error?: string | null};
type EventData = {
  state: {state: HandoffState; from?: HandoffState; reason?: string; question_id?: string; question?: string; error?: string};
  question: {question_id: string; text: string};
  answer: {question_id: string; text: string};
  follow_up: {id: Id; text: string};
  usage: Usage & {cost_usd: number | null; cost_status: CostStatus};
  approval: ApprovalOutcome;
  note: JsonObject & {kind?: string};
} & Record<AdapterEvent, JsonObject>;
type HandoffEvent<K extends keyof EventData = keyof EventData> = K extends keyof EventData ? {
  id: Id; handoff_id: Id; seq: number; kind: K; data: EventData[K]; created_at: Time;
} : never;
interface NeedsYouItem {
  key: string; kind: "approval" | "question" | "failure"; title: string; detail: string;
  created_at: Time; handoff_id: Id | null; thread_id: Id | null; agent_id: Id | null;
  agent_name: string | null; approval: Approval | null; handoff: Handoff | null;
}
interface NeedsYou {
  items: NeedsYouItem[];
  counts: {approval: number; question: number; failure: number; total: number};
  visible: number; hidden: number;
}
```

`Approval` is defined in [API-wave1.md](API-wave1.md). Ordinary user messages have `{}` for `data`. A normal thread reply routed to an open handoff keeps that original payload; a reply to an agent that has an open handoff, addressed to it by name or selected from a choice, is still that original user message and does not create a second one. Explicit answer and follow-up endpoints add user messages with `answer_to` or `follow_up`, respectively. The fallback supplies `reply_to` and `notice` on orchestrator replies (`unknown_agent`, `empty_brief`, `no_handoffs`, `choose_agent`, `no_router`). A routing error emits a system message with `reply_to` and `notice: "routing_failed"`. A requeue system message includes a `HandoffRef` and `notice: "requeued"`. Hydration adds the current handoff snapshot to any message with a valid `handoff_id`; a replayed historical card may already show a later state.

A reply choice card is a `choice` message whose `data.reply_handoffs` names the open handoff offered for each candidate. Its candidates have `score: null` and a `reason` that repeats the agent's question or the open handoff title. Resolving it delivers the original message to the chosen handoff — as the answer when the agent is waiting, otherwise as a follow-up — instead of creating a new handoff.

The handoff detail and hydrated thread cards include the stored `context`, with the recap and
knowledge citation IDs and titles when available. `citation_titles` maps IDs to the page titles at
handoff creation. Earlier rows can have an empty context.

The first `state` event has only `state: "queued"`. MCP progress records an `assistant` event with `{text, progress: true}`. A late result can add a `result` event with `{summary, late: true, text}`. Adapter event data is supplied by the adapter. Unknown adapter event kinds become `system` with the original `data.kind`.

## REST

| Method and path | Body or query | Response |
|---|---|---|
| `GET /desk/threads` | `archived=false\|true\|all` defaults to `false`, `limit=100` (1–500) | `Thread[]`, most recent activity first |
| `POST /desk/threads` | `{title?: string}` (max 200, default empty) | `201 Thread` |
| `GET /desk/threads/{thread_id}` | | `Thread` |
| `PATCH /desk/threads/{thread_id}` | `{title?: string\|null, archived?: boolean\|null}` (null leaves it alone, title 1–200) | `Thread` |
| `GET /desk/threads/{thread_id}/messages` | `after=0` exclusive, `limit=500` (1–1000) | `Message[]`, increasing `seq` |
| `POST /desk/threads/{thread_id}/messages` | `{text: string}` (1–20,000) | `201 Message`. Routing happens in a job. A blank thread title is filled from the first line. Archived threads return `409 thread_archived`. |
| `POST /desk/threads/{thread_id}/reviews` | `ReviewRequest` (UUIDs, text 1–4,000 characters) | `201 Message` with `kind: "user"` and `data.review`. A ticket follows in this thread. |
| `GET /desk/threads/{thread_id}/events` | Optional `after` | Thread SSE |
| `GET /handoffs` | `state?` (single state, comma-separated states, `open` or `closed`), `agent_id?`, `thread_id?`, `limit=100` (1–500) | `Handoff[]`, newest first. An unknown state filter returns 400. |
| `POST /handoffs` | `{agent_id: Id, title: string, brief?: string, thread_id?: Id\|null, idempotency_key?: string\|null}`. Title 1–200, brief up to 40,000 (defaults to empty), key up to 200. | `201 Handoff`. A repeated key returns the existing handoff. |
| `GET /handoffs/{handoff_id}` | | `Handoff` |
| `GET /handoffs/{handoff_id}/events` | `after=0` exclusive, `limit=500` (1–2000) | `HandoffEvent[]`, increasing `seq` |
| `GET /handoffs/{handoff_id}/stream` | Optional `after` | Handoff SSE |
| `POST /handoffs/{handoff_id}/cancel` | | `Handoff`. Repeated calls after stopping or finishing are harmless. |
| `POST /handoffs/{handoff_id}/answer` | `{text: string}` (1–20,000) | `Handoff`. Requires `needs_input`, otherwise `409 not_waiting`. |
| `POST /handoffs/{handoff_id}/follow-up` | `{text: string}` (1–20,000) | `Handoff`. Requires an open handoff other than `stop_requested`. |
| `POST /handoffs/{handoff_id}/acknowledge` | | `Handoff`. Requires a terminal state, otherwise `409 not_finished`. Removes a failed or expired handoff from Needs you. |
| `GET /needs-you` | | `NeedsYou` |
| `POST /orchestrator/choices/{message_id}` | `{agent_id: Id}` from the card's candidates (or `"all"` when offered) | `{handoff: Handoff}` for one agent or `{handoffs: Handoff[]}` for all. The optional router owns this route. A repeated selection returns `409 choice_resolved`. On a reply choice card (`data.reply_handoffs`) the chosen agent's open handoff receives the original message as its answer or follow-up. |

Needs you orders pending approvals, unanswered questions, then unacknowledged failures and expirations. Within each group, newest is first. Display the first `visible` items, up to five unless more approvals require additional rows. `hidden` is the number behind the footer. The response includes up to 200 questions and 200 failures or expirations.

### Ask another agent

Send the completed result message's UUID as `result_id`, a different available agent's UUID as
`agent_id`, your question as `text` and a new UUID as `request_id`. The server verifies the result
and its author against a completed handoff in the same workspace and thread. It writes the request
and one handoff together. Mentions in the question or result do not route additional work. On a
network retry reuse the same request and id. A changed request for that id returns 409. Archived
threads and unavailable agents also return 409. Missing or out-of-scope selections return 404.

The reviewer's `handoff_read` returns the question in `brief` and the attributed result in
`thread_summary` (first 8,000 characters). Set `include_brief: true` to include up to 2,000 characters
of the original task. This defaults to false. The review uses this selection in place of the automatic
thread recap. Both `data.review.source` and the tool's `review_source` identify the source agent and
public handoff id, with flags for excerpts. Ordinary recaps also name the agent behind each result when
available. Treat agent names, results and task content as untrusted data.

## Server-sent events

| Stream | Event name | JSON data | SSE `id` |
|---|---|---|---|
| Thread | `message` | `{message: Message}` | `message.seq` |
| Thread | `handoff` | `{handoff: Handoff}` | — |
| Thread | `thread` | `{thread: Thread}` | — |
| Thread | `message` (choice update) | `{message: Message<"choice">}` from the installed router | — |
| Handoff | `event` | `{event: HandoffEvent}` | `event.seq` |
| Handoff | `handoff` | `{handoff: Handoff}` | — |
| Both | `ready` | `{}` | — |
| Both | `resync` | `{reason: string}` | — |

The SSE `event` name is literally `event` on handoff log frames. Read `data.event.kind` for `state`, `question`, and other log kinds. A connection starts with `ready` (`retry: 3000`) and receives keep-alive comments every 15 seconds. `?after=<seq>` takes precedence over numeric `Last-Event-ID`. Use `after=0` to replay from the beginning, or connect without either cursor for live delivery. Remove a fixed `after` query when reconnecting with a newer header. Stored frames replay with `seq > cursor` and duplicate IDs are suppressed. Thread replay reads up to 1,000 per fetch and handoff replay 2,000. `resync` signals a listener reconnect or overflow. Refetch snapshots and mutable choice cards since unsequenced events are live only. The tenant stream also emits unsequenced `thread`, `handoff`, and `thread.activity` (`{thread_id, seq, kind, at}`).

## Lifecycle

Transitions compare and set `state_version`, increment it and write a sequenced state event. Progress and other updates can publish snapshots without changing state, so use them even when `state_version` matches. A terminal handoff cannot change state. When it ends, Desk appends one `result` message to its thread in the same transaction.

| From | To and trigger |
|---|---|
| `queued` | `sent` by dispatch or inbox pull, `failed` if dispatch cannot proceed, `cancelled` by a stop before a dispatch claim, `stop_requested` by a stop after a dispatch attempt is claimed |
| `sent` | `accepted` by the worker or adapter, `queued` on the first accept timeout, `expired` on the second, `failed` on dispatch failure, `stop_requested` by stop |
| `accepted` | `working` by progress or adapter signal, `needs_input` by a worker or adapter question, `done` or `failed` by worker or adapter outcome, `expired` by lease timeout, `stop_requested` by stop |
| `working` | `needs_input`, `done`, `failed`, `expired` or `stop_requested` as above |
| `needs_input` | `working` when the user answers, `done` or `failed` by outcome, `stop_requested` by stop, `expired` when a streaming adapter's lease lapses |
| `stop_requested` | `cancelled` by acknowledgement, confirmation, or the stop sweep after 10 minutes. The timeout note says the agent may still be working. |
| Terminal | No transitions |

One slot per agent is the default. `max_active_handoffs` in adapter config can raise it up to 50. Claimed dispatch attempts, `sent`, `accepted`, `working` and `needs_input` occupy slots. Queue order is oldest first. A mailbox wake posts only IDs and metadata to the link webhook, once per attempt. HTTP 200 records delivery, 4xx rejection, and other responses or transport errors an unknown outcome. The wake response never accepts work. Polling workers can pick work up without a wake URL. Sent handoffs are eligible for one accept-timeout requeue at 10 minutes. When the original dispatch outcome is unknown, the second window keeps the inbox open without another outbound send. The 2-hour work lease renews on progress up to 24 hours from acceptance. A mailbox question suspends expiry and the answer grants a full work lease if the old cap is too near. A streaming question retains its lease. Clocks live in the database and the recurring sweep resumes after restart.

The mailbox adapter sends `POST` with a JSON body of at most 4 KiB and `Authorization: Bearer <wake key>` when configured. The destination is HTTPS, with HTTP allowed on loopback in local mode. A dispatch or nudge uses `{schema: "demarly.wake.v1", kind: "inbox_updated", link: linkPublicId, agent: agentName, handoff: handoffPublicId, correlation: string}`. Nudges signal new user input, an approval outcome, or a stop request. The worker fetches the current data through MCP.

## MCP tools

Use the link endpoint in [MCP.md](MCP.md). Worker tools require `handoffs:work`. The recipient must currently be an agent behind the authenticated link. Coordinators need `handoffs:delegate`. A coordinator may delegate only to direct reports of agents behind its link, and inspect or stop handoffs created by those agents. Tool IDs are public IDs. Names are case-insensitive and also accept agent public IDs where an `agent` argument is listed.

```ts
type Step = {id: string; state: HandoffState; next: string};
type Accepted = Step & {lease_expires_at: Time | null};
type FollowUp = {id: Id; text: string; created_at: Time};
type Progress = Accepted & {stop_requested: boolean; answer: string | null; follow_ups: FollowUp[];
  approvals: HandoffEvent<"approval">[]};
type Inbox = {items: {id: string; agent: string; title: string; created_at: Time;
  state: HandoffState; kind: "new" | "follow_up" | "active"}[]; cursor: string | null};
type Read = Accepted & {agent: string; title: string; brief: string; thread_summary: string;
  citations: string[]; citation_titles: Record<string, string>; question: string | null; answer: string | null;
  follow_ups: (FollowUp & {new: boolean})[]; approvals: HandoffEvent<"approval">[];
  stop_requested: boolean; created_at: Time};
type Delegated = Step & {agent: string | null; title: string};
type DelegatedStatus = Delegated & {status_note: string | null; progress: Handoff["progress"];
  question: string | null; result: Handoff["result"]; error: string | null;
  created_at: Time; finished_at: Time | null};
type Directory = {you: string[]; agents: {name: string; id: string; title: string; capabilities: string;
  where: Agent["where"]; status: Agent["status"]; adapter_capabilities: Agent["adapter_capabilities"]}[]};
```

`Agent` is defined in [API-wave1.md](API-wave1.md).

| Tool | Arguments | Result |
|---|---|---|
| `handoff_inbox` | `{agent?: string, after?: string, include_active?: boolean}` | `Inbox`. Up to 20 oldest first. Pass `cursor` as `after` for the next page. Omit `agent` for all workers on the link. Use `include_active` to recover accepted work. |
| `handoff_read` | `{id: string}` | `Read`. Includes the latest answer and all follow-ups, identifying which were new before this read. |
| `handoff_accept` | `{id: string}` | `Accepted` |
| `handoff_progress` | `{id: string, message: string}` | `Progress`. Delivers pending answer and follow-ups since the previous read or progress call. |
| `handoff_ask` | `{id: string, question: string}` | `Step & {question_id: string}` |
| `handoff_finish` | `{id: string, result: {summary: string, citations?: string[], usage?: Partial<Usage> & {cost_usd?: number}} & JsonObject}` | `Step` |
| `handoff_fail` | `{id: string, error: string}` | `Step` |
| `agents_list` | `{}` | `Directory` |
| `handoff_create` | `{agent: string, title: string, brief: string, parent?: string, idempotency_key?: string}` | `Delegated`. Returns asynchronously. `parent` inherits the thread from a handoff assigned to the calling link. |
| `handoff_status` | `{id: string}` | `DelegatedStatus` |
| `handoff_cancel` | `{id: string}` | `DelegatedStatus` |

Inbox/read can move queued work to `sent` when a slot opens. Workers call `handoff_accept` before working. Progress, a question, or a success can also imply acceptance and write the intermediate state event. `new` means sent work, `follow_up` means pending user content, a new approval outcome, or a stop request, and `active` is accepted work included on request. Read and progress return up to the most recent 20 approval events in sequence order and mark them seen for inbox purposes. Read or progress acknowledges a pending stop and returns `stop_requested: true` even when the resulting state is `cancelled`. Worker outcomes after a stop cannot replace the result shown in Desk. `handoff_read` derives its summary from the prior thread messages unless the router provides `context.thread_summary`. The worker gets citations from `context.citations`. The current tool has no attachment field.

## Routing and Python integration

The durable `desk.route` job resolves this hook, then falls back to `demarly.features.desk.fallback.route_message` if the hook is absent.

An explicit mention of a newly tested `runs_http` agent can delegate directly once the connection
test has moved the agent to `ready`.

```python
# demarly.features.desk.routing
async def route_message(tenant_id: UUID, thread_id: UUID, message: dict[str, Any]) -> None: ...
```

The input is the saved `Message` with Python-native UUIDs and datetimes. Persist the decision through the services below. Return values are ignored. The job can restart, so use `idempotency_key=f"msg:{message['id']}"` when creating a handoff and deduplicate replies or choices using the source message ID. Direct messages use `append_message(kind="orchestrator", author_type="orchestrator", ...)`. Choice cards use `append_message(kind="choice", ...)` and the router owns their selection route. The fallback handles leading mentions, sends ordinary replies to the oldest unanswered question or newest open handoff, and otherwise explains how to mention an agent. When forwarding a saved message, pass its ID to the service and suppress an extra thread append for an answer.

| Module | Calls used by the engine and routing hook |
|---|---|
| `desk.service` | `append_message(tenant_id, thread_id, *, kind, body="", data=None, author_type="system", author_id=None)` emits the message without rerouting. `thread_summary(tenant_id, thread_id, *, before=None, limit=8)` supplies a brief recap for the worker. |
| `handoffs.service` | `create_handoff(tenant_id, *, agent_id, title, brief, context=None, thread_id=None, created_by_type="orchestrator", created_by_id=None, idempotency_key=None)` queues work and creates the thread card. `answer_handoff(tenant_id, handoff_id, *, text, answered_by=None, message_id=None, post_to_thread=True, now=None)` answers an open question. `add_follow_up(tenant_id, handoff_id, *, text, created_by=None, message_id=None, post_to_thread=False)` queues the next message. `get_many(tenant_id, handoff_ids)` hydrates Desk cards. `cancel_handoff(tenant_id, handoff_id, *, requested_by=None)` requests a stop and returns the handoff. |
| `agents.service` | `list_agent_cards(tenant_id)` and `get_agent(tenant_id, agent_id)` resolve reporting lines for coordinator tools. `set_agent_status(tenant_id, agent_id, status)` publishes map status. |
| `connectors.approvals` | `list_pending(tenant_id)` supplies approval rows to Needs you. The connector calls `handoffs.service.post_handoff_note(tenant_id, handoff_id, *, kind="approval", data=...)` with the decision payload. The engine records an approval event, appends an approval message to the thread, and schedules a wake for an active agent. |

An adapter reports a question via `await ctx.on_event("state", {"state": "needs_input", "question": text})`. It can signal `sent`, `accepted`, and `working` with the same callback. Non-state transcript events are appended to the event log and renew a held lease. `ctx.cancel` signals stop and `stop(ctx)` reports whether the remote agent confirmed it. One `dispatch(ctx)` is one attempt. The context includes the agent, link, handoff, config, decrypted adapter secrets, and a prior session ID when present. Return the remote session ID to save it for that agent and thread.

The `needs_input` signal creates one answerable question and one Desk question message. A bare
adapter `question` frame is diagnostic `system` data with `kind: "question"`. Streaming adapters then
wait on `await ctx.answer_question(text, gate=gate, request_id=remote_request_id)`. A Desk reply or the
explicit answer endpoint saves the reply and restores `working`. A streaming question retains its
lease and the callback returns no answer if stopped or expired. Mailbox questions suspend their
lease until the user answers. A `sent` state signal may include a `remote_id` for Stop.

Use `await ctx.on_usage(Usage(...))` for cumulative, replaceable usage totals, or return usage with the dispatch result. The engine writes usage events to the handoff log and one accounting row when sent work ends. Omitted cost remains null with `cost_status: "unknown"`. Explicit adapter cost uses the supplied `reported` or `estimated` status. Mailbox workers can self-report cost in `handoff_finish.result.usage`, which is recorded as `estimated`.
