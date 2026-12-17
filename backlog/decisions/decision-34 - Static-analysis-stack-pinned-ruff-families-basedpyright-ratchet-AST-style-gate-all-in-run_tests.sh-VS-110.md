---
id: decision-34
title: >-
  Static analysis stack: pinned ruff families + basedpyright ratchet + AST style
  gate, all in run_tests.sh (VS-110)
date: '2026-12-17T06:16:00Z'
status: accepted
---
## Context

The repo had no static analysis at all before 2026-12-17: no lint config, no
formatter, no type checker (audited for VS-110). Engine and routing code guards
a live desktop, so the gate has to reject correctness bugs (undefined names,
dangling tasks, lost exception causes) and lock the WRITING.md naming rules
mechanically instead of by review memory.

## Decision

Fix the stack in `pyproject.toml`, all wired into `scripts/run_tests.sh`:
ruff 0.17.7 pinned (format at line-length 100 + lint families E4/E7/E9/F, B,
UP, SIM, C90, N, PERF, C4, RET, RUF over src, scripts and tests);
basedpyright 1.40.2 in mode `recommended` = the full pyright-strict error
surface, `pythonVersion = 3.14`, errors ledged per (file, rule) in
`tests/typecheck-baseline.json` and gated by `scripts/pyright_ratchet.py`
(growth fails, shrink is banked); `tests/test_style.py` AST-checks the N2/N3
naming rules and redundant local annotations inside the unit suite.
Exemptions are explicit with reasons: C901 (state-machine density is by
design), N818 (public rename, owner ruling pending), TRY/PL/T20 (per-rule
adoption pending owner ruling), denoise math symbols, the capture stream-mode
handle, and the fakepyatspi camelCase mirror. plain pyright was rejected
(probed): it cannot flag redundant local annotations and stumbles on 3.14
syntax without pinning.

## Consequences

Style and type regressions fail the gate deterministically on every machine
(dev deps pinned). The type ledger turns debt repayment into a reviewable
shrink (seeded 379 -> 17 on the first pass) instead of a blocked gate. Three
rule families and one rename stay open owner decisions, tracked as the VS-110
discussion wave, and the 17 baselined constant-redefinitions need a rename
card because they ripple into tests.
