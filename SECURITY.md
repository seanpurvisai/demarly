# Security policy

Demarly is **beta** software. It handles credentials for your agents and connected apps, so please report
security problems privately and give us a chance to fix them before they are disclosed.

## Reporting a vulnerability

Report vulnerabilities through **GitHub's private vulnerability reporting**: open the repository's
**Security** tab and choose **Report a vulnerability**. This creates a private security advisory that only
the maintainers can see.

Please do not open a public issue, pull request or discussion for a vulnerability, and do not include
exploit details anywhere public.

A helpful report includes:

- what is affected (component, route, MCP tool, commit),
- steps to reproduce or a proof of concept,
- the impact you expect (for example cross-tenant access, credential exposure, SSRF),
- any suggested fix.

We aim to acknowledge reports within a week and to keep you updated until the issue is resolved. We are a
small team, so timelines for fixes depend on severity and complexity. We are happy to credit you in the
advisory unless you prefer to stay anonymous.

## Supported versions

Only the latest commit on the `main` branch is supported. There are no maintained release branches yet;
fixes land on `main`.

## Scope

In scope: the code in this repository (API, web app, MCP endpoint and OAuth, VPS connector, managed-agent
runtime, Docker and Cloudflare deployment kits) when run as documented.

Out of scope:

- deployments that ignore the documented requirements, for example a public instance with
  `AUTH_MODE=local`, a missing `SECRETS_KEY`, or Postgres exposed to the internet;
- vulnerabilities in third-party services and agents Demarly connects to (report those to the vendor);
- denial of service through volume alone, and findings from automated scanners without a demonstrated impact.

## Running Demarly safely

- Use `AUTH_MODE=password` with a strong owner password for anything that is not on `localhost`, and serve
  it over HTTPS only.
- Generate a unique `SECRETS_KEY` and back it up separately from the database.
- Keep Postgres on a private network or loopback, and use a non-default database password.
- Grant agents the narrowest link scopes and connector access they need, and keep approval on for connector writes.
- Treat everything agents, connectors and knowledge pages return as untrusted.

## Disclaimer

Demarly is provided as is, without warranty of any kind. See LICENSE.
