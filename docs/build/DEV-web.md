# Web (web/): how to run and how to build on it

Next.js 16.4 (App Router, Turbopack), React 19, TypeScript strict, Tailwind v4 (CSS-first), Base UI, SWR. `npm` only.

## Run

```powershell
cd web
npm install                       # once; the lockfile already holds every package features need
$env:NEXT_DIST_DIR=".next-<you>"; $env:PORT="31xx"; npm run dev     # PowerShell
NEXT_DIST_DIR=.next-<you> PORT=31xx npm run dev                     # Git Bash
npm run typecheck; npm run lint; npm test
NEXT_DIST_DIR=.next-<you> npm run build
```

- `PORT` defaults to 3100, `NEXT_DIST_DIR` to `.next`. Set your own dist dir when several dev servers or builds share one checkout.
- API base: `NEXT_PUBLIC_API_URL` (default `http://localhost:8100/api`). The shell works without the API and shows a quiet banner.
- Delete your `.next-<you>` folder when you finish.

## Where your code goes

| What | Where |
|---|---|
| Your route's page | `src/app/(app)/<route>/page.tsx` (replace the placeholder; add files beside it) |
| Feature components, typed API wrappers, SWR hooks | `src/features/<name>/` |
| Lifted third-party code | `src/vendor/` with its licence header |
| Shared primitives, shell, `lib/*`, `globals.css`, `(app)/layout.tsx`, `nav.ts` | Shared code: change it in a focused pull request of its own. |

Routes: `/desk` (also covers `/handoffs/[id]` in the rail), `/agents`, `/agents/new`, `/agents/[id]`, `/connectors`, `/knowledge`, `/knowledge/[pageId]`, `/handoffs/[id]`, `/settings`. `/` redirects to `/desk`. `/dev/ui` is the kitchen sink (not in the nav): every primitive in every state. Copy usage from `src/app/(app)/dev/ui/kitchen-sink.tsx`.

Page skeleton:

```tsx
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
export default function AgentsPage() {
  return (
    <Page>
      <PageHeader title="Agent map" description="..." actions={<Button variant="primary">Connect an agent</Button>} />
      <AgentMap />   {/* from src/features/agents */}
    </Page>
  );
}
```

## Fetching

- `import { api, ApiError, isApiError, apiUrl, upload } from "@/lib/api"`. Paths start with `/` and are relative to the API base: `api.get<Agent[]>("/agents")`, `api.post<T>(path, body)`, `api.put`, `api.patch`, `api.del`. Options take `{ query, signal, headers }`.
- Every failure is an `ApiError` with `status` (0 = no response), `code` (from `{"error": {"code"}}`, or `network_error`, `aborted`, `http_<status>`, `validation_error`), `message` (safe to show) and `details`.
- Reads go through SWR: `useApi<T>(path | null)` from `@/lib/swr` (null skips the fetch). The default fetcher and retry policy (no retries on 4xx) are already installed. Mutate with `api.*`, then `mutate()`.
- Uploads with progress: `upload<T>(path, fileOrFiles, { onProgress: ({ percent }) => ..., fields, signal })`.
- `useMe()` from `@/lib/me` returns `{ me: { user, workspace } }` from `GET /me`.

## Streaming

```tsx
import { useEventStream } from "@/lib/sse";
const { status } = useEventStream<MessageEvent>(`/desk/threads/${id}/events`, (e) => { mutate(); }, {
  enabled: !!id, events: ["message", "handoff"], initialLastEventId: lastSeq,
});
```

The hook reconnects with backoff and resumes from the last `id:` it saw (header on browser retries, `?after=` on fresh connections). `onEvent` need not be memoised. `e.data` is parsed JSON when possible.

## Look and feel

`docs/build/REDESIGN.md` is the design direction. In short: **dark by default**, light kept; affectUI's clean style
(soft surfaces a step lighter than the ground, quiet edges, 6 px controls, 10 px cards, 16 px dialogs, a
restrained lift, small purposeful motion); the Demarly mark and the lime accent; Instrument Sans for all UI
text; Young Serif only for the wordmark and the page title in `PageHeader`.

## Theming

- The theme is `data-theme="dark" | "light"` on `<html>`. The inline `THEME_SCRIPT` (root layout) sets it
  before first paint from `localStorage["demarly-theme"]` (`"dark" | "light" | "system"`; anything else or no
  storage means dark), together with `color-scheme` and the `theme-color` meta.
