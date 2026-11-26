---
id: VS-27
title: >-
  voicectl: 'console' types as English, KDE Overview searches 'konsole' — no
  match (homophone gap)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:51:00Z'
labels:
  - stt
  - from-HS-175
milestone: m-0
dependencies: []
priority: low
type: enhancement
ordinal: 238000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want saying "console" in the overview to narrow to the
open Konsole windows, so that the console-decline fix (d12f16be84)
actually finds them.

Found in field testing 2026-11-25: the decline fix works — no new
window is launched and the word IS typed into the overview search
field — but vosk transcribes the word as English "console" while
KDE Overview matches app names, i.e. "konsole" with a K. Result:
the search filters to nothing. Not an implementation bug on our
side; the two spellings never meet. Bookmark for later; low
priority.

Candidate directions (not chosen): a spoken->typed spelling map for
the type route (say "console", type "konsole"; could also cover
similarly misspelled app names), or always typing both spellings,
or a fuzzy retype fallback when the first yields nothing.

---
Migrated from probe HS-175 2026-11-25 (plan HS-176). Original created 2026-11-25T21:14:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
