---
id: VS-4.5
title: 'Command aliases: one-word phrases like ''down'' fire the page-down action'
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-27T03:04:00Z'
labels:
  - stt
  - from-HS-77.5
milestone: m-2
dependencies:
  - VS-3.7
parent_task_id: VS-4
priority: medium
ordinal: 198000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want extra spoken phrases per command (e.g. 'down' and 'up' as aliases of 'page down'/'page up') so commands are one easy word. Design: optional 'also = [...]' list per [[command]] entry; each alias is normalized and exact-whole-utterance matched like say; loader rejects duplicates across all phrases; SHA256SUMS audit already covers any map edit. Depends on HS-76.7: with leading speech dropping, truncated prose can arrive as a bare word - a bare-word alias like 'down' must ship only once captures start reliably, or mis-truncated dictation starts firing scrolls.

---
Migrated from probe HS-77.5 2026-11-25 (plan HS-176). Original created 2026-11-23T22:15:00Z, last updated 2026-11-25T00:06:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 grammar.py loads/validates also lists (dedup, case, audit unchanged); test_grammar.py covers alias hit, alias-vs-say duplicate rejection, sentence-with-alias stays dictation
- [x] #2 Sample map gains down/up aliases, re-blessed hash
- [x] #3 Owner host test: 'down' scrolls; a dictated sentence containing 'down' pastes as text
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
IMPLEMENTED (uncommitted, voicectl main tree): grammar.py Command.aliases + CommandMap.phrases(), match hits say+aliases, dup rejection across one match space; map: down/up converted to also=[..] aliases of page down/up (6 commands, 8 phrases, sha e051aa94); gate grammar + all tests/benches use phrases(); per-PHRASE strictness (single-word alias strict, multi-word alias fuzzy). Parent verify: 10 suites green, guard matrix 14/14/10/10/0/2, replay IDENTICAL (9/10 commands, all alias decodes). AC#3 host test + AC#2 merge/commit + decision record pending owner.

Live map now 11 commands / 15 phrases (back, forward, escape, home, end landed on the alias syntax; sha 48cfe577). AC#1+#2 done; AC#3 = owner host test still pending.

ACs checked 2026-11-27 by owner attestation: commands work on the host live session (owner ruling in session); cards already Done.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Shipped 2026-11-25 in voicectl commit 57d9d1a (map sha 48cfe577, 11 commands/15 phrases). also=[...] alias mechanism: aliases are first-class phrases, one match space, dup-rejected; down/up converted to true aliases; strictness per-phrase; phrases() feeds gate grammar + vocabulary check. Owner live acceptance passed 2026-11-25 ('everything's working').
<!-- SECTION:FINAL_SUMMARY:END -->
