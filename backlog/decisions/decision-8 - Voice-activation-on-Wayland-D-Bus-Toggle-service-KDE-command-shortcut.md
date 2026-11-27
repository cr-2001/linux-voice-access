---
id: decision-8
title: 'Voice activation on Wayland: D-Bus Toggle service + KDE command shortcut'
date: '2026-11-27T01:25:00Z'
status: accepted
---
## Context

The shipped activation listener (ptt.py) is a passive pynput/X11 read of the
Pause key. It is blind to native Wayland input, so voice detection dies on
Wayland unless activation is re-expressed (decision-6 item 2). The evdev-read
alternative was rejected: a machine-wide keylog door. Hold-style push-to-talk
is out of scope (no Plasma 6 shortcut API reports key release; VS-34 retired
hold; the pedal lane is B5). VS-33 asked for the sanctioned Wayland pattern:
the desktop binds the key and invokes a voicectl entry point.

## Decision

Activation becomes a source switch (`[ptt].source = listener | shortcut`,
default listener) over ONE toggle path. The daemon always serves
`org.voicectl.Activation` (`/Activation`, `Toggle() -> s`, dbus-fast, same
pattern as the identity receiver) on the session bus; the handler is an
adapter (`activation.make_toggle`) over the daemon's own press/release
closures, so lockgate refusal fail-closed, tray state and press/locked debug
events apply by construction — there is no second implementation to drift.
A KDE global shortcut (kglobalacceld command `.desktop` under
`~/.local/share/kglobalaccel/`, bound via the Shortcuts KCM) runs
`qdbus-qt6 org.voicectl.Activation /Activation org.voicectl.Activation.Toggle`
— plain argv, no shell, no venv, no device permissions. In `shortcut` mode
the pynput listener is never constructed (build_trigger returns None), which
is what guarantees one press, exactly one toggle. A `toggle` CLI subcommand
is the visible-error client (exit 0/2).

## Consequences

+ One trigger path serves X11 and Wayland unchanged; the Pause key stays the
  owner's key, now bound by Plasma instead of read by pynput.
+ Zero new privileges: session-bus calls only; nothing setuid, no uinput, no
  evdev.
+ `shortcut` mode loses the key if the desktop binding dies (no fallback
  listener by design — double-toggle hazard); the `toggle` CLI and any other
  D-Bus client remain.
+ press() returning False is reported as `refused: screen locked` even for
  the two rarer refusals (kill switch, recorder failure); those cases log
  their true reason on stderr, and the reply stays fail-closed.
+ The card's "kshortcutsrc" snippet is really `kglobalshortcutsrc` +
  `.desktop` (kglobalacceld registry); the importable file ships marked
  best-effort, the GUI binding path is the documented default.

