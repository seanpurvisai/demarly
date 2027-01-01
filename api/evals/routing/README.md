# Router eval

Gold set for the rules-first router described in `docs/build/ROUTER.md`. A turn is one decision: `delegate` to one or more agents, `answer` from Demarly's own records, or `clarify` with a choice card. `answer` is only handoff status, who is connected, or a knowledge-base lookup.

No model and no installed packages. Python 3.11+ standard library.

## Rosters

`rosters.json` is an object of roster name to agent cards.

| Roster | Agents | What it is |
|---|---|---|
| `small` | 5 | Solo founder. All five are `ready`. |
| `medium` | 12 | `small` plus seven. Superset, same card text. |
| `large` | 25 | `medium` plus thirteen. Superset, same card text. |
| `solo` | 1 | `claude-code` only, so the one-agent rule has a workspace to fire on. |
| `group` | 5 | Synthetic cards with active and pending links for the separate group suite. |

`medium` and `large` are where routers fail: two research agents, several repos, and agents that are paused, offline, or already working.

Each card has `name`, `title`, `capabilities` (one paragraph, 30–70 words), `where` (`cloud` | `your_machine` | `local_harness`), `adapter_type` (`mailbox` | `runs_http` | `openclaw_gateway` | `bridge`), and `status` (`ready` | `working` | `offline` | `paused`). Cards may also specify `link_status` for broadcast eligibility.

On `large`, `ledger` and `bloom` are paused, `reel`, `kit`, and `lumen` are offline, and `sentry` is working. Working agents can still be delegated to. Paused and offline agents are not keyword candidates. An `@name` or an open handoff still selects them.

## Cases

`cases.jsonl` is one JSON object per line.

```json
{"id": "s16", "roster": "small", "message": "docker disk is full on the home lab", "expected": {"action": "delegate", "agent": "hermes", "acceptable_agents": []}, "tags": ["clear"]}
```

Optional `thread`:

```json
{"open_handoff_agent": "codex", "summary": "Fixing the Stripe webhook in billing-scripts."}
```

`expected.action` is `delegate`, `answer`, or `clarify`. `expected.agent` is the preferred name, or `null`. `acceptable_agents` lists other agents that are also a correct delegate. Ambiguous and no-fit rows leave that list empty, so a guess is wrong. An offline specialist with a real backup (the transcript case, `l37`) lists the backup: asking the user is right, and so is delegating to that backup.

Tags, each on at least five rows: `mention`, `followup`, `single_agent`, `clear`, `overlap`, `ambiguous`, `status_query`, `kb_query`, `offline_target`, `no_fit`, `multi_step`, `terse`, `long`. Messages include typos, one-line notes, and pasted fragments. `ambiguous` and `no_fit` are always `clarify`. `offline_target` is `clarify`, or `delegate` when a mention or an open handoff names the unavailable agent.

There are 132 canonical cases. The separate `cases.groups.jsonl` suite covers explicit recipients,
broadcasts to active links (including an offline agent), duplicate mentions, named exclusions,
file paths, alternatives and replies to open questions. Use `thread.reply_choices` with the roster
IDs of multiple agents waiting for a reply. For a single agent, use `thread.open_handoff_agent`.
An exact delegation uses `expected.agents` to list every intended recipient. The legacy
`acceptable_agents` field continues to list alternatives for a single recipient.

## Predictions

One JSON object per line:

```json
{"id": "s16", "action": "delegate", "agent": "hermes", "confidence": 0.9}
```

`agent` is `null` for `answer` and `clarify`. `confidence` is recorded and not scored. Agent names are matched case-insensitively.
For a group decision, the runner records the roster names from the decision's recipient IDs:

```json
{"id": "g01", "action": "delegate", "agent": null, "agents": ["research", "design"], "confidence": 0.99}
```

## Scoring

A row is correct when the action matches and its delegated recipients match the expectation. For a
single-agent case, either the preferred agent or one of the `acceptable_agents` is correct. If the
gold action is `clarify` with `acceptable_agents`, delegating to one of those alternatives also
counts as correct. For `expected.agents`, all listed names must appear exactly once, in any order.
A legacy `agent` prediction counts as one recipient.

- **wrong-agent rate** — share of all gold rows with an invalid delegation or an extra recipient. For single-agent cases, delegating to more than one recipient counts as extra.
- **over-clarify rate** — share of all gold rows where the prediction is `clarify` and the gold action is `delegate` or `answer`.
- **missing/extra recipient rates** — share of exact-recipient cases with an omitted or extra recipient, respectively. A duplicate counts as extra. These rates appear when the selected cases include exact-recipient expectations.
- Accuracy's denominator is every gold row. A missing prediction is not correct.

