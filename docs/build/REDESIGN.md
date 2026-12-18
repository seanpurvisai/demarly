# Design direction

The visual direction for the web app. `docs/build/DEV-web.md` covers how to apply it in code (tokens,
primitives, theming); this file says what the product should look and feel like.

## Principles

- **Modern product, not a print specimen.** Keep what is Demarly's own (the woven D mark, the lime accent,
  Instrument Sans) and present it as software: soft surfaces, quiet borders, generous spacing.
- **Dark theme by default**, with a light theme behind a toggle.
- **Agent map.** React Flow with animated dashed connection lines in a clear top-down hierarchy. Every agent
  shows the logo of its harness or model (Claude, ChatGPT/OpenAI, Grok/xAI, Muse/Meta, Hermes/Nous, ...) so
  people understand the map at a glance. The orchestrator at the top carries the Demarly mark.
- **Connectors** is a long, scrollable library of Composio toolkits with their logos.
- **Knowledge** is simple: a drop area at the top, search under it, and a knowledge graph of pages and links
  as the main component.

## Direction

- **Dark first.** Design and check every screen in dark; light must still work. The theme is the
  `data-theme` attribute on `<html>` (`"dark"` | `"light"`). Never hard-code a colour: use the semantic
  Tailwind tokens and CSS variables from `web/src/app/globals.css`. Canvas or SVG drawing code reads CSS
  variables with `getComputedStyle` and redraws when `data-theme` changes (watch it with a `MutationObserver`).
- **Feel.** A clean style in the spirit of affectUI (MIT): surfaces a step lighter than the ground, quiet
  borders, comfortable radii (roughly 8–12 px on cards, 6–8 px on controls), restrained depth (a subtle
  shadow or inner border), crisp sans type, small purposeful motion. Take the feel, write our own components.
- **Brand.** Demarly mark and lockup, lime as the accent (lime thread `#B9C77A` on dark, lime ink `#586222`
  on light), Instrument Sans for UI. Young Serif is sparing: the product wordmark and at most the page title;
  never inside cards, nodes or controls.
- **Rules.** Sentence case; status is never colour alone (word or glyph too); accessible contrast (4.5:1
  text, 3:1 UI) in both themes; keyboard operable; reduced motion respected; no emoji; honest copy (for
  example "Stop requested. The agent may still be working in its own app.").
- **Logos.** Harness, model and connector logos identify third-party products. Use them unmodified, at small
  sizes, with the product name beside them or as an accessible label; monochrome marks take `currentColor`
  so they read in both themes; always have a monogram fallback. `simple-icons` provides brand SVG paths;
  Composio serves toolkit logos at `https://logos.composio.dev/api/<slug>`.
- **Shared code.** `globals.css`, `components/ui/`, `components/shell/` and `lib/` hold the tokens,
  primitives and theme switch. Keep primitive names and props stable; pages consume primitives and tokens
  and keep page-specific code inside their feature folder.

## Agent emblem

The **thread node** is the emblem for an agent Demarly runs on its own computer (a managed agent). It is a
secondary brand element that stands for "your agent". The **woven D stays the company and product mark**
everywhere it is today; the thread node never replaces it.

- **Shape:** a soft tile body with the woven D's squared top-left corner, two punch-card slot eyes, and the D's
  thread bar stood upright as an antenna ending in the square node. viewBox `0 0 100 100`, fills only: no
  strokes, gradients, shadows, outlines or 3D.
- **One drawing:** `ManagedMark` (`web/src/features/agents/managed-mark.tsx`) is the only place the paths live in
  code. `AgentLogo` uses it for managed agents; anything else imports it. Do not copy the paths. Static files for
  docs and decks are in `web/public/brand/thread-node*.svg` (mono, lime on flax, reverse on ink).
- **Paint:** thread `currentColor` at 55%, node and body `currentColor`, eyes `var(--managed-eye)` (`#1d1714`
  in dark, `#fffbf3` in light). The body colour comes only from the 32 managed colours in
  `managed-colors.css`; the default is lime. Eyes meet at least 3:1 against every body colour in both themes
  (lowest: brick in dark at 4.6:1, mint in light at 5.0:1; a unit test guards this).
- **Size and space:** 16px minimum; below 20px it sits only on a plain ground. Clear space is at least 12.5% of
  its size on every side. Inside an `AgentLogo` tile it fills 72%; tiles too small to hold it at 16px drop the
  tile and show the bare emblem.
- **Where it appears:** the create-agent sheet (a 64px live preview with the colour named in words), agent
  tiles (list, map, desk chip, handoff rows), the agent page header (48px), and agent empty states (lime, 72px,
  for example "No agents yet. Create one and it gets its own computer to work on.").
- **Motion:** while a managed agent is working, only the node square pulses its opacity (1.6s, `--ease`), off
  under `prefers-reduced-motion`, and always beside a status word. The shape itself never moves.
- **Never:** rotate, stretch, outline or animate the shape; add a mouth or limbs; use round or pill eyes (the
  slot eyes are the signature); put it on a gradient or busy ground; put its face on a product, connector or
  third-party logo. Colour alone never carries status: pair it with a word or glyph.
- **Out of scope:** the marketing site, favicon and app icon, the wordmark and lockup, and third-party agent
  logos, which keep their own marks.

The `/dev/ui` kitchen sink has an "Agent emblem" section with the size ladder, all 32 colours in both themes,
and these rules.
