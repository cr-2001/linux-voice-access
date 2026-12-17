---
id: VS-110
title: 'Static analysis gate: the strongest lint + type rules, wired into run_tests'
status: Done
assignee: []
created_date: '2026-12-16T23:29:00Z'
updated_date: '2026-12-17T23:58:00Z'
labels: []
milestone: m-12
dependencies: []
priority: high
type: enhancement
ordinal: 333000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a committed static-analysis gate covering correctness and clean style, so bugs and sloppy constructs are rejected before review instead of during it. Today the repo has NOTHING: no ruff/flake8/pylint config, no formatter, no type checker in .venv or run_tests.sh (audited 2026-12-16; pyproject has only build-system/project/pytest). This card is the next work item after the VS-107 naming sweep lands. Scope: pick the strictest practical rule stack for a stdlib-first Python 3.14 codebase - ruff with the full correctness families (pyflakes E/F, bugbear B, pyupgrade UP, tryceratops TRY, simplify SIM) plus style/shape rules (pep8-naming N, complexity C90/PLR, PERF, loop-shape rules like prefer-enumerate and no-unused-loop-variable), a formatter decision (ruff format), and a type checker decision (mypy strict vs pyright) with a baseline policy. Rules must enforce style the way VS-107 enforces naming: not just crash-prevention. Integration point: scripts/run_tests.sh as a new fail gate, config committed to pyproject.toml. Rule-by-rule waivers need a one-line reason; a bare blanket ignore is not acceptable.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 ruff check (full selected rule families) and the formatter check exit 0 across src/ and tests/ with no blanket ignores and every waiver carrying a reason comment
- [x] #2 the type checker runs clean (or to a documented ratchet baseline that only shrinks) on src/
- [x] #3 scripts/run_tests.sh fails on any lint/format/type violation and a clean full run ends ALL GREEN including the new gate
- [x] #4 a short decision note in docs/DESIGN.md changelog records the chosen stack, loop/style rules selected, and what was rejected with reasons
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
- [x] #5 unit tests pass (pytest); deterministic, no live-host dependency
- [ ] #6 no behavior changes: any rule that would change code semantics is waived and reported, not auto-fixed
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
INHERITED 2026-12-17 from VS-107 closure: AC3 residual = N3 type-tag suffixes in src (~39 *_list/*_dict/*_str-style + 7 clipped suffixes like _cfg/_buf) untriaged; consider a mechanical rule or grep gate for WRITING.md N1-N3 inside this card's scope so naming policy stops being hand-enforced.

FORMAT PASS LANDED 2026-12-17 as 0d63460fd7 (owner-directed first pass, before any lint rules): ruff 0.17.7 format, line-length 100 in [tool.ruff], 129 files reformatted of 135 scanned (23865/14147 lines). Semantics proof: AST snapshot diff = identical for 133/135; the two diffs are docstring text only (__init__.py trailing newline, b12_media.py four-quote typo reflow). One .md touched: ruff 0.17 formats fenced python blocks (ATSPI-STATES.md comment realign, no prose). Gate after format: ALL GREEN + bench ACCEPT 0 regressions. REMAINING for this card: pin ruff in project deps, lint family rollout with temporary ignore list, pyright baseline ratchet + optional-import policy, tests/test_style.py AST naming gate (incl. VS-107 AC3 residue), run_tests.sh wiring + fail-probe proof.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-12-17T06:35:00Z

---

WAVES LANDED 2026-12-17 (owner-directed order W0..W5,W7; discussion wave W6 = next): W0 ruff format 0d63460 + pin ruff==0.17.7; W1 53f2037 default lint families + Gate 0 in run_tests.sh (5 findings incl activation Toggle D-Bus-signature noqa); W2 24fdb65 safe-autofix sweep 101 fixes whole repo; W3 6dfa813 parked-finding payoff (real bug: focusgate orphaned asyncio task -> strong-ref set); W4a bf29744 basedpyright==1.40.2 recommended-mode ratchet (tests/typecheck-baseline.json, scripts/pyright_ratchet.py, Gate 0b, pythonVersion 3.14, gi/PySide6 file pragmas); W4b 9e0449e 379->17 errors (residual reportConstantRedefinition -> rename card candidate); W5 0c6d9b7 tests/test_style.py AST gate (N3 hard zero + vocabulary, N2 ratchet ledger file::name->count, redundant-annotation lock fn-body-only) + 96 strips + N3 renames; W7 ce20f1f gate scope src+scripts+tests at zero, 270 test findings cleared, fakepkg per-file exemption, decision-34 recorded, DESIGN.md toolchain note. AC1 green (full families over src+tests, every waiver reasoned); AC2 green (ratchet only-shrinks, 17 baselined); AC3 pending final --e2e drill (running now, expected reds only a9=VS-41, b15=VS-84). OPEN for W6 discussion: TRY/PL/T20 per-rule table (src+scripts 530: T201 170, TRY003 168, PLR2004 38...; tests 913: PLR2004 357, T201 144, TRY003 130...), N818 ConfirmRequired/HelperDown rename ruling, C901 keep-ignore confirm, pytest warnings uncarded.

---

created: 2026-12-17T07:05:00Z

---

E2E DRILL 2026-12-17 (run_tests.sh --e2e, wayland, snap vs81-b15, 30min): 22/24 scenarios PASS; failures ONLY the two known reds a9_transmission_menus (VS-41 repro: signature NOT reproduced, by-design red) and b15_confirm_lane (VS-84). No new failures from any VS-110 wave. Unit+bench gate ALL GREEN at ce20f1f (563 tests, manifest 85/85, bench ACCEPT 0 regressions). DoD#2 n/a (no perf claims); card held In Progress for the owner's W6 rulings (TRY/PL/T20 adoption, N818 rename, C901 confirm).

---

created: 2026-12-17T07:44:00Z

---

W6 RULINGS 2026-12-17 (owner): N818 = rename, not exempt -> ConfirmRequired -> ConfirmRequiredError (atspi.py:433), HelperDown -> HelperDownError (atspi.py:1737), all sites+tests renamed, noqa removed, N818 now enforced (ignore list down to C901+TRY/PL/T20). C901 = confirmed off. Both in fe0186d, gate ALL GREEN (563 unit + manifest 85/85, ruff/format/pyright). Remaining open owner decisions: per-rule TRY/PL/T20 adoption (owner: defer to another story), card the 17 constant reassignments?, card the 3 pre-existing pytest warnings (thread-exception tests from d1b6f1d; tuple-return from 701522f2).

---

created: 2026-12-17T23:58:00Z

---

CLOSING 2026-12-18: the held-open owner decisions are resolved - N818 rename and C901 confirm landed in fe0186d; TRY/PL/T20 adoption moved to and completed on VS-112 (decision-35, commits 2dae43a..e0eade3). Gate now enforces the final rule set; no work remains on this card.

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Static-analysis gate complete across six commits (0d63460..ce20f1f): ruff 0.17.7 pinned (format + families E4/E7/E9/F/B/UP/SIM/C90/N/PERF/C4/RET/RUF over src+scripts+tests, every waiver reasoned in pyproject.toml), basedpyright 1.40.2 recommended-mode ratchet (tests/typecheck-baseline.json seeded 379 -> banked 17, growth fails Gate 0b), tests/test_style.py AST lock on WRITING.md N2/N3 + redundant local annotations. ~372 findings fixed (lint) + 362 type errors cleared; real bugs caught: orphaned asyncio task (GC-killable mid-run), ptt stream-stop unlink AttributeError, unchained clipboard timeout raises. Verification: gate ALL GREEN 563 unit + manifest 85/85 + bench ACCEPT 0 regressions at every wave; full e2e drill 22/24 PASS, failures only the known a9 (VS-41) and b15 (VS-84). Held In Progress: owner rulings pending on TRY/PL/T20 adoption (measured table in card comment), N818 rename, C901 confirm; follow-ups proposed: module-global rename card (17 baselined), pytest-warnings card.
<!-- SECTION:FINAL_SUMMARY:END -->
