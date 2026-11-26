---
id: VS-7
title: 'Paste gate: only paste when a focused editable text field exists'
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:51:00Z'
labels:
  - stt
  - from-HS-153
milestone: m-0
dependencies:
  - VS-6
priority: medium
ordinal: 196000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want dictation misses to never paste into an app that cannot receive text, so stray 'down' pastes cannot happen while browsing - owner clarification 2026-11-23: the condition is a CARET in a focused text field (not mouse position). Feasibility: X11 alone cannot answer this - there is no generic 'is the focused widget editable text' query; AT-SPI can (focused/active element role in {TEXT, ENTRY, PASSWORD_TEXT} + editable state), which is exactly the HS-79 probe lane. Reliability bounds: GTK/Qt apps with the bridge work; Chromium/Electron need accessibility enabled and vary; the daemon must fail-open or fail-closed by an explicit config, never guess. The mode-cycle card is the deterministic cheap alternative if this proves flaky.

---
Migrated from probe HS-153 2026-11-25 (plan HS-176). Original created 2026-11-23T22:15:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 HS-79 probe extended: focused-editable detection verified in Kate, Konsole, Firefox, one Electron app; per-app results recorded
- [ ] #2 Gate implemented with [exec] paste_gate = off|ask|block (default off); tests with a fake atspi responder
- [ ] #3 Owner host test: browsing, a miss does not paste; caret in Kate, dictation pastes
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
