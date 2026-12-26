# Getting Started: Your First Spoken Command

This page takes you from an installed repo to a spoken command, following the
[README install section](../../README.md#install). Commands
run from the repo root.

## 1. Finish the one-time setup

Whether you unpacked a release archive or cloned the repo, run these two
once (the README explains what each does):

```bash
sudo ./install-deps.sh   # distro packages + the uinput key-delivery rule
./setup.sh             # venv, model weights (~700 MB), kdotool where
                       # needed, panel widget, trigger key
```

`setup.sh` checks every requirement before changing anything. On a miss
it exits without touching anything and prints the exact fixing command.
Rerunning either script is safe: each step reports what is already
satisfied.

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

`./setup.sh` from step 1 already registered `Pause` as the KDE global
shortcut that toggles listening. To rebind the key or redo the
registration, run the installer script with the key as argument:

```bash
./scripts/install-toggle-shortcut.sh              # binds Pause
./scripts/install-toggle-shortcut.sh ctrl+alt+v   # any key
```

The key binds live — no logout. The script prints `press Pause to toggle.` and
the line to rebind later (`System Settings -> Shortcuts -> search
'linux-voice-access'`). Pass any key as an argument to bind a different one:
`./scripts/install-toggle-shortcut.sh ctrl+alt+v`.

The daemon runs no key listener of its own: the desktop owns the key. See
[voice detection and the tray](voice-detection-and-tray.md) for the tray menu
and the D-Bus toggle.

## 4. Press the key — arm the mic

A fresh daemon starts **asleep**: the mic and voice detection run, but the
daemon answers only its wake phrases and the key, and the tray icon is amber.
You can wake it by voice — `voice access activate`, `activate voice access`,
`turn on voice access`, or `voice access turn on` — or skip the phrases and
just press the key.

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
pressed Page Down. To start a program that is installed on the computer,
say `open` followed by its name — `open firefox` starts Firefox. To move
an already-open window to the front of where you are looking, say
`switch to` followed by its title — `switch to konsole` raises the
Konsole window. If several open windows could answer the name, a numbered
card appears and asks which one: say the number, or say `cancel` to back
out. While that card waits, other words are ignored — nothing else fires
or types until you answer it — and an unanswered card goes away by itself
after about fifteen seconds. If your own name for a program is not the
name the desktop uses, list it in the config under `[apps].aliases`
(`aliases = { console = "konsole" }`) and both `open` and `switch to`
will understand it. The
[command reference](commands.md) lists all 174 phrases.

## 6. Dictate your first sentence

Click into any text field (a terminal, a message box), keep the mic armed,
and say a normal sentence that is not a command, for example:

> the meeting moved to Thursday

Nothing in that sentence matches the command map, so the daemon types it
where your cursor sits. A fired command never dictates and a dictated
sentence never fires: the whole utterance must equal a mapped phrase to
count as a command. Punctuation works the same way — say `period`,
`comma` or `new line` on its own and the mark is typed at the cursor.

## 7. Stop listening

Press `Pause` again. The card shows `Asleep — Say "voice access activate"
or press the key` and the tray returns to the amber asleep icon: the daemon
heard you stop, but the mic stays open for the next wake phrase, so you
never need the key again. Saying
`voice access deactivate` (or `deactivate voice access`,
`turn off voice access`, `voice access turn off`) does the same. If you want
the old behavior — press to open the mic, press to close it, nothing
listening in between — set `hotword_enabled = false` under `[activation]` in
`linux-voice-access.toml`: the tray then returns to the idle icon
(`linux-voice-access: idle — not recording`) and the mic is closed.

## 8. Optional: the panel widget

`./setup.sh` from step 1 installed the widget files. Add the widget to
the panel once: right-click the desktop or panel → Add Widgets → search
"Linux Voice Access". The widget repeats the tray: capture state, router
mode, and the last segment the daemon ran. To (re)install the files, run
`./scripts/install-plasmoid.sh`.

## What success looks like

- Tray icon: asleep (amber) → recording (`RECORDING — mic live`) on the
  first press, briefly `thinking — transcribing` while a finished segment
  runs, back to asleep on the second press. With `[activation].hotword_enabled
  = false` the two ends are the gray idle icon instead. Details in [voice
  detection and the tray](voice-detection-and-tray.md).
- On-screen notices: `Listening`, `Asleep`, `Microphone off`, and the mode
  cards; fired commands stay silent until you turn on
  `[overlay].command_toasts`.
- Dictated text appears in the focused app; a failed command reports itself
  in the log — nothing fires or fails silently.

When a step fails, find the exact line in [troubleshooting.md](troubleshooting.md).
