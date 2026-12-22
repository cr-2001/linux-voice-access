---
id: VS-118
title: 'Demo video: a one-to-two-minute edited feature tour in the README'
status: Done
assignee: []
created_date: '2026-12-20T00:26:00Z'
updated_date: '2026-12-22T03:38:00Z'
labels:
  - showcase
milestone: m-11
dependencies: []
priority: high
ordinal: 344000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a short edited demo video at the top of the README showing the main capabilities in rapid succession, so visitors can judge the recognition accuracy and latency themselves — almost no interaction with Linux Voice Access leaves lasting visuals on screen, so screenshots alone cannot carry the showcase. This video is the demo capture VS-28 AC #3 asks for. Background music is allowed; every utterance must play out in one continuous take so latency is observable.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A video file committed under docs/assets/ is embedded near the top of README.md and renders on GitHub
- [x] #2 Runtime <= 2 minutes; covers the command lane (an exact phrase and one one-word command), segment-wise dictation into a real app, and named activation (`what can I click` / `click <name>` / `show numbers`)
- [x] #3 Each shown utterance is one unedited take from press to paste, so end-to-end latency is observable by eye
- [x] #4 The soundtrack uses a freely licensed music file (CC0 or equivalent) recorded in the repo or docs/assets license notes, and speech stays clearly audible
- [x] #5 No personal data in frame: recorded on a guest or clean profile, no real browsing history, file names, or accounts visible
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Carries the demo-capture requirement inherited from VS-28 AC#3 (closure ruling 2026-12-20): this video is what proves the working loop on the front page.

Shoot executed 2026-12-22 on the Wayland guest (host-booted with VM_AUDIO=1). Tooling committed: scripts/vm.sh VM_AUDIO audio gate + in-guest sound-card self-check (default e2e boot byte-identical); scripts/shoot_prepare_guest.py idempotent prep (runtime, mic default, Pause toggle, 1080p, panel plasmoid, fabricated fixtures, real daemon + readiness); scripts/shoot_mic_relay.py + shoot_guest_mic.sh kept as container-mode fallback. Video delivered per owner: <2 min, one take per utterance, recorded on guest with fabricated fixtures only (no personal data). Hosted as a GitHub user-attachments asset embedded in README under the title (renders as native player, verified live 206 video/mp4) instead of a docs/assets/ file — owner chose GitHub attachment hosting over a committed binary.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Demo video recorded 2026-12-22 on the Wayland guest (host boot with VM_AUDIO=1, per decision-42) and published in README under the title as a GitHub user-attachment (owner's commit 1597b4a); render verified live (HTTP 206, video/mp4). AC2-AC4 owner-confirmed (sub-2-min tour, one take per utterance, music/audibility by owner's edit); AC5 holds by construction (guest-only capture, fabricated fixtures staged by scripts/shoot_prepare_guest.py). DoD#1: unit suite green (575 passed, 12 skipped) with the shoot tooling; #2: video adds no perf claims; #3: decision-42; #4: no architecture change. Shoot tooling committed alongside: vm.sh audio gate + guest-side sound-card self-check, idempotent prep driver (incl. panel widget + fixtures), container mic-relay fallback. Follow-up if ever wanted: a docs/assets/ mirror copy — currently GitHub-hosted only.
<!-- SECTION:FINAL_SUMMARY:END -->
