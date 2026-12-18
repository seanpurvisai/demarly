# Deploy Demarly on Cloudflare

This guide runs Demarly on your own Cloudflare account: one Worker routes requests to two Cloudflare Containers (the FastAPI API and the Next.js web app), with Postgres from a managed provider and private blobs in R2. The kit lives in [`deploy/cloudflare/`](../../deploy/cloudflare/README.md). If you only want Demarly on one machine or server, [Docker Compose](SELF-HOST.md) is simpler.

Demarly is beta software. Back up your database and keep your secrets key safe before you rely on it.

## What you need

- A Cloudflare account with **Workers Paid** (Containers require it) and a registered `workers.dev` subdomain, or a custom domain on Cloudflare.
- A Postgres **17** database with the `vector` extension (for example Neon or Supabase).
- Docker running locally (Wrangler builds the images with it) and Node 24.

## Values to set

Every value in [`wrangler.jsonc`](../../deploy/cloudflare/wrangler.jsonc) that contains `replace-me` must be changed. The Worker answers `503 Demarly API is awaiting configuration.` until they are.

| Setting | Where | Value |
|---|---|---|
| `name` | `wrangler.jsonc` | Your Worker name, for example `demarly`. With `workers_dev: true` the public origin is `https://<worker-name>.<your-subdomain>.workers.dev`. |
| `PUBLIC_API_URL`, `PUBLIC_WEB_URL` | `wrangler.jsonc` → `vars` | Both the same HTTPS origin, no path, no trailing slash: `https://<worker-name>.<your-subdomain>.workers.dev` or your custom domain. |
| `MCP_ORIGINS` | `wrangler.jsonc` → `vars` | That origin plus the exact browser MCP client origins you use, comma-separated, for example `https://claude.ai,https://chatgpt.com`. |
| `R2_BUCKET` | `wrangler.jsonc` → `vars` | Your private R2 bucket name. |
| `R2_ENDPOINT_URL` | `wrangler.jsonc` → `vars` | `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`, the S3 endpoint shown for your account. |
| `DATABASE_URL` | Worker secret | TLS connection string for your Postgres database, with `sslmode=require`. |
| `SECRETS_KEY` | Worker secret | A Fernet key (generator below). Back it up with the database. |
| `OWNER_PASSWORD_HASH` | Worker secret | Hash of the owner password (generator below). |
| `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | Worker secrets | An R2 API token with **Object Read & Write** scoped to the bucket. |
| `COMPOSIO_API_KEY`, `ROUTER_MODEL_*`, `EMBEDDINGS_*` | Optional; secrets for keys, `vars` for URLs and model names | See [`.env.example`](../../.env.example). The Worker forwards only the names listed in `worker.ts`. |

## Set up

1. **Worker origin.** In Cloudflare, enable Workers Paid and register your account's `workers.dev` subdomain under Workers & Pages. [workers.dev setup](https://developers.cloudflare.com/workers/configuration/routing/workers-dev/)
2. **Database.** Create a new Postgres 17 database. Enable `vector` and make sure the role can apply the schema, including `CREATE EXTENSION IF NOT EXISTS pgcrypto`. Copy the TLS connection string as `DATABASE_URL` and add `sslmode=require` if it is missing. Keep the provider's `postgres` maintenance database reachable for the same role: the boot migration checks there whether the target database exists. On Supabase, use the direct connection or the port-5432 session pooler, and turn off the Data API. [Neon connection strings](https://neon.com/docs/connect/connect-from-any-app) · [Supabase connection modes](https://supabase.com/docs/guides/database/connecting-to-postgres) · [Supabase Data API settings](https://supabase.com/docs/guides/api/securing-your-api#disable-the-data-api)
3. **R2.** Create a private **Standard** bucket. In R2 → Manage API Tokens, create an **Object Read & Write** token scoped to that bucket and note the Access Key ID, Secret Access Key and S3 endpoint. Keep public bucket access disabled. [R2 setup](https://developers.cloudflare.com/r2/get-started/s3/)
4. **Config.** Edit `deploy/cloudflare/wrangler.jsonc` with the values from the table above, or a git-ignored copy named `wrangler.local.jsonc` that you pass to every `wrangler` command with `-c wrangler.local.jsonc`.
5. **Secrets.** From the repo root, generate the owner password hash and a Fernet key. Store the password in a password manager and keep the Fernet key with your database backups, or stored connector credentials become unreadable.

   ```sh
   uv run --project api python -m demarly.scripts.hash_password
   uv run --project api python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

