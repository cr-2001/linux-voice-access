---
id: decision-20
title: Media keys keep keyboard parity; VS-30 closed not-a-bug
date: '2026-12-08T15:53:00Z'
status: accepted
---
## Context

VS-30 reported voice "play"/"pause" reaching the wrong player (focused MPV
ignored, clementine answering). A focused-app MPRIS routing lane shipped the
same day (decision-19), then collapsed under its own premise. dbus-monitor
attribution of raw injected presses (sender PID on every MPRIS call) plus
upstream source review showed: KWin's shortcut registry consumes the bound
`XF86AudioPlay` — the focused window never receives it, for any keyboard —
and kded's `MprisService` toggles `Multiplexer::activePlayer()`
(plasma-workspace `libkmpris`), a sticky last-played-wins state machine with
no notion of window focus. Physical and uinput presses are indistinguishable
to KWin (no device branch in the key path); the original misroute reproduced
with a raw injected press, and the owner reproduced it with the physical
keyboard. Voice media commands are MPRIS calls, so each voice press
re-points the sticky player — the state in which the field reports appeared.

## Decision

Not a bug: KDE's behavior is its design, and the daemon already delivers
exactly what hardware delivers. `play`/`pause` stays the plain keysym
(`XF86AudioPlay`) with zero routing code — keyboard parity (owner ruling
2026-12-08). The routing lane (`_route_media_to_focused` and helpers,
`t_media_lane`, the focused legs of `b12_media`) is reverted the same day;
`b12_media` returns to its inventory-only role. decision-19 is superseded.

## Consequences

- Voice and keyboard media behavior cannot diverge, and KDE heuristic changes
  need no daemon response.
- The measured gap stays open as a usability ask, not a bug: toggling the
  FOCUSED player when it is not the sticky one. Space-bar injection is
  piloted as the candidate (mpv/clementine both toggle on window-level
  Space, focus-bound, still zero routing code); see the bench record.
- All measurements, the attribution table, and the flatpak service-name
  finding (`org.mpris.MediaPlayer2.mpv.instance-<rand>`) remain in
  `bench/results/vs30-media-routing-2026-12-08.md` as the reference for any
  future media feature.
