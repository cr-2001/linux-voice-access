---
id: VS-111
title: 'Publish beyond GitHub: pick a package channel and ship installable voicectl'
status: To Do
assignee:
  - '@owner'
created_date: '2026-12-17T10:28:00Z'
updated_date: '2026-12-26T10:44:00Z'
labels:
  - showcase
milestone: m-11
dependencies:
  - VS-28
priority: high
ordinal: 334000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a Fedora KDE adopter, I want to install voicectl from a standard package channel with copy-paste install steps, so that I can run voice control without cloning the repo or building a dev environment.

Technical context: voicectl is a session-integrated daemon (session D-Bus, the AT-SPI helper, kdotool/kglobalaccel, wpctl mute, tray, autostart). Flathub is GUI-app-centric and its sandbox withholds the cross-app input synthesis and AT-SPI bus access the daemon needs; a headless system daemon is a poor Flatpak fit. Candidates to compare: COPR (Fedora-native dnf), pipx console script, openSUSE OBS. The card opens with that channel decision, then implements the chosen channel. Note the FOSS constraint: model weights follow the existing first-run download flow, never bundled.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A backlog decision records the chosen channel and the reason Flathub is in or out (capability analysis, not preference)
- [ ] #2 On a fresh Fedora VM, without cloning the repo, the channel's standard commands (e.g. dnf copr enable + dnf install, or pipx install) install the daemon; it starts and the tray icon appears
- [ ] #3 The package carries the repo license, adds no proprietary/cloud STT dependency, and does not bundle model weights
- [ ] #4 The README links to the channel's install steps from the public repo
- [ ] #5 After any decision that changes DESIGN.md architecture sections, the doc is updated in the same wave
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
