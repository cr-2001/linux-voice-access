---
id: VS-108
title: E2E scenario suite runs under pytest like the unit suite
status: To Do
assignee: []
created_date: '2026-12-16T04:29:00Z'
labels: []
milestone: m-12
dependencies: []
priority: medium
type: enhancement
ordinal: 331000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the 25 tests/e2e scenarios to run under pytest - the single runner the unit suite moved to - so one command, one report format, and selection tools (-k, --lf, xdist) cover the both-stack acceptance bar. Current: scenarios follow the run(ctx) contract (tests/e2e/run_scenario.py); scripts/run_tests.sh --e2e loops them. Shape: guest connection + ensure_runtime + repo sync map to session-scoped fixtures; each leg becomes one pytest item; ctx.fail becomes an assert. Guest lifecycle stays with scripts/vm.sh + orchestrator (VM-PLAYBOOK: run_scenario never calls vm.sh). NOT the ask: Playwright automates web browsers only; voicectl drives desktop surfaces (konsole, Dolphin, KWin overview, tray, AT-SPI) and keeps its probe/kdotool/injector oracles. RESEARCH (owner 2026-12-16): finish the desktop computer-use library survey before adopting anything. Candidates and notes: 1) Appium + KDE selenium-webdriver-at-spi - WebDriver protocol over AT-SPI, what KDE app autotests use; heavyweight; Appium models an app-under-test, and voicectl is the input device, so it could only script fixture apps, not test the daemon. 2) xa11y + pytest-xa11y - cross-platform accessibility-tree driver with pytest plugin, closest to our hand-rolled harness, young project. 3) pytest-qt - in-process PySide6 testing, covers the overlay-helper Qt surface without a display. 4) ydotool/uinput input injection - we already ship uinput.py. 5) pyguitest - coordinate/window automation, Wayland support unclear. 6) ldtp2 - dead, note only. 7) computer-use MCP servers (wayland-computer-use portal-RemoteDesktop route etc.) - donor code, not frameworks. Deliverable: docs decision note comparing our harness vs xa11y and selenium-webdriver-at-spi, plus one scenario prototyped on the shortlist; keep-or-reject in writing.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 pytest tests/e2e --collect-only succeeds with no guest booted, and a live run with no guest skips every scenario with a named reason - no silent passes
- [ ] #2 scripts/run_tests.sh --e2e drives the suite through pytest and the both-stack guest drill passes unchanged
- [ ] #3 Every leg is a separate pytest item named per WRITING.md N5, so a failure line names the failing leg
- [ ] #4 Artifacts per run still land in the e2e-runs directory (events.jsonl, node dumps, screenshots, probe.log) and PASS/FAIL lines stay orchestrator-readable
- [ ] #5 Per-scenario assertion multiset before equals after - zero checks dropped
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
