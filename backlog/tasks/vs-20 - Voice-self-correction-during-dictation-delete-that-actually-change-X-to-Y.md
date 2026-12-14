---
id: VS-20
title: Voice self-correction during dictation (delete that, actually, change X to Y)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-14T01:15:00Z'
labels:
  - from-HS-168
milestone: m-13
dependencies:
  - VS-19
priority: medium
ordinal: 228000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want to dictate, notice a mistake and fix it by voice - 'delete that' removes what was just typed, 'actually' reverts the previous correction, 'change <word> to <word>' rewrites the last stretch - so dictation stops being fire-and-forget. Scope: daemon remembers the last inserted text (bounded history); 'delete that' backspaces or re-pastes minus the tail; 'change X to Y' applies within the remembered window. Depends on spoken-punctuation card for consistent spacing/punctuation in the remembered text. Non-goals: full document editing, cursor-word targeting, AT-SPI text manipulation - macros within the remembered insert only. Acceptance: scripted unit tests of the history model + live dictation drill fixing 5 injected errors; suite + replay unchanged.

---
Migrated from probe HS-168 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T03:34:00Z.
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
macOS research: 'Correct <phrase>' needs ASR n-best which Parakeet TDT doesn't emit - stays OUT. 'Undo that' on macOS = app undo (moved to HS-166 per note there).
<!-- SECTION:NOTES:END -->
