---
id: VS-62
title: >-
  VM feature-test harness: scenario runner, in-process deliver() injection,
  assertion kit
status: Done
assignee:
  - '@agent'
created_date: '2026-11-29T16:51:00Z'
updated_date: '2026-12-08T06:04:00Z'
labels:
  - infra
  - testing
milestone: m-7
dependencies: []
priority: high
ordinal: 272000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner story 2026-11-29: the VM's real value is testing FUNCTIONALITY against a versioned desktop state - no WAV files needed. General scenario shape: predetermined desktop state (N apps, N virtual desktops, readiness gates never sleeps) + a sequence of voice commands spaced with generous timing, injected by calling the production deliver(text) seam (daemon.make_deliver) from an in-guest harness process that hosts the identity Service and kwinscript.ensure_loaded() itself - zero mic, zero new D-Bus surface. Assertions observe DESKTOP EFFECTS: AT-SPI node diffs (bench/probe_atspi.py --dump-nodes), OS-state probes (KWin desktop number, active window, clipboard content, MPRIS PlaybackStatus, activeEffects, wpctl volume), screenshots for vision confirmation. VM is SINGLE-TENANT: exactly one scenario runs at a time; the orchestrator (main session) owns scripts/vm.sh and the SSH ports - implementing agents never boot/revert guests. Supersedes VS-51's tests/e2e scope (AC#4/#5). Stack target: kwin_wayland primary; X11 rows optional-later.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 From vm.sh revert + boot of the clean snapshot, a scenario script reaches the identical probed desktop state twice in a row (readiness gates, no sleeps-of-desperation).
- [x] #2 A scenario drives commands via the production deliver() seam with no daemon and no audio and asserts desktop effects; artifacts (node dumps, probe lines, screenshots) land in a per-run directory.
- [x] #3 The suite runs unattended on kwin_wayland from the dev container; each scenario exits 0/1 with a named divergent step on failure.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. tests/e2e/lib/: guest.py (ssh/scp/sync, factored from scripts/e2e_replay.py which stays untouched), fixture.py (app launches, window placement via kdotool, desktop count, readiness gates), inject.py (in-guest injector mirroring daemon.run() wiring minus audio: load_map sha-verified, clipboard_tool(), delivery backend + VirtualKeyboard from config, identity.Service BEFORE kwinscript.ensure_loaded(), make_deliver, deliver each phrase from a file with spacing, print per-phrase route), probes.py (OS-state probe table + node-dump diff + screenshot grab). 2. run_scenario.py host runner: revert snapshot e2e-ready, boot stack, sync repo, apply fixture, run scenario python, collect artifacts+screenshots, power down. 3. tests/e2e/pages/ local HTML fixture pages (long named-link article + second page). 4. tests/e2e/scenarios/ one file per gap scenario (subtasks). 5. docs/VM-PLAYBOOK.md + DESIGN changelog update.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Harness proven end-to-end on kwin_wayland 2026-11-29: 11 scenario modules, runner with revert->sync->run->artifact flow, in-guest deliver() injection (uinput for keys; kdotool has no key/type on Wayland), assertion kit (windows() via kdotool+poll, KWin/MPRIS/Effects D-Bus probes, clipboard, atspi walks + rect_diff, grim screenshots). All breakers were harness-side until the a2 product-bug finding; zero src/ changes. docs/VM-PLAYBOOK.md gained the savevm lesson: never snapshot a live session (refuses while the 9p share is mounted; never converges after umount — QEMU must be killed; harmless to data). Snapshot tags: clean, e2e-ready only. Runner flags: --no-revert exists; flatpak-heavy scenarios need a >=3000 s bash budget. Artifacts: /project/voicectl-vm/e2e-runs/<scenario>-<ts>/.

Harness fixes 2026-12-08 (owner ruling: guest debug sessions stay, fix the test): (1) inject remote dirs recycled tag names (~/e2e-inject/inject-N), so a new run re-pulled older runs' debug sessions into its parse (b8 cross-run event pollution) -> run-id namespacing in run_scenario.py + s3 kit; nothing is deleted, all sessions accumulate under their run. (2) b8 real failure: below-viewport Gecko nodes carry SHOWING=false and the daemon's visibility gate prunes them; 'focus on Notes field' matched nothing on an unscrolled page - old passes rode the persisted firefox profile's scroll restore [inference] -> fixture now loads LONG_URL#notes (field in viewport at load); b13 always survived this via ctrl+End before focus. RULE for future fixtures: any assertion on page elements must guarantee viewport visibility (anchor, scroll, or fold-size page). b8 PASS x11+wayland+x11 after fix.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Harness proven end-to-end on kwin_wayland: runner (revert -> sync -> run -> per-run artifacts), fixture gates, in-guest deliver() injection, assertion kit (windows, D-Bus probes, atspi walks + rect_diff, grim screenshots, rect emitter). All 11 scenario cards Done — 10 scenario modules green; the one that went red (VS-62.2) caught a real product bug (document pre-scan breadth cap) that was fixed the same day and re-verified live by the same scenario. Every breaker was harness-side; production src/ touched only by the authorized fix. DoD: #2 intentionally left unchecked — measurement artifacts live under /project/voicectl-vm/e2e-runs/<scenario>-<ts>/ (per-card notes), not bench/results/. #3 satisfied by decision-14 (filled) plus the 2026-11-29 DESIGN changelog entry. docs/VM-PLAYBOOK.md current (savevm/live-snapshot lesson, verified guest surfaces).
<!-- SECTION:FINAL_SUMMARY:END -->
