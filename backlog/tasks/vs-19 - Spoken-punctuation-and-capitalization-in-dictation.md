---
id: VS-19
title: Spoken punctuation and capitalization in dictation
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-14T01:15:00Z'
labels:
  - from-HS-167
milestone: m-13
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

IMPLEMENTATION LINK (owner ruling 2026-12-14): keep separate from VS-54 (user-visible features differ) - implement on one seam. Both live in the post-transcription, pre-paste text stage of the dictation lane; VS-54 builds that general deterministic pass first (config table: case-insensitive, longest-phrase-first, applied after the exact-phrase command map). VS-19 then ships as built-in rows of the same stage (punctuation words -> glyphs, capitalization rules), NOT a second pipeline stage. Whoever takes either card first builds/extends the stage so the second is data, not new machinery.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-28T01:41:00Z

---

Harvest merged (decision-11 / docs/VOXTYPE-MINING.md §2, owner GO 2026-11-28 via story merge): voxtype's shipped mechanism is an ORDERED phrase table (~40 entries) applied in TextProcessor::apply_spoken_punctuation (/tmp/voxtype src/text/mod.rs:416-458) with word-boundary matching so 'new line' never rewrites 'renew lined'. Adopt for VS-19: small ordered table, dictation route ONLY, applied AFTER the exact-phrase command map (grammar keeps priority — a phrase that is also a command stays a command); ordered so longer phrases match first; config-bypassable per the card's AC. This also satisfies the card's own design note ('voxtype ships this... may harvest') and combines with the macOS verbatim-table note already in the implementation notes (stateful spans like caps-on/off ride the same ordered-table design).

---
<!-- COMMENTS:END -->
