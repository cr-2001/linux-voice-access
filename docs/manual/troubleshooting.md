# Troubleshooting

Each entry gives the exact symptom (a log line or a tray state), the cause,
and the fix. The daemon prints every refusal itself — look in the terminal
where you ran `./run`. Line prefixes say who is talking:
`linux_voice_access.daemon:` (the daemon), `linux_voice_access.lockgate:`
(the screen-lock gate), `linux_voice_access.confirm:` (the confirmation
lane), `linux_voice_access.executors:` (the overlay helper), `[tray]` (the
tray).

## The daemon exits at startup: `/dev/uinput is not writable`

Cause: the uinput rule that grants your user the key-delivery device is not
installed. Fix: run `sudo ./scripts/install-uinput-rule.sh` once, then
`./run`. A different line, `the uinput module is not loaded`, means the
kernel module is absent — the same script loads it.

## Startup says `engine parakeet: unavailable (python module '<name>' missing — re-run scripts/setup_env.sh)`

Cause: the venv lacks the engine package. Fix: `./scripts/setup_env.sh`.

## Startup says `model dir missing (...) — run scripts/fetch_models.sh`, or `cannot start engine 'parakeet': ...`

Cause: the model weights are not staged (the follow-up line names the models
root: `models root = models_dir in linux-voice-access.toml (default
<repo>/models)`). Fix: `./scripts/fetch_models.sh` (about 700 MB for the
shipped engine). If `[stt].models_dir` points at a data disk, check that
path is mounted.

## Startup says `the VAD needs the sherpa-onnx package and the silero model in the interpreter above`

Cause: the segment detector is missing its package or model. Fix: re-run
`./scripts/setup_env.sh` and `./scripts/fetch_models.sh`.

## Startup says `cannot paste (wl-copy binary not found (dnf install wl-clipboard)) — transcripts will print to stdout instead of landing in the focused app`

