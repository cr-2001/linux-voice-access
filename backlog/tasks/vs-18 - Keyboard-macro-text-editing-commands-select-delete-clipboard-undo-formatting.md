---
id: VS-18
title: >-
  Keyboard-macro text editing commands (select, delete, clipboard, undo,
  formatting)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - from-HS-HS-166
milestone: m-0
dependencies: []
priority: low
ordinal: 226000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want a small fixed grammar - 'select that', 'select line', 'delete that', 'delete previous word', 'copy that', 'cut that', 'paste that', 'undo', 'redo', 'select all', 'go to the top', 'bold that' - so I can edit without touching the keyboard while dictating. Scope: ~15-20 map entries implemented as PURE KEYSTROKE MACROS (Home/Shift+End/Shift+Ctrl+Right style chords), no accessibility API - the macro-safe subset of the Windows-VA grammar (see docs/research/windows-voice-access-gap-analysis-2026-11-25.md gap G4). Depends on the command-sequences card for multi-step entries. Non-goals: count/literal ranges ('select 3 lines'), correction grammar ('delete that' history semantics), anything needing the AT-SPI text interface - all separate cards. Acceptance: each command live-tested in Firefox + Konsole + an editor; collision tests per the strict-word rules; suite + replay unchanged.

---
Migrated from probe HS-166 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T03:33:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
macOS research 2026-11-25: fold in COUNTED grammar ('select previous 3 words') - a count is just a repeated chord, macro-safe. Only literal-string ranges + 'correct X' need the AT-SPI Text lane / ASR n-best: keep OUT. 'Undo/redo that' = app undo stack, belongs here.
<!-- SECTION:NOTES:END -->
