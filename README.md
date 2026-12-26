<div align="center">

<img src="docs/assets/logo-hero.webp" alt="Linux Voice Access: a penguin with a megaphone directing a robot at a keyboard" width="640">

# Linux Voice Access

**Voice control and dictation for the Linux desktop**

![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)

</div>

Linux Voice Access is free, open-source, offline/local voice control for
the Linux desktop, at feature parity with
[Windows Voice Access and macOS Voice Control](docs/feature-parity.md).

Say **`page down`**, it scrolls down. **`volume up`** turns the
sound up. **`show numbers`** puts a number on everything clickable on
screen — say a number, and it clicks. Start talking, and your words are
typed wherever your cursor sits.

<div align="center">

  https://github.com/user-attachments/assets/b42e04ce-305f-4a86-bc00-ed89b3067a82
  
*Demo video - turn on sound*

</div>

**What it does**

- **Voice detection.** One press of `Pause` activates listening; Linux Voice
  Access automatically detects the beginning and end of your commands and
  dictation.
- **Commands that mean exactly what you say.** 138 commands, 183 phrases:
  scrolling, keys, media and volume, tabs, windows, virtual desktops, app
  shortcuts. Each one is an exact phrase in a plain-text map you can read
  and edit.
- **Dictation everywhere.** Anything that is not a command becomes text,
  typed into whatever has focus.
- **Click anything by name.** `click save as`, `focus on url bar`,
  `show names` or `show numbers` displays an overlay if you're not sure.
  `right click` and `middle click` send real button events to the same
  targets — a background browser tab is `middle click <link>`. Nothing on
  screen? `show grid` covers the display in nine numbered zones; say a
  number to zoom, say `right click five` (or `click`/`middle click`) at
  any level to fire there.
- **Issue commands without fear.** Destructive commands (`close window`,
  `quit`, `close tab`) trigger a confirmation pop-up by default (which
  can be turned off).
- **Private by construction.** No cloud, no accounts, no root, CPU-only.
  Transcripts are never saved, logged, or sent anywhere — only debug logging you
  explicitly enable writes what was said, and to a local file, because that is
  what debug mode is for. The tray icon always shows when the mic is live.

Works today on KDE Plasma — Wayland and X11 alike. Other desktops are next
(see "Platform support"). This project is also open to integrating a full-blown
local agent mode as in Skydive, but the primary focus is predictable, reliable
user-driven input strictly using FOSS and local AI.

