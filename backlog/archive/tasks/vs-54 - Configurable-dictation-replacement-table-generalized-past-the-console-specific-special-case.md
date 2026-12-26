---
id: VS-54
title: >-
  Configurable dictation replacement table, generalized past the
  console-specific special case
status: To Do
assignee: []
created_date: '2026-11-28T01:54:00Z'
updated_date: '2026-12-26T04:25:00Z'
labels:
  - from-decision-11
milestone: m-13
dependencies: []
priority: medium
ordinal: 264000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Story (owner approved 2026-11-28, voxtype mining candidate #2)
As the admin, I want a CONFIGURABLE table of phrase -> text replacements applied to dictation between transcript and paste, so words the model reliably mishears in my vocabulary are fixed in every app - and I want one general mechanism, not per-app special cases.

## Requirements (owner rulings verbatim intent)
- MUST be config-driven (a [dictation] replacements table in voicectl.toml; disabling the feature = table absent/empty).
- The owner notes we ALREADY partially do this for Konsole: implementation starts by finding that special case (grep src/ for the terminal/console text handling; adjacent existing machinery: [atspi].aliases, the configurable terminal paste chord from VS-3.6) and generalizing it - the console case becomes a row of the general table, the special case is removed (clean cutover, no shim). If the hunt shows the console behavior is something else (e.g. chord handling, not text), say so in the PR notes and build the general table anyway.
- Mechanics to adopt from voxtype (docs/VOXTYPE-MINING.md §3, src/config/text.rs:26-28 + cleanup stages): case-insensitive match, longest-phrase-first ordering, applied on the DICTATION route only AFTER the exact-phrase command map (a phrase that is also a command stays a command), no LLM, deterministic.
- Deterministic unit tests (fake transcript in, expected pasted text out); DESIGN changelog entry when it lands.

## Acceptance
A configured replacement lands in the pasted text in a browser field AND a terminal; the console-specific path is gone or explicitly documented as not-text-related; empty table = byte-identical behavior to today.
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
IMPLEMENTATION LINK (owner ruling 2026-12-14): keep separate from VS-54 (user-visible features differ) - implement on one seam. Both live in the post-transcription, pre-paste text stage of the dictation lane; VS-54 builds that general deterministic pass first (config table: case-insensitive, longest-phrase-first, applied after the exact-phrase command map). VS-19 then ships as built-in rows of the same stage (punctuation words -> glyphs, capitalization rules), NOT a second pipeline stage. Whoever takes either card first builds/extends the stage so the second is data, not new machinery.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Won't implement (owner ruling 2026-12-26).

The substitution is unconditional, so a row makes the mis-heard form untypeable except by spelling — the trap owner identified. The shipped engine measures WER median 0.00 on the owner corpus, so the tail it fixes is not a demonstrated problem here, and VS-20 (spoken self-correction) covers the in-context case interactively without a standing rewrite rule. Command/app-name resolution already has its own alias tables; a third table that rewrites user text at paste time adds machinery for a niche the vendors (Windows, macOS, Android) also skip. If ASR vocabulary misses ever become real, restore with task restore VS-54 — the voxtype mining and decision-11 lineage stay intact.
<!-- SECTION:FINAL_SUMMARY:END -->
