# VS-30 media routing — measured on the VM bench, 2026-12-08

Question: why does voice "play"/"pause" reach the last mouse-clicked player
instead of the focused one? Answered on the test bench (Fedora 43 KDE guest,
kwin_wayland primary run, kdotool focus moves — no mouse anywhere).

Fixtures: `mpv` 0.40 + `mpv-mpris` (mpv 0.40 core ships no MPRIS) playing a
generated tone; `clementine` 1.4.1 with the same file opened over MPRIS
`OpenUri`. Both registered as `org.mpris.MediaPlayer2.mpv` and
`org.mpris.MediaPlayer2.clementine`. `PlaybackStatus` read by
`qdbus-qt6 Properties.Get` before and after every press. Key sent through the
production path: `linux_voice_access.uinput.VirtualKeyboard` (`KEY_PLAYPAUSE`, code 164,
writable `/dev/uinput` via the uaccess ACL).

## Mechanism

The map entry (`grammar/commands.toml`, `say = "play"`, `also = ["pause"]`,
`target = "XF86AudioPlay"`) sends only the keysym. KWin's in-process
kglobalacceld registry consumes the press because a bound, active global
shortcut swallows the key (`input.cpp GlobalShortcutFilter::keyboardKey` →
`GlobalShortcutsRegistry::processKey`) — the focused window never sees it,
whichever keyboard sent it. The handler is kded's `MprisService`
(plasma-workspace `libkmpris/kded/mprisservice.cpp`): `onPlayPause` toggles
`Multiplexer::activePlayer()`, a sticky last-played-wins state machine
(`libkmpris/multiplexer.cpp`: keep the current player while it is Playing; a
player that starts Playing takes over; else the first Playing player; if none
plays, keep the previous selection). The focused window, app identity and
window focus have no role in that selection — in Plasma 6 the shortcut ships
as bare `Qt::Key_MediaPlay` under component `mediacontrol` (the guest's
Fedora 43 config names the same action `media_keys`). linux-voice-access names no
player.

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

## Mechanism established (same day): attribution probes + source research

Question raised by the owner: the physical keyboard never misrouted in the
field, so is the injected key somehow different hardware-wise? Answered with
dbus-monitor attribution (sender PID) on raw `linux_voice_access.uinput` injections
(media lane bypassed; `vs30-raw-keysym-probe.sh`, `vs30-caseE-flatpak.sh`,
`vs30-replay-morning.sh` in the VM `scripts/`), plus upstream source
research (KWin, kglobalacceld, libinput, systemd udev, plasma-workspace).

Source verdicts (KWin/kwin `input.cpp` L1058–1090, `keyboard_input.cpp`;
kglobalacceld `globalshortcutsregistry.cpp`; libinput `evdev.c` ~L2059,
`udev-seat.c`; systemd `udev-builtin-input_id.c`; plasma-workspace
`libkmpris`):

- A uinput keyboard with KEY_PLAYPAUSE registered gets `ID_INPUT_KEY=1`,
  which alone makes libinput treat it as a keyboard; KWin's key path has no
  device-identity branch (seat-wide xkb keymap, device-agnostic filters).
  **Physical and uinput KEY_PLAYPAUSE are indistinguishable to KWin.**
- A bound, active global shortcut consumes the key in-process; it is never
  delivered to the focused surface — for any device.
- The selection is `Multiplexer::activePlayer()`: sticky last-played-wins,
  focus-blind, by design.

Attribution table (every toggle was a single `Pause`/`Play` method call with
sender resolved to `pid 1210 = /usr/bin/kded6`; the daemon named nothing):

| # | Fixture state (both Playing unless noted) | Focused | kded6 acted on |
|---|---|---|---|
| A | mpv + clementine | mpv | mpv (sticky agreed) |
| B | mpv + clementine | clementine | clementine (sticky agreed) |
| C | mpv only | mpv | mpv |
| D | clementine only | clementine | clementine |
| E | flatpak mpv (`mpv.instance-pRAMkWoO`, empty WM_CLASS) + clementine | flatpak mpv | flatpak mpv (sticky agreed) |
| R1 | morning replay: X11-mpv (`--vo=x11`) + clementine | clementine | **mpv** — original crosstalk reproduced with raw injection |
| R2 | mpv Paused, clementine Playing | clementine | clementine |
| R3 | both Paused | konsole | clementine (`Play`) — "keep the previous selection" branch |

Reading: the pre-fix crosstalk above reproduces with raw injection (R1) and
every case matches the sticky algorithm — the "clean" A/B/E results were the
sticky state happening to agree with focus, not focus-following. The
keyboard follows focus only insofar as mouse usage makes the last-played
player the intended one; voice media commands re-point the sticky player via
their MPRIS signals, so it diverges from focus. The lane therefore provides
something Plasma does not: routing by the focused window. Predicted physical
host check (falsifiable): pause all players; play then pause clementine from
its own window UI (sticky = clementine); mouse-click MPV's window; press the
physical key → clementine starts playing while MPV stays paused.

Scripts: probe tables preserve raw `dbus-monitor` lines; run outputs are in
this session's records. The earlier claim in this file that the first fix's
measurement implied any device difference is withdrawn — there is none.

## Outcome (owner ruling, same day)

The keyboard reproduces the same routing (owner re-test on the host;
R1 here), so VS-30 closed not-a-bug: `play`/`pause` stays the plain keysym
for keyboard parity (decision-20). The lane code was reverted the same day.
The focused-window toggle stays open as a usability ask; a space-bar command
was piloted here (focus-bound: Space at mpv paused only mpv, Space at
clementine paused only clementine, both players playing).
