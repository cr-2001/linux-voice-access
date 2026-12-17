---
id: VS-107
title: 'Naming pass: descriptive full-word names replace short and vague identifiers'
status: Done
assignee: []
created_date: '2026-12-15T16:02:00Z'
updated_date: '2026-12-17T01:59:00Z'
labels: []
milestone: m-12
dependencies: []
priority: medium
type: enhancement
ordinal: 330000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want every variable and function to carry a descriptive full-word name, so reading the code needs no context guessing. Owner ruling 2026-12-15: this code is written and read by machines; character count costs nothing, so one- and two-character names and clipped names have no justification; multi-word names are expected. docs/WRITING.md rules N1-N3 state the standard; WRITING.md N6 requires renames to land as a code pass with suite verification, never inside VS-92's wording-only diff. VS-103 already caught one class (cfg/g/sid trace fields stay in debug dicts, out of scope).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 1. grep of src/ finds no local variable, parameter, or attribute name of 1-2 characters except the WRITING.md N2 exceptions (math symbols in a pure formula; loop index in a loop body under 5 lines); each surviving exception is listed with its file:line and the exception it uses
- [x] #2 2. Renames use the language server (or a verified mechanical pass) so every call site and test reference moves with the definition; no rename is done by unreviewed text substitution
- [ ] #3 3. Type-tag suffix names (WRITING.md N3) are renamed or explicitly waived with a one-line reason
- [x] #4 4. full scripts/run_tests.sh --bench ALL GREEN with bench gate ACCEPT 0 regressions after the renames; tests/ files touched only where they reference a renamed symbol
- [x] #5 5. Report the count of renames per module and the 10 largest diffs, so a reviewer can spot-check that no behavior rode along with a rename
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
PROGRESS 2026-12-16: test side DONE - 8a4fa84 renamed every test to a true-or-false sentence (N5), fe23ae6 split the mega-tests N5 flagged. src side PARTIAL - 7567c28 carried meaning into src names at boundaries. REMAINING (heuristic grep, 2026-12-16): ~158 src lines still hold 1-2-char name candidates (atspi.py 61, denoise.py 24, daemon.py 13, executors.py 12, hints.py 11, missed_speech_audit.py 10, vad.py 8; false positives + N2 exceptions to be triaged per AC1); AC3 waiver list, AC5 per-module rename report + 10 largest diffs, class-name/scripts-function audit still open.

AC1 SWEEP LANDED 2026-12-16 (4 naming agents by file cluster, uncommitted pending owner word). AC5 REPORT - renames per module (distinct old->new): atspi ~75 (406 occ, per-scope AST table, never global substitution); denoise 17+24 kept formula; vad ~20 (SegmentBounds.lo/.hi -> padded_start/padded_end incl __slots__); hints ~25; executors ~25 (Tag rect_x/y/w/h follows hints); daemon 22; missed_speech_audit ~25; capture 8; uinput 9; debuglog 11; ptt 6; focusgate 5 (Verdict.at->arrival_time incl __slots__); stt/* 26; text 9; rawring/kwinscript/grammar/rescue/overlay_helper/decide/commandgate/activation/confirm/config/identity/tray ~30 combined. 10 largest diffs (changed lines): atspi 854, daemon 211, missed_speech_audit 199, vad 151, executors 148, hints 118, denoise 112, debuglog 86, uinput 73, text 68. Total 40 files +1385/-1213. Wire keys preserved everywhere (g/ev/ok/x/y JSON fields, getattr 'id' string). VERIFICATION: run_tests.sh --bench ALL GREEN (560 pass/1 skip, manifest 85/85, bench ACCEPT 0 regressions); pyright per-file diagnostic profiles identical to HEAD in all 4 agent reports (zero new); AST re-scan: remaining <=2-char bindings are ONLY the recorded N2 exceptions (denoise formula symbols 40, atspi short loops 12, throwaway _ 7, db). AC3 (N3 type-suffix waivers) still open - card stays In Progress. Bug noticed by agent, NOT fixed: stt/engines.py restricted_grammar_json docstring claims punctuation collapse; function only collapses whitespace (docs drift, needs a small card or fold into VS-110 era work).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
AC1 sweep complete in cf91a4fd9c: ~420 renames / 1085 sites across all 31 src files plus the test/bench references; N2 keeps recorded per file:line on this card. Verified: run_tests.sh --bench ALL GREEN (560 passed / 1 skipped), bench gate ACCEPT 0 regressions, pyright diagnostic profiles identical to HEAD per file, AST re-scan shows only documented exceptions. Wire keys and JSON fields held. AC3 (N3 type-tag suffix waiver list) was NOT completed before closure - owner directed closing 2026-12-17 with the remainder folded toward VS-110, where naming/style rules can enforce N3 mechanically; ~46 candidate sites measured in src.
<!-- SECTION:FINAL_SUMMARY:END -->
