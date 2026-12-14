---
id: VS-44
title: >-
  Background-tab documents stay in the active tab's walk (Gecko, same window) —
  invisible content is clickable
status: Done
assignee: []
created_date: '2026-11-27T18:40:00Z'
updated_date: '2026-11-27T23:07:00Z'
labels:
  - needs-host
milestone: m-5
dependencies: []
priority: high
ordinal: 254000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner correction (2026-11-28) - READ FIRST
The Amazon content was NOT a previous page of the Rust tab. The Amazon page was in a DIFFERENT TAB OF THE SAME WINDOW, previously focused, hidden at walk time. So this is not stale navigation cache: a hidden tab's document is still present in the window's accessibility tree, and the walk attributes its nodes to the window title - which is the ACTIVE tab's name. That is exactly why the user's wrong-tab clicks feel impossible: the names come from a tab they cannot see, and the breadcrumbs lie (frame says Rust, content says Amazon).

## Evidence (debug-captures/session-20261127T182722)
g22 node rows: Amazon page elements (menu items 'Whole Foods Market', 'Under $10', "Women's Clothing, Shoes & Jewelry", context items 'Take Screenshot', 'View Page Source') labeled frame 'Flow of Control - Rust By Example'. Tab titles that exist on the bus ('Startpage Search Results') never appear as frames[] rows - hidden tabs contribute no frame row, yet their CONTENT appears under the active tab's label. Gecko exposes only the active tab of a window as a frame node - hidden tabs are not frames, so per-window gating (VS-43) does NOT fix this: both tabs live inside the one walked window.

## Mechanism hypotheses (owner rule: no premature conclusions)
H1 (primary now): Gecko keeps a tab's a11y tree attached after the tab is hidden - lazy teardown - so recently-hidden tabs' documents linger in the window subtree. The owner's exact sequence (Amazon focused -> Rust focused -> walk shows Amazon under Rust) fits perfectly.
H2: the window subtree always contains non-selected tab documents and our walk crosses a container it should not (would mean ALL hidden tabs are always walkable, not just recently-focused ones).
H3: libatspi client-cache lag (events dropped, no main loop) keeps showing a detached tree. H1 vs H3 differ in TIMING - the experiment below distinguishes them.

## Experiments (owner host - bench/probe_atspi.py --app firefox --dump-nodes or one-liners)
1. One window, two tabs: Amazon + Rust. Focus Rust, walk immediately: Amazon present? Walk again at +5 s, +30 s: does it fade (H1 lazy teardown) or persist (H2 always-present / H3 never-invalidated)?
2. Add a NEVER-focused third tab (open, load, switch away without ever focusing... e.g. open in background tab): is its content in the walk? Never-focused present -> H2; absent -> H1/H3 (focus-linked).
3. With states visible (VS-45c lands states_api): do the lingering document nodes differ in states from the active one? Also dump the 'page tab' list items - do they carry 'selected'?
4. document-web getAttributes URI per subtree (wake-poke already proves attributes readable): is there a URI mismatch detector usable to prune (frame title vs doc URI of each candidate subtree)?

## Fix directions (list, decide after data - NO commitment)
(a) walk-level tab gate: only descend subtrees whose document matches the active tab (needs a reliable active-document signal - H4: page-tab 'selected' item maps to the document via index);
(b) attribute detector: prune document subtrees whose URI disagrees with the frame title's page (fragile - titles edited by sites);
(c) force Gecko teardown before walking (what triggers it? experiment 1 timing tells);
(d) if states work: drop subtrees without STATE_VISIBLE.

## Acceptance
Mechanism recorded here with experiment output; pool provably contains no content of tabs the active tab does not show (capture proves it); regression scenario in the bench dump.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-27T23:07:00Z

---

Host proof closed by owner ruling 2026-11-28: fresh instances of Dolphin, Konsole and Transmission answer the interface click commands correctly on the desktop. The earlier empty results were VS-50 app orphaning, not this feature. Firefox-side evidence already captured (session-20261127T221004: ladder upgrades to active-state, 11 hidden docs + 36 closed menus pruned, real states).

---
<!-- COMMENTS:END -->
