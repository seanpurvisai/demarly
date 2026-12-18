# Cloudflare deployment kit

This folder holds the Worker (`worker.ts`), its config (`wrangler.jsonc`) and the two images (`api.Dockerfile`, `web.Dockerfile`) that run Demarly on Cloudflare Containers. The [deployment guide](../../docs/guides/DEPLOY-CLOUDFLARE.md) walks through account setup, secrets, deploy and rollback.

The same two images also power the self-hosted Docker Compose stack (`docker compose --profile full up`, see [SELF-HOST.md](../../docs/guides/SELF-HOST.md)). Neither image contains secrets: configuration arrives as environment variables when the container starts. Both run as unprivileged users and pin their base images by digest.

## What you must set

`wrangler.jsonc` ships with placeholders. Replace each one before `wrangler deploy`; until you do, the Worker answers `503 Demarly API is awaiting configuration.`

| Key | Placeholder | Set it to |
|---|---|---|
| `name` | `demarly` | Your Worker name. |
| `vars.PUBLIC_API_URL`, `vars.PUBLIC_WEB_URL` | `https://demarly.replace-me.workers.dev` | The same HTTPS origin: `https://<worker-name>.<your-subdomain>.workers.dev` or your custom domain. |
| `vars.MCP_ORIGINS` | the placeholder origin plus `https://claude.ai,https://chatgpt.com` | Your origin plus the browser MCP client origins you use. |
| `vars.R2_BUCKET` | `replace-me-demarly-blobs` | Your private bucket. |
| `vars.R2_ENDPOINT_URL` | `https://replace-me-account-id.r2.cloudflarestorage.com` | `https://<ACCOUNT_ID>.r2.cloudflarestorage.com` |

To keep your real values out of git, copy `wrangler.jsonc` to `wrangler.local.jsonc` (git-ignored), edit the copy, and pass `-c wrangler.local.jsonc` to every `wrangler` command (`secret put`, `deploy`, `tail`).

