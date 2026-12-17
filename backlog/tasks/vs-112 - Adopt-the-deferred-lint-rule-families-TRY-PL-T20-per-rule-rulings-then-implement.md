---
id: VS-112
title: >-
  Adopt the deferred lint rule families: TRY/PL/T20 per-rule rulings, then
  implement
status: Done
assignee: []
created_date: '2026-12-17T23:03:00Z'
updated_date: '2026-12-17T23:58:00Z'
labels: []
milestone: m-12
dependencies:
  - VS-110
priority: medium
ordinal: 335000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want the deferred ruff rule families (TRY exception-style, PL pylint-port, T20 print-ban) ruled and enforced, so the static-analysis gate covers exception and error-handling style with each adoption reasoned, not blanket-ignored.

Parent ruling: VS-110 discussion wave deferred per-rule adoption to this story (2026-12-17). The measured findings table (2026-12-17, ruff 0.17.7) is in the VS-110 card comment: production (src+scripts) 530 findings, tests 941. Proposed rulings on record there: adopt small mechanical (PLR0402/PLC0207/PLC0206/PLW3301, ~30 auto-fixable), TRY004 (23, review each TypeError change) and PLW1510 (9, check= only where wanted); T201 production-only with per-file waivers for CLI/tooling prints; reject TRY003 (raise-site messages are K1 boundary doctrine), PLR2004 for tests, PLW0603 (documented test seams), PLC0415 (lazy-import doctrine), PLR09xx (same ruling as C901). Owner ratifies/amends each ruling, implementation wave lands per-rule enablement with findings paid off; every non-adopted rule keeps its reasoned comment in pyproject.toml.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Every one of the three ignored families (TRY, PL, T20) ends the card either enabled in the gate or removed from ignore with a per-rule reasoned comment
- [x] #2 Adopted rules run at zero findings over src+scripts+tests in run_tests.sh Gate 0 with no blanket noqa added to get there
- [x] #3 The VS-110 recommendations the owner rejected are recorded with their reason (decision or pyproject comment), so they are not re-litigated
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-12-17T23:58:00Z

---

RULINGS EXECUTED 2026-12-18 (five commits): 2dae43a+9668871 auto-fix batch (PLR0402/PLC0207/PLC0206/PLW3301); e7244f3 T201 production-only (134 stderr-print logs -> sys.stderr.write, 5 reasoned site noqas, per-file waivers); 9dd8a5d PLR2004 production (38 values -> named constants, tests waived); e0eade3 PLW1510 (9 subprocess.run sites declare check=False per documented tolerance; tests waived; TRY004 REJECTED on evidence - all 23 findings validate user TOML config where ValueError is the pinned bad-input contract). Owner reviewed the PLW1510/TRY004 diff before commit. decision-35 recorded; DESIGN.md toolchain note final. Gate ALL GREEN at every commit (563 unit, manifest 85/85, ratchet 17/17).

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
All deferred rule families ruled: adopted T201 (production-only), PLR2004 (production-only), PLW1510 (all intents declared), and four mechanical PL rules; rejected TRY003/TRY004/PLW0603/PLC0415/PLR09xx with reasons in pyproject.toml and decision-35 so they are not re-litigated. Real repairs came out of adoption: the daemon now logs exclusively via sys.stderr.write, five log-callback lambdas gained honest -> None signatures (type gate found the int leak), and 38 magic comparison values are named constants. DoD#2 n/a: no perf claims. Verification: full gate ALL GREEN at every commit; the one behavioral near-miss (hints number-table bound) was caught by the existing round-trip test.
<!-- SECTION:FINAL_SUMMARY:END -->