- `ThemeProvider` (root layout) keeps it in sync with the stored choice, the OS (for System) and other tabs.
  Read or change it with `useTheme()` from `@/components/theme`: `{ theme, preference, setPreference }`.
- The switch lives in the shell: rail footer (segmented Dark / Light / System), the compact icon menu when the
  rail is collapsed and in the mobile top bar. Any page may render `<ThemeSwitch />` (`compact`, `showLabels`).
- Any element can carry `data-theme` to render a subtree in the other theme (the kitchen sink does). Tokens
  follow the nearest `[data-theme]`. Tailwind's `dark:` variant only checks for *a* dark ancestor, so for
  theme-only content (logos, art) use the `dark-only` / `light-only` utilities, which are exact.
- Logic and tests: `src/components/theme/theme-core.ts`, `theme.test.tsx`.

## Tokens

Use the Tailwind names, never hex. Every pair below is checked in both themes (table on `/dev/ui`, data in
`src/app/(app)/dev/ui/contrast-data.ts`): text 4.5:1 or more (lowest: 4.64 dark, 4.62 light), control
outlines, focus ring and fills 3:1 or more (lowest: 3.32 dark, 3.19 light). Translucent tokens were checked
composited on the grounds they sit on.

| Role | Tailwind | Dark | Light | Use |
|---|---|---|---|---|
| Frame | `bg-sunken` | `#100C0B` | `#EFE8DD` | App frame and rail behind the main canvas, wells |
| Ground | `bg-background` | `#161211` | `#F8F4ED` | The main canvas (pages render on it) |
| Surface | `bg-surface` | `#1E1918` | `#FFFDF9` | Cards, panels, inputs |
| Raised | `bg-raised` | `#272120` | `#FFFFFF` | A step above surface: card on card, segmented thumb, secondary hover |
| Overlay | `bg-overlay` | `#2A2321` | `#FFFEFB` | Menus, popovers, dialogs, sheets, toasts |
| Muted surface | `bg-surface-muted` | `#1A1514` | `#F2ECE2` | Code blocks, tracks, disabled fills |
| Hover / selected | `bg-hover`, `bg-selected` | flax 6% / lime 12% | ink 5% / lime 10% | Washes that work on any surface |
| Edges | `border-rule`, `border-rule-strong` | `#2F2826`, `#433936` | `#E6DDD0`, `#D3C6B5` | Quiet edges (decorative) / overlays, secondary buttons |
| Control edge | `border-control` | `#82716A` | `#958072` | Input, checkbox, switch outlines (3:1) |
| Text | `text-foreground`, `text-muted-foreground`, `text-subtle-foreground` | flax `#F5EDDE`, `#B8A99E`, `#A6978C` | ink `#30201E`, clay `#5C4841`, `#74615A` | Body / secondary / hints, placeholders, meta |
| Accent | `text-accent`, `bg-accent-soft` | lime thread `#B9C77A` | lime ink `#586222` | Links, ids, live work, selection, focus (`ring`) |
| Primary | `bg-primary`, `text-primary-foreground`, `-hover`, `-pressed` | lime thread on near-black | lime ink on cream | One solid action per view |
| Status | `text-success`/`-soft`, `text-attention`/`-soft`, `text-danger`/`-soft`, `text-info`/`-soft` | `#8DD0A4`, `#EBC875`, `#F0A090`, `#9CC2F0` | `#2F6B3F`, `#7A5708`, `#A3311F`, `#2C5D94` | Pills, notices, badges (always with a word or glyph) |
| Danger fill | `bg-danger`, `text-danger-foreground` | | | Only the confirm button of a destructive ConfirmDialog |
| Tooltip | `bg-tooltip`, `text-tooltip-foreground` | | | Tooltips |
| Scrim | `bg-scrim` | | | Behind dialogs and sheets |

- **Radii:** `rounded-xs` 4 (chips, keys, badges), `rounded-sm` 6 (buttons, inputs, menu rows), `rounded-md` 8
  (nav items, icon tiles), `rounded-lg` 10 (cards, menus, popovers), `rounded-xl` 12 (main canvas, drop zone),
  `rounded-2xl` 16 (dialogs), `rounded-full`.
- **Elevation:** `shadow-xs` (buttons, inputs), `shadow-sm` (cards), `shadow-md` (hovered cards, tooltips),
  `shadow-lg` (menus, popovers, toasts), `shadow-xl` (dialogs, sheets). Edges come from borders; shadows lift.
