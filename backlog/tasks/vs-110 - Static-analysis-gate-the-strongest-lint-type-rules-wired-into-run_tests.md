---
id: VS-110
title: 'Static analysis gate: the strongest lint + type rules, wired into run_tests'
status: To Do
assignee: []
created_date: '2026-12-16T23:29:00Z'
updated_date: '2026-12-17T01:59:00Z'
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
- [ ] #1 ruff check (full selected rule families) and the formatter check exit 0 across src/ and tests/ with no blanket ignores and every waiver carrying a reason comment
- [ ] #2 the type checker runs clean (or to a documented ratchet baseline that only shrinks) on src/
- [ ] #3 scripts/run_tests.sh fails on any lint/format/type violation and a clean full run ends ALL GREEN including the new gate
- [ ] #4 a short decision note in docs/DESIGN.md changelog records the chosen stack, loop/style rules selected, and what was rejected with reasons
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
- [ ] #5 unit tests pass (pytest); deterministic, no live-host dependency
- [ ] #6 no behavior changes: any rule that would change code semantics is waived and reported, not auto-fixed
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
INHERITED 2026-12-17 from VS-107 closure: AC3 residual = N3 type-tag suffixes in src (~39 *_list/*_dict/*_str-style + 7 clipped suffixes like _cfg/_buf) untriaged; consider a mechanical rule or grep gate for WRITING.md N1-N3 inside this card's scope so naming policy stops being hand-enforced.
<!-- SECTION:NOTES:END -->
