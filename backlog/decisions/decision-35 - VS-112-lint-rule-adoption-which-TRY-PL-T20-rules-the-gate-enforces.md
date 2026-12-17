---
id: decision-35
title: 'VS-112 lint rule adoption: which TRY/PL/T20 rules the gate enforces'
date: '2026-12-17T23:57:00Z'
status: accepted
---
## Context

VS-110 wired ruff+basedpyright into `scripts/run_tests.sh` with the TRY (exception style), PL (pylint port) and T20 (print ban) families parked pending per-rule rulings (VS-112, owner discussion wave 2026-12-18). Measured findings at decision time: production (`src`+`scripts`) 530, tests 941.

## Decision

Adopt into the gate's `select` list, rule by rule: `T201` production-only (daemon logs via `sys.stderr.write`; per-file waivers for `tests/**`, `scripts/**`, `stt/cli.py` where stdout is the product), `PLR2004` production-only (magic comparisons named; waived in tests where a literal states the contract), `PLW1510` (every `subprocess.run` declares `check=`; all nine production sites tolerate failure and say `check=False` inline; waived in tests where the harness inspects exit codes), plus the mechanical `PLR0402`/`PLC0207`/`PLC0206`/`PLW3301`. Reject permanently, reasons kept in `pyproject.toml`: `TRY003` (raise-site messages are the K1 boundary doctrine), `TRY004` (all 23 sites validate user TOML config - a wrong-kind value is bad input = ValueError, not a caller bug = TypeError), `PLW0603` (module globals are the documented test seams), `PLC0415` (lazy imports keep optional host bindings off module load), `PLR09xx` (the C901 state-machine ruling).

## Consequences

The ignore list is rule-by-rule: each family entry is gone and each reject carries its reason, so neither question is re-litigated. Production code now logs exclusively through `sys.stderr.write`, subprocess intents are explicit, and magic comparison values are named constants. Test leniency is a recorded pattern, not an oversight: harness output and asserted literals are the product of tests.

