---
id: VS-44
title: >-
  Gecko pool contains stale documents: hidden-tab page content walks under other
  frames' titles
status: To Do
assignee: []
created_date: '2026-11-27T18:40:00Z'
labels:
  - needs-host
milestone: m-5
dependencies: []
priority: high
ordinal: 254000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Symptom (debug-captures/session-20261127T182722)
g22 node rows: Amazon page elements (menu items 'Whole Foods Market', 'Under $10', 'Women's Clothing...', context items 'Take Screenshot', 'View Page Source') labeled frame 'Flow of Control - Rust By Example' - the Rust book page has none of that; it is the DOM of a page the tab showed EARLIER. A frame title that exists on the bus ('Startpage Search Results') never appears in frames[] while ITS content presumably also floats under a wrong title. This is the second wrong-tab mechanism (VS-43 fixes windows, this fixes content): names the user cannot see enter the pool and win resolution.

## Hypotheses (research first, owner rule: no premature conclusions)
H1 libatspi client cache staleness: invalidation events (children-changed:remove) dropped because no GLib main loop runs; cache keeps the dead document under the reparented frame. (Upstream NEWS 2.61.0 added atspi_set_g_main_loop_reentrancy for call-time pumping - the area is known-rough.)
H2 Gecko itself keeps the previous document attached until something flushes it.
H3 The frame nodes are per-window but the walk descends a sibling document belonging to a background tab of the same window (Gecko exposes only the selected tab as frame - does it expose hidden-tab documents as extra children?).

## Experiments (owner host, bench/probe_atspi.py or one-liners)
1. Tab with page A -> navigate to B -> walk twice, 2 s apart: does A content persist, fade, or need interaction?
2. Focus the tab, walk, walk again: does focusing flush?
3. document-web node getAttributes URI (atspi.py wake-poke already calls getAttributes) per frame: record doc URIs vs frame title in probe dump - a mismatch detector may be buildable.
4. ATSPI_NO_CACHE exists only >= 2.61 (checked NEWS) - NOT available on 2.58.9; note for the Fedora update angle (relates to VS-42).

## Acceptance
Root cause measured and recorded here; pool provably contains no content of pages the active tab does not show (capture proves it); fix lands with a regression scenario in the bench dump.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
