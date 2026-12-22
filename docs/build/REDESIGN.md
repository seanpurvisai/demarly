# Design direction

The workspace should feel like one place to direct a mixed team. Keep its rail, Desk, agent map,
Connectors, Knowledge and Settings in the same places. Make the agent, the current task and anything
waiting for the owner easy to identify. [DEV-web.md](DEV-web.md) covers implementation.

## Identity and materials

- Use Instrument Sans for controls, page headings and reading. Keep Young Serif for the wordmark.
  The woven D and a small amount of lime identify Demarly. Reserve strong neutral fills for the
  primary action, with one primary action per view.
- In dark mode use a black rail around a graphite canvas. In light mode use white on a cool gray
  frame. Follow the user's Dark, Light or System choice. Dark is the default.
- Read colors from `web/src/app/globals.css`. Reading surfaces stay opaque. Use `glass-panel` on small
  floating surfaces. Give a raised object a highlight on the top edge, a narrow lower rim and a
  contact shadow. Limit background blur to panels with a solid fallback.
- Keep the largest surfaces quiet. Put provider color around the mark and along the card edge.
  Claude uses orange, Grok monochrome, Muse blue, ChatGPT green, Codex cyan-blue, Gemini violet and
  Antigravity a blue tint with its own multicolor mark. These are UI tints. Display third-party
  artwork unmodified, with an accessible name, and use theme ink for monochrome marks. A product
  identity never implies a working connection, verified delivery or access to a tool.
- A mark smaller than 32 px sits on a flat surface. Larger tiles can carry a bevel and reflection.
  Keep the light effects behind the mark. The thread node has its own rules below.

## Interaction

- The agent map opens in 3D. Place the orchestrator in the centre and keep each team together in
  its own sector. The glass rim and landing ring give each agent depth. The mark and text stay upright.
  Hover or focus an agent to emphasise its direct reporting lines. Active work adds a dashed path
  and moving marker. With reduced motion the marker stays still.
- Keep the 2D tree and its saved positions available. Turning the 3D view, moving its agents and
  tidying it leave the 2D layout untouched. At smaller scales keep the name, logo and
  status visible. Opening details, switching to List and fitting the map must work with the keyboard.
  Check the department layout and Product team on `/dev/map` and a populated signed-in workspace.
  Full screen must keep the map interactive and return focus to the same control on exit.
- On the Desk, keep the message and the proposed recipient together. The shortcut inserts an editable
  mention. Only Send or the send shortcut submits. The BoardUI perimeter animation appears during
  uploads, sends or active work and becomes a static line under reduced motion. Keep the composer
  mounted while switching to full screen and opening Threads or Needs you.
- Show the full approval headline and readable values at the width of the containing panel. A narrow
  desktop rail needs the same layout care as a phone. Keep confirmation controls explicit.
- Connectors keeps its searchable library of toolkits. Knowledge keeps its upload, search and graph
  order. Use the section colour consistently across the explorer, tabs, notes and graph. Keep the
  outline and both link directions available on phones. Keep page titles, controls and help in
  sentence case. Show status with words and glyphs.
- In the 3D Knowledge graph, pages are spheres, sources are blocks and indexes are gems. A ring
  identifies a section. Give direct links priority on hover and selection. Allow exploring the graph
  in full screen, choosing a note by name and returning to 2D with the same filters and selection.
  Both scenes wait for user input to rotate. Offer buttons as well as gestures.
- Check `/dev/ui` in both themes. Text should reach 4.5:1 and essential controls and focus rings 3:1.
  Check keyboard focus after closing dialogs, reduced motion, reduced transparency and forced colors.
  Keep all critical information available without animation, transparency or color cues.

## Agent emblem

The **thread node** is the emblem for an agent Demarly runs on its own computer (a managed agent). It is a
secondary brand element that stands for "your agent". The **woven D stays the company and product mark**
everywhere it is today; the thread node never replaces it.

- The shape uses a soft tile body with the woven D's squared top-left corner, two punch-card slot eyes, and the D's
  thread bar stood upright as an antenna ending in the square node. viewBox `0 0 100 100`, using fills. Avoid
  strokes, gradients, shadows, outlines or 3D.
- `ManagedMark` (`web/src/features/agents/managed-mark.tsx`) is the only place the paths live in
  code. `AgentLogo` uses it for managed agents; anything else imports it. Do not copy the paths. Static files for
  docs and decks are in `web/public/brand/thread-node*.svg` (mono, lime on flax, reverse on ink).
- The thread uses `currentColor` at 55%, the node and body use `currentColor` and the eyes use
  `var(--managed-eye)`. Choose among the 32 colors in `managed-colors.css`. Lime is the default.
  `managed-mark.test.tsx` checks a minimum 3:1 eye contrast against every body in both themes.
- Use a 16px minimum. Below 20px use a plain ground. Clear space is at least 12.5% of
  its size on every side. Inside an `AgentLogo` tile it fills 72%; tiles too small to hold it at 16px drop the
  tile and show the bare emblem.
- Use the mark in the create-agent sheet (a 64px live preview with the colour named in words), agent
  tiles (list, map, desk chip, handoff rows), the agent page header (48px), and agent empty states (lime, 72px,
  for example "No agents yet. Create one and it gets its own computer to work on.").
- While a managed agent is working, only the node square pulses its opacity (1.6s, `--ease`), off
  under `prefers-reduced-motion`, and always beside a status word. The shape itself never moves.
- Never rotate, stretch, outline or animate the shape. Avoid a mouth, limbs or round eyes (the
  slot eyes are the signature). Keep its face off gradients, busy backgrounds and product, connector or
  third-party logos. Pair status with a word and glyph.
- Preserve the favicon, app icon, official lockup and other products’ marks.

The `/dev/ui` kitchen sink has an "Agent emblem" section with the size ladder, all 32 colours in both themes,
and these rules.
