---
id: decision-16
title: >-
  Tab-structure pool gate: page tab list Selection prunes hidden tab pages
  (VS-67)
date: '2026-11-30T19:31:00Z'
status: accepted
---
## Context

Owner report 2026-11-30 (VS-67): with multi-tab Dolphin, `what can I click`
listed the FIRST tab's files while a later tab was active, and clicks landed
wrong. The a8 repro (500 files per tab, wayland guest) proved the toolkit
lies: hidden-tab file cells report states (active,focused,showing,visible)
AND an in-window rect, so both existing visibility axes — VS-47's states
gate (document/menu roles only) and decision-15's box gate (geometry) — are
structurally blind to Qt tab pages. Measured truth: Qt tab widgets expose no
`selected` state anywhere; the page tab list's Selection interface is the
only selection signal (nSelectedChildren == 1, getSelectedChild(0) is the
named page tab). Child order differs per toolkit: Qt enumerates
[stacked container, tab strip], Gecko [tab strip, content].

## Decision

- **The pool is pruned by STRUCTURE, not state**: a `page tab list` with
  >=2 `page tab` children next to a stacked container whose child_count
  equals the role-filtered tab count; pages pair POSITIONALLY with tabs
  (page i <-> tab i — the pairing the container identity asserts); only the
  tab the strip's Selection names is descended.
- **Judgement runs at the container's own pop**: before pushing children,
  the popped node peeks at its parent's first 4 children for a strip (one
  cached scan per parent), and if its own child_count answers the tab count,
  the skip set lands in that same push loop. Order-blind by construction —
  a first cut registered at the strip pop and the DFS had already pooled the
  hidden tab's 500 rows before the skip existed (counted `off_tabs: 1` while
  the pool leaked: counters are only trustworthy next to a pool assertion).
- **No usable signal means axis OFF, counted, never a guess**: no Selection
  interface, 0 or 2 selected children, selected child that is not a page
  tab, or no count-matching container child (audited after the walk as one
  `no-container` row) all count `tabs_unjudged` and the walk proceeds
  unchanged. Firefox stays the state gate's business — the axis honestly
  declines there (`tabs_unjudged: 1` with its row, a2).
- **Cost is capped**: nodes with child_count outside 2..64 pay zero probes;
  each scanned parent pays <=4 role reads once (cached, asserted by a
  counting-backend unit test).

## Consequences

- `trace.pages` rows (one per page, NAMED by tab i — Qt page fillers
  answer no name of their own, the pairing is what we assert),
  `prune.off_tabs` / `prune.tabs_unjudged`, all in the sidecar header.
- a8 (Dolphin, two 500-file tabs) is the standing regression scenario on
  both stacks: 0 hidden-tab pool rows, off-tab names refuse (AMBIG via the
  resolver's fuzzy rung — never fire), Voice tab-switch + click-there FIRES,
  Vision screenshots reviewed. Post-fix a2/a6/a7 floors unchanged on the
  primary stack.
- The walk gets cheaper on tabbed apps (Dolphin out_of_view 1002→536): the
  hidden subtree is never descended, so the fold-cull budget goes to the
  active tab — larger tab corpora now fit the walk.
- Unit doctrine reinforced: fixtures must use the LIVE child order
  (container-before-strip is now the primary leg); the strip-first fake tree
  is what hid the trigger-order bug from the unit suite.