`score.py` prints overall accuracy, accuracy per roster, accuracy per tag, the two rates, and an action confusion table (rows are gold, columns are predicted).

```text
python score.py predictions.jsonl
python score.py predictions.jsonl --cases cases.jsonl
python score.py predictions.jsonl --min-accuracy 0.8 --max-wrong-agent 0.05
```

Exit 0 when every requested gate passes. Exit 1 if accuracy is below `--min-accuracy` or the wrong-agent rate is above `--max-wrong-agent`. Exit 2 if any gold id is missing or a file cannot be read. Paths default to the files next to `score.py`. PowerShell 5 writes `>` as UTF-16; the scorer accepts UTF-8 and UTF-16.

## Baseline

`baseline_rules.py` is the no-model router. Decision order:

1. `@name` of a roster agent wins, whatever that agent's status is. The first matching mention in the text wins.
2. A leading `/status`, `/ask`, or `/kb` is `answer`.
3. A thread with `open_handoff_agent` goes back to that agent.
4. A natural-language "who is connected / handoff status" question, or a knowledge-base lookup, is `answer`. This beats the one-agent rule, so a one-agent workspace still does not send "who's connected" out as a task.
5. A roster with exactly one `ready` or `working` agent delegates to it.
6. Otherwise, IDF-weighted keyword overlap against each routable agent's name, title, and capabilities. Sentences that say "Does not ..." are ignored. `clarify` when nothing matches, the match is weaker than one rare noun, or the second score is at least 67% of the first.

```text
python baseline_rules.py > predictions.baseline.jsonl
python score.py predictions.baseline.jsonl
```

Run both from this directory.

## Measured baseline

Command: `python baseline_rules.py > predictions.baseline.jsonl`, then `python score.py predictions.baseline.jsonl`. The redirect was UTF-16; `score.py` read it. `predictions.baseline.jsonl` in this folder is the same bytes rewritten as UTF-8. Numbers:

```text
cases	132
missing	0
accuracy	0.864	114/132
wrong_agent_rate	0.023	3/132
over_clarify_rate	0.114	15/132

roster
large	0.909	50/55
medium	0.909	20/22
small	0.766	36/47
solo	1.000	8/8

tag
ambiguous	0.941	16/17
clear	0.696	39/56
followup	1.000	10/10
kb_query	1.000	8/8
long	1.000	6/6
mention	1.000	13/13
multi_step	1.000	8/8
no_fit	1.000	8/8
offline_target	1.000	11/11
overlap	0.870	20/23
single_agent	1.000	6/6
status_query	1.000	11/11
terse	0.891	49/55

confusion	delegate	answer	clarify
delegate	67	0	15
answer	0	19	0
clarify	2	0	29
```

Rules are perfect on this set: mention, follow-up, single-agent, status, and knowledge lookup are all 1.000. The 18 misses are wording a keyword overlap cannot see. Fifteen are over-clarify on typos and paraphrases (`demarlyweb`, `calender`, `lnkedin`, "something on X", "the receipt sender"). Three are wrong-agent:

- `m26` "remind me in the other chat, not mail" goes to `dot` because "not" is invisible and "mail" is on the inbox card. Gold is `openclaw`.
- `l54` "prices in a table with sources" goes to `grok` because the card says "sources". Gold is `scout` (pricing comparisons, citations).
- `l55` "hero overlaps on mobile" goes to `forge` because the phone repo owns the word "mobile". Gold is `clarify`: it may be the website or the phone app.

The clarify/delegate cell is 2. `l55` is a wrong agent. `l37` delegates to the listed backup, `duet`, and counts as correct. The other two wrong agents (`m26`, `l54`) sit in the delegate/delegate cell because the action matched and the name did not.

A model has to beat 0.864 accuracy. The wrong-agent rate to beat is 0.023. Guessing on the ambiguous rows moves that rate up, which is the failure this set is here to catch.

## The real router versus the baseline

`run_router.py` runs Demarly's own decision function (`demarly.features.orchestrator`) over the same cases.
Rules-only, measured 2026-12-01:

| | Accuracy | Wrong-agent rate |
|---|---|---|
| `baseline_rules.py` | 0.864 | 0.023 |
| Router, rules only (`run_router.py`) | 0.826 | 0.015 |

The router scores lower on accuracy because five gold cases expect an immediate delegate to an agent that is
paused or offline, and the router asks the user to confirm instead. It delegates to the wrong agent less often,
which is the costly error. Details in `docs/build/ROUTER.md`.


## Group eval

From the API directory after `uv sync`, run the rules-only eval and score it:

```sh
uv run python evals/routing/run_router.py --cases evals/routing/cases.groups.jsonl --output routing.groups.predictions.jsonl
uv run python evals/routing/score.py routing.groups.predictions.jsonl --cases evals/routing/cases.groups.jsonl
```
