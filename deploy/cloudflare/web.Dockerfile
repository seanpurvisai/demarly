# Web image (Next.js standalone). It calls the API on the same origin at /api, so it needs a router in
# front: the Cloudflare Worker, or the Caddy proxy in docker-compose.yml. Runs as the `node` user.
FROM node:25-bookworm-slim@sha256:81db02c4b671288a03915da9534dbd54f96d0e7c24d80ccc54f5b36b2e684370 AS build
WORKDIR /app
ENV NEXT_DIST_DIR=.next-cloudflare NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_API_URL=/api
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/next.config.ts ./next.base.config.ts
COPY web/postcss.config.mjs web/tsconfig*.json ./
COPY web/src ./src
COPY web/public ./public
COPY deploy/cloudflare/next.config.ts ./next.config.ts
RUN npm run build

FROM node:25-bookworm-slim@sha256:81db02c4b671288a03915da9534dbd54f96d0e7c24d80ccc54f5b36b2e684370
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3100 HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/.next-cloudflare/standalone ./
COPY --from=build --chown=node:node /app/.next-cloudflare/static ./.next-cloudflare/static
COPY --from=build --chown=node:node /app/public ./public
USER node
EXPOSE 3100
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s \
    CMD ["node", "-e", "fetch('http://127.0.0.1:3100/', {redirect:'manual'}).then(r => process.exit(r.status >= 200 && r.status < 400 ? 0 : 1), () => process.exit(1))"]
CMD ["node", "server.js"]
