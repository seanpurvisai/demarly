# Brand files

| File | What it is |
|---|---|
| `mark.svg`, `mark-reverse.svg` | The woven D, the company and product mark (full cut) |
| `mark-small.svg`, `mark-small-reverse.svg` | The woven D small optical cut, for small sizes |
| `demarly.svg`, `demarly-reverse.svg`, `demarly-stacked.svg` | The Demarly lockups |
| `favicon.svg`, `woven-d-192.png`, `woven-d-512.png` | Favicon and app icons (woven D) |
| `thread-node.svg` | The agent emblem (thread node), mono: `currentColor` body, `#1d1714` eyes |
| `thread-node-lime.svg` | The agent emblem, lime `#586222` on flax `#F5EDDE`, eyes `#fffbf3` |
| `thread-node-reverse.svg` | The agent emblem, lime `#B9C77A` on ink `#30201E`, eyes `#1d1714` |

The woven D marks the company and the product. The thread node marks an agent, and only an agent:
never put it on a product, connector or third-party logo. The coloured files include 12.5% clear
space on every side. In the app, draw the emblem with `ManagedMark`
(`src/features/agents/managed-mark.tsx`); these files are for docs and decks. The rules are in
`docs/build/REDESIGN.md`, "Agent emblem".