- **Type:** `text-caption` 12/16, `text-small` 13/20 (most UI), `text-body` 15/24 (reading text),
  `text-section` 16/24 and `text-title` 24/32 with `font-display` (Instrument Sans semibold, tight),
  `font-brand` (Young Serif, 400 only) for the wordmark and page title. Weights: 400, 500 (`font-medium`,
  labels and buttons), 600 (titles). `tabular`, `font-mono`.
- **Motion:** one easing `var(--ease)` (also `ease-out`), `--duration-fast` 120 ms (colour), `--duration-base`
  180 ms (popovers, glides), `--duration-slow` 280 ms (dialogs, sheets). Utilities: `press` (97% while held),
  `popup-motion` (fade + scale for Base UI popups), `toast-enter`, `skeleton-pulse`, `working-dot`. All stop
  under `prefers-reduced-motion`.
- **Other utilities:** `selected-bar` (2 px lime bar on the left), `elevation-card`, `elevation-popover`,
  `elevation-dialog`, `dark-only`, `light-only`.
- Old names all still work (`bg-surface-muted`, `border-rule-strong`, `text-accent` ...); they now point at the
  values above. The `--pr-ink-*` brand palette stays in `globals.css` for reference only.

## Drawing on canvas or SVG with theme colours

```tsx
import { useThemeColors } from "@/components/theme/theme-colors";
const VARS = ["--foreground", "--muted-foreground", "--rule-strong", "--accent", "--surface"] as const; // module constant
const c = useThemeColors(VARS);            // re-reads when data-theme changes
useEffect(() => { if (!c["--accent"]) return; draw(ctx, c); }, [c]);   // redraw on change
```

- Values are computed CSS colours (hex or `rgb(... / a)`); canvas accepts them as-is. Skip drawing while a
  value is empty (server render, first client render).
- Outside React: `readThemeColor("--accent", el?)` and `onThemeChange(cb)` (a MutationObserver on
  `data-theme`, returns an unsubscribe).
- SVG inside React can simply use `fill="var(--accent)"` / `stroke="currentColor"` with a Tailwind text
  class; it follows the theme without any code.
- Edges and lines: `--rule-strong` for idle links, `--accent` for live ones, `--control` where a line must
  reach 3:1. Labels: `--foreground` / `--muted-foreground` on `--surface`.

## Page patterns settled in the polish pass (2026-12)

- **Agent map** (`features/agents/map-model.ts`, `agent-map.tsx`). Top-down tree. A manager with up to
  `MAX_ROW` (4) reports gets one centred row; with more, reports without reports of their own come first
  in rows of four, then the managers, and the rows split either side of a trunk channel straight below
  the manager. Every line is a rounded orthogonal path (`reportingPath`): down the trunk, one turn above
  its row (`edge.drop`), down into the card. The camera opens at zoom 0.8 or more (`MIN_FIT_ZOOM`) and
  pans instead of shrinking cards; the fit button does the same. Saved positions win; an agent without
  one goes to its auto-layout spot if free, else the nearest free spot under its manager
  (`placeNodes`, never overlapping). "Tidy layout" saves the fresh auto-layout for every card (the API
  has no way to clear a position) and is enabled only when a card sits off its automatic spot.
  Idle lines drift slowly in `--control`; a line into an agent with work in flight runs faster in
  `--accent` with a moving dot; reduced motion shows a static "In flight" tag instead.
- **Agent logos.** `AgentLogo` everywhere an agent is named: map, list, detail, pickers, wizard, Desk
  (tickets, results "via", questions, choice candidates, `@` picker, needs-you rows), the handoff page
  header and Settings links (by `link_kind`). The Desk helpers are `AgentAvatar`, `AgentRef` (logo + name
  with a hover preview) and `useAgent` in `features/desk/agent-chip.tsx`.
- **Desk transcript.** Your messages: right-aligned soft card. Orchestrator and agents: a 28 px logo
  column (the Demarly mark for the orchestrator) and a label line. System notes: a quiet centred line.
  Handoff tickets show the agent logo, a thin lime run along the top while in flight and the progress line
  in `ShimmerText`. The composer is one rounded box (textarea, attach, Send); the routing hint sits above it.
- **Needs you.** `NeedsYouSync` is mounted once in `(app)/layout.tsx`, so the top-bar count and the Desk
  lists stay live on every page. Do not call `useNeedsYouCount` for it elsewhere.
