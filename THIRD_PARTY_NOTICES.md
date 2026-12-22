# Third-party notices

Demarly includes or adapts work from the projects below. Adapted files keep their licence header.
When you adapt code from another project, check that its licence is compatible and append one line to
the matching table. Do not copy code whose licence restricts hosted use or is otherwise incompatible.

Runtime dependencies installed from PyPI and npm are listed in `api/uv.lock` and `web/package-lock.json`
with their own licences and are not repeated here.

## Code and designs adapted

| Where in this repo | Source | Licence | What was taken |
|---|---|---|---|
| `web/src/features/desk/composer-loader.tsx` | [BoardUI Composer Loader](https://github.com/BoardUI/boardui/blob/8190cb4318307e7c3ed193e2a6bc6c18fcc73517/components/application/composer-loader/composer-loader.tsx) | MIT, © 2026 Mertcan Dundar Esmergul (BoardUI) | The moving SVG stroke and glow adapted for the active Desk composer, with semantic colours and reduced motion. |
| `api/demarly/adapters/base.py` | Paperclip, `packages/adapter-utils/src/types.ts` (`ServerAdapterModule`, `AdapterConfigSchema`, `TranscriptEntry`) | MIT, © 2025 Paperclip AI | Contract shape and event-kind names, re-expressed as Python dataclasses and a Protocol. No code copied. |
| `api/demarly/net.py` | Paperclip, `server/src/services/remote-http-fetch.ts` | MIT, © 2025 Paperclip AI | The idea: resolve once, validate every address, connect to the approved address with the original host name for TLS, never follow redirects. Independent implementation on httpx. |
| `api/demarly/safety.py` | Demarly v1, `backend/agents/core/prompt_safety.py` | Demarly's own code | `wrap_untrusted` and `sanitize_inline`, ported with the opening-tag case added. |
| `api/demarly/secrets.py` | Demarly v1, `backend/app/services/credential_service.py` | Demarly's own code | The Fernet-at-rest pattern only; the Supabase-based service was not ported. |
| `web/src/components/ui/{button,dialog,sheet,select,dropdown-menu,tabs,table}.tsx`, `web/src/lib/utils.ts` | shadcn/ui | MIT | Component structure, adapted and re-skinned. |
| `web/src/app/fonts/`, `web/public/licenses/` | Young Serif and Instrument Sans | SIL OFL 1.1 | Font files bundled with their licence texts. |
| `web/src/vendor/org-layout/layout.ts` | Paperclip, `ui/src/pages/org-chart/layout.ts` (`layoutOrganization`) | MIT, © 2025 Paperclip AI | The tiered tree packing, with the `OrgNode` type import replaced by a local interface. The edge router in the same file was left out. |
| `api/demarly/adapters/runs_http.py` | Paperclip, `packages/adapters/hermes/src/gateway/server/execute.ts` | MIT, © 2026 Nous Research | Runs API client: request body, SSE-plus-poll loop, terminal status mapping, usage and cost parsing. Re-expressed in Python on httpx. |
| `web/src/components/ui/segmented-control.tsx` | affectUI, `components/segmented-control-clean.tsx` | MIT, © 2026 Florian Höller (adfects) | SegmentedControl: the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/toggle-group.tsx` | affectUI, `components/toggle-group-clean.tsx` | MIT, © 2026 Florian Höller (adfects) | ToggleGroup: the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/thinking-loader.tsx` | affectUI, `components/thinking-loader-clean.tsx` | MIT, © 2026 Florian Höller (adfects) | ThinkingLoader: the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/tool-call-card.tsx` | affectUI, `components/tool-call-card-clean.tsx` | MIT, © 2026 Florian Höller (adfects) | ToolCallCard, ToolCallGroup (labels made sentence case): the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/decision-inbox.tsx` | affectUI, `components/decision-inbox-clean.tsx` | MIT, © 2026 Florian Höller (adfects) | DecisionInbox: the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/spinner.tsx` | affectUI, `components/spinner-clean.tsx` | MIT, © 2026 Florian Höller (adfects) | Spinner: the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/scroll-area.tsx` | affectUI, `components/scroll-area-clean.tsx` | MIT, © 2026 Florian Höller (adfects) | ScrollArea: the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/hover-card.tsx` | affectUI, `components/hover-card-clean.tsx` | MIT, © 2026 Florian Höller (adfects) | HoverCard: the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/notification-stack.tsx` | affectUI, `components/notification-stack-clean.tsx` | MIT, © 2026 Florian Höller (adfects) | NotificationStack (type renamed StackNotice; label made sentence case): the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/number-ticker.tsx` | affectUI, `motion/number-ticker.tsx` | MIT, © 2026 Florian Höller (adfects) | NumberTicker: the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/shimmer.tsx` | affectUI, `motion/shimmer-loader.tsx` | MIT, © 2026 Florian Höller (adfects) | ShimmerText, ShimmerBlock (renamed from Skeleton): the whole file, colours re-pointed at Demarly tokens through the `--aui-*` bridge in `globals.css`. |
| `web/src/components/ui/*` (button, card, badge, dialog, select, switch, checkbox, input, kbd, empty-state, tooltip, dropdown-menu) | affectUI clean variants | MIT, © 2026 Florian Höller (adfects) | Proportions, states and micro-motion only; re-implemented with Tailwind on Base UI. No code copied. |
| `web/public/logos/agents/*.svg` | LobeHub Icons, `@lobehub/icons-static-svg` 1.107.0 | MIT (icon set); each logo is a trademark of its owner | Product marks for Claude, Claude Code, OpenAI, Codex, Grok, Grok Bot, Hermes Agent, OpenClaw, Muse, Meta, Gemini, Antigravity, Cursor and OpenCode, used unmodified to identify the agent product a user has connected. |
| `api/demarly/features/managed_agents/boat.py` | [Rakazo Boat provider](https://github.com/elie222/rakazo/tree/2cc6e8ea94c5bd4d779847d74a6d61ca927cec09/packages/adapters/src/providers/computer/boat) | Apache-2.0 | Lifecycle, polled readiness, retry classification and rate-limit handling informed the independent Python client. |
| `runtime/managed-agent` | [Pi](https://github.com/earendil-works/pi), `@earendil-works/pi-agent-core` and `@earendil-works/pi-ai` | MIT | Pinned runtime dependencies for the OpenRouter engine. Package notices travel with the guest release. |
| `runtime/screen-tools` bundle (built into the API image) | Ubuntu 24.04 packages `x11vnc` (GPL-2.0), `websockify` (LGPL-3.0), noVNC from `novnc` (MPL-2.0) and their dependencies | Each package's own licence | Unmodified Ubuntu binary packages and noVNC's web files, redistributed to agent VMs. Each package's copyright file travels with it; sources are in the Ubuntu archive. |

## Spatial views

- The web app uses [gl-matrix](https://github.com/toji/gl-matrix) 3.4.4 for camera and projection math in the agent map and Knowledge graph. The MIT notice ships in `web/public/licenses/gl-matrix-MIT.txt`.
- The map adapts the curved links and depth cues of [affectUI Model Orbit](https://github.com/flohoeller/affectui/blob/b4c3d125d7b57b057a27febfd04ecb58646f2b29/illustrations/model-orbit.tsx) (MIT, © 2026 Florian Höller). The original notice is in `licenses/affectui-MIT.txt`.

## Licence texts

Full licence texts for adapted code ship in `licenses/`:

- BoardUI (MIT, © 2026 Mertcan Dundar Esmergul) in `licenses/boardui-MIT.txt`
- Paperclip (MIT, © 2025 Paperclip AI): `licenses/paperclip-MIT.txt`
- affectUI (MIT, © 2026 Florian Höller): `licenses/affectui-MIT.txt`
- Young Serif and Instrument Sans (SIL OFL 1.1): `web/public/licenses/`
- Rakazo Boat provider (Apache-2.0): no code copied; see https://www.apache.org/licenses/LICENSE-2.0

## Product trademarks

- The sample workspace uses app marks from [Simple Icons](https://github.com/simple-icons/simple-icons/tree/16.39.0) 16.39.0, plus the Slack and LinkedIn paths from [11.15.0](https://github.com/simple-icons/simple-icons/tree/11.15.0/icons) in `web/src/features/connectors/demo-marks.ts` (CC0-1.0). Trademarks belong to their respective owners.

- `web/public/logos/agents/openai-dot.svg`. OpenAI owns the Dots mark, used to identify the Dots product. Source: [Meet dots](https://learn.chatgpt.com/docs/dots), the inline SVG for the Dots character icon.
- `web/public/logos/agents/claude-duet.svg`. Anthropic, PBC owns the Claude Duet mark, used to identify the Claude Duet product. Source: [Introducing Claude Duet](https://claude.com/resources/articles/claude-duet) ([app icon SVG](https://assets.claude.com/9273e22b909074c1c2d42ca3514a239623f8af40.svg)).
