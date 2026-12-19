---
id: VS-28
title: 'voicectl: publish on GitHub once v0 works'
status: To Do
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-19T02:25:00Z'
labels:
  - blocked-on-github-account
  - showcase
  - from-HS-144
milestone: m-11
dependencies: []
priority: high
ordinal: 178000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want a working voicectl published on GitHub, so the voice-stack work is visible to employers.

Scope (owner ruling 2026-11-18): publication and showcase only - implementation lives on the voice-lane cards (HS-76 family). This card starts when v0 works.

---
Migrated from probe HS-144 2026-11-25 (plan HS-176). Original created 2026-11-17T06:01:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 #1 v0 milestone on HS-76 reached (gate)
- [ ] #2 #2 Public repo: no secrets or machine paths, license, README that explains the PTT->VAD->ASR loop in under 90 seconds
- [ ] #3 #3 Demo capture (gif/video) of the working loop in the README
- [ ] #4 README carries copy-paste install steps: distro dependency packages, the install command, and autostart setup, ending in a running daemon on a fresh Fedora user session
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
Publish blocker closed 2026-12-19: the tracked linux-voice-access.toml is now a machine-free default config; per-host settings (owner's offload models_dir) live in the gitignored linux-voice-access.local.toml overlay (decision-39, commit b0e50d6). Nothing personal remains in the tree to scrub.
<!-- SECTION:NOTES:END -->
