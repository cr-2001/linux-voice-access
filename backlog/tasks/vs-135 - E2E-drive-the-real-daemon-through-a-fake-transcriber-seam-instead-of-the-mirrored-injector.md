---
id: VS-135
title: >-
  E2E: drive the real daemon through a fake-transcriber seam instead of the
  mirrored injector
status: To Do
assignee: []
created_date: '2026-12-28T22:00:00Z'
labels: []
dependencies: []
priority: low
type: task
ordinal: 362000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the suite owner, I want the e2e scenarios to run against the real daemon process with a fake transcriber behind the STT seam, so that the harness stops re-implementing daemon.run()'s routing-chain wiring in tests/e2e/lib/inject_main.py and scenarios also cover the arm/disarm, toast and gate state machines that the injector bypasses today.

Context: inject_main.py mirrors daemon.run() steps 1-7 (config, load_map, clipboard_tool, delivery_backend, identity/kwinscript order, AtspiHub, make_deliver) with eight hand-maintained 'daemon parity' annotations; every startup change must be hand-mirrored, and a missed mirror surfaces as an e2e failure that looks like a product bug. Proposal: give the STT lane a constructible transcriber interface; a fake transcriber (env-gated, e.g. LVA_E2E_FAKE_AUDIO=1) skips capture/VAD, reads canned phrases from a guest FIFO when the session is armed, and emits them as transcripts. Everything downstream of STT stays production: hotkey arm/disarm, route, grammar, paste gate, confirm, toast, make_deliver, hub, uinput. Capture/VAD/engines keep unit tests and benches. e2e_replay.py (real models over WAVs) stays a dev tool; the fake transcriber removes model-decode variance from the suite entirely. Migration is scenario-by-scenario with the injector kept until daemon-driven parity passes both stacks; daemon lifecycle (restart cadence for per-scenario config posture, crash blast radius) is the main design risk to resolve in the plan.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 daemon.run() can start with ears replaced by the fake transcriber via a documented env/config gate, off by default, and the gate is refused loudly when the binary is built without test support
- [ ] #2 At least one routing scenario, test_lock_gate, and test_mode_toast run daemon-driven on both kwin_wayland and kwin_x11 with the same assertions the injector path uses
- [ ] #3 A canned phrase exercises the real hotkey arm -> toast -> route -> deliver -> disarm loop end to end
- [ ] #4 inject_main.py's mirrored wiring steps are deleted or reduced to the phrase loop + guest-env chores once parity is proven; no 'daemon parity' annotations remain in migrated lanes
- [ ] #5 Full suite green on both stacks with the daemon restart/reload policy documented in docs/VM-PLAYBOOK.md
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
