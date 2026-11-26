---
id: VS-4.6
title: 'Media playback command reaches no player: XF86AudioPlay is a no-op here'
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:52:00Z'
labels:
  - stt
  - from-HS-77.6
milestone: m-0
dependencies:
  - VS-3.7
parent_task_id: VS-4
priority: medium
ordinal: 200000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want one spoken word to start/pause my music, so the media lane is real. Evidence 2026-11-23: 'play' matched once and the daemon logged command 'play' -> keys XF86AudioPlay, yet nothing happened - Clementine did not start playing and MPV did not toggle even while focused. Two independent problems to split once diagnosed: (a) inconsistent matching - 'play' is one word, so the VAD truncation of HS-76.7 eats it (this is why the card is gated on HS-76.7: validate match frequency only after the capture fix); (b) delivery - the synthesized XF86AudioPlay keysym is not reaching players on this PipeWire desktop (XF86 consumer keys need the desktop media-keys daemon / global focus, not just any focused window). Likely fix: an MPRIS lane - playerctl play-pause is deterministic for Clementine/MPV (MPV exposes MPRIS via --mpris) - either a new action type 'mpris' in the map or replacing the keys target for the media rows.

---
Migrated from probe HS-77.6 2026-11-25 (plan HS-176). Original created 2026-11-23T22:24:00Z, last updated 2026-11-25T04:22:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Host diagnosis recorded: does the daemon-synthesized XF86 keysym reach Clementine/mpv when xdotool is run manually from a terminal? (owner one-liner, isolates daemon vs desktop)
- [ ] #2 Delivery mechanism chosen and implemented (playerctl/MPRIS action vs keys) with tests updated
- [ ] #3 Owner host test AFTER HS-76.7 is Done: say 'play' ten times, music toggles every time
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
CLOSED by owner field verification 2026-11-25: the 'play' command (XF86AudioPlay) now reaches the player and works as play/pause toggle. Mechanism of the fix not attributed [INFERENCE: the 2026-11-23/24 media-keysym or session changes resolved the routing] - owner tested and confirmed working. Follow-up folded into HS-76.21: 'pause' becomes an alias of 'play' (single consumer Play/Pause toggle key), standalone XF86AudioPause entry removed.
<!-- SECTION:FINAL_SUMMARY:END -->
