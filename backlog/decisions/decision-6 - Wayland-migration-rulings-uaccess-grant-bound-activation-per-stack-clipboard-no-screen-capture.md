---
id: decision-6
title: >-
  Wayland migration rulings: uaccess grant, bound activation, per-stack
  clipboard, no screen capture
date: '2026-11-26T18:52:00Z'
status: accepted
---
## Context

Plasma 6.8 removes the X11 session and Fedora 44 already obsoleted the X11
session packages, so voicectl must run on Plasma Wayland (research:
docs/research/wayland-voice-control-feasibility-2026-11-25.md). Four open
questions came up in the owner conversation 2026-11-26: what permission may
key injection use, how the PTT / voice-detection key survives Wayland, how
dictation reaches the clipboard there, and whether the screen-capture tier
stays in the plan.

## Decision

1. **Injection permission: uinput with the uaccess tag, nothing else.**
   One rule file `/etc/udev/rules.d/99-voicectl-uinput.rules`
   (`KERNEL=="uinput", TAG+="uaccess"`) plus
   `/etc/modules-load.d/voicectl-uinput.conf`; installer
   `scripts/install-uinput-rule.sh`. The grant follows the active console
   seat and opens only the write door. Rejected: `input`-group membership
   (machine-wide keylog + inject grant for every process of the user) and
   private-group pinning (needs a usermod for no real gain on this box).
   `/dev/input/event*` stays closed: no evdev keyboard read.
2. **Activation: the Pause key becomes a KDE global shortcut** (System
   Settings custom shortcut / kglobalaccel) invoking a voicectl toggle entry
   point. No device permission. Press-only is accepted for the default
   voice-detection (toggle) mode. Hold-style push-to-talk is NOT offered by
   any shortcut mechanism on Plasma 6: kglobalaccel/custom shortcuts fire on
   activation only; KWin filters auto-repeat out of shortcut processing; the
   KWin 6 scripting API exposes no key-press/release signals (checked
   against the official KWin 6.0 scripting reference). Hold semantics move to
   the B5 HID pedal (joystick-class nodes already carry uaccess upstream —
   no new rule), decision deferred at VS-4.2. The InputCapture portal is the
   only sanctioned event-tap future; watch, do not build.
3. **Clipboard: runtime per-stack backend.** Daemon startup picks the
   clipboard tool from `XDG_SESSION_TYPE` — `xclip` on X11, `wl-copy`
   (>= 2.3.0, ext-data-control) on Wayland — behind one seam in the text
   executor. No neutral library exists or is adopted.
4. **Screen capture: out of the plan, no date.** The "numbered targets by
   looking at pixels" tier (org.kde.KWin.ScreenShot2 + OCR) is dropped:
   apps without usable AT-SPI data are explicitly unsupported, so all
   targeting stays AT-SPI-rects/actions (VS-8/8.2/24) and KWin-native
   surfaces (VS-26).

## Consequences

- VS-14 builds `delivery.backend = xdotool|uinput` with the rule installable
  today on X11 (no exposure delta under X11, where XTEST is already open to
  every client); this decision satisfies its DoD3.
- Two new cards: clipboard backend switch (m-0) and bound-activation entry
  point (m-0). Activation setup moves into install docs (per-user step).
- Wayland loses nothing for the default toggle mode; hold-mode push-to-talk
  is the one regression, closed by the pedal lane.
- Clipboard versions and seat-ACL behavior are `[HOST VERIFY]` items before
  any Wayland switch is declared working.

