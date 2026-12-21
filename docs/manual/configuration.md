# Configuration

Linux Voice Access reads one TOML file. The daemon applies every value once at
startup and never reloads the file, so a change needs a daemon restart: press
Ctrl+C in the daemon's terminal, then start it again with
`PYTHONPATH=src .venv/bin/python -m linux_voice_access.daemon` or `./run`.

## Which file the daemon reads

The daemon resolves the file in this order (src/linux_voice_access/config.py):

1. The `--config PATH` argument of `python -m linux_voice_access.daemon`.
2. `$LINUX_VOICE_ACCESS_CONFIG`.
3. `<repo>/linux-voice-access.toml`: the tracked file with the shipped values.

Choice 3 is optional. With no file at all the daemon starts on the built-in
defaults in the tables below. A `--config` path or a `$LINUX_VOICE_ACCESS_CONFIG`
path that does not exist stops the daemon: it prints
`linux_voice_access.daemon: linux-voice-access config not found: <path>` and
exits 2.

Then the daemon merges the machine-local overlay
`linux-voice-access.local.toml`, read from the same directory as the base file,
on top of it. The merge works key by key, and nested tables merge key by key, so
an overlay that names one `[exec].paste_keys_by_class` app keeps the apps the
base file lists. The overlay is always optional, and `.gitignore` lists it, so
your machine's settings never reach the repo. Put anything specific to one
machine there; `python -m linux_voice_access.stt` accepts the same `--config`
argument and environment variable.

The README's example moves the model weights to a data disk. Write this in
`linux-voice-access.local.toml`:

```toml
[stt]
models_dir = "/path/to/volume"
```

## Rules that apply to every key

- An unset key takes the code default in the table below. The comment inside
  `linux-voice-access.toml` is documentation, not the source of the default.
- A value of the wrong type stops the daemon. It prints one line
  `linux_voice_access.daemon: <key> ...` and exits 2, before the mic opens.
- Where the reader clamps a number, the Notes column names the range. The
  reader moves your number inside the range instead of refusing it.

## `[ptt]` — the trigger and segmenting

Readers: src/linux_voice_access/ptt.py, and `source` in
src/linux_voice_access/activation.py.

| Key | Default | What it changes | Notes |
|---|---|---|---|
| `key` | `"pause"` | The hotkey that arms and disarms the mic. | One pynput key attribute name (`pause`, `ctrl_r`, `f13`) or a single printable character. An unknown name raises `not a pynput key name: '<name>'`. This key takes no modifiers: bind a modified combination with `scripts/install-toggle-shortcut.sh ctrl+alt+v` and `source = "shortcut"`. Unused when `source = "shortcut"`. |
| `source` | `"listener"` | Who owns the trigger key: the daemon's own key listener, or your desktop shortcut. | The shipped file sets `"shortcut"`, so the desktop shortcut arms the mic and the daemon builds no listener. Values outside `"listener"` and `"shortcut"` exit 2. See [getting-started.md](getting-started.md). |
| `mode` | `"toggle"` | Voice detection: one press arms the mic, the voice detector splits your speech into segments, a second press disarms. | `"toggle"` is the only accepted value. Any other value, `"hold"` included, exits 2; push-to-talk (hold) is retired. |
| `live` | `true` | Each segment is transcribed and pasted the moment you stop speaking. | `false` exits 2: the one-clip-per-session capture path is retired. A non-boolean exits 2. |
| `end_silence_s` | `1.5` | Seconds of trailing silence that close a segment and send it to the paste queue. | Clamped to 0.8 to 3.0. Unused while `dynamic_end_silence = true`. |
| `vad_threshold` | `0.5` | How much speech energy the voice detector needs to open a segment. | Clamped to 0.1 to 0.9. The shipped file sets `0.3`: raise it when room noise cuts sentences short, lower it when quiet speech is missed. |
| `preroll_s` | `1.0` | Seconds of audio kept before a segment's onset, so a word started just before the press still reaches the recognizer. | Clamped to 0.5 to 2.0. |
| `min_speech_duration` | `0.10` | The shortest speech burst the detector confirms; shorter audio is dropped as noise. | Clamped to 0.05 to 0.5. The shipped default is lower than the recognizer library's own 0.25 because that floor drops short commands such as "down". |
| `dynamic_end_silence` | `false` | One closing window for every segment, or two windows that follow how the speech ended. | The shipped file sets `true`: speech shorter than `long_after_s` closes after `end_silence_short_s`, longer speech waits for `end_silence_long_s`. |
| `end_silence_short_s` | `0.5` | The fast close after a short utterance, so a spoken command lands quickly. | Clamped to 0.3 to 1.5. It must stay below `end_silence_long_s`, otherwise the daemon exits 2. |
| `end_silence_long_s` | `1.5` | The longer window that keeps a breath inside a sentence from splitting dictation. | Clamped to 1.0 to 3.0. |
| `long_after_s` | `2.0` | Speech at least this long counts as an utterance instead of a command candidate. | Clamped to 0.5 to 5.0. src/linux_voice_access/decide.py applies the rule: such a segment never reaches the command lane. |

