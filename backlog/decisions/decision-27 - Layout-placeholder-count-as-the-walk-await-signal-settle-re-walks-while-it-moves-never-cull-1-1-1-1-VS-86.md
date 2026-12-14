---
id: decision-27
title: >-
  Layout-placeholder count as the walk await signal: settle re-walks while it
  moves, never cull (-1,-1,-1,-1) (VS-86)
date: '2026-12-13T22:57:00Z'
status: accepted
---
## Context

The VS-66 box gate judges every pooled row from ONE `rect()` read. Measured
2026-12-12 (b19_disambiguate, wayland guest): right after a fresh page load a
pooled CHILD answers the `(-1,-1,-1,-1)` layout placeholder, and a single read
cannot tell that from a real off-window element — the box gate culled it and
the user's first phrase after load was eaten (`click <link>` answered
"nothing clickable in the app matches that name"; the marker link was missing
from `show numbers`, counted as `prune.out_of_view=1`). Reading the same
link's extents directly (`gi Atspi get_extents`) answers the true rect at all
times; the wrong rect reaches only the walk's read. Load signals cannot gate
it: at the wrong-answer sample (t=0.82 s, 30 ms sampling) `STATE_BUSY` of
frame and document is already clear, `SHOWING|VISIBLE|SENSITIVE` are all set,
and Gecko exposes no load attribute — the next 30 ms sample is already right
(bench/results/vs86-settle-2026-12-13.md).



## Decision

- **Negative extents = layout placeholder, never culled.** A pooled row
  answering the placeholder is a real on-screen element whose place is not
  decided yet: it stays pooled and clickable by name, counted
  `prune.unplaced`. A row with no place gets no chip (the existing
  hints rule — chips need a rect).
- **The placeholder COUNT is the await signal (owner ruling 2026-12-13).**
  While the number of placeholder rows MOVES, the page is laying out: the
  walk re-walks every `SETTLE_WAIT_S` (0.05 s, ~3 frames), up to
  `SETTLE_WALKS` (6), and returns the first pool whose count held. The
  count need NOT reach zero — parked dropdowns (menu / menu item rows)
  answer the placeholder until opened and hold the count steady; one
  stable poll is the "done" verdict.
- **Re-walks replace, not add**: a settle re-walk swaps the per-app
  counter snapshot so a settling page never double-counts its rows;
  untraced walks pace identically (one sleep constant).



## Consequences

- The first walk after a fresh load now returns the marker link placed
  (guest pilot t=1.08: `settle=1`, link at `8,254,135,22`; before the fix
  the same walk pooled 14 rows without the link). A settled page never
  wakes the loop (walk cost unchanged, 55–57 ms); one settling generation
  costs one re-walk + 50 ms; a steady count costs one confirm poll; a
  count that never stabilizes pays the cap (6 walks) and still returns a
  usable pool.
- **Pool semantics widen:** the 54 parked-popup placeholder rows per
  recorded Firefox page (28 named, 26 nameless, roles menu/menu item) are
  now kept clickable by name — previously-culled language items are
  reachable. The recorded-fixture recompute (26 kept / 444 culled) became
  80 kept / 390 culled / 54 unplaced, replayed by
  `tests/test_atspi.py::t_offview_fixtures`; `t_unplaced_settle` pins the
  fake-app contract (wrong-rect-then-right, steady count, cap, no double
  count).
- **The debug capture names the transient:** a walk trace reports
  `settle_walks` (re-checked) alongside `prune.unplaced` (kept, place not
  yet decided) and `prune.out_of_view` (confirmed off-window) — a cull and
  a settle are distinguishable in the log without ever carrying speech.
- The await is walk-local, not an event subscription (zero AT-SPI events
  fire during reflow — the VS-66 lesson), so there is no new listener lane
  to go silent.