6. **Deploy.** With Docker running, authorize Wrangler in your account and enter each secret at its prompt. If the first `secret put` offers to create the Worker, accept. On Windows PowerShell use `npm.cmd` and `npx.cmd`.

   ```sh
   cd deploy/cloudflare
   npm ci
   npm run deploy:check
   npx wrangler login
   npx wrangler secret put DATABASE_URL
   npx wrangler secret put SECRETS_KEY
   npx wrangler secret put OWNER_PASSWORD_HASH
   npx wrangler secret put R2_ACCESS_KEY_ID
   npx wrangler secret put R2_SECRET_ACCESS_KEY
   npx wrangler deploy
   ```

   Worker secrets reach the API process when its container starts. To apply a changed secret or variable to a running API, increment `containers[0].image_vars.API_CONTAINER_REVISION` and deploy again; the image label changes and the container rolls out with the new environment. [Worker secrets](https://developers.cloudflare.com/workers/configuration/secrets/) · [Container environment](https://developers.cloudflare.com/containers/examples/env-vars-and-secrets/) · [Rollouts](https://developers.cloudflare.com/containers/configuration/rollouts/)

7. **Check.** When both images have provisioned, open `/api/health` and confirm the database is OK, events are connected, the jobs worker runs and no migrations are pending. Sign in at `/login`. Create an MCP link and confirm an unauthenticated request to it returns 401 with a `WWW-Authenticate` header on the same origin. Open a Desk thread and send a message. Upload and download a knowledge file to exercise R2. VPS connectors use the `wss://` form of the same origin.

## How it runs

- **Two containers.** The kit uses one named Durable Object instance per service and the `basic` instance type for each. Wrangler builds both Dockerfiles with your local Docker engine, uploads them to Cloudflare's registry and rolls out the Worker and containers. [Instance types](https://developers.cloudflare.com/containers/platform/limits/) · [Deploy flow](https://developers.cloudflare.com/containers/guides/deploy/)
- **Next.js on Node.** The web container runs the standalone Next.js server, keeping server rendering, cookies and the auth flow identical to local runs. It sleeps after five idle minutes.
- **One origin.** The Worker sends `/api`, `/mcp`, `/oauth`, `/.well-known`, `/kb/l`, `/releases/vps` and their descendants to FastAPI and everything else to Next.js. The OAuth consent redirect (`/oauth/authorize?request=oar_...` or `?error=...`) goes to Next.js. Upgrade headers and response streams pass through untouched, so Desk SSE, MCP and VPS WebSockets share the host. The Worker overwrites `X-Demarly-Client-IP` from `CF-Connecting-IP` and the API trusts only that header.
- **Jobs stay warm.** The API container does not stop on idle so its job worker keeps running. A cron trigger requests `/api/health` every minute to start it after provisioning or a crash. A rollout can still drop live connections; VPS connectors reconnect and the Postgres job queue reclaims work after missed heartbeats.
- **Direct database access and boot migrations.** The API connects to Postgres over TCP with its own pool (it needs session connections for `LISTEN/NOTIFY`), and applies pending migrations at start under an advisory lock (`AUTO_MIGRATE=true`).
- **Private blobs in R2.** The API uses R2's S3 endpoint through its blob-store interface with a bucket-scoped key. Object keys start with the tenant ID and downloads go through authorized API routes. Container disk is ephemeral, so the Worker requires R2 for any non-localhost origin.

## Costs

Containers, Durable Objects, R2 and your Postgres provider are billed by those providers. Check their current pricing before you deploy: [Containers](https://developers.cloudflare.com/containers/platform/pricing/) · [Durable Objects](https://developers.cloudflare.com/durable-objects/platform/pricing/) · [R2](https://developers.cloudflare.com/r2/pricing/). Sustained API polling can keep a serverless database awake.

## Logs

Use the Cloudflare dashboard's Worker Observability and Containers views for invocation logs, API output and rollout state. `npx wrangler tail` follows Worker logs and `npx wrangler containers list` lists the container applications. Look for failed cron probes and API startup or migration errors.

## Roll back and tear down

- **Roll back.** Before a rollout, note the release you deploy, the current Worker version and image references, and back up Postgres and R2. To roll back, deploy the Worker and Dockerfiles from the previous release together with `npx wrangler deploy --containers-rollout=immediate`, keeping the current secrets and origin. A Worker version rollback alone leaves the container images unchanged. Check that the previous release can use the current schema; if data must be restored, restore into a separate database and bucket first.
- **Tear down.** Back up your data, then run `npx wrangler delete --name <worker-name>` to remove the Worker and its cron. Confirm with `npx wrangler containers list` that both container applications are gone, and delete any that remain with `npx wrangler containers delete <ID>`. Remove unneeded images with `npx wrangler containers images delete <IMAGE:TAG>`, revoke the R2 token, and delete the bucket and database once the backups are confirmed.
