---
id: decision-19
title: Media play/pause routes to the focused app's MPRIS player
date: '2026-12-08T13:16:00Z'
status: superseded
---
## Context

`play`/`pause` in the command map is one `keys` entry whose target is the
consumer keysym `XF86AudioPlay` (grammar/commands.toml:147-150). The daemon
delivers that keysym and nothing else, so the desktop decides which player
acts: Plasma consumes it as the `media_keys` global shortcut
(kglobalshortcutsrc `playpausemedia=Media Play`) and calls its own MPRIS
"active player" heuristic.

Measured on the wayland VM guest 2026-12-08 with mouse-free `kdotool` focus
moves, mpv and Clementine both registered and playing, the key sent through
the production uinput path (VirtualKeyboard, KEY_PLAYPAUSE 164): with
Clementine focused the press toggled mpv, and with mpv focused it toggled
Clementine. The heuristic followed neither KWin's active window nor the last
mouse focus, so no amount of focus tracking inside Plasma would have made the
voice path predictable. Numbers: `bench/results/vs30-media-routing-2026-12-08.md`.

## Decision

Route the media toggle in `executors.run` instead of delegating it. When a
`keys` entry's resolved target is `XF86AudioPlay`, look the focused identity
up on the session bus: if `org.mpris.MediaPlayer2.<exact id>` or
`org.mpris.MediaPlayer2.<reverse-DNS short name>` is registered, send
`PlayPause` to that service over qdbus argv, reusing the `kde` action's
`_KDE_TOOLS` chain, `runner` and `finder` seams (`_route_media_to_focused`).

The keysym path stays the fallback for every negative: no qdbus binary, the
focused app owns no player (the normal case — this is one bus lookup, not a
new lane), or a bus error, the last two naming themselves on stderr. That
keeps the owner's working behavior: with a browser focused, "pause" still
pauses whatever is playing in the background.

playerctl was rejected as the mechanism (decision-11 voxtype mining: direct
D-Bus, playerctl unreliable in both directions). No config keys were added
and the map is unchanged.

## Consequences

- "pause" acts on the player in front of the speaker, deterministically on
  both stacks; `tests/e2e/scenarios/b12_media.py` asserts mpv-focused,
  Clementine-focused and konsole-fallback, PASS wayland and x11.
- Two extra subprocesses (`ListNames` + the method call) per media command,
  only on that one target.
- The fallback is now a measured leg in the scenario suite instead of
  observed behavior only, so a Plasma heuristic change cannot silently move
  it.
- Apps whose window identity does not match their MPRIS service name are not
  reached by the lane; they keep today's keysym behavior rather than being
  silently dropped.

