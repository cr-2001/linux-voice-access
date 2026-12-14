---
id: VS-24
title: Activate named UI elements by voice ('click <name>') via AT-SPI
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-30T22:11:00Z'
labels:
  - from-HS-172
milestone: m-5
dependencies: []
priority: medium
ordinal: 232000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'click <element name>' (and 'focus on <name>') to press real buttons and toggles in any app so I can operate dialogs and settings hands-free. Scope: AT-SPI2 walk (pyatspi) resolving name + role with Voice-Access-style partial matching + Action.doAction/Toggle; the mechanics and Linux exposure caveats (Qt lazy bridge, Chromium/Electron --force-renderer-accessibility, name quality) are documented in docs/research/windows-voice-access-gap-analysis-2026-11-25.md G1. HARD PREREQUISITE: HS-79 probe results (bridge present? which apps expose what?) - do not start before it closes; its findings may resize this card. Non-goals: numbered overlay and grid fallback (HS-154.2), mouse coordinates. Acceptance: press named elements live in a GTK app, a Qt app and Firefox behind the flag; unit tests against a fixture AT-SPI tree; suite + replay unchanged.

---
Migrated from probe HS-172 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T03:34:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
macOS research: AX->AT-SPI mapping is 1:1 (AXPress/doAction, getExtents, Text; AT-SPI even exposes action NAMES for free matching). Real deltas: Chromium/Electron need --force-renderer-accessibility on Linux (auto on macOS) + no per-character extents guarantee. Leave a slot for a later offline re-ranker (Apple Intelligence-style 'tap the blue button').

decision-10 evidence (bench/results/atspi.md): names-first GO — Qt named 94-100%, Gecko web content 99% named/100% action. Verb matching case-insensitive per toolkit (Press/click/jump). Chromium/Electron apps need frame getAttributes() wake-poke before first walk (2->215 on VSCodium). Windowless reused app nodes exist (kate) — tolerate windows:0. Daemon writes IsEnabled=true at start; no QT_ACCESSIBILITY wrapper.

UX gap owner raised 2026-11-28: users cannot see accessible names (URL bar case). Mitigations in scope: built-in alias table (address bar -> URL/Location bar per toolkit) + 'what can I click' list-names command reading the same resolver. Discoverability is a first-class feature of VS-24, not an afterthought.

2026-11-28 implemented (code committed 2b78da0): prefix-args grammar, atspi.py, 112 headless checks green. Awaiting owner live-host acceptance (AC: GTK/Qt/Firefox press + bench artifact) before Done.

GTK evidence 2026-11-28 (host): GTK3 menu items expose no Action/Selection (see bug card) — GTK acceptance lane = action-bearing widgets (e.g. Transmission toggles). Window-preference was silently degraded to walk-all during the first host run due to the queryState/getStates bug (fixed a0653253d6) — re-test the ambiguous-tab cases after restart.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
click <name> / focus on <name> / what can I click shipped: prefix-args grammar, AT-SPI resolver (names-first, decision-10), destructive-name blocklist, visibility gates (VS-47/66/67), per-stack clipboard/delivery. bench/results/atspi.md evidence; regression scenarios a1-a3 green on final code. Live acceptance = owner daily use through 2026-11-30. Open edges live on their own cards (VS-39, VS-45, VS-57, VS-58, VS-24.1, VS-41). Closed by owner 2026-11-30.
<!-- SECTION:FINAL_SUMMARY:END -->