- **Knowledge graph** colours come from `useThemeColors(GRAPH_COLOR_VARS)` and are handed to
  `GraphViewport.setColors`; the viewport no longer watches `data-theme` itself.
- **Settings, links.** The link sheet lists the link's OAuth grants ("Signed-in apps",
  `GET /oauth/links/{id}/grants`, revoke with `DELETE /oauth/grants/{id}`).

## Which primitive for what

All in `src/components/ui/` (file name in brackets). Names, exports and props of the older primitives did not
change in the redesign; some gained optional props (noted).

| Need | Use |
|---|---|
| Next useful action | `Button variant="primary"`, **one per view** (`button`). Sizes sm 28, md 32, lg 40, icon 32, icon-sm 28 |
| Any other action | `Button` (secondary is the default), `ghost` for toolbars/icon buttons, `link` |
| Destructive | `danger-ghost` row action, then `ConfirmDialog destructive` (`confirm-dialog`); never a solid red button outside the confirm |
| Busy button | `<Button pending>` (working dots, keeps the label) |
| Anything in progress | `<Working label="Uploading" />` (`working`); `Spinner` for tight spots (`spinner`); `ShimmerText` for a "Reading sources" line (`shimmer`) |
| An agent thinking | `ThinkingLoader phases done` (`thinking-loader`) |
| A tool call | `ToolCallCard` / `ToolCallGroup` (`tool-call-card`) |
| Quick decisions | `DecisionInbox decisions onDecide` (`decision-inbox`) |
| Status of agent, handoff, connector, source | `<StatusPill status={raw} />` (`status-pill`): tinted pill with glyph; `variant="plain"` in dense rows. Mapping and tones in `src/lib/status.ts` (ready/done/connected are now `success`, working/processing `active`) |
| Ids and citations | `<IdTag id="ho_0042" copyable />`: mono, tabular, lime (`id-tag`) |
| Endpoint, token shown once, JSON, logs | `<CodeBlock label code />` with copy (`code-block`) |
| Lists, master/detail rails | `List` + `ListRow selected render={<Link/>}` (`list`) |
| Tabular data | `Table`, `TableRow selected interactive` (`table`); wrap in `Panel className="overflow-hidden"` for a card |
| A boxed region | `Panel`, `PanelHeader`, `PanelTitle`, `PanelBody`, `PanelFooter` (alias `Card*`); new optional `interactive` (hover lift) and `selected` (`card`) |
| Forms | `FormField label hint error` wrapping `Input`, `Textarea` (auto-grow), `Select`, `Checkbox`, `Switch` |
| One of a few options | `RadioGroup` + `RadioItem`, or `RadioGroup variant="cards"` + `ChoiceCard icon label description` (`radio-group`) |
| Switch views or filters | `SegmentedControl options value onChange` (`variant` buttons / tray / underline, `kind="tabs"`) (`segmented-control`); several on/off chips: `ToggleGroup` (`toggle-group`) |
| Files | `DropZone onFiles` (`drop-zone`) + `upload()` |
| Section label above a heading | `SectionSlug` (lime 13 px medium, sentence case) |
| Page/tab views | `Tabs`, `TabsList`, `TabsTab`, `TabsPanel` (underline with a gliding 2 px lime line) |
| Detail panel | `Sheet` + `SheetContent side="right"` |
| Modal form | `Dialog` + `DialogContent` |
| Row menu | `DropdownMenu` (`variant="danger"` items; icons in items are fine) |
| Small floating card | `Popover` + `PopoverTrigger` + `PopoverContent title description` (`popover`) |
| Preview on hover | `HoverCard content` (`hover-card`); never the only copy of something important |
| Icon button label | `Tooltip content` (never the only copy of something important) |
| Long box that scrolls | `ScrollArea maxHeight` (`scroll-area`) |
| Page-level message | `Notice tone="attention" title action` (`notice`) |
| Transient confirmation | `const { toast } = useToast(); toast({ title, tone })` (`toast`) |
| Product news, tips | `NotificationStack notices` (`notification-stack`) |
| Nothing yet | `EmptyState title description action icon? art? align?` (`empty-state`; new optional `icon`, `align`) |
| Loading | `Skeleton`, `SkeletonRows`, `ShimmerBlock` |
| A count that changes | `NumberTicker value` (`number-ticker`) |
| Keys | `Kbd` |
| Counts, kinds, scopes | `Badge` (`neutral`, `strong`, `accent`, `success`, `attention`, `danger`, `info`, `count`); not for status |
| Page title | `PageHeader title description actions slug` (title in Young Serif; new optional `titleFace="sans"`) |
| Top-bar "Needs you" count | `useNeedsYouCount(n, href)` from `@/components/shell/needs-you` (Desk feature owns it) |
| Theme | `useTheme()`, `ThemeSwitch` from `@/components/theme` |
| Names | `ORCHESTRATOR_NAME` ("Demarly"), `SURFACES` from `@/lib/brand`. Never hard-code the name. |
| Dates, durations, ids | `@/lib/format`: `formatRelative`, `formatDuration`, `formatElapsed`, `formatTime`, `formatCount`, `formatBytes`, `formatUsd`, `formatPublicId`; render inside `tabular` |

