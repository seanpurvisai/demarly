# Contributing to Demarly

Thanks for your interest. Demarly is in beta and changes quickly; issues, fixes and focused improvements
are all welcome.

## Licence and contributor agreement

Demarly is fair source, under [FSL-1.1-ALv2](LICENSE). Before we can merge your first pull request, you
need to agree to the [Contributor License Agreement](CLA.md). You keep the copyright in your work. You give
Demarly LLC the right to use and relicense it, including in commercial products.

To agree, post this comment on your pull request:

> I have read the Demarly CLA (version 1.0) and I agree to it.

You only need to do this once. If you are contributing for a company, open an issue first. Automated
dependency updates are exempt.

Please read [AGENTS.md](AGENTS.md) first. It holds the conventions for humans and AI coding agents alike:
stack, tenant isolation, untrusted text, migrations and UI rules.

## Set up

Requirements: Docker, [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you), Node 24 and npm.
Go 1.25 only if you work on `vps-connector/`.

```sh
git clone <your fork>
cd <repo>
docker compose up -d db                 # Postgres 17 + pgvector on 127.0.0.1:5433

cd api
uv sync
uv run python -m demarly.scripts.migrate --create
uv run python -m demarly.scripts.serve --reload     # http://127.0.0.1:8100

cd ../web
npm ci
npm run dev                             # http://localhost:3100
```

No configuration is needed for local development: the defaults run in `AUTH_MODE=local` with offline
fallbacks for connectors, routing and embeddings. Copy `.env.example` to `.env` only to change something.
More detail: [docs/build/DEV-api.md](docs/build/DEV-api.md) and [docs/build/DEV-web.md](docs/build/DEV-web.md).

## Checks

CI runs these on every pull request; run the ones for the parts you touched before you push.

| Part | Commands (from the folder) |
|---|---|
| `api/` | `uv run ruff check` · `uv run pytest` (needs the `db` container; tests create and drop their own databases) |
| `web/` | `npm run typecheck` · `npm run lint` · `npm test` · `npm run build` |
| `runtime/managed-agent/` | `npm run check` · `npm test` |
| `vps-connector/` | `go vet ./...` · `go test ./...` |

CI also runs a [gitleaks](https://github.com/gitleaks/gitleaks) secret scan over the full history.

## Pull requests

- **One change per pull request.** Keep refactors, formatting and dependency bumps separate from features.
- **Branch from `main`** and keep your branch up to date by rebasing or merging `main`.
- **Commit messages:** a short imperative summary line ("Add Grok routine check-in to the inbox"), then
  a blank line and any detail. Reference issues with `Fixes #123`.
- **Tests:** backend changes come with tests against real Postgres, including one that proves another
  tenant's data cannot be read or written. UI changes are checked in dark and light themes.
- **Docs:** update `.env.example` for new settings and the relevant file under `docs/` when behaviour changes.
- **Migrations:** add a new file in `db/migrations/`; never edit one that is already on `main`.
- **No secrets or personal data** in code, tests, fixtures, docs or screenshots. Use placeholders such as
  `https://demarly.example.com` and `owner@example.com`.
- Fill in the pull request template, including what you ran and what you checked by hand.

A maintainer will review your pull request. Expect questions; small, well-tested changes are merged fastest.

## Reporting bugs and requesting features

Use the issue templates. For security problems, follow [SECURITY.md](SECURITY.md) and report privately.

## Code of conduct

This project follows the [Contributor Covenant](CODE_OF_CONDUCT.md). By participating you agree to uphold it.