Shout out to [Qwen3.8-Flash-Next](https://huggingface.co/Qwen/Qwen3.8-Flash-Next)!
All generated code in this repo so far came from local, open weights AI, no
proprietary/cloud/datacenter AI was used.

## Documentation

- **Architecture** — a current guided walkthrough of the system is work in
  progress. Until it lands: the normative spec is
  [`docs/DESIGN.md`](docs/DESIGN.md) and the tested platform profile is
  [`docs/target-host.md`](docs/target-host.md).
- **User manual** — [`docs/manual/index.md`](docs/manual/index.md): every
  shipped feature, every configuration knob, and troubleshooting with the
  exact daemon log lines. The command map `grammar/commands.toml` lists
  every phrase.
- **Command reference** — [`docs/manual/commands.md`](docs/manual/commands.md),
  generated from the command map so it always matches the map.
- **Feature parity** — [`docs/feature-parity.md`](docs/feature-parity.md):
  feature comparison matrix of Linux Voice Acces, Windows Voice Access, and 
  macOS Voice Control.

## Using Linux Voice Access

Start the daemon with `./run`.

Enable voice detection via the trigger key (`Pause` by default) or the tray
icon's right click menu. Once voice detection is turned on, you're ready to
go. You can issue commands and dictation, and Linux Voice Access will automatically
transcribe your speech wherever your cursor is focused if your speech doesn't
match a command.

**Wake by voice.** At startup the daemon starts ASLEEP: the mic and
detection run, but nothing is transcribed, typed, pasted or executed until
you say `voice access activate` (other phrasings in the command reference)
or press `Pause`. To go back to sleep, say `voice access deactivate` or
press the key again; the tray icon glows amber while asleep.

### Commands

Every finished utterance first matches the command map
(`grammar/commands.toml`): the whole normalized utterance must equal a mapped
phrase, so a dictated sentence can never fire a command. A hit runs the
action instead of pasting; a miss becomes dictation. Two other modes are one
phrase away: `command mode` turns a miss into a refusal that types and pastes
nothing (the safety mode), and `dictation mode` types everything literally,
map phrases included; `default mode` restores the shipped route, and every
daemon start begins there. Destructive phrases (`close window`, `quit`,
`close tab`) never fire on first contact: an on-screen panel names the action
and the target, and only `yes` runs them. A failed command reports itself —
nothing fires or fails silently. Punctuation is dictated as spoken commands:
`period`, `comma` or `new line` said on their own type that mark at the
cursor, and the [Command reference](docs/manual/commands.md) lists every one.

The shipped map (138 commands, 183 phrases) covers these categories:

| Category | Say, for example | What happens |
|---|---|---|
| Scrolling & navigation | `page down`, `back`, `reload` | page/scroll, browser and file-manager history, reload; terminals get their own scroll keys |
| Keys | `enter`, `escape` | named keys, pressed |
| Media & volume | `play`, `mute`, `volume up` | one phrase toggles play/pause; volume follows the desktop |
| Tabs & app chords | `new tab`, `next tab`, `save`, `find` | the focused app's own shortcut |
| Windows | `switch window`, `switch to konsole`, `snap left`, `maximize`, `minimize`, `center` | Alt+Tab, raise a named window, KWin tiling and sizing |
| Window placement | `window to next screen`, `move window to desktop two` | multi-screen and per-desktop placement (KWin) |
| Desktops | `desktop two`, `next desktop`, `show overview` | Plasma virtual desktops and the overview |
| Named activation | `click save as`, `focus on url bar`, `show numbers` | fires one named element of the focused app over its accessibility tree; `show numbers` overlays numbered chips on everything clickable |
| Mouse & grid | `show grid`, `right click five`, `middle click wikipedia`, `go up` | voice-mouse grid: drill zones and fire left/right/middle clicks at any level; real button events on named elements too; `go up`-style aliases for the arrows |
| System | `lock` | lock the screen |

Say `open` followed by the name of any installed program and it starts
(`open firefox`); the name resolves against the `.desktop` entries the
installed apps ship. Words the desktop does not know work through
`[apps].aliases` in the config — `aliases = { console = "konsole" }`
makes `open console` and `switch to console` talk to Konsole. A map row
naming one program outright wins over the name lookup. Say `switch to` followed by an open window's title and it comes
to the front where you are (`switch to konsole`); when several windows could
mean the name, a numbered card asks which one — say a number, or
`cancel` to back out. The full phrase list is
`grammar/commands.toml`; a browsable command reference generated from
that map is at `docs/manual/commands.md`.

**What else it does.** Everything below works without saying a command:

| Feature | Where it is documented |
|---|---|
| Voice detection: press `Pause` to start listening; the program finds the start and end of each thing you say, so you never hold a key | [Using Linux Voice Access](#using-linux-voice-access) |
| Dictation: say something that is not a command and it types it where your cursor is | [Commands](#commands) |
| Modes: say `command mode` and it ignores everything that is not a command; say `dictation mode` and it types everything, even command words; say `default mode` to go back to normal | [Command reference](docs/manual/commands.md) |
| Destructive commands: `close window`, `quit`, and `close tab` trigger a confirmation pop-up | [Commands](#commands) |
| Feedback: an on-screen notice and the KDE panel widget show each command as it runs; dictated text appears in quotes | [`scripts/install-plasmoid.sh`](scripts/install-plasmoid.sh) |
| Tray icon: shows when the microphone is live, amber when the daemon is asleep and waiting for the wake phrase; click it to start or stop listening, or to quit | [How it works](#how-it-works) |
| Trigger key: bind it in any desktop's shortcut settings; the program will not start listening while the screen is locked | [Trigger key as a desktop shortcut](#trigger-key-as-a-desktop-shortcut) |
| Speech-recognition engine: pick the engine, and the downloader fetches only the models that engine needs | [Configuration](#configuration) |
| Command list: a plain text file you can read and edit — 138 commands, 183 phrases | [`grammar/commands.toml`](grammar/commands.toml) |

## How it works

- Shape: one `systemd --user` daemon + tray icon (capture state, activation
  toggle, kill switch).
- Pipeline: **voice detection** — one press or wake phrase arms the mic, the
  Silero VAD segments each utterance, a second press or the sleep phrase
  disarms → `pw-record` 16 kHz mono
  (piped, no file) → a resident ASR engine behind one
  `transcribe(wav) -> text` boundary → exact-phrase router (versioned TOML,
  sha256-audited) → executors: the uinput virtual keyboard or `xdotool`,
  clipboard paste via `wl-copy`/`xclip`, `qdbus6` → `kglobalaccel`,
  `systemd-run --user`.
- Engines (open weights required, registry in
  `src/linux_voice_access/stt/engines.py`): parakeet-unified-en 0.6B int8
  (prose default), faster-whisper large-v3-turbo int8 (equal-accuracy
  second-pass swap), Vosk small (routing-only command gate). Rejected with no
  profile: Moonshine v2 streaming (WER mean 0.19–0.21, cold 25–47 s) and
  tdt-0.6b-v3-multilingual.

## Install

Get the code either way — everything after is the same:

- **Release:** on the repository's Releases page, download the source
  archive (zip or tarball), unpack it, and open a terminal in the folder.
- **Git (latest code):** `git clone <repo-url> && cd linux-voice-access`.

```bash
sudo ./install-deps.sh   # system part: distro packages + the /dev/uinput rule
./setup.sh               # user part: venv, model weights, kdotool where the
                         # distro lacks it, panel widget, Pause trigger key
./run                    # starts the daemon; Ctrl-C stops it
```

`install-deps.sh` picks dnf, apt or pacman from `/etc/os-release`. It
installs Python 3.14 with pip/venv, PipeWire utils (`pw-record`),
`wl-clipboard` (plus `xclip` for the X11 stack), `qdbus`, `pyatspi`, the
GObject and AppIndicator typelibs, PySide6 (overlay; optional), `kdotool` —
rust/cargo instead on apt/Arch, where `setup.sh` builds it — and a C
toolchain one pinned Python dependency needs. Its last act is the one-time
udev rule that lets your own login session write `/dev/uinput`. KDE Plasma
already ships the rest; a systemd user session and PipeWire are assumed.
Debian 13 and Ubuntu 25.x ship an older Python: `setup.sh` detects that and
prints the deadsnakes/uv fix with the `LINUX_VOICE_ACCESS_PY=python3.14
./setup.sh` line.

`setup.sh` does the sudo-free part: the venv with pinned dependencies, the
model weights the configured engine needs — about 700 MB for the shipped
default, 70 MB for `engine = "vosk"`, 1.7 GB for `engine = "whisper"`
(`./scripts/fetch_models.sh --dry-run` prints the exact plan, `--all` the
~5 GB research corpus) — the panel-widget files, and the trigger key. All
three commands are safe to rerun; every step prints its own state.

Press `Pause`: the tray shows armed and the mic opens. Speak; the VAD cuts
each utterance and pastes it into the focused app. Press again to disarm.
If the daemon refuses a route, its startup lines name the script or package
that is missing — every lane fails visibly, never silently.

Optional, once — the panel widget: right-click the panel → "Add Widgets" →
search "Linux Voice Access". Optional — for the second engine, the
bench/research scripts, or the e2e fixtures, add the extra pins:
`.venv/bin/pip install -r requirements-bench.txt`.

Tested on Fedora 44 with KDE Plasma, both stacks (kwin_wayland and
kwin_x11); see "Platform support" for what to expect elsewhere.

### Configuration

Linux Voice Access reads its settings from `linux-voice-access.toml` in the
repo root; the comment on each option states what it does. Custom values
can go in `linux-voice-access.local.toml`, a gitignored overlay merged on
top of the shipped file. For example, `[stt] models_dir = "/path/to/volume"`
keeps the model weights on a data disk.

### Trigger key as a desktop shortcut

On Wayland — or anywhere you want the desktop to own the key — register a
global shortcut that calls the daemon over the session bus:

```bash
scripts/install-toggle-shortcut.sh                  # binds Pause
scripts/install-toggle-shortcut.sh ctrl+alt+v       # or any QKeySequence text
scripts/install-toggle-shortcut.sh remove           # undo
```

On KDE Plasma the script writes a `NoDisplay` .desktop entry carrying
`X-KDE-Shortcuts` and refreshes ksycoca, so the key binds live with no
logout (Plasma 6 discovers command shortcuts exactly that way). Rebind
later in System Settings → Shortcuts (search "linux-voice-access").

The daemon always serves
`org.linuxvoiceaccess.Activation.Toggle()` on the session bus — the same
press/release pair a physical key drives, screen-lock gate included (arming
is refused while the screen is locked). Any desktop can bind that command as
its shortcut:

```bash
qdbus-qt6 org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle
.venv/bin/python -m linux_voice_access.daemon toggle    # prints "toggle: armed", exit 2 if no daemon
```

(`qdbus-qt6` is Fedora's name for the Qt 6 qdbus, package `qt6-qttools`;
elsewhere the binary is plain `qdbus`.)

## Platform support

The core loop — `pw-record` capture, VAD, engine, exact-phrase router,
executors — calls no desktop API; it is DE-agnostic by construction. The
fully supported desktop today is KDE Plasma (tested on Fedora 44, both
stacks); the rest below is code truth, not a test report. Porting to other
desktops and window managers is planned, and contributions that add backends
for other environments are welcome.

| Piece | KDE Plasma (tested) | elsewhere |
|---|---|---|
| capture / VAD / engines / router | yes | yes — needs PipeWire, nothing else |
| key delivery, clipboard | yes | yes — the uinput rule is universal; `wl-copy`/`xclip` follow the stack, not the DE |
| named activation, focus gate | yes | rides the AT-SPI accessibility bus, not KWin; untested outside Plasma (GTK/Gecko/Electron expose themselves; Qt 6 exposes itself too — force it on with `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1`; `QT_ACCESSIBILITY` is read by Chromium) |
| trigger key | one script, live bind | bind any launcher shortcut to `PYTHONPATH=src .venv/bin/python -m linux_voice_access.daemon toggle` — the same D-Bus door the physical key presses |
| tray | SNI host built in | needs a StatusNotifier host (GNOME: an extension); with none the daemon still runs, tray logs to stderr |
| window ops: title, overlay anchor, bands, move-to-desktop, `kde` command rows | KWin scripting + kdotool + kscreen-doctor | KWin-only today; these commands fail with a named reason, never silently. A port swaps that trio for the compositor's own control channel (`xdotool` covers the same window ops on bare X11; wlroots compositors each have their own IPC) |

Note the two axes: key/pointer **input** already goes through `/dev/uinput`
directly, so uinput-injecting tools (`ydotool`, `dotool`) have no role here;
kdotool solves the other problem — asking the compositor to move and place
windows — which no compositor-neutral protocol exposes yet. That makes the
window-ops trio the natural first porting seam for a new desktop.

## Testing

`scripts/run_tests.sh` is the gate: the static-analysis passes plus the unit
suite (`tests/test_*.py`), all headless with no live-host dependency.
`--bench` and `--e2e` add the corpus board and the both-stack VM scenarios
(guest setup lives in `docs/VM-PLAYBOOK.md`).

The tests need the daemon's Install section plus these pieces:

- `pip install --group dev` — ruff and basedpyright (pip >= 25.1). The gate
  fails with a named hint when either is missing.
- `sudo dnf install python3-pyside6` — the overlay's real Qt helper process
  test imports PySide6 from the system interpreter (the venv is created with
  `--system-site-packages`, so it sees the package). `pip install PySide6`
  inside the venv passes the same test without a system install.
- `sudo dnf install xorg-x11-server-Xvfb` — on a headless machine this is the
  compositor the overlay helper needs: start `Xvfb :99 &` and run the gate
  with `DISPLAY=:99`. A desktop session satisfies the same requirement.
- The model weights (Install section, or any directory with the same layout
  via `LINUX_VOICE_ACCESS_MODELS`). Without weights, 11 real-stack tests
  skip and 56 of the 85 audio-manifest rows skip: rows in the gate, none
  and rescue lanes need the vosk model, only the remaining timing rows score.

Each missing piece skips with a named reason and the gate stays green, so a
green run is only full strength with zero skips in the `SKIPPED` summary.

## Ground rules (see AGENTS.md)

Open code + open weights only. GPL/AGPL welcome. No root/system installs in
dev (venv inside the repo; model weights in `<repo>/models`, relocated via
`[stt].models_dir` in `linux-voice-access.local.toml` (machine-local
overlay, gitignored) or `linux-voice-access.toml` (the shared defaults);
packaged installs fall back to `$XDG_DATA_HOME/linux-voice-access/models`).
Nothing leaves the machine. No commits without explicit owner permission.

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md). AI-generated contributions are
welcome on one condition: the human submitting them has read and understood
every line and stands behind the result.
