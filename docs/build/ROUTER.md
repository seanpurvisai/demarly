# Desk router

The Desk job calls `demarly.features.desk.routing.route_message` once per saved user message. The router
selects one action and uses the existing Desk and handoff services to record it.

## Decision order

1. The first known `@name` wins, including inline mentions. Names match case-insensitively with
   interchangeable spaces, hyphens, and underscores. The longest name at a mention wins. Mentioning
   an agent that has an open handoff in the thread delivers the brief to that agent's handoff: as
   the answer when it is waiting for input, otherwise as a follow-up. Mentioning any other agent
   starts a new handoff.
2. `/status` shows in-flight handoffs and the Needs you list. `/agents` shows the worker roster and its
   statuses. `/ask <question>` and `/kb <question>` search the workspace knowledge base. Recognizable
   status and roster lookups get direct answers and never land on an open handoff.
3. A reply without a mention continues the thread's open handoff. One agent waiting for an answer
   takes the reply ahead of any other open handoff; with none waiting, one open handoff takes it.
   When several agents are waiting, or several other handoffs are open, the reply gets a choice card
   that names each candidate and its question or handoff, and resolving it delivers the reply to the
   chosen handoff. Paused or offline targets get a choice card asking for confirmation.
4. Recognizable knowledge lookups and the remaining direct answers are handled next. Otherwise, if
   exactly one agent is routable, that agent receives the brief.
5. Rules mode ranks the agent names, titles, and capability text with inverse document frequency.
   A clear lead delegates. Close or weak matches offer up to three candidates. Paused and offline
   agents are excluded from the automatic ranking.
6. Model mode classifies the remaining messages in one request. Above eight cards, it uses the
   top five routable cards from the keyword ranking. The system prompt identifies wrapped user
   text, thread summary, and agent data as untrusted. The recap keeps the newest complete messages
   that fit its 650-character budget. Invalid JSON, an ineligible target, a timeout,
   or confidence below the threshold falls back to the same keyword decision.

The composer hint, `POST /orchestrator/test` (with the thread's id), and the delivered message all
follow these same rules: a single open handoff is named as the destination, several candidates are
announced as a choice, and a directed mention answers the named agent's open question.

Handoffs use the user's brief with a leading routing mention removed, the preceding thread summary,
and knowledge citation IDs with a map of IDs to page titles. Knowledge answers show excerpted
records with their citation IDs. Router output is limited to acknowledgments, choices, roster and
handoff status, and retrieved knowledge.

## Settings and endpoints

All paths are relative to `/api`. Workspace settings override the process environment. The
environment defaults are `ROUTER_MODEL_BASE_URL`, `ROUTER_MODEL`, and optional
`ROUTER_MODEL_API_KEY`. With neither workspace nor environment configuration, the router runs
in rules mode. The default model confidence threshold is 0.6.

| Method and path | Behavior |
|---|---|
| `GET /orchestrator/settings` | Returns the effective mode, public model settings, confidence threshold, and source. |
| `PUT /orchestrator/settings` | Saves the mode, optional base URL and model, write-only key, and threshold. Omit the key to retain it for the same endpoint. Send `null` to clear it. Settings are encrypted through `demarly.secrets`. |
| `POST /orchestrator/test` | Takes `{message, thread_id?}`. Returns `{decision, latency_ms, used_model}` without creating a message, choice, or handoff. Model attempts are metered even during dry runs. |
| `POST /orchestrator/choices/{message_id}` | Takes `{agent_id}`. Returns `{handoff}` for the chosen candidate. A second resolution returns 409. |

Use an OpenAI-compatible API base such as `http://127.0.0.1:11434/v1` for local Ollama. The router
appends `/chat/completions` if needed. Requests use the guarded HTTP client, a three-second deadline,
and no tools. Known OpenAI and OpenRouter hosts get the JSON response format. Other compatible
endpoints use prompt-based JSON with the same parser. Each attempted call records a
`usage_events` row with token counts when returned.

## Desk messages

- `orchestrator` acknowledgments have a `reply_to` marker and `handoff_id`. The handoff service also
  appends its standard `handoff` card. Follow-ups and answers to an agent's question stay on that handoff.
- `orchestrator` answers carry Markdown and `data.citations`, an array of citation IDs.
- `choice` messages carry `candidates`, `original_message_id`, `brief`, and `reply_to`. Each candidate
  has `agent_id`, `name`, `title`, `where`, an IDF score, and a reason. Resolving adds
  `data.resolved` with the selected agent and public handoff ID. The existing choice is published
  as an unsequenced `message` update for live subscribers and is returned with its new state on reread.

Routing uses the source message ID as the handoff idempotency key. The handoff, reply marker, and
`orchestrator.routed` activity entry commit together. The routing activity contains the action
and reason. Choice resolution also commits the new handoff and the resolved marker together.

## Routing eval

From `api/`:

```powershell
uv run python evals/routing/run_router.py --output evals/routing/predictions.router.local.jsonl
uv run python evals/routing/score.py evals/routing/predictions.router.local.jsonl --max-wrong-agent 0.023
```

Add `--model` to the runner to use the configured environment endpoint. Default runs use rules
only. Both use the same decision code as Desk.

| Metric, 132 cases | Fixture baseline | Desk rules |
|---|---:|---:|
| Accuracy | 0.864 (114/132) | 0.826 (109/132) |
| Wrong-agent rate | 0.023 (3/132) | 0.015 (2/132) |
| Over-clarify rate | 0.114 (15/132) | 0.159 (21/132) |

The gold set expects immediate delegation in five unavailable-agent mention or follow-up cases.
Desk asks for confirmation in all five. Wrong-agent rate passed the baseline gate.
Baseline details are in the [routing eval README](../../api/evals/routing/README.md).
