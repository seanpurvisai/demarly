# Desk router

The Desk job calls `demarly.features.desk.routing.route_message` once per saved user message. The router
selects one action and uses the existing Desk and handoff services to record it.

## Decision order

1. Known `@name` mentions win, including inline mentions. Each mentioned agent gets one handoff, and
   `@all` or `@everyone` addresses every connected, unpaused agent. Names match case-insensitively with
   interchangeable spaces, hyphens, and underscores. The longest name at a mention wins. Agents the
   message rules out are removed first (see [Exclusions](#exclusions)).
2. `/status` shows in-flight handoffs and the Needs you list. `/agents` shows the worker roster and its
   statuses. `/ask <question>` and `/kb <question>` search the workspace knowledge base.
3. Recognizable roster, handoff status and Knowledge lookups get direct answers. Requests for each
   agent to do something offer a broadcast for confirmation, including in model mode. With pending
   replies this requires an explicit request such as "Ask each agent to summarize the release".
   Wording such as "Use the same template for all agents" remains a reply.
4. A single mention continues that agent's open work if present. Per agent, the oldest open question
   takes priority, then the most recent active handoff, then queued work. A plain reply goes to the
   one agent asking a question, or to the only agent with open work. Multiple waiting agents, or
   multiple active agents with no question, get a choice card. The router never sends that reply to
   every agent. Paused or offline targets require confirmation. With no open work, a single routable
   agent receives the brief.
5. Rules mode ranks the agent names, titles, and capability text with inverse document frequency.
   A clear lead delegates. Close or weak matches offer up to three candidates. Paused and offline
   agents are excluded from the automatic ranking.
6. Model mode classifies the remaining messages in one request. Above eight cards, it uses the
   top five routable cards from the keyword ranking. The system prompt identifies wrapped user
   text, thread summary, and agent data as untrusted. The recap keeps the newest complete messages
   that fit its 650-character budget. Invalid JSON, an ineligible target, a timeout,
   or confidence below the threshold falls back to the same keyword decision.

### Exclusions

Exclusions control who receives this handoff. Desk threads still share context. If you later address
another agent in the same thread, it can receive a recap of recent messages and results. Use a
separate thread for work that should stay out of that recap.

- `not @X`, `@all except @X` (or `but`, `excluding`, `other than`), `@dot instead of @X`, and
  `do not ask @X` or `do not send this to @X` rule X out, even if X is also mentioned as a recipient.
  A list such as `not @X, @Y or @Z` rules out every name in it, with or without the later `@`s.
- The `@` is also optional after `@all`, `everyone`, `the team` or `all agents`, in `do not ask X`, and in
  `not X` within the address. These are read before the follow-up rule, so `Ask everyone except X to report`
  never continues X's open handoff.
- An exclusion with no recipient (`Do not ask @X to check this`) asks the owner. It never goes to the
  open handoff, the only remaining agent, or the model. `@all except` a name that is not on the roster
  also asks, as does a list that could run into the task (`@all except @X, research the market` when an
  agent is called Research).
- A group message that may rule an agent out also asks when more words follow the name, as in
  `@all report except X today` or `everyone except X should report`.
  If formatting makes the list unclear, the group choice omits all named agents.
  An unfamiliar name can also be task content. For example, a broadcast to summarize notes
  except pricing may ask for an individual recipient. Rephrase the task or use explicit mentions.
- `@X or @Y` in the address asks which of them should take the task.
- A choice card for either case leaves out the excluded agents and does not offer "All agents". Decisions
  carry `has_exclusions`.
- Exclusions next to the recipients are removed from the brief, with a routing verb before them (`ask @X,
  not @Y, to`). Verbs after the address belong to the task. Elsewhere exclusions stay, because they can be
  part of the task: `@dot invite the team except @X` reaches only dot, with its wording intact.
- Other negations are ordinary task text: `do not publish it`, `not only @X`, `don't forget to ask @X`.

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
  has `agent_id`, `name`, `title`, `where` and a reason. Ranked candidates include an IDF score.
  Reply choices instead record `reply_targets` keyed by agent ID. They bind the original handoff and
  question, and return 409 if either changed. Resolving adds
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
