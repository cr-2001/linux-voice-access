---
id: VS-30
title: >-
  Media play/pause reaches the last-clicked player, not the focused window
  (voice-focused MPV ignored)
status: To Do
assignee: []
created_date: '2026-11-26T00:36:00Z'
updated_date: '2026-11-26T16:25:00Z'
labels:
  - bug
milestone: m-2
dependencies: []
priority: low
ordinal: 239000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want voice play/pause to reach the media app I am actually focused on, so I never need a mouse click before controlling the player in front of me.

Field report 2026-11-26. Play/pause commands work, but they always reach the app that last had MOUSE focus:
- Works as desired: Clementine playing; I work in Firefox (no player focused); "pause" pauses Clementine. Keep this.
- The bug: Clementine was the last app I clicked; I move focus to MPV by voice (e.g. "cycle tab") without clicking; while MPV is focused, "play"/"pause" still hits Clementine, not MPV.

Expected: if the focused window is a media app the command goes to it; when no player is focused, today's fallback behavior stays.

Investigation entry points (not yet verified): how the play/pause commands execute in voicectl — if they send an XF86Audio* keysym, the routing is KDE's global-shortcut/playerctk "active player" tracking, which a voice-cycled focus change may not register (then the question is whether voicectl can route per focused app instead, e.g. playerctl -p or per-class targets); if voicectl already routes per app, the stale-focus logic is ours to fix. Fixability unknown — may be upstream behavior; owner ruled low priority, deal with it later.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Repro recorded on the host, both cases, plus the mechanism the play/pause commands actually use (keysym vs per-app routing) with the code path named
- [ ] #2 Decision recorded (backlog decision): fixable in voicectl or upstream-blocked; if fixed, focused-player control works AND the Firefox/Clementine fallback case is unchanged; if not, wontfix with evidence
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
