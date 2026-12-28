---
id: VS-117
title: Parallel e2e regression lane on headless private KWin (--virtual) sessions
status: Done
assignee: []
created_date: '2026-12-19T23:17:00Z'
updated_date: '2026-12-28T22:20:00Z'
labels: []
dependencies:
  - VS-108
priority: low
ordinal: 343000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want e2e regression to run as many parallel headless sessions instead of one scenario suite per VM, so full regression stays minutes while host RAM (taken by the local LLM server) and VM count stay flat, and full-VM runs are reserved for stack acceptance and the surface under change.

Research findings (2026-12-19, recorded here so the option can be picked up cold):
- Multi-login single VM (seat2 via a second virtio-gpu) does NOT save RAM: the Plasma session itself is the cost and it duplicates; plus logind serializes input/DRM to the active session, so real seats need per-seat card + uinput re-tagging. Dropped.
- Direction that works (KDE CI's own pattern; best public example: wayexpand's test-kwin-e2e.sh): per-runner private kwin_wayland --virtual - real KWin on a virtual DRM/KMS device, llvmpipe, private D-Bus session/HOME/XDG_RUNTIME_DIR; input via libei/EIS or the fake-input protocol, so N sessions coexist with no kernel-device fights. Runs in a guest or a plain container; no GPU, no seat, no VM per runner.
- The scenario layer is already backend-agnostic: injection enters at the STT boundary and observation is KWin-scripting + AT-SPI, both per-session. Needed: a test-only delivery backend in the daemon (EIS/fake-input) behind a delivery-backend gate (clipboard_tool()/per-stack pattern), lane tags per scenario (any | vm), a runner/lane flag.
- Permanent evidence boundary (wayexpand publishes the same table): the nested lane certifies semantics above the delivery syscall - router, grammar, AT-SPI resolution, executor behavior, KWin scripting. It never certifies the uinput path, seats, lockguard, tray, wpctl. The decision-13 both-stack real-VM drill stays the acceptance bar; dev loop = VM run for the surface under change + nested lane for parallel regression.
- Probe first, both unknowns decide scope: does Fedora 44's kwin_wayland ship the --virtual backend (wayexpand evidence is Plasma 6.6; guest runs 6.7), and how bad is llvmpipe timing for timing-heavy scenarios (b13 VAD tails, b15/b21 pixel bands).
Blocked by VS-108: no new e2e harness work until the suite runs under pytest.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 probe lands a bench artifact: three representative scenarios (light, timing-heavy, pixel-band) under a hand-launched private kwin_wayland --virtual, with PASS/FAIL, per-phase timings, and the --virtual availability answer for Fedora 44 recorded
- [ ] #2 a decision record states the delivery-backend gate design and the evidence boundary; docs/DESIGN.md documents both lanes
- [ ] #3 with the lane flag set to nested, every any-tagged scenario runs in >=3 concurrent session slots without any VM, and daemon stderr proves delivery used the test backend, never uinput
- [ ] #4 flipping the flag to vm reproduces today's both-stack suite unchanged, zero scenario logic diffs
- [ ] #5 delivery-fidelity scenarios (b11, uinput chord legs) carry the vm tag and are excluded from nested-lane collection with a named skip reason
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Closed as NOT PLANNED (owner ruling 2026-12-28): headless --virtual KWin parallel lane needs infrastructure the setup does not have (nested GPU/EGL stack inside the VM, per-lane desktops); the serial both-stack suite runs in 14-16 min, which removes the pressure this card existed for.
<!-- SECTION:FINAL_SUMMARY:END -->
