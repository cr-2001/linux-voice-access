---
id: decision-50
title: 'E2E suite is pytest-only: scenario runner retired'
date: '2026-12-27T14:11:00Z'
status: Approved
---
## Context

The e2e suite grew as one script per scenario behind `run_scenario.py --scenario`:
22 scenario files (14,604 lines) re-narrating fixture choreography around a
`run(ctx) -> int` contract, each paying its own repo sync (21 s measured),
fixed phrase pacing, and 55 blind sleeps. The card's notes measured ~10-12 min
of pure overhead per stack pass before any test logic. The paste_gate pytest
pilot showed the same coverage in one file against shared fixtures.

## Decision

The e2e suite is pytest-only (tests/e2e/test_*.py, marker e2e, session-scoped
connect/ensure_runtime/sync_repo + desktop fixtures in conftest.py; every leg
is one item; ctx.fail became assert; waits are `wait_for` only). The scenario
runner, scenarios/, poll_until and scenario-only libs are deleted;
run_scenario.py keeps only the harness runtime the fixtures use.
`scripts/run_tests.sh --e2e` runs pytest once per stack; no-guest runs skip
every item with a named reason.

## Consequences

One report, one command; per-stack runs stay the acceptance bar, and the suite
tree is 7,741 lines (was 20,033). Session overhead is one ~7 s connect+ensure+sync
instead of ~10 min of per-scenario syncs; a full wayland pass of all 42 items
measured 14 m 57 s, x11 green too (one intentional skip: the wayland-only
numbered-chip refusal). Wall time is now dominated by injection pacing, which
VS-117's parallel lanes can attack; pruning makes per-item assertion reasons
mandatory, not optional.
