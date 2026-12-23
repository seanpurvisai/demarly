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

## Sample workspace

Open `/dev/map` from the sign-in screen without credentials or a running API. The default Studio
team uses department columns. `/dev/map?team=product` shows the smaller general reporting tree.
The toolbar on both the map and Desk calls `useFullscreen`. If the browser declines full screen,
the in-window view still fills the viewport. Escape dismisses a nested popup first.

The demo layout scopes an in-memory workspace and SWR cache to its own navigation. Use
`@/lib/workspace` links and router helpers for Desk and Knowledge links in shared views. Read from
the scoped client hooks and keep live streams disabled in the sample. Never put real workspace data,
account names, callback URLs or remote marks in the fixtures. The signed-in app uses its normal
clients and authentication. Check both paths when editing shared components.

Never label these pages as a demo in the interface, page titles or screenshots. When an action does
nothing here, say so after the person tries it.

- `/dev/desk?thread=studio` shows prepared replies with links to notes. Replay reveals those replies
  again. Messages typed in the demo stay in the tab and do not start a handoff.
- `/dev/connectors` uses local app marks, a separate cache and simulated access and approval controls.
  It cannot connect an account, grant access or approve an action.
- `/dev/knowledge` opens a linked graph. Try the file explorer, page tabs, section colours, outline
  and backlinks. Sample notes can be edited. File imports accept text, Markdown and CSV up to 256 KB.
  Reloading the demo recreates the sample data.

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

[REDESIGN.md](REDESIGN.md) describes the neutral palette, glass materials and product identity.
Use Instrument Sans for the interface. Keep the woven D, lime focus and active markers and the
Young Serif wordmark. Default to dark and test light and system settings.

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

Use the semantic Tailwind names. `src/app/globals.css` is the source of truth for theme values.
The contrast table on `/dev/ui` reads resolved variables from both theme roots.
`contrast-data.test.ts` also checks the source tokens, including translucent states composited over
their surfaces. Require 4.5:1 for text and 3:1 for essential indicators. Decorative rules are informational.

| Role | Tokens or utility | Use |
|---|---|---|
| Frame and canvas | `bg-sunken`, `bg-background` | Rail, wells, reading area |
| Surfaces | `bg-surface`, `bg-raised`, `bg-overlay`, `bg-surface-muted` | Panels, thumb, menus, tracks |
| Feedback | `bg-hover`, `bg-selected` | Quiet changes on interactive rows |
| Edges | `border-rule`, `border-rule-strong`, `border-control` | Separators, popovers and inputs respectively |
| Text | `text-foreground`, `text-muted-foreground`, `text-subtle-foreground` | Body, secondary, hints |
| Primary | `bg-primary`, `text-primary-foreground` | Near-white in dark mode and near-black in light mode |
| Accent | `text-accent`, `bg-accent-soft`, `ring-ring` | Identity, links, activity, focus |
| Status | `text-success`, `text-attention`, `text-danger`, `text-info` | Pair with a word and glyph |
| Provider | `agentToneStyle(identity)` in `agent-logo.tsx` | Sets `--agent-tone` for a tint or border |
| Material | `glass-panel`, `--reflection`, `--glass-edge` | Floating controls with opaque fallback |
| Overlays | `bg-tooltip`, `text-tooltip-foreground`, `bg-scrim` | Tooltips and dialog backdrops |

Use `rounded-xs` for chips, `rounded-sm` for buttons, `rounded-md` for navigation, `rounded-lg` for
cards, `rounded-xl` for large panels and `rounded-2xl` for dialogs.

- **Elevation:** `shadow-xs` (buttons, inputs), `shadow-sm` (cards), `shadow-md` (hovered cards, tooltips),
  `shadow-lg` (menus, popovers, toasts), `shadow-xl` (dialogs, sheets). Edges come from borders; shadows lift.
- **Type:** `text-caption` 12/16, `text-small` 13/20 (most UI), `text-body` 15/24 (reading text),
  `text-section` 16/24 and `text-title` 24/32 with `font-display` (Instrument Sans semibold, tight),
  `font-brand` (Young Serif, 400 only) for the wordmark. Available weights include 400, 500 (`font-medium`,
  labels and buttons), 600 (titles). `tabular`, `font-mono`.