Secrets (`npx wrangler secret put <NAME>`): `DATABASE_URL`, `SECRETS_KEY`, `OWNER_PASSWORD_HASH`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`. Optional integration keys (`COMPOSIO_API_KEY`, `ROUTER_MODEL_API_KEY`, `EMBEDDINGS_API_KEY`, ...) are secrets too; their URLs and model names go in `vars`. The Worker forwards only the names listed in `worker.ts`. Never commit a `.dev.vars` file; it is git-ignored.

## Validate the Worker locally

Use Node 24 and run these commands in this folder. After dependencies are installed the check works offline: it runs the Worker unit tests, type-checks the router and bundles the real Wrangler config with a dry run (container rollout disabled). On Windows PowerShell use `npm.cmd`.

```sh
npm ci
npm run deploy:check
```

The Worker starts the API with `TRUSTED_CLIENT_IP_HEADER=X-Demarly-Client-IP` and overwrites that header from `CF-Connecting-IP` on API requests. Keep the API container reachable only through the Worker.

## Build and test the containers

From the repo root, start the development Postgres (port 5433) and use a dedicated `demarly_deploytest` database; the API image creates it and applies every migration at start. Choose a throwaway password when the hash utility prompts. If you changed `POSTGRES_PASSWORD`, set `DEPLOYTEST_DATABASE_URL` accordingly.

```powershell
docker compose up -d db
$env:OWNER_PASSWORD_HASH = uv run --project api python -m demarly.scripts.hash_password
$env:SECRETS_KEY = uv run --project api python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
docker compose -f deploy/cloudflare/docker-compose.local.yml up -d --build --wait
uv run --project api python deploy/cloudflare/smoke.py
```

The containers run on separate loopback ports (API 18100, web 13100). The smoke script prompts for the test password and exercises health, login, the MCP 401 and discovery response, the OAuth redirect, live Desk SSE and a WebSocket upgrade.

## Test the same origin with Wrangler

Native Windows Wrangler cannot run local Containers. Use a Linux shell with Node 24 and Docker, such as WSL 2 with Docker Desktop integration, and install the Wrangler dependencies with Linux Node there. Stop the Compose stack first, then write the loopback test credentials to `.dev.vars` in this folder (PowerShell shown):

```powershell
docker compose -f docker-compose.local.yml down
@(
  'DATABASE_URL=postgresql://demarly:demarly@host.docker.internal:5433/demarly_deploytest'
  "OWNER_PASSWORD_HASH=$env:OWNER_PASSWORD_HASH"
  "SECRETS_KEY=$env:SECRETS_KEY"
) | Set-Content -LiteralPath .dev.vars -Encoding ascii
```

From this folder in the Linux shell, run Wrangler in local mode:

```sh
npm ci
WRANGLER_SEND_METRICS=false CLOUDFLARE_LOAD_DEV_VARS_FROM_DOT_ENV=false npx wrangler dev --local --ip 127.0.0.1 --port 18787 --test-scheduled --var PUBLIC_API_URL:http://localhost:18787 --var PUBLIC_WEB_URL:http://localhost:18787 --var MCP_ORIGINS:http://localhost:18787 --var STORAGE_BACKEND:disk
```

Wrangler loads `.dev.vars` without variable expansion, so the `$` characters in the password hash reach the API unchanged. From a second shell in this folder, run the scheduled probe and the smoke test through the Worker:

```sh
curl --fail http://localhost:18787/__scheduled
uv run --project ../../api python smoke.py --api http://localhost:18787 --web http://localhost:18787
```

## R2 tests

The API image includes an S3 client for R2; local development uses disk. The R2 test runs against real Postgres tenants and a Moto S3 server on loopback. From `api/`:

```sh
uv run --with-requirements ../deploy/cloudflare/r2-requirements.txt --with 'moto[server]==5.2.6' pytest -q tests/test_r2_storage.py
```

## Managed agents on Boat (experimental, optional)

Managed agents are off unless `DEMARLY_MANAGED_AGENTS_PROVIDER` is set. To try the Boat provider, use a separate Worker, database, bucket, password hash and secrets key from your main instance. Add `"DEMARLY_MANAGED_AGENTS_PROVIDER": "boat"` to `vars`, store `DEMARLY_BOAT_API_KEY` and `OPENROUTER_API_KEY` as secrets (a scoped Boat key and an inference key with a spending limit), and set `DEMARLY_BOAT_ORG`, `DEMARLY_BOAT_SIZE` and `DEMARLY_BOAT_NETWORK_JSON` for your Boat workspace. Changing the provider restarts the API container; apply it with `--durable-objects-code-update-mode immediate` and recycle the API container after rotating a key. Design notes: [MANAGED-BOAT-AGENTS.md](../../docs/build/MANAGED-BOAT-AGENTS.md).

The API image builds the guest release from `runtime/managed-agent` (archive and SHA-256 in `/app/releases/managed-agent`) and an offline bundle of x11vnc, websockify and noVNC from an `ubuntu:24.04` amd64 stage with `runtime/screen-tools/build-bundle.sh` (in `/app/releases/screen-tools`). Managed VMs cannot reach apt, so the API uploads that bundle to a VM that lacks the tools. Check both from the repo root:

```sh
docker build --tag demarly-api-check --file deploy/cloudflare/api.Dockerfile .
docker run --rm --workdir /app/releases/managed-agent --entrypoint sh demarly-api-check -c 'sha256sum -c *.sha256'
docker run --rm --workdir /app/releases/screen-tools --entrypoint sh demarly-api-check -c 'sha256sum -c *.sha256'
```

## Local cleanup

After stopping Wrangler, run from the repo root. Keep the development Postgres running.

```powershell
docker compose -f deploy/cloudflare/docker-compose.local.yml down
docker image rm demarly-deploytest-api demarly-deploytest-web
docker exec demarly-v2-db dropdb -U demarly --if-exists demarly_deploytest
Remove-Item -LiteralPath deploy/cloudflare/.dev.vars -ErrorAction SilentlyContinue
Remove-Item Env:OWNER_PASSWORD_HASH, Env:SECRETS_KEY -ErrorAction SilentlyContinue
```
