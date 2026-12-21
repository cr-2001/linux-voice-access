# Linux Voice Access — User Manual

This manual explains how to use Linux Voice Access: how to start it, what to
say, what the screen and the tray show back, and what to do when something
refuses. The product overview and the installation commands live in
[the README](../../README.md).

## Pages

- [Getting started](getting-started.md) — from an installed repo to your
  first spoken command: start the daemon, bind the trigger key, arm the mic,
  say a command, dictate a sentence.
- [Voice detection and the tray](voice-detection-and-tray.md) — how a press
  starts and stops listening, how the daemon splits your speech into
  segments, the trigger key and where it comes from, lock-screen behavior,
  and what the tray icon and panel widget show in each state.
- [Confirmation panel](confirmation-panel.md) — which phrases ask first, what
  the on-screen panel shows, answering `yes` or `no`, and turning the panel
  off.
- [Window commands](window-commands.md) — switching, snapping, maximizing,
  and moving windows and desktops.
- [Media and volume](media.md) — play, mute, and volume phrases.
- [Dictation](dictation.md) — typed text everywhere your cursor sits, and
  the dictation focus gate.
- [Hints and click-by-name](hints-and-click-by-name.md) — `show numbers`,
  `show names`, and clicking named elements.
- [Editing the command map](command-map-editing.md) — adding, renaming, and
  removing phrases in `grammar/commands.toml`.
- [Configuration](configuration.md) — every table and key in
  `linux-voice-access.toml` and the machine-local overlay.
- [Troubleshooting](troubleshooting.md) — symptom → cause → fix, using the
  exact daemon log lines and tray states.
- [Command reference](commands.md) — every phrase the shipped command map
  listens for, generated from `grammar/commands.toml`.

Start with [getting-started.md](getting-started.md) if nothing works yet;
jump to [troubleshooting.md](troubleshooting.md) if the daemon or a key
press names a problem in the log.
