# Getting Started: Your First Spoken Command

This page takes you from an installed repo to a spoken command, following the
[README install section](../../README.md#install-from-source). Commands
run from the repo root.

## 1. Finish the one-time setup

If you have not run these yet, run them once (the README explains each):

```bash
./scripts/setup_env.sh              # venv + pinned requirements
./scripts/fetch_models.sh           # model weights into models/
sudo ./scripts/install-uinput-rule.sh   # key delivery, once
```

## 2. Start the daemon

```bash
./run
```

The daemon loads the engine, starts the tray icon, and stays running. Watch
stderr (or the terminal you started it in) for the proof lines:

- `interpreter ...` and one `engine ...: ready` line per recognizer.
- `engine parakeet warm, rss=... MiB, 4 threads`.
- `confirm: on — a destructive action arms on screen for 10s and fires only
  on "yes" or the shown phrase`.

If a lane is missing, a startup line names the script or package that is
missing. If the engine line says `model dir missing`, run
`./scripts/fetch_models.sh`. On the screen, a card named
`linux-voice-access ready` appears for two seconds when the overlay is
available.

## 3. Bind the trigger key

```bash
./scripts/install-toggle-shortcut.sh
```

This registers `Pause` as a KDE global shortcut that toggles listening. The
key binds live — no logout. The script prints `press Pause to toggle.` and
the line to rebind later (`System Settings -> Shortcuts -> search
'linux-voice-access'`). Pass any key as an argument to bind a different one:
`./scripts/install-toggle-shortcut.sh ctrl+alt+v`.

The shipped config already sets `[ptt] source = "shortcut"`, so the desktop
owns the key and the daemon needs no extra listener. See [voice detection and
the tray](voice-detection-and-tray.md) for the other source.

## 4. Press the key — arm the mic

Press `Pause`. Three things happen:

- The tray icon switches to the recording icon (tooltip `linux-voice-access:
  RECORDING — mic live`).
- An on-screen card says `Listening` with the line `Press again to stop`.
- The session-bus door answers the same toggle to any caller:

```bash
qdbus-qt6 org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle
```

The CLI twin prints `toggle: armed` for the same round trip:
`PYTHONPATH=src .venv/bin/python -m linux_voice_access.daemon toggle`.
If nothing answers, no daemon is running; start `./run` first
([troubleshooting](troubleshooting.md)).

## 5. Say your first command

With the mic armed, say:

> page down

The page scrolls. The daemon matched your words to the command map and
pressed Page Down. The [command reference](commands.md) lists all 114
phrases.

## 6. Dictate your first sentence

Click into any text field (a terminal, a message box), keep the mic armed,
and say a normal sentence that is not a command, for example:

> the meeting moved to Thursday

Nothing in that sentence matches the command map, so the daemon types it
where your cursor sits. A fired command never dictates and a dictated
sentence never fires: the whole utterance must equal a mapped phrase to
count as a command.

## 7. Stop listening

Press `Pause` again. The card shows `Microphone off` and the tray returns to
the idle icon (`linux-voice-access: idle — not recording`). The mic is closed
again.

## 8. Optional: the panel widget

```bash
./scripts/install-plasmoid.sh
```

Right-click the desktop or panel → Add Widgets → search "Linux Voice
Access". The widget repeats the tray: capture state, router mode, and the
last segment the daemon ran.

## What success looks like

- Tray icon: idle → recording (`RECORDING — mic live`) on the first press,
  briefly `thinking — transcribing` while a finished segment runs, back to
  idle on the second press. Details in [voice detection and the
  tray](voice-detection-and-tray.md).
- On-screen notices: `Listening`, `Microphone off`, and the mode cards;
  fired commands stay silent until you turn on `[overlay].command_toasts`.
- Dictated text appears in the focused app; a failed command reports itself
  in the log — nothing fires or fails silently.

When a step fails, find the exact line in [troubleshooting.md](troubleshooting.md).