## `[stt]` — the recognizer

Reader: src/linux_voice_access/stt/engines.py.

| Key | Default | What it changes | Notes |
|---|---|---|---|
| `engine` | `"parakeet"` | Which recognizer turns your speech into text. | Accepted: `"parakeet"`, `"whisper"`, `"vosk"`. An unknown name stops the run at the first decode: `unknown engine '<name>'; known: parakeet, vosk, whisper`. The command lane always decodes with `"vosk"`, whichever engine dictates. |
| `threads` | `4` | Inference threads the recognizer may use. | Exported as `OMP_NUM_THREADS` before the engine library loads, so an `OMP_NUM_THREADS` you set yourself wins. The code applies no clamp. |
| `cpus` | unset: no pinning | The CPU ids the recognizer may run on. | A list of integers, for example `cpus = [8, 9]`. Applied with `os.sched_setaffinity`; use it to keep dictation off cores another process owns. |
| `models_dir` | unset | The folder that holds the model weights. | Resolution order: `$LINUX_VOICE_ACCESS_MODELS`, then this key, then `<repo>/models` in a checkout, then `$XDG_DATA_HOME/linux-voice-access/models`. The value must be absolute or start with `~`; a relative value stops the daemon. Only `$LINUX_VOICE_ACCESS_MODELS` and `$LINUX_VOICE_ACCESS_CONFIG` move the models for a one-off run: this key is read from the resolved default profile, not from `--config`. |

## `[exec]` — pasting, confirmation, the command map

Reader: src/linux_voice_access/daemon.py.

| Key | Default | What it changes | Notes |
|---|---|---|---|
| `restore_ms` | `750` | Milliseconds the paste waits after the chord before it puts the previous clipboard content back. | The focused window fetches the selection during that wait, so a shorter value can paste the wrong text. |
| `paste_keys` | `"ctrl+v"` | The chord every dictation paste presses. | Every chord is validated at startup, so a typo exits 2. |
| `paste_keys_by_class` | empty, over the built-in `konsole = "ctrl+shift+v"` | Per-app chords for apps where the global chord does nothing. | Keys are the lower-cased app id: the WM_CLASS class on X11, the app_id on Wayland. Raw-mode apps such as Vim and tmux need their own chord. |
| `paste_gate` | `"off"` | Whether dictation may paste into a window the focus gate cannot confirm as editable. | `"on"` pastes only on a positive verdict, refuses a definite negative visibly, and arms the confirmation panel for an unknown caret. `"block"` is accepted as `"on"`; any other value exits 2. See [dictation.md](dictation.md). |
| `paste_gate_allow` | `["org.kde.konsole"]` | App ids that always pass the gate while `paste_gate = "on"`. | The escape hatch for roles the built-in ladder refuses, for example a terminal. A password field still refuses. A non-string entry exits 2. |
| `confirm` | `"on"` | Whether a destructive action shows the on-screen panel and waits for a spoken answer. | `"off"` fires that tier on the first utterance; the never-permit catalog stays refused either way. Any other value exits 2. See [confirmation-panel.md](confirmation-panel.md). |
| `confirm_timeout_s` | `10.0` | Seconds the panel waits for your answer. | Floor 1.0: a lower number is raised to 1.0. |
| `command_map` | `"grammar/commands.toml"` | Which command map the daemon loads. | A relative path resolves against the repo root. An absent file is the empty map, so the daemon dictates only. See [command-map-editing.md](command-map-editing.md). |

