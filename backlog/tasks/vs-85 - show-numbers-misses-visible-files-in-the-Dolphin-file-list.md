---
id: VS-85
title: show numbers misses visible files in the Dolphin file list
status: To Do
assignee: []
created_date: '2026-12-12T22:22:00Z'
labels:
  - bug
milestone: m-5
dependencies: []
priority: medium
type: bug
ordinal: 309000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner-reported on the host (Fedora 44 KDE, Wayland).

Reproduce:
1. Open a Dolphin folder containing more files than fit on screen.
2. Say 'show numbers'.

Expected: every file row you can see gets a number, and 'click <number>' picks that file.

Actual: some visible file rows get no number - 'it seems to be running into some limits', the owner says.

Suspects to measure in the guest: the tree-walk node cap (3000) and time budget; the VS-66 off-screen fold gate deciding rows are outside the window when they are not; the VS-78 list-role surface gate misjudging Dolphin's tree view (the same zero-area-shape family as VS-84); the VS-58 numbered-list limits.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 On a Dolphin folder with 50+ visible file rows, 'show numbers' puts a number chip on every visible row
- [ ] #2 'click <number>' selects the file whose row showed that number
- [ ] #3 After scrolling, a new 'show numbers' numbers the newly visible rows (no stale numbers left over)
- [ ] #4 The card records WHY rows were missed: which limit or gate dropped them, measured in the guest
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
