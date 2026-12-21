## What and why

<!-- What does this change do, and why? Link the issue it addresses, e.g. "Closes #123". -->

## How it was tested

<!-- Commands you ran and what you checked by hand. -->

- [ ] API: `uv run ruff check` and `uv run pytest` (from `api/`)
- [ ] Web: `npm run typecheck`, `npm run lint` and `npm test` (from `web/`)
- [ ] Exercised the change for real (route, page or tool)

## Checklist

- [ ] Queries filter by the verified tenant; a test shows another tenant cannot read or write the new data
- [ ] Untrusted text (knowledge, connector results, agent output) reaching a model goes through `wrap_untrusted`
- [ ] No secrets, real hostnames, account IDs or personal data in code, tests, docs or screenshots
- [ ] New settings are documented in `.env.example`; new migrations are new files (existing ones untouched)
- [ ] Docs updated where behaviour changed
- [ ] First contribution: I posted the agreement comment from [CLA.md](../blob/main/CLA.md)