The components lifted from affectUI (segmented-control, toggle-group, thinking-loader, tool-call-card,
decision-inbox, spinner, scroll-area, hover-card, notification-stack, number-ticker, shimmer) are single files
with their own injected CSS. They read our tokens through the `--aui-*` bridge in `globals.css`; do not wrap
them in Tailwind colour classes (they do not reach inside), and do not edit their colours in place.

## Do

- Design and check every screen in dark first, then light, at 1280 px and at phone width.
- Use the semantic tokens; `var(--token)` in canvas/SVG via `useThemeColors`.
- Show third-party product logos (harness, model, connector) unmodified at small sizes with the product name
  beside them or as the accessible label; monochrome marks in `currentColor`; always a monogram fallback.
- Sentence case everywhere, including buttons, tabs, menu items, badges and titles.
- Status is never colour alone: `StatusPill`, or word + glyph.
- Keyboard: every control reachable and operable; focus is the 2 px lime ring (do not remove outlines).
- Respect reduced motion (the base layer already stops animations; do not add JS motion that ignores it).

## Do not

- No hex or rgb values in feature code, no default Tailwind palette (`bg-white`, `text-gray-500` produce nothing).
- No chat bubbles: transcripts are full-width entries with a small label line.
- No emoji, no robot or sparkle icons. (Product logos are fine and wanted.)
- No tracked-caps eyebrows (`uppercase tracking-wide`). Use `SectionSlug`.
- Young Serif only via `font-brand`, for the wordmark and page titles; never inside cards, nodes or controls.
  No faux bold (it is 400 only, enforced). No italics (none are bundled); `<em>` renders as semibold.
- More than one solid lime button in a view; a solid red button outside a confirm step.
- `border-rule` for input outlines or text (it is decorative, about 1.3:1). Use `border-control`.
- Heavy shadows, glows, gradients for decoration, or blur. One lift per layer, from the scale.
- Don't change the shell, `globals.css`, `nav.ts` or `components/ui` as a side effect of a feature; propose those changes separately.

## Next 16 gotchas hit here

- `params` and `searchParams` are Promises: `async function Page({ params }: { params: Promise<{ id: string }> }) { const { id } = await params; }`. `cookies()`/`headers()` are async too.
- `next lint` is gone; `npm run lint` runs the ESLint CLI with flat config. `next build` no longer lints.
- Turbopack is the default for dev and build. Do not add a `webpack` config (the build fails).
- `next dev` writes to `<distDir>/dev`, and a lockfile stops two servers sharing one dist dir. Hence `NEXT_DIST_DIR`.
- Next rewrites `tsconfig.json` (adds `<distDir>/types/**` to `include`) unless it uses `extends`. Ours extends `tsconfig.base.json`, so it stays stable across dist dirs. `next-env.d.ts` points at one dist dir, so it is excluded and gitignored; `src/types/next.d.ts` provides Next's ambient types. Typed `PageProps<'/x'>` helpers are therefore not available: type `params` by hand.
- `middleware.ts` is now `proxy.ts` (nodejs runtime only). We use none.
- A constant exported from a `"use client"` module becomes a client reference on the server. Put shared constants in plain modules (see `components/shell/constants.ts`).
- Base UI: render a link as a button with `<Button render={<Link href="/x" />} nativeButton={false}>`. Triggers take `render={<Button />}`. State attributes are `data-active`, `data-checked`, `data-highlighted`, `data-popup-open`, `data-starting-style`/`data-ending-style`. Docs ship in `node_modules/@base-ui/react/docs/`.
- `useEffectEvent` (React 19.2) is stable; `sse.ts` uses it for the latest-callback pattern.
