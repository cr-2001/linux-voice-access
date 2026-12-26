---
id: decision-49
title: 'Voice-mouse grid: closed-loop relative warp on the shared uinput device'
date: '2026-12-26T06:57:00Z'
status: accepted
---
## Context

The voice-mouse grid (VS-131) must click arbitrary screen points on both
compositor stacks. evdev button events are routed by the core pointer position,
and evdev offers no absolute-warp API: motion must be either relative deltas
(EV_REL) on a virtual device or X11's xdotool. Pointer acceleration made
open-loop relative moves unreliable - measured in the kwin_wayland guest, a
single large batch landed at about double its requested distance, and
send-the-full-delta oscillated instead of converging. Rejected alternatives:
a second EV_ABS virtual touchscreen device (guest_mouse.py proves ABS works,
but it adds a device and compositor mapping the app behavior of is untested),
X11 floating-slave pointers and a virtual pen tool (toolkit click routing
unreliable exactly on Electron and Qt surfaces the grid exists for).

## Decision

Extend the existing single uinput virtual keyboard, at its one UI_DEVCREATE,
with EV_REL motion and BTN_LEFT; no second device. Wayland motion is a
closed loop: read the live position over a one-shot SetCursor push on the
existing KWin-script identity channel (workspace.cursorPos plus
workspace.screenAt for the output rect), send bounded relative batches,
measure the landed/sent gain per iteration, and divide the remaining delta
by the measured gain, starting at gain 2.0. X11 uses xdotool
getmouselocation, mousemove and click 1, with the KWin push only for the
output rect. The pointer moves to the target and warps back to the session
start after the click.

## Consequences

Warp converges in 3-6 reads in the guest with the accelerated seat;
non-convergence refuses by name and fires no button event, pinned by the
unit test that doubles every batch. The visible cursor excursion is the
vendor-standard UX (Windows Voice Access and macOS Voice Control move the
real pointer) and the restore requirement makes it reversible. VS-127
reuses the device and the cursor channel unchanged, adding only
BTN_RIGHT/BTN_MIDDLE. Wayland position reads depend on the daemon-loaded
KWin script, which is already mandatory for window identity; no new
privilege beyond the existing uaccess rule.

