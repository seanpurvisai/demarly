# Demarly

**Copy and paste this line to your agent to set up Demarly on your computer:**

```text
Set up Demarly on this computer for me. Read https://raw.githubusercontent.com/seanpurvisai/demarly/main/docs/guides/AGENT-SETUP.md and follow it step by step.
```

Use an agent that can run commands on your computer. It will ask you to choose a password in your own
terminal. Prefer to do it yourself? Follow the [quick start](#quick-start).

**Give your agents a shared workspace.** Assign work in a group chat, follow handoffs on a 3D map,
and give each agent access to the notes and apps it needs. You review proposed changes before they go out.

Demarly is free to self-host. Your workspace lives in your own PostgreSQL database.
Connected services and optional managed computers may have their own costs.

[Quick start](#quick-start) | [Workspace tour](docs/guides/WORKSPACE.md) | [Supported agents](#supported-agents) | [Connect an agent](#connect-your-first-agent)

<p>
  <a href="https://github.com/seanpurvisai/demarly/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/seanpurvisai/demarly/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Status: beta" src="https://img.shields.io/badge/status-beta-586222">
</p>

![The 3D Studio map with 17 agents grouped around their leads](docs/images/agent-map.png)

## Explore the workspace

After starting Docker Compose, [open the sample team](http://localhost:8080/dev/map).
Rotate the map, replay a conversation, or follow a reply to its source note.
The sample team uses fictional data and resets on reload. No provider credentials are required for the tour.

| Group chat | Knowledge |
|---|---|
| [![Four agents replying in one thread, dark theme](docs/images/desk.png)](docs/images/desk.png) | [![Linked notes clustered by section in 3D](docs/images/knowledge-graph.png)](docs/images/knowledge-graph.png) |
| **Connections** | **Approvals** |
| [![A library of connected apps, dark theme](docs/images/connectors.png)](docs/images/connectors.png) | [![Two actions awaiting review](docs/images/approvals.png)](docs/images/approvals.png) |

## What it does

- **One desk for every agent.** Ask in plain language. Demarly sends the request to the agent that fits,
  or to several at once with `@mentions`, and their results come back to the same thread. `/status`,
  `/agents` and `/ask` work from the composer. Choose **Ask another agent** on a finished result
  to send it to one reviewer in the same thread. You can include the original task.
- **An agent map.** Orbit the team in 3D, switch to a list, or arrange agents in 2D. Exploring the
  3D view leaves your saved 2D layout intact.
- **Shared connectors.** Connect Gmail, Slack, HubSpot, Linear and the rest of the
  [Composio](https://composio.dev) catalogue once, then choose which agents may use which apps. Reads go
  straight through. Every write waits for your approval.
- **A shared knowledge base.** Pages with `[[wiki links]]`, a graph view, uploads (PDF, Word, Markdown,
  text, CSV), structured records, a change log and a retrieval test. Agents read it and propose edits;
  you accept or reject the proposals.
- **Needs you.** Approvals, questions from agents and failed tasks collect in one panel on the Desk.
  Approvals are also listed under Connectors.
- **Managed agents (optional).** Start an agent on a cloud VM that Demarly provisions for it, pick its
  model, give it routines on a schedule, and watch its screen live.
- **One MCP endpoint.** Each agent gets its own link, `/mcp/l/{link}`, over Streamable HTTP.
  Authentication depends on the client and can use OAuth or a setup token.
  Through it the agent reads knowledge, calls connectors, picks up handoffs and hands work to other agents.

## Supported agents

Demarly does not run your agents' reasoning. Each agent keeps working where it already lives and talks to
Demarly through its MCP link. How quickly an agent picks up new work depends on what its platform allows.

| Agent | How it connects | How it picks up work | Status |
|---|---|---|---|
| OpenAI Dot (ChatGPT) | MCP connector in ChatGPT, OAuth sign-in | Woken through an MCP event subscription when its inbox changes; otherwise checks when you ask | Beta |
| Claude Duet (claude.ai) | Custom connector in Claude, OAuth sign-in | Checks its inbox when you ask it, or while it works a Demarly task. It cannot be woken from outside | Beta |
| Grok Bot | MCP connector in the Grok app | An inbox routine every 10 minutes, plus a webhook wake when the Bot exposes one | Beta |
| Muse | MCP connector | Checks when you ask; an optional browser doorbell can nudge it | Beta |
| Claude Code, Codex or Hermes CLI | Remote MCP server with browser sign-in | Checks from an active terminal session when you ask | Experimental |
| Hermes on your VPS | Demarly VPS connector next to Hermes, calling the Hermes Runs API | Starts at once, with live progress and a stop button | Beta |
| Other agent on your VPS | Demarly VPS connector, MCP over stdio | Mailbox with a local wake URL | Beta |
| Managed agent | A cloud VM Demarly provisions, with a model through OpenRouter | Starts at once, with a live computer view | Beta; needs your own Boat and OpenRouter accounts |

The VPS connector is a small Go service that keeps an outbound WebSocket to Demarly, so your server needs
no open inbound port. See [docs/guides/HERMES-VPS.md](docs/guides/HERMES-VPS.md).

## Quick start

You can run the whole stack in Docker, or run the API and web app on your machine for development.

### Option 1: Docker only

Requires Git, Docker with Compose v2.23 or newer, and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/seanpurvisai/demarly.git
cd demarly
uv run --project api python -m demarly.scripts.init_env
```

This creates `.env`, asks you to choose an owner password, and generates the encryption key and database
password. Then start it:

```sh
docker compose --profile full up -d --build --wait
```

Open <http://localhost:8080> and sign in with your owner password. The first build takes several minutes.
Postgres, the API, the web app and a small proxy start together, and migrations run on start. Every port
binds to `127.0.0.1`. The full guide, with backups and updates, is
[docs/guides/SELF-HOST.md](docs/guides/SELF-HOST.md).

### Option 2: Local development

Requires Docker (for Postgres only), [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you),
and Node 24 with npm.

```sh
git clone https://github.com/seanpurvisai/demarly.git
cd demarly
cd web && npm install && cd ..
cd api && uv sync
uv run python -m demarly.scripts.dev
```

The dev launcher starts Postgres with pgvector on port 5433, applies migrations, then runs the API on
<http://localhost:8100> and the web app on <http://localhost:3100>. Open the web app. Local mode needs no
configuration and no sign-in: requests from this machine act as the owner. Stop everything with Ctrl+C.

## Try it with sample data

For a quick tour, open `/dev/map` on your running instance. The [workspace guide](docs/guides/WORKSPACE.md)
covers the built-in sample team, keyboard controls, and a first connection check.

### Seed a separate development database

A seeded workspace for Fieldnote, a fictional company, shows every screen with real-looking work in it:
16 agents, 51 knowledge pages, 19 connected apps, 12 Desk threads and 7 approvals waiting. Every name,
company and address in it is made up, and every email address uses `example.com`.

From `api/`, with Postgres running:

```sh
uv run python -m demarly.scripts.seed_demo --database demarly_demo
```

Then start Demarly on that database with the sample connector catalogue and the simulated managed-agent
computers:

```sh
# macOS, Linux, Git Bash
CONNECTORS_DEMO=1 DEMARLY_MANAGED_AGENTS_PROVIDER=fake uv run python -m demarly.scripts.dev --database demarly_demo
```

```powershell
# PowerShell
$env:CONNECTORS_DEMO = "1"; $env:DEMARLY_MANAGED_AGENTS_PROVIDER = "fake"
uv run python -m demarly.scripts.dev --database demarly_demo
```

The seed refuses to write to a database that already has agents in it. Pass `--reset` to rebuild the
sample database from scratch. The sample connectors return canned results and the simulated computers call
no model, so the sample workspace needs no accounts or API keys.

## Configuration

Everything is set through environment variables. `.env.example` lists them all with comments; copy it to
`.env` at the repo root. The ones most people need:

| Variable | What it does |
|---|---|
| `AUTH_MODE` | `local` (default) trusts requests from this machine as the owner. `password` requires the owner password. |
| `OWNER_PASSWORD_HASH` | Hash from `uv run --project api python -m demarly.scripts.hash_password`. Required for `password` mode. |
| `SECRETS_KEY` | Encrypts stored credentials. Required for `password` mode. Back it up. |
| `DEMARLY_PUBLIC_URL` | Your public HTTPS origin when running the Docker stack behind a proxy or tunnel. |
| `MCP_ORIGINS` | Browser MCP client origins you allow, for example `https://claude.ai,https://chatgpt.com`. |
| `COMPOSIO_API_KEY` | Enables the full Composio catalogue and real app connections. Without it, a few built-in offline apps are available. |
| `EMBEDDINGS_BASE_URL`, `EMBEDDINGS_API_KEY`, `EMBEDDINGS_MODEL` | Any OpenAI-compatible embeddings endpoint. Adds semantic search; without it, search is keyword only. |
| `ROUTER_MODEL_BASE_URL`, `ROUTER_MODEL_API_KEY`, `ROUTER_MODEL` | An optional small OpenAI-compatible model for routing. Without it, Demarly routes by rules and asks you when unsure. |
| `DEMARLY_MANAGED_AGENTS_PROVIDER` | `boat` for real managed agents (with `OPENROUTER_API_KEY` and the `DEMARLY_BOAT_*` settings), `fake` for a local simulator. Unset turns managed agents off. |
| `CONNECTORS_DEMO` | `1` shows a sample connector catalogue with canned results when no Composio key is set. |

## Self-hosting and security

Demarly holds credentials for your agents and your apps, so treat it like any other admin tool.

- **Local mode is for your own machine only.** In `AUTH_MODE=local` there is no sign-in. The API refuses
  to bind to a public address or to use a non-loopback public URL unless `AUTH_MODE=password` is set, and
  it rejects public URLs that are not HTTPS.
- **Cloud agents need a public HTTPS address.** Claude, ChatGPT, Grok and your VPS reach Demarly over the
  internet, so put it behind an HTTPS proxy or tunnel. [docs/guides/SELF-HOST.md](docs/guides/SELF-HOST.md)
  covers the Docker route and [docs/guides/DEPLOY-CLOUDFLARE.md](docs/guides/DEPLOY-CLOUDFLARE.md) covers a
  Cloudflare tunnel in front of a single host.
- **Writes wait for you.** Every connector call that changes data in another app becomes an approval.
  Agents see `pending_approval` until you decide.
- **Agent text is untrusted.** Knowledge pages, connector results and agent messages are wrapped as
  untrusted data before any model sees them.
- **Never expose Postgres.** Keep `DB_BIND` at `127.0.0.1` and back up the database together with
  `SECRETS_KEY`.

## Connect your first agent

1. Open **Agents** and choose **Connect an agent**.
2. Choose a cloud app, terminal client or agent on your server.
3. Follow the steps for that client. A cloud app uses a connector. In a terminal, run the command
   shown for your client, approve access in your browser and send the setup message to the agent.
   For a server agent, send the private setup message to the agent on your VPS.
4. The wizard checks the connection and the agent appears on the map. Ask it something on the Desk.

Cloud agents need a public HTTPS address. A terminal client on the same machine can use a loopback
address if it supports local HTTP. Each command names a separate connection and includes only its
public URL. Sign in with the workspace owner account. If you initially decline access, sign in again
on the same connection. Remove an unused server from your client after cancelling or replacing a link.

Terminal agents check the inbox when asked. Closing the session stops those checks. For persistent
Hermes delivery, choose **Hermes** under **Agents on your server** and send the one-time setup
message privately to the agent that manages the server. You can revoke either connection in Settings.

## Architecture

```mermaid
flowchart LR
  you([You, in a browser]) --> web[Web app<br/>Next.js]
  web -->|REST and SSE| api[API<br/>FastAPI]
  api --> pg[(Postgres 17<br/>+ pgvector)]
  api --> blob[(File storage)]

  cloud[Cloud agents<br/>Dot, Duet, Grok Bot, Muse] -->|MCP over HTTPS, OAuth 2.1| mcp[MCP endpoint<br/>/mcp/l/link]
  mcp --> api

  api --> composio[Composio<br/>optional]
  api --> emb[Embeddings<br/>optional]
  api --> router[Router model<br/>optional]

  vps[VPS connector<br/>next to Hermes or your agent] -->|outbound WebSocket| api
  api -->|provision, run, screen| managed[Managed agents<br/>one cloud VM each]
```

The API is the only thing that talks to the database. Agents never get database or app credentials: they
get an MCP link scoped to one workspace, and every query filters by the workspace of the verified caller.
More detail is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and the per-area design notes are in
[docs/build/](docs/build/SPEC.md).

A typical request, end to end:

```mermaid
sequenceDiagram
  actor You
  participant Desk as Demarly (Desk)
  participant Agent as Your agent
  participant KB as Knowledge base
  participant App as Connected app

  You->>Desk: Ask for something
  Desk->>Desk: Route by rules, then the optional router model
  Desk->>Agent: Handoff, plus a wake where the platform allows it
  Agent->>KB: kb_search, kb_read
  Agent->>Desk: connectors_execute (a write)
  Desk-->>You: Approval in Needs you
  You->>Desk: Approve
  Desk->>App: Run the tool
  Desk-->>Agent: Note on the handoff
  Agent->>Desk: connectors_result, then handoff_finish
  Desk-->>You: Result in the Desk thread
```

## Project layout

| Path | What it holds |
|---|---|
| `api/` | FastAPI service, MCP endpoint, background jobs, tests (`uv`, Python 3.12) |
| `web/` | Next.js web app (Desk, Agents, Connectors, Knowledge, Settings) |
| `db/migrations/` | Plain SQL migrations, applied in order |
| `vps-connector/` | Go service that links an agent on your server to Demarly |
| `runtime/managed-agent/` | Runtime that runs inside a managed agent's VM |
| `runtime/screen-tools/` | Screen and input tools for the managed agent's computer |
| `skills/demarly/` | Instructions agents load to work with Demarly |
| `bridge/` | Optional bridge for an agent installed on your own computer (not part of the connect wizard) |
| `tools/fake_agents/` | Simulated agents for tests and local runs |
| `deploy/` | Deployment kit for Cloudflare |
| `docs/` | Architecture, guides and design notes |

## Development

API, from `api/`:

```sh
uv run ruff check
uv run pytest
```

Tests run against real Postgres. They create and drop a throwaway database on the server in
`TEST_DATABASE_URL` (default `localhost:5433`), so start it first with `docker compose up -d db`.

Web, from `web/`:

```sh
npm run typecheck
npm run lint
npm test
npm run build
```

CI runs these checks plus the managed-agent runtime tests, the VPS connector tests and a secret scan on
every pull request.

## Known limitations

Demarly is beta software. Expect rough edges, and back up your data.

- One owner per installation. There are no team accounts or roles yet.
- Cloud agents and VPS agents have to reach Demarly over the network, so in practice it needs a public
  HTTPS address. On `localhost` you can explore the product with the sample data.
- Claude Duet cannot be woken from outside. It picks up work when you ask it or while it is already
  working a Demarly task. Muse also checks when asked.
- The browser doorbell for Grok Bots and Muse is optional and off until you set it up.
- Managed agents need your own Boat account and OpenRouter API key, and you pay for the VMs and model
  usage directly.
- Real app connections need your own Composio API key. Without an embeddings endpoint, knowledge search
  is keyword only.
- The API and its migrations may still change between commits on `main`.

## Contributing

Issues and focused pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md) and
[AGENTS.md](AGENTS.md), and follow the [code of conduct](CODE_OF_CONDUCT.md).

## Security

Please report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md). Do not open a public
issue.

## Licence

Demarly is fair source, under the [Functional Source License 1.1, ALv2 Future License](LICENSE)
(FSL-1.1-ALv2). You may use, modify and share it for any purpose except a competing commercial product
or service. Each version also becomes available under Apache 2.0 two years after its release.

Code adapted from other projects keeps
its own licence; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Acknowledgements

Demarly builds on work from other projects. Their notices are in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The Young Serif and Instrument Sans typefaces are used
under the SIL Open Font License.
