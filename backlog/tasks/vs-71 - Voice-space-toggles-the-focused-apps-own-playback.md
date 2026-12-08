---
id: VS-71
title: Voice 'space' toggles the focused app's own playback
status: Done
assignee: []
created_date: '2026-12-08T16:13:00Z'
updated_date: '2026-12-08T16:24:00Z'
labels:
  - from-HS-media
dependencies: []
type: enhancement
ordinal: 295000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a voice operator, I want a 'space' command that sends the space bar to the focused window, so that play/pause hits the player I am looking at even when KDE's sticky last-played player is elsewhere.

The media key (XF86AudioPlay) is consumed by KWin's shortcut registry and toggles Plasma's sticky last-played player, focus-blind by design (decision-20; bench/results/vs30-media-routing-2026-12-08.md). A plain Space key is not bound to any global shortcut: KWin delivers it to the focused window, where the app's own play/pause binding runs. Guest pilot 2026-12-08 (both players playing): Space at focused mpv paused only mpv; Space at focused clementine paused only clementine.

Plan: one grammar/commands.toml entry (say 'space'; aliases 'space bar', 'pause this', 'play this'; action keys, target Space). No executor code — uinput KEYCODES already carries Space=57 and xdotool knows the Space keysym. Update test_grammar t_shipped_map counts + a new entry check, regenerate grammar/SHA256SUMS, add scenario b14_space_toggle asserted on both stacks.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 mpv and clementine both playing, mpv window focused: 'space' pauses mpv and clementine stays Playing
- [ ] #2 clementine focused: 'pause this' pauses clementine and mpv's PlaybackStatus is unchanged
- [ ] #3 'play'/'pause' still deliver the plain XF86AudioPlay keysym; executors.py gains no media-specific code
- [ ] #4 pytest tests/ green: t_shipped_map counts the new command, fires each alias to the same entry, and SHA256SUMS holds the live map hash
- [ ] #5 b14_space_toggle PASS on kwin_wayland and kwin_x11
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
Implemented 2026-12-08. One map entry (say 'space'; also 'space bar','pause this','play this'; action keys; target Space) + grammar/SHA256SUMS regenerated; zero executor code (uinput KEYCODES Space=57 existed; xdotool knows Space). Strictness: commandgate derives single-word strictness from the map itself (no hardcoded list) — 'space' is strict like 'enter', the 3-word aliases ride the fuzzy lane. ACs: (1)(2) scenario legs mpv-focused 'space' pauses only mpv; clementine-focused 'pause this' pauses only clementine (4 s constancy asserts on the unfocused player); (3) executors.py untouched by this card — play/pause keysym unchanged (t_shipped_map check pins it); (4) pytest tests/ 12 passed + module runners green (t_shipped_map 54/70 + 3 new checks; t_uinput 26 keys targets; SHA256SUMS live); (5) b14_space_toggle PASS wayland b14_space_toggle-20261208T162152 + x11 b14_space_toggle-20261208T162230. Real-daemon STT pilot preceded the scenario (guest, both players playing): 'space' at mpv -> mpv-only Paused; 'pause this' at clementine -> clementine-only Paused. Docs: README command list + DESIGN changelog entry.
<!-- SECTION:NOTES:END -->
