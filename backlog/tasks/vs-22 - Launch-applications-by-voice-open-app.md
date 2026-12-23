---
id: VS-22
title: Launch applications by voice ('open <app>')
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-23T18:04:00Z'
labels:
  - from-HS-170
milestone: m-2
dependencies: []
priority: medium
ordinal: 230000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'open firefox', 'open dolphin', 'open konsole' so launching apps is hands-free. Scope: build a launch vocabulary from installed .desktop files (name + normalized spoken forms), new executor action resolving phrase -> desktop entry -> launch, ambiguity (two close names) refused with a log line, per-app map override still wins. Non-goals: opening documents/URLs, 'open file X', window switching (separate card). Acceptance: 5 apps launch live; unit tests for vocabulary build + ambiguity refusal; suite + replay unchanged.

---
Migrated from probe HS-170 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T20:55:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 "open <name>" launches the resolved installed app on Wayland and X11 via its desktop entry (5 apps confirmed live by owner).
- [x] #2 Catalog built from system+user .desktop dirs: NoDisplay/hidden/utility entries excluded, same-app duplicates deduped, localized names handled without crash.
- [x] #3 Resolution = deterministic ladder: exact normalized match (lowercase, spaces/punctuation stripped BOTH sides, no word removal) -> alias -> unique prefix (exactly one candidate) -> named refusal; tests pin that an ambiguous prefix never launches and unknown apps change nothing.
- [x] #4 Existing per-app map rows win over discovery; the pre-existing konsole/terminal launch row keeps working identically, expressed as the alias example, pinned by a test.
- [x] #5 Unit tests deterministic against fixture .desktop trees; no VM audio; full suite ALL GREEN.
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
2026-11-25: NOT redundant with the overview type route (owner ruling).
The overview search route (show overview -> speak name -> enter) works and
launches apps, but it is a different, slower UX flow with a different feel;
the owner wants the direct 'open <app>' path. Keep this card's scope as
written: .desktop-derived launch vocabulary + launch executor.

AC1 evidence: owner live hardware test 2026-12-23 - reported working, launch + alias + refusal behavior good ('better than I thought'). Verification: 19 unit tests in tests/test_open_app.py against fixture .desktop trees; suite ALL GREEN twice sequential 649+ tests, manifest 29/0; ruff + basedpyright ratchet clean after three mechanical fixes (str.split literal + %d field-code typo, optionxform param rename, import style). Dynamic ASR grammar injection deferred by ruling - bench-gated follow-up if real-world app-name misrecognition shows up.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
open <app> ships: one verb row (args capture), runtime catalog over installed .desktop entries (XDG dirs, filtered, deduped, user-wins), deterministic ladder exact -> alias map rows -> unique prefix -> named refusal, single systemd-run argv launch route shared with the old launch action. open console -> konsole kept as the alias example, exact rows beat the verb (incl. open parenthesis punctuation row). Reference 119 commands / 158 phrases. 19 new tests.
<!-- SECTION:FINAL_SUMMARY:END -->