Cause: the clipboard tool for your stack is missing; dictation falls back to
printing transcripts on stdout. Fix: install `wl-clipboard` (Wayland) or
`xclip` (X11) per the [README install list](../../README.md#install),
then restart the daemon.

## The trigger key does nothing: `toggle: no session bus or org.linuxvoiceaccess.Activation unreachable`

Cause: no daemon is running to answer the key (the CLI
`python -m linux_voice_access.daemon toggle` exits 2 with this line; a hung
daemon answers `toggle: ... did not answer within 60 s` instead). Fix:
start `./run`, then press the key again.

## No tray icon; stderr prints `[tray] backend: fallback (stderr, live=False)` or `no tray indicator (...)`

Cause: the tray needs GObject and the AppIndicator typelib inside the
daemon's interpreter; without them it degrades and prints capture states to
stderr (`state: rec`). The same happens on `tray has no session bus, it is a
stderr-only backend`. Fix: `sudo dnf install python3-gobject
libappindicator-gtk3` (see the [README](../../README.md#install)),
recreate the venv with `./scripts/setup_env.sh`, restart the daemon. A
mid-run breakage logs `tray set_state('rec') failed (...) — using stderr
for capture state`.

## You speak, the tray arms, nothing is typed; the log says `live capture: DEAD INPUT — ... the source delivered no audio at all`

Cause: the capture source is muted or mis-routed — `wp-record` runs, but
every sample is silence (the line names the device and points at
`wpctl status`). The screen shows the card `Microphone unavailable` /
`check the input device`. Fix: run `wpctl status`, pick the right input, and
unmute with `wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 0`.

## A press is refused: `capture refused — kill switch is active`

Cause: the tray menu item "Stop linux-voice-access (kill switch)" ran — it
muted the mic and stopped the daemon (`KILLED — capture muted, listener
stopped`). Fix: `wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 0`, then start
`./run` again.

## A press is refused at the login screen: `live capture refused — screen locked` or `toggle: refused: screen locked`

Cause: the daemon will not open the mic while the screen is locked — this
gate has no off switch, and the refusal is expected behavior. Fix: unlock.
The daemon re-arms the session itself and logs `live capture re-armed — the
screen unlocked; voice detection is working again (press once more to
stop)`.

## No response at all and the tray icon is amber: the daemon is ASLEEP

That is the VS-35 wake-phrase lane working, not a failure: the mic and voice
detection run, but the routing gate refuses everything except the wake
phrases. Say `voice access activate`, `activate voice access`,
`turn on voice access`, or `voice access turn on` — or just press the key —
and the tray switches to the recording icon. The same press stops listening
back to asleep, never to mic-off, while the lane is on; setting
`hotword_enabled = false` under `[activation]` restores the
mic-off-until-the-key behavior: wake phrases then do nothing and sleep
phrases close the mic outright.
A wake spoken while the screen is
locked is refused on purpose — the log says `wake refused — screen locked` —
unlock and wake again.

## No on-screen cards and no confirmation panel: `linux_voice_access.executors: overlay helper start failed:` or `overlay helper stopped answering`

Cause: the overlay helper process (PySide6) is missing or died; cards, the
[confirmation panel](confirmation-panel.md), and the hint overlay cost a
surface, never the session. Confirmation fails closed: `NOT ARMED — the
confirmation surface could not be shown; ... did not fire` means the action
was refused, not run. Fix: install the distribution's PySide6 (the
[README](../../README.md#install) names it) and restart the daemon.

## Dictation never pastes with `[exec].paste_gate = "on"`: `paste gate: on, listener down (...)`

Cause: the focus gate cannot reach the accessibility bus (missing AT-SPI
bindings), so it refuses every paste by design. Fix: install the
`pyatspi` bindings per the [README](../../README.md#install), or
set `paste_gate = "off"` (the shipped value) to paste without the check.

## The confirmation panel vanishes before you answer: `linux_voice_access.confirm: EXPIRED after 10s with no answer`

Cause: the armed window closed on its timer — normal behavior; nothing
fired. Fix: say the phrase again, or raise `[exec].confirm_timeout_s` (floor
1 second) in `linux-voice-access.toml` and restart the daemon.

## `open <name>` says `open: unknown app ...` for a program you installed

Cause: the launcher lists what the desktop lists — `.desktop` entries in
the standard directories that are applications and not hidden from the
menu. `NoDisplay=true`, `Hidden=true`, templates and non-Application
entries are excluded, and a file that fails to parse is skipped (the
`linux_voice_access.apps:` line counts the skips). So a program that is
installed but absent from the application menu is not launchable by
name. Fix: add an exact map row for it — `say = "open firefox"`,
`action = "launch"`, `target = "firefox"` — which also wins over the
name lookup as its alias (see [command map editing](command-map-editing.md)).

## `switch to <name>` says `no open window matches ...` or `has no window on this desktop ...` although the window is open

Cause: `switch to` reads KWin's own window list, filtered to the desktop and
activity you are on right now. A window minimized on this desktop counts
(and focusing it restores it); a sticky window that lives on every
desktop counts; a window on another virtual desktop or in another
activity is named and refused instead of yanking you across the desktop.
Windows that are not normal windows — panels, docks, notification
surfaces — are in no list at all. The two refusals differ:
`has no window on this desktop` means the name matched somewhere else;
`no open window matches` means no window title or program answered the
name anywhere. Fix: switch to the desktop (or activity) the window lives
on and say it again, click through the overview, or use `switch window`
for Alt+Tab. On X11 a name that could mean several windows refuses with
their captions instead of showing the numbered card, which is
Wayland-only.

## The tray shows the wrong state or lies

Cause: none — the daemon prints the capture state itself (tray when it
works, stderr otherwise), and any broken lane says so on stderr (see the
entries above). If the tray and stderr disagree, trust the stderr `state:`
line and report the log.
