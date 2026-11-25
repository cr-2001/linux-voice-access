---
id: VS-19
title: Spoken punctuation and capitalization in dictation
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - from-HS-HS-167
milestone: m-0
dependencies: []
priority: medium
ordinal: 227000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want to say 'period', 'comma', 'new line', 'question mark' and get typed punctuation, with sentences auto-capitalized, so dictated text is not a run-on lowercase line. Scope: post-transcription formatting pass on the dictation lane (Parakeet output), phrase table for punctuation words, capitalization at start and after new-line. Design note to check first: voxtype ships this and HS-160 may harvest their approach. Non-goals: number/word expansion (ITN), spell-mode, correction grammar (separate cards). Acceptance: dictation of a 3-sentence paragraph with spoken punctuation renders correctly in at least two apps; formatting pass is unit-tested and bypassable via config; suite + replay unchanged.

---
Migrated from probe HS-167 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T03:34:00Z.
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
macOS research: adopt Apple's verbatim phrase table incl. stateful spans (caps on/off, no space on/off, numeral, roman numeral, tab key) - see macos doc §vocabulary.
<!-- SECTION:NOTES:END -->
