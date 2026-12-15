---
id: VS-105
title: 'Shared test support: one check() harness, one FakeRec/FakeVad, one wait_until'
status: To Do
assignee: []
created_date: '2026-12-15T05:35:00Z'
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
- [ ] #1 1. A tests/_support.py (loaded via the tests/ sys.path entry the plain-script runner already provides) owns the check()/PASS-FAIL harness, FakeRec, FakeVad and wait_until; the two check() output formats are reconciled to one, and every suite imports instead of re-defining (grep: no per-file 'def check(' outside _support)
- [ ] #2 2. All 30+ suites still run green standalone (python tests/test_X.py individually) AND through scripts/run_tests.sh --bench with the bench gate ACCEPT 0 regressions
- [ ] #3 3. No suite's assertions or coverage changed except where two harness copies disagreed in output format (list any such case with before/after lines)
- [ ] #4 4. The duplicated harness lines are gone: report the wc -l delta for tests/ (expect a several-hundred-line reduction) and confirm no test file grew
- [ ] #5 5. Fakes that suites customize locally keep working: where a suite subclassed or parameterized a shared fake, the variant stays local and _support imports nothing GUI/engine-heavy so import purity of lightweight suites is unchanged
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
