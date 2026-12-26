---
id: VS-108
title: 'E2E suite overhaul: pytest migration + prune redundant/over-detailed scenarios'
status: To Do
assignee: []
created_date: '2026-12-16T04:29:00Z'
updated_date: '2026-12-24T22:19:00Z'
labels: []
milestone: m-12
dependencies: []
priority: medium
type: enhancement
ordinal: 331000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the end-to-end suite as one tidy pytest-driven suite that runs only checks that earn their cost, so the both-stack acceptance bar stays a single command with a single report. Scope: (1) pytest migration as previously shaped - guest connection + ensure_runtime + repo sync map to session-scoped fixtures; each leg becomes one pytest item; ctx.fail becomes an assert; guest lifecycle stays with scripts/vm.sh + orchestrator (run_scenario never calls vm.sh). (2) Optimization: remove or merge redundant and over-detailed scenarios and legs - duplicated coverage across scenarios, within-scenario over-detailing, and fixed pacing that could wait on events instead; every removal or merge is listed with the reason it was judged redundant, for owner review. (3) Document the per-stack work split (wayland full path vs x11 gated path, e.g. the decision-21 numbered overlay) so suite durations are explainable from the board alone. NOT the ask: Playwright automates web browsers only; voicectl drives desktop surfaces (konsole, Dolphin, KWin overview, tray, AT-SPI) and keeps its probe/kdotool/injector oracles.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 pytest tests/e2e --collect-only succeeds with no guest booted, and a live run with no guest skips every scenario with a named reason - no silent passes
- [ ] #2 scripts/run_tests.sh --e2e drives the suite through pytest and the both-stack guest drill passes unchanged
- [ ] #3 Every leg is a separate pytest item named per WRITING.md N5, so a failure line names the failing leg
- [ ] #4 Artifacts per run still land in the e2e-runs directory (events.jsonl, node dumps, screenshots, probe.log) and PASS/FAIL lines stay orchestrator-readable
- [ ] #5 The pytest migration alone drops zero checks: per-scenario assertion multiset before equals after
- [ ] #6 Redundant or over-detailed scenarios/legs are removed or merged with an explicit per-item justification list; suite wall time drops measurably and the both-stack drill still passes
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
Measured findings (2026-12-24/25 e2e passes, owner-approved scope note):
- Size: 14,604 lines scenario code vs 1,938 lines shared harness (tests/e2e/lib incl. runner). b16_close_window.py = 507 lines; b15 = 27 helper defs in 1,119 lines. Harness ratio is the root cause: each scenario re-narrates fixture choreography, stack gates, retries, oracle prose around the run(ctx) contract.
- Runtime cost is NOT line count; four measured drivers: (1) full-repo rsync to guest per scenario: 21 s x 25 = ~9 min per stack pass -> map to one session-scoped fixture sync per pass; (2) fixed phrase pacing on inject legs (~163 inject phases, e.g. '~22 s of pacing' legs) -> wait on the deliver event instead of pacing; (3) 55 blind time.sleep() calls (14 x 2.0 s) -> event waits; (4) fully serial suite -> VS-117 lanes. ~10-12 min pure overhead per stack pass before test logic.
- Reliability: run6 wayland 2026-12-24 went 5 FAIL where the guest AT-SPI registry degraded mid-run (artifact events.jsonl: atspi verdict=NONE nodes=0; downstream 'expected deliver' failures in a7/a8/a9/b13 look like routing bugs but are guest a11y state). Needed: suite-start guest health gate (prove a11y alive in ~10 s, restart-or-abort) so env deaths don't masquerade as functional failures; distinguish 'row missing at pull' from 'route never happened' in harness reporting.
- Per-stack split to document: wayland legs are the full path (101 phrase-injection deliveries vs 62 on x11; numbered overlay Wayland-only per decision-21 / daemon stack gate) - explains wayland ~2x wall time; durations must be explainable from the board alone.
Owner note: 'there is even more to this, good start' - expect further findings added during the overhaul.
<!-- SECTION:NOTES:END -->
