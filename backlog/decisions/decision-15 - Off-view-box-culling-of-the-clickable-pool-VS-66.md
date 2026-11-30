---
id: decision-15
title: Off-view box culling of the clickable pool (VS-66)
date: '2026-11-30T02:34:00Z'
status: accepted
---
## Context

The walk pool kept every node answering showing|visible. Measured 2026-11-29
(bench/results/offview-2026-11-29.md): 94.5% of the Firefox clickable pool
(444 of 470 rows) sat OUTSIDE the window's frame box — below the fold or in
collapsed chrome. A sighted user can neither see nor click those, yet they
diluted listings and resolver matches. VS-66 (origin card from probe)
asked for the third visibility axis: element position vs window box.

## Decision

- **Box source: the AT-SPI frame component's own extents, not KWin
  geometry.** The daemon reads the walked window's frame box once per walk
  and culls pool nodes whose component rect misses it; on a failed box read
  nothing is culled and the walk counts `boxes_unjudged` (conservative,
  VS-45 no-silent-False doctrine).
- **The cull is counted and reported, never silent**: `prune.out_of_view` on
  every walk, `box` on the frames row, `rects_unjudged`/`boxes_unjudged`
  answering the classes the box test cannot judge. Culled names stay
  COMMANDS: `click <off-view name>` is a loud NO (verdict NONE with the
  executor error), and the same phrase FIRES once scrolled into view — the
  a2 scroll step owns that half.
- **Scenario floors come from the repo page's committed tree** (measured
  2026-11-30, both stacks: wayland walked 111 / pool 8 / out_of_view 32;
  x11 105 / 8 / 33). The 470-row dumps in tests/fixtures/ were recorded by a
  RICHER bench page that never lived in git — they stay valid recorded
  evidence for the unit cull tests but are not a floor source; recreating a
  rich stress page is a follow-up card, not a silent fix.
- **Guest hygiene is part of the measurement contract**: screensaver, DPMS,
  dim and suspend are disabled in guest config BEFORE the session boots and
  three D-Bus inhibits are held — a blanked wayland session strips
  `showing` from document nodes and silently fakes a thin tree.

## Consequences

- `a7_offview_cull` (new) plus `a2_resolver_corpus` assertions pin the
  contract on both stacks; `t_offview_fixtures` pins the box verdict
  offline (26 kept / 444 culled on the recorded dumps, both stacks).
- **Correction, measured 2026-11-30 (same-day live repro, VS-66 follow-up
  card): the box verdict judges CLICKABLES only — containers are never
  box-judged and geometry never cuts a subtree.** Scrolled, Gecko reports
  wrapper containers with lying extents (Wikipedia's article section:
  y shifted by the scroll, height pinned to the viewport, `showing`
  flipped false — `[0,-5113,1280,669]` — while every link inside read
  correct and showing). The all-nodes gate cut the whole article at that
  one container (pool 71→5, walked 269→66, out_of_view 26→4, reproduced
  on kwin_wayland AND kwin_x11; zero AT-SPI events fire on scroll, so no
  subscription fixes it). VS-47's states gate owns whole-subtree pruning;
  geometry owns the fold. The scenario floors moved from the all-nodes
  32-33 to clickables-only counts (3 top-of-fixture, 51 scrolled-wiki),
  and a7 gained a live-Wikipedia leg because no local page reproduces
  the lying extents (seven CSS wrapper variants all report honest rects).
- The box test adds no measurable walk cost (~0.5–1.5 ms/node on both
  stacks); the VS-50 walk budget needs no change.
- docs/VM-PLAYBOOK.md now documents the screensaver falsification, the
  config boot-order trap, the powerdevil PolicyAgent inhibit, and the
  grim-always-fails-on-guests fact, so the next measurement does not burn
  a night on it.