- **Motion:** one easing `var(--ease)` (also `ease-out`), `--duration-fast` 120 ms (colour), `--duration-base`
  180 ms (popovers, glides), `--duration-slow` 280 ms (dialogs, sheets). Utilities: `press` (97% while held),
  `popup-motion` (fade + scale for Base UI popups), `toast-enter`, `skeleton-pulse`, `working-dot`. All stop
  under `prefers-reduced-motion`.
- **Other utilities:** `selected-bar` (2 px lime bar on the left), `elevation-card`, `elevation-popover`,
  `elevation-dialog`, `dark-only`, `light-only`.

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

## Page patterns

- The agent map uses the same reporting edges in both views. In 3D, `features/agents/spatial-map.ts`
  assigns sectors to teams and uses gl-matrix to project marks on tilted orbits. React Flow keeps
  the controls, button hit areas and lines in the same coordinates. Drag the background to turn,
  Shift-drag to pan, or use the rotate buttons. Moving an agent adds a temporary offset in this view.
- The 2D editor uses `features/agents/map-model.ts` for layout and `agent-map.tsx` for React Flow.
  Automatic rows hold up to four reports. Adjacent subteams and narrow displays wrap at two.
  Saved positions win. A new unsaved card takes its automatic spot where free and otherwise seeks
  space beneath its manager. Drag saves are batched. Tidy clears stored positions and refits the tree.
- `AgentDiagram` renders the same map with or without a persistence callback. `/dev/map` supplies
  a fictional roster inside the demo shell with no save callback. Reloading resets local changes.
  `/agents` supplies live data, active handoffs and a serialized save queue. Full screen has its own
  focus boundary, and Escape returns to the control that opened it.
- Use `AgentLogo` at agent references. The product palette is centralized in `globals.css` and the
  product-to-tone mapping lives in `agent-logo.tsx`. Use `AgentRef` and `AgentAvatar` from
  `features/desk/agent-chip.tsx` for references in the transcript.
- A new thread offers up to six ready agents. Selecting one inserts a mention without sending.
  `ComposerLoader` is adapted from BoardUI under MIT. Keep its notice in `THIRD_PARTY_NOTICES.md`.
  Key/value payloads stack when a containing panel is narrow, including the Desk side rail.
- **Desk transcript.** Your messages: right-aligned soft card. Orchestrator and agents: a 28 px logo
  column (the Demarly mark for the orchestrator) and a label line. System notes: a quiet centred line.
  Handoff tickets show the agent logo, a thin lime run along the top while in flight and the progress line
  in `ShimmerText`. The composer is one rounded box (textarea, attach, Send); the routing hint sits above it.
- **Needs you.** `NeedsYouSync` is mounted once in `(app)/layout.tsx`, so the top-bar count and the Desk
  lists stay live on every page. Do not call `useNeedsYouCount` for it elsewhere.
- **Knowledge graph.** The d3-force layout has a separate depth pass. `graph-camera.ts` projects
  notes with gl-matrix. `graph-scene.ts` paints from back to front and picks in reverse order. Both
  views receive colours from `useThemeColors(GRAPH_COLOR_VARS)` through `GraphViewport.setColors`.
  Drag to turn or Shift-drag to pan in 3D. Arrow keys do the same, plus and minus zoom, and zero
  restores the opening angle. Full screen keeps the canvas mounted. The workspace retains the chosen
  view, filters and selection when opening a note and coming back.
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
| Page title | `PageHeader title description actions slug` (Instrument Sans by default, optional `titleFace="brand"`) |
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
- Reserve `font-brand` for the wordmark and specifically requested brand treatments.
  No faux bold (it is 400 only, enforced). No italics (none are bundled); `<em>` renders as semibold.
- More than one primary action per view, or a danger fill outside a destructive confirmation.
- `border-rule` for input outlines or text (it is decorative, about 1.3:1). Use `border-control`.
- Blur across a reading surface, continuous motion on idle edges, or tinting vendor artwork.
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