## `[delivery]` — how keys reach the window

Reader: src/linux_voice_access/daemon.py; validation in
src/linux_voice_access/executors.py.

| Key | Default | What it changes | Notes |
|---|---|---|---|
| `backend` | `"xdotool"` | How key chords and paste chords are pressed. | Accepted: `"xdotool"` (X11 fallback) or `"uinput"` (kernel virtual keyboard, the only choice that works on Wayland and in raw-mode apps such as Vim). The shipped file sets `"uinput"`. Any other value exits 2. `"uinput"` needs the udev rule: a device that cannot be opened stops the startup, and the message names `scripts/install-uinput-rule.sh`. |

## `[denoise]` — mic cleanup

Reader: src/linux_voice_access/daemon.py.

| Key | Default | What it changes | Notes |
|---|---|---|---|
| `enabled` | `false` | Strip line hum and normalize loudness before recognition. | The shipped file sets `true`. |
| `agc_target_dbfs` | `-14.0` | The loudness the gain stage aims for, in dBFS. | Clamped to -24.0 to -6.0. Closer to zero means louder. |

## `[atspi]` — clicking named elements

Reader: src/linux_voice_access/atspi.py.

| Key | Default | What it changes | Notes |
|---|---|---|---|
| `enabled` | `true` | Click menu items and buttons by name through the accessibility bus instead of memorized positions. | `false` falls back to plain clicks. A non-boolean exits 2. See [hints-and-click-by-name.md](hints-and-click-by-name.md). |
| `extra_destructive` | `[]` | Extra element names the confirmation lane must treat as destructive. | Each word joins the built-in blocklist and must compile as a regular expression; a bad word exits 2 instead of quietly stopping the block. |
| `aliases` | empty, over the built-in aliases | Spoken aliases that name a menu path, for example `aliases = { "hamburger" = "application menu" }`. | A value is one name or an array of names; the names resolve against the live tree of the focused window. |

## `[commands]` — the rescue lane

Reader: src/linux_voice_access/daemon.py.

| Key | Default | What it changes | Notes |
|---|---|---|---|
| `energy_rescue` | `true` | When recognition returns nothing usable from audio that clearly held speech, offer the best raw decode instead of staying silent. | `false` re-decodes nothing above the voice-detection floor. A non-boolean exits 2. |
| `rescue_min_snr_db` | `8.0` | The loudness margin above the rolling room-noise floor that makes an off-phrase decode worth offering. | Clamped to 4.0 to 16.0. |
| `rescue_offer_delay_s` | `0.5` | Seconds the daemon waits for the next recognition result before the offer replaces it. | Clamped to 0.0 to 2.0. |

## `[overlay]` — on-screen cards

Reader: src/linux_voice_access/daemon.py.

| Key | Default | What it changes | Notes |
|---|---|---|---|
| `command_toasts` | `false` | Show a card naming the phrase of each fired command for 3 s at top-center of the primary screen. | The mode, mic, startup and failure cards are unaffected, and dictated text never gets a toast. A non-boolean exits 2. |

## `[debug]` — the replay capture

Reader: src/linux_voice_access/daemon.py.

| Key | Default | What it changes | Notes |
|---|---|---|---|
| `enabled` | `false` | Record recent mic audio and transcripts under `debug-captures/` so a run can be replayed offline. | The `--debug` flag turns on the same capture for one run. The capture folder is the one place audio and transcripts land on disk, and it stays on your machine until you delete it; `$LINUX_VOICE_ACCESS_DEBUG_DIR` moves it. |
| `chunk_s` | `300` | The rotation step of the recorded audio, in seconds. | Must be a positive integer or the daemon exits 2. |
