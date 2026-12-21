# Voice Detection and the Tray

Voice detection is the only trigger model: press the trigger key to start
listening, the daemon finds the start and end of each thing you say, and
press the key again to stop. The retired push-to-talk model (hold the key while
speaking) no longer exists.

## How listening works

1. Press the trigger key (or click "Toggle voice input" in the tray menu,
   or call the same toggle over the session bus — all doors run the same
   switch). The daemon opens the microphone and a capture session begins.
2. Speak. The voice detector (VAD) listens on the live stream: it marks the
   onset of each utterance and closes that segment after a trailing pause.
   You never hold anything; each finished segment goes straight to the
   recognizer and lands in the focused app.
3. Keep talking. Each new utterance becomes the next segment — one press
   serves any number of commands and sentences.
4. Press the key again. The daemon closes the session and the mic.

The end-of-utterance wait adapts to how you stopped: a pause after a comma
closes the segment sooner (`end_silence_short_s = 0.5`), a pause after a
full sentence waits longer (`end_silence_long_s = 1.5`). `preroll_s = 1.0`
keeps the second of audio before the press, so a word spoken as you press
still reaches the recognizer. If the detector cuts you off too early in a
noisy room, raise `vad_threshold` in `[ptt]` (the shipped value is 0.3; the
code default is 0.5); quiet speech that goes unnoticed means lower it.
A speech burst shorter than `min_speech_duration = 0.10` counts as noise and
is discarded. The keys live in `linux-voice-access.toml`; see
[configuration.md](configuration.md).

## The trigger key and its sources

The shipped `[ptt]` table sets:

```toml
mode = "toggle"          # voice detection: press to start, press to stop
source = "shortcut"      # the desktop owns the key
key = "pause"            # the key name, used by the daemon's own listener
```

`./scripts/install-toggle-shortcut.sh` binds `Pause` as the KDE global
shortcut; pass another key as the argument to rebind, or rebind later in
System Settings → Shortcuts (search "linux-voice-access").

`[ptt].source` picks who owns the key:

- `"shortcut"` (the shipped value): the desktop shortcut is the trigger, and
  the daemon never builds its own key listener. One press is exactly one
  toggle, on Wayland and X11 alike.
- `"listener"`: the daemon passively watches `[ptt].key` itself. This
  listener is X11-only; on Wayland use the shortcut source. The name in
  `[ptt].key` is a key name such as `pause`, `ctrl_r`, or `f13` (or one
  printable character); holding the trigger through key auto-repeat cannot
  flip the session back and forth.

Whatever the source, the daemon always serves
`org.linuxvoiceaccess.Activation.Toggle()` on the session bus, and every
door — key, tray menu, bus call — passes the same screen-lock gate. The
toggle answers `armed`, `disarmed`, or `refused: screen locked`.

## The screen lock

The daemon refuses to open the mic while the screen is locked:

```
live capture refused — screen locked (locked-poll)
```

A refused press is remembered. On a confirmed unlock the daemon re-opens the
session itself and logs `live capture re-armed — the screen unlocked; voice
detection is working again (press once more to stop)`. An utterance that
reaches the router during a lock is not sent: the log says `utterance NOT
sent — screen locked (...)`. This gate cannot be turned off, and it covers
the D-Bus door too.

## Tray states

The tray icon reports capture state with three pictures and tooltips:

| State | What you see | What it means |
|---|---|---|
| idle | tooltip `linux-voice-access: idle — not recording` | The daemon runs; the mic is closed. |
| armed | card `Listening` + `Press again to stop`; icon shows recording (`RECORDING — mic live`) | Your press opened a session; the detector waits for speech. |
| live | the recording icon while you speak; a brief `thinking — transcribing` per finished segment | The mic is open and segments are running. |
| degraded | no icon (or no state change), state lines on stderr instead | The tray could not be drawn; the daemon still runs. |

The tooltip carries the router mode too, for example `... idle — not
recording · default mode`. The tray menu offers "Toggle voice input" and
"Stop linux-voice-access (kill switch)" — the kill switch mutes the mic and
stops the daemon. A tray that cannot draw degrades instead of lying: the
daemon logs `no tray indicator (...)` and prints the state to stderr
(`state: rec`). See [troubleshooting.md](troubleshooting.md).

## Panel widget and on-screen notices

The fixed cards (they never show your words):

| Card | When |
|---|---|
| `linux-voice-access ready` | Daemon startup finished. |
| `Listening` / `Press again to stop` | A press armed the mic. |
| `Microphone off` | The next press disarmed it. |
| `Command mode`, `Default mode`, `Dictation mode` | A router-mode switch. |
| `Microphone unavailable` / `check the input device` | A mic failure mid-session. |

Fired commands paint nothing unless you set `[overlay].command_toasts =
true`; then each fired command shows its map phrase at the top of the
screen for 3 seconds. Dictated text never gets a toast: it appears in the
app you are typing into.

The optional [panel widget](getting-started.md#8-optional-the-panel-widget)
reads the same state the tray gets: capture state, router mode, and the
last segment. It shows `offline` when no daemon answers.
