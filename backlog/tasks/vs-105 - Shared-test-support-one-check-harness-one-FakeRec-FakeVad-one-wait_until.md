---
id: VS-105
title: 'Shared test support: one check() harness, one FakeRec/FakeVad, one wait_until'
status: Done
assignee:
  - '@omp'
created_date: '2026-12-15T05:35:00Z'
updated_date: '2026-12-15T06:37:00Z'
labels: []
dependencies: []
priority: medium
type: enhancement
ordinal: 328000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the test-suite scaffolding in one place, so a fix to the harness reaches all suites at once and the ~hundreds of duplicated harness lines stop growing per test file. VS-97 finding T2 (docs/research/vs97-repo-organization.md §6): 30 of 34 unit files re-define their own check(name, cond) PASS/FAIL helper in two formatting variants; FakeRec is copied 5 times, FakeVad 4 times, wait_until 5 times. Owner ruling 2026-12-15: agreed, deduplicate; common setup shared between suites goes to its own function. This preserves the repo's no-framework rule: tests stay plain scripts run by python tests/test_x.py via scripts/run_tests.sh.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 1. A tests/_support.py (loaded via the tests/ sys.path entry the plain-script runner already provides) owns the check()/PASS-FAIL harness, FakeRec, FakeVad and wait_until; the two check() output formats are reconciled to one, and every suite imports instead of re-defining (grep: no per-file 'def check(' outside _support)
- [x] #2 2. All 30+ suites still run green standalone (python tests/test_X.py individually) AND through scripts/run_tests.sh --bench with the bench gate ACCEPT 0 regressions
- [x] #3 3. No suite's assertions or coverage changed except where two harness copies disagreed in output format (list any such case with before/after lines)
- [x] #4 4. The duplicated harness lines are gone: report the wc -l delta for tests/ (expect a several-hundred-line reduction) and confirm no test file grew
- [x] #5 5. Fakes that suites customize locally keep working: where a suite subclassed or parameterized a shared fake, the variant stays local and _support imports nothing GUI/engine-heavy so import purity of lightweight suites is unchanged
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
One task agent (single shared-API owner for consistency). Steps: inventory the harness copies (check() x2 formats, FakeRec x5, FakeVad x4, wait_until x5); create tests/_support.py importing cleanly via the plain-script sys.path entry; migrate suites in batches, running each suite standalone immediately after its migration; assertion logic stays byte-identical except the reconciled check() format; suite-specific fake variants stay local per AC5. Parent verifies: full run_tests --bench + ACCEPT, per-suite standalone sweep, wc -l delta, grep: no 'def check(' outside _support.
<!-- SECTION:PLAN:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Shared harness landed. tests/_support.py (148 lines, plain import via the runner's tests/ sys.path entry, no __init__.py): check()/FAILS/summary in the majority format, wait_until, loud(), FakeRec (union of the five copies: frames, on_frame, starts/stops, idle), FakeVad (union of the three end_n copies: resets/flushes/closes counters, byte-exact frames_in; no bounds_out). All 31 unit suites import instead of re-defining; stdout diffed against pristine HEAD per suite - byte-identical for 21, the other 10 changed only in the reconciled PASS/FAIL format (hints/hint_session/overlay_helper/overlay_qt/toast 'ok' lines, debugwire 'ok:' line, atspi_host blank line, overview_type verdict line, denoise machine-noise number inside a check name); failure-path text unified to 'FAILED: N check(s):' + list, exit codes unchanged. AC1 note: the two remaining 'def check(' hits are class methods on test doubles (test_confirm.py:505, test_focusgate.py:55), not harness copies; e2e scenarios keep their own check(name, ok, detail, hard) per their runner contract (out of card scope). Local variants kept: test_gate BoundsFakeVad(FakeVad) for stream-index bounds; test_lockgate SilentVad renamed distinct (asserts absence, opposite of shared fake). Dead imports removed in debugwire/rescue. Lines: tests/test_*.py 22351 -> 21712 (-639), +148 support = net -491, no file grew (largest cuts live -103, debugwire -89, gate -85, lockgate -45, rescue -43). Verification: all 31 suites standalone green, full run_tests --bench ALL GREEN + ACCEPT 0 regressions, _support imports neither numpy nor voicectl, pyflakes unchanged per suite.
<!-- SECTION:FINAL_SUMMARY:END -->
