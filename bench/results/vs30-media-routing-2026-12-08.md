# VS-30 media routing — measured on the VM bench, 2026-12-08

Question: why does voice "play"/"pause" reach the last mouse-clicked player
instead of the focused one? Answered on the test bench (Fedora 43 KDE guest,
kwin_wayland primary run, kdotool focus moves — no mouse anywhere).

Fixtures: `mpv` 0.40 + `mpv-mpris` (mpv 0.40 core ships no MPRIS) playing a
generated tone; `clementine` 1.4.1 with the same file opened over MPRIS
`OpenUri`. Both registered as `org.mpris.MediaPlayer2.mpv` and
`org.mpris.MediaPlayer2.clementine`. `PlaybackStatus` read by
`qdbus-qt6 Properties.Get` before and after every press. Key sent through the
production path: `voicectl.uinput.VirtualKeyboard` (`KEY_PLAYPAUSE`, code 164,
writable `/dev/uinput` via the uaccess ACL).

## Mechanism

The map entry (`grammar/commands.toml`, `say = "play"`, `also = ["pause"]`,
`target = "XF86AudioPlay"`) sends only the keysym. The guest's
`~/.config/kglobalshortcutsrc` holds `[media_keys] playpausemedia=Media
Play,...`: Plasma consumes the key as a global shortcut and calls its own
"active player" heuristic to pick an MPRIS player. voicectl names no player.

## Pre-fix measurement (wayland guest, 2026-12-08)

| Press | Focused window (kdotool) | Both players before | Player toggled |
|---|---|---|---|
| 1 | clementine (Playing) | clem Playing, mpv Playing | **mpv** |
| 2 | mpv (Playing) | clem Playing, mpv Playing | **clementine** |
| 3 | konsole | clem Playing, mpv Playing | clementine |

The heuristic followed neither KWin's active window nor the last-focused
player. Press 2 is the owner's field bug (focused MPV ignored); press 1 shows
the heuristic is not even "last-clicked" under kdotool focus.

## Post-fix (same bench, `executors._route_media_to_focused`)

Focused app identity → `org.mpris.MediaPlayer2.<exact id | short name>` on the
session bus → `PlayPause` on that service; keysym only when no player matches.

- mpv focused, press → routed `.mpv`: mpv Paused, clementine unmoved.
- clementine focused, press → routed `.clementine` (identity
  `org.kde.clementine` resolves to the short service name): clementine
  Paused, mpv unmoved.
- konsole focused, press → no lane line, keysym fires, the playing player
  answers — the kept fallback.

Scripted: `tests/e2e/scenarios/b12_media.py` asserts all three legs, PASS on
both stacks (`b12_media-20261208T131224` wayland, `b12_media-20261208T131408`
x11). Unit proof: `tests/test_executors.py` `t_media_lane` (12 checks).

## Same-day correction: flatpak MPV (owner host report)

The owner's host MPV is the flatpak (`io.mpv.Mpv` 0.42) and the first
matcher declined it. Measured in the wayland guest (flatpak installed from
flathub): the service registers as `org.mpris.MediaPlayer2.mpv.instance-
wubzCWdq` — base plus random instance suffix, per the manifest's bus
ownership `org.mpris.MediaPlayer2.mpv.*` — while the identity push the
daemon sees is `io.mpv.mpv` (lower-cased app id). With Clementine also
Playing and the flatpak window focused, the unfixed matcher sent the keysym
(Plasma answered — one-player luck), exactly the host symptom. After the
`_pick_service` fix (exact case / case-insensitive / `.instance-` base):
same fixture, press routed `media: play/pause -> focused player
org.mpris.MediaPlayer2.mpv.instance-wubzCWdq`, flatpak Paused, Clementine
stayed Playing. Unit: `t_media_lane` flatpak legs (9 of 21 checks).
Regressions after the change: `b12_media` PASS wayland
`b12_media-20261208T133810` + x11 `b12_media-20261208T133939`, full pytest
12 passed.
