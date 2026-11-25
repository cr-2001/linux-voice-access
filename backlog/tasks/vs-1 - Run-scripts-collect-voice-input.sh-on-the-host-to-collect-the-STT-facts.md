---
id: VS-1
title: Run scripts/collect-voice-input.sh on the host to collect the STT facts
status: Done
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - h10
  - h
  - host-check
  - owner-pending
  - stt
  - from-HS-HS-7
milestone: m-0
dependencies: []
priority: high
ordinal: 7000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Legacy: H10 — State: Collector written, **never run** (no voice folder in `inbox/`) — Mechanism: host-check

---
Migrated from probe HS-7 2026-11-25 (plan HS-176). Original created 2026-11-08T05:00:00Z, last updated 2026-11-08T06:39:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Evidence: `docs/action-plan.md:134-141`; `scripts/collect-voice-input.sh`
State: Collector written, **never run** (no voice folder in `inbox/`)
Priority high — named high in the migration rule; status To Do — default rule

state.md pending since 2026-10-05: host-check | scripts/collect-voice-input.sh (H10, never run; gates the priority STT lane)

Plan phase (docs/voice-control-plan.md Phase 0 — facts): SUPERSEDED as a gate. The owner answered the research questions directly on 2026-11-02: session = X11, mic = USB and working in KDE, ~30 GB RAM free with Strata loaded, and the multi-GB-allocation refusal (Committed_AS ~92 GiB > CommitLimit ~69.7 GiB at overcommit=0) is empirically dead — large allocations evidently proceed. The collector stays hygiene, not a pilot gate.
The doc's remaining host VERIFY is 4 one-liners riding any future collection: dnf list installed xdotool xclip kdotool (presence), wpctl status (source name), ls ~/.config/kglobalshortcutsrc, loginctl show-session <id> -p Type — the session type is the one answer the record still lacks (X11 by owner statement, never re-verified).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Superseded as a gate: the STT Phase-0 facts were answered directly by the owner on 2026-11-02 (session = X11, mic = USB and working in KDE, ~30 GB RAM free with Strata loaded), so the collector is hygiene, not a pilot gate. — evidence: state.md §Priority project lanes → STT bullet ("superseded 2026-11-02: user answered directly"); decision-112 'STT research complete: Parakeet-ONNX #1, vibed X11 command daemon'. The four one-line host VERIFY checks now ride HS-76 (Voice B2 prerequisites).
<!-- SECTION:FINAL_SUMMARY:END -->
