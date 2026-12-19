# linux-voice-access — voice control plane for KDE Plasma

Local, offline, FOSS voice control for the desktop. linux-voice-access answers exact-phrase
commands (`page down`, `click ok`), dictates text, and activates named controls.
The daemon runs CPU-only, needs no root and no setuid, keeps no LLM in the
execution path, and never persists transcripts. Fedora 44 with KDE Plasma 6 on
Wayland (kwin_wayland) is the primary platform (decision-13); X11 (kwin_x11) is
the secondary regression stack under the same both-stacks rule. uinput +
`wl-copy` are the primary delivery pair, `xdotool`/`xclip` the fallback
(decision-6).

**Status: live segment-wise dictation (HS-76.5), the command lane (exact-phrase map,
Vosk routing gate, energy rescue), named activation (VS-24) and the confirmation lane
(VS-68) are shipped; hot-mic and the B5 pedal stay parked (`docs/DESIGN.md`).**

## Design (normative)

- Architecture, decisions, and evidence: `docs/DESIGN.md` (normative spec). The
  full research record lives in
  [`docs/voice-control-plan.md`](docs/voice-control-plan.md); the tested
  platform profile in [`docs/target-host.md`](docs/target-host.md).
- Shape: one `systemd --user` daemon + tray icon (mode indicator, activation toggle, kill switch).
- Pipeline: toggle wake — voice detection, the only trigger since decision-7 →
  `pw-record` 16 kHz mono (piped, no file; VAD-segmented, caps) →
  resident ASR server (engine-swappable behind `transcribe(wav) -> text`) →
  exact-phrase router (versioned TOML, sha256-audited) → executors
  (the uinput virtual keyboard or `xdotool` / `wl-copy` or `xclip` + paste
  chord / `qdbus6`→`kglobalaccel` / `systemd-run --user`).
- Engines (open weights required, registry in `src/linux_voice_access/stt/engines.py`):
  parakeet-unified-en 0.6B int8 (prose default), faster-whisper large-v3-turbo
  int8 (equal-accuracy second-pass swap, no prompt — decision-5), Vosk small (the
  routing-only command gate). Rejected at B1, no profile: Moonshine v2 streaming
  (WER mean 0.19–0.21, cold 25–47 s) and tdt-v3-multilingual; sherpa-onnx KWS was
  the B1 command-lane pick and never shipped — the gate decodes with Vosk (HS-76.2).
- Shipped: named activation on the focused app's AT-SPI tree (VS-24) — app-agnostic,
  keymap-free, the same door under kwin_x11 and kwin_wayland.
- Rejected: screen grids (slow UX), LLM-driven action execution, cloud STT.

## Layout

| Path | Purpose |
|---|---|
| `src/linux_voice_access/` | the daemon package |
| `grammar/` | the command map and its `SHA256SUMS` audit |
| `requirements.txt` | the pinned production stack `scripts/setup_env.sh` installs |
| `requirements-bench.txt` | optional pins: whisper engine, bench/research, e2e fixtures |
| `tests/` | headless proofs (plain scripts), the audio corpus, the `tests/bench/` tooling |
| `scripts/` | machine setup, installers, `run_tests.sh`, the shipped overlay UI |
| `docs/` | DESIGN.md (spec), research, VM playbook |

## Install (from a clone)

Tested on Fedora 44 with KDE Plasma, both stacks (kwin_wayland and
kwin_x11); see "Platform support" for what to expect elsewhere.

Any distro runs the daemon if it provides:

- Python 3.14+ with pip and venv;
- PipeWire — the daemon records the microphone through `pw-record`;
- clipboard helpers per stack: `wl-clipboard` (Wayland), `xclip` (X11);
- the Qt D-Bus tool `qdbus` — it drives the trigger-shortcut installer and
  the D-Bus toggle door;
- AT-SPI client bindings (`pyatspi`) for named activation (`click save` and
  friends) and the dictation focus gate;
- GObject introspection and the AppIndicator typelib for the tray (KDE ships
  the host side already);
- the distro's PySide6 for the on-screen overlay (the overlay helper runs on
  the system python3, not the venv); without it the daemon runs anyway and
  says the overlay is unavailable;
- a systemd user session (launch, tray, lock detection);
- about 700 MB free for the default model fetch (about 5 GB if you also
  stage the research corpus with `--all`), and one-time sudo for the uinput
  key-delivery rule.

```bash
# Fedora (current releases ship Python 3.14)
sudo dnf install python3 python3-pip wl-clipboard qt6-qttools \
                 python3-pyatspi python3-gobject kdotool
```

```bash
# Debian 13 / Ubuntu 26.04+ (Kubuntu works)
sudo apt install python3 python3-pip python3-venv wl-clipboard qdbus-qt6 \
                 python3-pyatspi python3-gi
# kdotool (window commands) has no apt package: cargo install kdotool
```

```bash
# Arch
sudo pacman -S python python-pip wl-clipboard qt6-tools python-pyatspi \
               python-gobject
# kdotool: AUR
```

Ubuntu 25.x and Debian 13 ship a Python older than 3.14: install 3.14
(deadsnakes PPA on Ubuntu; `uv`, `pyenv`, or conda anywhere) and tell
`setup_env.sh` which interpreter to use:
`LINUX_VOICE_ACCESS_PY=python3.14 ./scripts/setup_env.sh`.

Then, from a clone:

```bash
git clone <repo-url> && cd linux-voice-access
./scripts/setup_env.sh              # venv + pinned requirements.txt + engine report
./scripts/fetch_models.sh           # sha256-pinned weights into models/
sudo ./scripts/install-uinput-rule.sh   # once: uaccess rule for /dev/uinput
./run                               # daemon + tray
```

`fetch_models.sh` downloads by default only what the configured
`[stt].engine` runs: the Silero VAD model, the Vosk model behind the command
gate (the gate decodes with Vosk under every engine), and the engine's own
weights — about 700 MB for the shipped default (parakeet-unified-en),
about 70 MB for `engine = "vosk"`, about 1.7 GB for `engine = "whisper"`
(large-v3-turbo). `--all` stages the full research corpus (~5 GB, adding
parakeet-ctc-1.1b, tdt, moonshine and KWS) for bench runs and
second-engine use; `--dry-run` prints the plan with no network access.

Then register the trigger key once — it binds live, no logout:

```bash
./scripts/install-toggle-shortcut.sh    # binds Pause (any key as argument)
```

The venv from `requirements.txt` runs the shipped default engine. For the
optional second engine (`[stt].engine = "whisper"`), the bench/research
scripts, or the e2e scenario fixtures, add the optional pins:
`.venv/bin/pip install -r requirements-bench.txt`.

Press the key: the tray shows armed, the mic opens. Speak; the VAD cuts each
utterance and pastes it into the focused app. Press again to disarm. If the
daemon refuses a route, its startup lines name the script or package that is
missing — every lane fails visibly, never silently.

The shipped `linux-voice-access.toml` holds the defaults; machine-specific
settings belong in `linux-voice-access.local.toml` (gitignored, merged on
top) — for example `[stt] models_dir = "/path/to/volume"` to keep the weights
on a data disk. On X11 you may prefer `backend = "xdotool"` under
`[delivery]`; `uinput` (the default) works on both stacks and is required on
Wayland.

### Let an agent read this repo (install and daily use)

The steps above are verified on Fedora 44; your machine may differ —
distro packaging, Python versions, unusual hardware. This repo is built to be
read by a coding agent: the scripts are plain bash with a written contract in
each header, the Python is one commented package, dependencies are pinned,
and configuration is TOML with shipped defaults plus one overlay file. For
any purpose — deriving an install plan when the distro table does not cover
your OS, choosing config values, adding command rows to
`grammar/commands.toml` — pointing an agent at the clone and asking it to
analyze the code and propose its own plan is a recommended way to work. Ask
it to show the plan before changing anything, and treat the one sudo step
(the uinput rule) like any sudo: read it first. A good agent plan ends at
the same proof points the human path uses: `scripts/setup_env.sh` prints its
engine report, `./run` starts, and the daemon's startup lines say which
lanes are live.

## Platform support

The core loop — `pw-record` capture, VAD, engine, exact-phrase router,
executors — calls no desktop API; it is DE-agnostic by construction. The
tested and supported desktop today is KDE Plasma (Fedora 44, both stacks);
the rest below is code truth, not a test report. Porting to other desktops
and window managers is the plan — contributions that add a backend for
another environment are exactly how that happens.

| Piece | KDE Plasma (tested) | elsewhere |
|---|---|---|
| capture / VAD / engines / router | yes | yes — needs PipeWire, nothing else |
| key delivery, clipboard | yes | yes — the uinput rule is universal; `wl-copy`/`xclip` follow the stack, not the DE |
| named activation, focus gate | yes | rides the AT-SPI accessibility bus, not KWin; untested outside Plasma (GTK/Gecko/Electron expose themselves; Qt apps need `QT_ACCESSIBILITY=1`) |
| trigger key | one script, live bind | bind any launcher shortcut to `PYTHONPATH=src .venv/bin/python -m linux_voice_access.daemon toggle` — the same `org.linuxvoiceaccess.Activation.Toggle` door the physical key presses |
| tray | SNI host built in | needs a StatusNotifier host (GNOME: an extension); with none the daemon still runs, tray logs to stderr |
| window ops: title, overlay anchor, bands, move-to-desktop, `kde` command rows | KWin scripting + kdotool + kscreen-doctor | KWin-only today; these commands fail with a named reason, never silently. A port swaps that trio for the compositor's own control channel (`xdotool` covers the same window ops on bare X11; wlroots compositors each have their own IPC) |

Note the two axes: key/pointer **input** already goes through `/dev/uinput`
directly, so uinput-injecting tools (`ydotool`, `dotool`) have no role here;
kdotool solves the other problem — asking the compositor to move and place
windows — which no compositor-neutral protocol exposes yet. That makes the
window-ops trio the natural first porting seam for a new desktop.

## Usage

`./run` starts the daemon (its logs go to the terminal). The documented bare
command, for a `systemd --user` unit or debugging:

```bash
PYTHONPATH=src .venv/bin/python -m linux_voice_access.daemon   # profile from linux-voice-access.toml
```

The trigger is **voice detection** (the only mode since decision-7 retired
push-to-talk on 2026-11-26). Press the key (`[ptt].key`, default Pause) once to
arm the mic, then talk. The VAD cuts each utterance, the engine transcribes it,
and the daemon pastes it into the focused app the moment you stop speaking
(live segment-wise dictation, HS-76.5). No keypress per sentence: one session
carries a whole paragraph. A second press flushes a mid-sentence tail and
returns to idle. The tray shows the live capture state, and its right-click
menu carries "Toggle voice input" above the kill switch that mutes the mic;
that item runs the same toggle as the key and the D-Bus door (VS-38).
Dictation assumes headphones (owner ruling 2026-12-10, VS-55 closed): the
engine transcribes loud speaker output during a session as if it were speech.
The project plans no echo cancellation and no media auto-pause: AEC would
degrade the measured transcript accuracy, and the UX review rejected
auto-pause. The menu exists only on a real tray: with no session bus the tray
is a stderr-only backend and there is nothing to click.

- `[ptt] end_silence_s = 1.5` (clamped 0.8–3.0): the trailing silence that
  closes an utterance. Lower pastes faster but splits sentences on thinking
  pauses; higher waits longer for the next word.
- `[ptt] vad_threshold = 0.5` (clamped 0.1–0.9): how sure the streaming VAD
  must be that a window is speech. Lower catches quieter speech, too low lets
  room noise open segments, and those go to the engine as if they were words.
  Measured on a real desk mic: 0.3 recovered 5 utterances the default dropped,
  with no noise-only segment in 260 s of capture and no loss on the segments
  0.5 already caught.
- `[ptt] preroll_s = 1.0` (clamped 0.5–2.0): seconds of raw audio kept before
  each segment's detected onset and handed to the engine with it, so a clipped
  word head survives the slice (measured onset back-fill undershoots up to
  278 ms; `tests/bench/results/vad-preroll-2026-11-24.md`).
- `[ptt] min_speech_duration = 0.10` (clamped 0.05–0.5): the shortest speech
  burst the VAD confirms — sherpa's own default 0.25 never confirms a bare
  "down" at all; measured over 32 bare words the 0.10 floor confirms 29/32
  with zero noise-activation delta over 300 s of the owner's quiet-room
  capture.
  Duplication guard: with the preroll on, a segment's audio still never
  starts before the end of the previous emitted segment's audio, so the
  back-fill can never duplicate engine input.
- **Dynamic end-silence (HS-76.16):** spoken commands feel slow when every
  utterance pays the same 1.5 s window, while dictation needs that window to
  survive mid-sentence breaths. `dynamic_end_silence = true` splits the
  difference by utterance length: speech shorter than `long_after_s` closes
  `end_silence_short_s` after end-of-speech; speech at least that long keeps
  waiting until `end_silence_long_s`, and a later burst starting inside that
  window merges back into one paste (the audio between bursts is kept whole).
  Off by default — `end_silence_s` then closes every segment exactly as
  before. The four keys, all `[ptt]`:
  - `dynamic_end_silence = false` (bool; a non-boolean fails at startup)
  - `end_silence_short_s = 0.5` (clamped 0.3–1.5)
  - `end_silence_long_s = 1.5` (clamped 1.0–3.0; must stay above the short
    window — a config asking for the fast close after the long one has
    expired fails at startup)
  - `long_after_s = 2.0` (clamped 0.5–5.0): the speech duration that counts
    as an utterance rather than a command.
  Measured (`tests/bench/results/chunk-equivalence-2026-11-24.md`): commands paste
  ~1 s earlier; on the owner's noisy command capture the emitted chunks are
  identical to the static window (9/9, bounds within 20 ms). Long emissions
  land ~0.4 s after their window closes — one measured detector
  confirmation lag (0.354 s) held so a breath inside the long window can
  never split dictation. One shape does change: speech under `long_after_s`
  followed by a < long-window breath and more speech closes at the first
  breath.
- `[exec] paste_keys = "ctrl+v"` + `[exec].paste_keys_by_class`: the paste
  chord per app, chosen by the focused window's app identity (VS-36): the
  daemon loads a tiny KWin script from its repo at every start and the
  script pushes the focused window's id at load time and on every
  activation — KWin's lower-cased value, the WM_CLASS class on
  X11 and the app_id on Wayland, so the key `konsole` matches on both stacks
  (the table also tries the app_id's short name). Terminals ignore Ctrl+V,
  so Konsole ships mapped to Ctrl+Shift+V; unknown apps keep the default.
  A chord typo fails at startup. `install-kwin-script` /
  `uninstall-kwin-script` manage the script by hand; the daemon loads it
  from its repo at every start, installs nothing on disk, and never
  reconfigures KWin, so `uninstall-kwin-script` only unloads it from the
  running KWin.
- **Activation source (`[ptt] source`, VS-33):** beside the key listener the
  daemon always serves `org.linuxvoiceaccess.Activation.Toggle()` on the session
  bus — the same press/release pair a physical press drives. `shortcut`
  mode builds no listener at all and arms/disarms through a KDE global
  shortcut (the Wayland-ready path; section "Bound shortcut activation
  (Wayland-ready)"). The `toggle` subcommand is its human client.
- **Overview dictation is typed, not pasted (2026-11-25):** while kwin's
  Overview effect is open, the paste chord never lands. Its search field
  lives in kwin's overlay window, where the Ctrl+V shortcut does not fire but
  keystrokes do (the field is keyboard-focused on open). The daemon asks kwin
  (`qdbus org.kde.KWin /Effects org.kde.kwin.Effects.activeEffects`, the
  effects KCM's own call; the list contains `overview` exactly while the
  effect is shown) and dictates with `xdotool type --clearmodifiers --delay
  12`. One XTEST injection carries the whole transcript, so a spoken window
  or app name filters the overview live; `enter` activates the match. The
  search box gets the NAME, not the sentence: trailing `" ."`/`","`/`"…"`
  from the transcript (a dictated stop transcribes as a period) would filter
  every window title out, so the daemon strips trailing whitespace and
  punctuation before typing; the paste route keeps dictation byte-identical.
  The daemon does not type through pynput: its Xorg backend sends characters
  via XSendEvent (send_event flag set) and kwin ignores synthetic-flagged
  events. If the probe fails (no qdbus, no session bus) dictation falls back
  to the paste route and says so once; every dictation debug event carries
  the probe outcome and the focused window class. `tests/test_overview_type.py`
  covers the probe, the typer and the routing.
- **`open console` never fires while the overview is open (2026-11-25):**
  the owner in overview says "console" to narrow the search to the consoles
  already open; the command gate fuzzy-matches the word onto the map phrase
  `open console` (difflib 0.74 ≥ its 0.7 floor), and opening a new Konsole
  there killed the overview. So while the probe reports the overview active,
  the router declines that one command (keyed on action+target `launch` +
  `konsole`, not on the phrase, because a rename must not rearm it) and the
  worker's command gate declines its phrase match too, sending the utterance
  to transcription so the spoken word itself lands in the search field.
  Every other command — the overview toggle, arrows, `enter` — fires normally
  in overview mode; the router suppresses only this launch.
- **Commands (HS-76.3):** the router first matches every finished utterance
  against the command map (`grammar/commands.toml`, default on). The match is
  exact after normalization — the whole utterance must equal a mapped phrase,
  so a dictated sentence can never fire a command. Three phrases are reserved
  switches (VS-4.4): `command mode` turns a map miss into a log-only refusal
  (nothing typed, nothing pasted), `dictation mode` types everything
  literally — map phrases included — and `default mode` restores the route
  below; each name works from every mode, never passes through as text, and
  every daemon start begins in `default mode`. The one exception (VS-24): an
  entry marked `args = true` is a VERB, and the rest of the utterance is its
  argument (`click save as`). Exact matches keep priority over verb prefixes,
  so `press enter` is still the `enter` chord and never a click on something
  called "enter". A hit runs the action instead
  of pasting: `keys` (xdotool, or the uinput virtual keyboard via
  `[delivery].backend` — the Wayland-ready door, see `linux-voice-access.example.toml`),
  `kde` (kglobalaccel), `launch`
  (`systemd-run --user`), `atspi` (the focused app's accessibility tree —
  see the named-activation bullet), with per-app target overrides by WM_CLASS.
  An entry can add `also = ["refresh"]`: extra phrases (HS-77.5), each
  normalized and matched exactly like `say`, and the loader refuses any
  phrase a map entry already claims — `say` and `also` are one match space,
  so no utterance ever has two actions. The map is the attack surface: the
  daemon refuses to start unless its bytes match `grammar/SHA256SUMS`, so
  review every edit, aliases included, like an outbox script, then bless it
  (`cd grammar && sha256sum commands.toml > SHA256SUMS`). Sample
  map (85 commands, 114 phrases): page up/down (Konsole-aware); the
  single-word arrows `left`/`right`/`up`/`down`, plus `enter` with the aliases
  `hit enter`/`press enter`. `up`/`down` were the page commands' one-word
  aliases until the owner ruled them the arrow keys themselves (owner ruling
  2026-11-25), so a rescued word moves the cursor and only a full
  `page up`/`page down` pages. Browser/file-manager history `back`/`forward`
  with the aliases `go back`/`go forward` (Alt+Left/Alt+Right); the navigation
  keys `escape`/`home`/`end` (HS-76.12–15); `reload` with the alias `refresh`
  (Ctrl+r, Konsole and Dolphin resolve to F5). Media: one `play` entry with
  `pause` as its alias plus `mute`/`volume up`/`volume down`, because the
  consumer key and the MPRIS/KDE action are a single toggle (probe
  decision-332). The focused-window play/pause entry is `space` with the
  aliases `space bar`/`pause this`/`play this`: it sends a plain Space to the
  focused window and lets that app's own binding run, because the media key
  answers Plasma's sticky last-played player whatever is focused
  (decision-20). Window switching `switch window` with the alias `cycle`
  (Alt+Tab); the Plasma desktops `desktop one` … `desktop ten` (number WORDS:
  vosk transcribes digits as words) with `next desktop`/`previous desktop`
  and their aliases `desktop next`/`desktop previous`/`desktop back`; the app
  chords `save`/`find`/`new tab`. Tab switching: `previous tab` with the alias
  `cycle tab` (Ctrl+Tab) and `next tab` (Ctrl+Shift+Tab), an owner-convention
  pair that inverts the browser default, ruled after field drills; plus
  `tab right`/`tab left` (Ctrl+Next/Ctrl+Prior). Then `show overview`, `lock`,
  `open console`, and the three verb entries `click <name>`,
  `focus on <name>` and `what can I click` (aliases `what can you click`,
  `list clickable`). No map file = commands off.
- **Named activation (VS-24):** `click ok`, `focus on url bar` and
  `what can I click` work on the FOCUSED APP'S accessibility tree
  (`src/linux_voice_access/atspi.py`) instead of on keys: the resolver matches the name
  against the app's interactive elements and fires that element's own action,
  so one phrase works in Qt, GTK and browser trees alike and the door is the
  same under kwin_x11 and kwin_wayland (the tree is session-bus D-Bus).
  Resolution is a deterministic ladder — exact name, exact normalized
  (so `save as` finds `Save As…`), name-prefix, all-words-in-name, then
  difflib at 0.8 — over one walk capped at 1500 nodes / 1.5 s, with
  `[atspi].aliases` bridging what people say to what toolkits name
  (`address bar` → `url bar` …). The walk visits children in the toolkit's own
  order, so a browser's tab strip and toolbars are in the pool before the web
  page behind them, and a window holding a document gets 6000 nodes / 3 s
  instead; that allowance is what makes `click <tab>`, `click home` and the
  hamburger menu work in Firefox at all. The walk itself decides whether a
  window hosts a web page; it runs no separate hunt first. The first on-screen
  `document` node the walk reaches raises that walk's allowance from 1,500 to
  6,000 nodes, and the walk prunes a document nobody can see (a background tab)
  without buying room for it. The capture counts a role read that raises in
  `role_read_errors`; the walk never skips one in silence. State, not a guess,
  picks the window: a program reaches the bus as several application nodes and,
  inside each one, several frames, and the walk visits only frames whose state
  set says `active`/`focused`. It never pools, lists or clicks a background
  window's widgets. Where no state is readable — which is exactly what Firefox
  frames do here — the window KWin says is active decides: the walk visits only
  the frames whose names match that caption. When a caption matches none of
  them (the window renamed itself since the last focus change) the daemon
  re-reads the caption from KWin once before the walk falls back to every
  window, so the walk reports a name living in two of them as an ambiguity
  instead of guessing. The capture carries both answers per window (`title`:
  matched / no-match / no-title), and when the client library does not expose
  its state constants at all it says `states_api: unknown` instead of claiming
  that no window is active. The focused window is not the same as the screen:
  the walk never descends into a `document` whose state set lacks
  SHOWING+VISIBLE (a browser tab the speaker is not looking at), and a menu
  that is not showing keeps only its own node (the named menu-bar entry a click
  can open), never its unrealized items. Where a toolkit publishes no states,
  the component extents decide (zero area is not on screen), and with neither
  signal the walk keeps everything it always kept; the capture says what was
  dropped (`prune`) and which signal judged the walk (`gate`).
  Exactly one element fires; several print the candidates and fire nothing;
  none reports and says to ask `what can I click`. Nothing fires without a
  name, the resolver never picks `SetFocus` as a click, and the
  destructive-name blocklist (delete / remove / empty trash / close / quit /
  force / kill / format / shutdown / restart / log out / clear / revert /
  cancel …, extendable with `[atspi].extra_destructive`) refuses both the
  element and the action before any D-Bus call. One skip (VS-46, owner ruling
  2026-12-08): the spoken phrase **`click tab <name>`** names the target kind,
  so for a **page tab** the resolver consults no name blocklist at all — a tab
  titled "...close to your users" switches. A **bare** `click <name>` that
  resolves to the same tab stays refused until the VS-68 confirmation lane
  replaces refusal with confirm; the action-name guard applies to every
  request. The daemon never loads the accessibility client library itself: a
  child process runs the walk and the activation
  (`src/linux_voice_access/atspi_host.py`, one JSON object per line over a pipe), because
  libatspi 2.58.9 aborts on this box — measured as a double-free core dump in
  `_atspi_dbus_handle_event` during a walk. A child the daemon restarts turns
  that crash into one failed utterance instead of a dead session. Startup
  writes `org.a11y.Status IsEnabled=true` once (required on this box's at-spi2
  2.58.9 — `tests/bench/ATSPI-PROBE.md`), logs the accessibility-bus address it
  resolved, and pokes a Chromium-family tree once with `getAttributes` before
  re-walking it. An app that was already running when the accessibility bus
  last restarted stays invisible forever (VS-50): when a capture's header
  shows no candidates and its `bus_apps` list lacks the app, relaunch the app.
  Accepted tradeoff: dictation that STARTS with `click` is a command
  ("click the link in the mail" tries to click "the link") — a wrong guess
  fires nothing and the daemon reports it like any failed command, never
  pastes it. The daemon never logs the spoken name (it is transcript content);
  the reports quote the app's element names. A recorded node dump replays
  through
  `.venv/bin/python tests/bench/atspi_dump.py <dump>`; `tests/test_atspi.py`
  pins the resolver, findings in `tests/bench/ATSPI-STATES.md`.
- **Vosk command gate:** live sessions with a non-empty command map arm a
  second, routing-only decoder. Its grammar is the full command map (every
  `say` and `also` phrase + `[unk]`). It decodes each segment's ±0.5 s
  *continuous* cleaned context slice, and its transcript decides routing
  only: a decode
  matching a map phrase exactly (after normalization) or fuzzily
  (`difflib` ratio ≥ 0.7) fires that command instead of reaching parakeet,
  and the gate drops any decode that matched nothing and never pastes it.
  Single-word phrases (`down`, `up`, `back`, `forward`, `escape`, `home`,
  `end`, `enter`, `left`, `right`, `reload`, `refresh`, `play`, `pause`,
  `space`, `cycle`, `mute`, `save`, `find`, `lock`, `click`) are strict — the decode must be
  that word alone (no `[unk]` neighbours, no fuzzy slack) from speech at
  most 1.3 s long:
  closed-grammar decodes attract single words out of full sentences (owner
  field log 2026-11-24: ten utterances, ten hijacks). A
  word decode also never fuzzy-fires through its own multi-word alias
  (`[unk] back [unk]` is a sentence, not `go back` at 0.727) — a phrase
  that IS a map word gets only its strict rule.
  A verb entry (`args = true`) gains nothing from the gate: `click ok` is not
  a map phrase, so the gate drops it and the full
  transcription delivers the utterance to the router, which captures the
  argument there. Only a bare "click" takes the fast lane (and answers with
  "say it with a name").
  Multi-word neighbours keep the fuzzy slack, and two families are
  near-strings of each other: the ten `desktop <number>` phrases reach
  0.870 pairwise, and a clipped "volume down" that loses its last word
  leaves `volume` closest to `volume up` (0.800), so a garbled decode can
  pick the wrong neighbour. Exact decodes are unaffected.
  Cost: ~220 MiB RSS (the small model) and ~25 ms mean per decode; measured
  on the owner-labeled noisy fixtures: 14/14 commands fired, 10/10 quiet,
  0/2 dictation guards misfired (`tests/bench/results/gate-tune-2026-11-24.md`).
  Live geometry matches: the ring carries the same ±0.5 s window the fixtures bake
  in (cap 8.0 s covers every segment to 6 s; the old 2.0 s cap truncated the left
  context of every command — fixed 2026-11-24, pinned by `tests/test_gate.py`).
  Vosk silently drops any grammar word outside its vocabulary, and such a phrase
  can then never fire: `tests/bench/check_map_vocab.py` names the dead ones after
  every map change; the live map passes it clean. The daemon-side router stays the
  confirmation gate: only a phrase `cmap.match` also accepts can fire an action.
  Regression fixtures: `tests/audio/pagedown/` and the noisy raw set
  `tests/audio/pagedown-noisy-raw/` (committed slices, checked by
  `tests/test_gate.py`). A missing
  vosk model or module degrades to router-only with one startup line —
  dictation never depends on the gate.
- **Energy rescue (`[commands]`, HS-76.18, trial):** the VAD misses
  isolated 100–200 ms words ("up") entirely — no onset at any threshold —
  and audio cleanup attenuates them further, so an energy catcher
  (`src/linux_voice_access/rescue.py`) taps the **raw pre-denoise** mic frames (the
  debug tee's tap point; VAD/ASR stay on the cleaned stream) and finds
  floor-relative bursts: per-frame RMS dBFS, floor = p20 of a rolling 30 s
  window, no decision during a 2 s warmup, a burst opens at floor +
  `rescue_min_snr_db` and closes after ~250 ms below; the rescue treats bursts
  over 2.5 s as dictation and drops them. The rescue offers a completed burst
  only
  when no VAD-emitted segment's window overlaps it, and the guard runs both
  ways: a
  command the rescue fires also records the audio it consumed, so the daemon
  skips the VAD's later segment for that same word outright (it always closes
  ~0.5 s after the rescue fires). One utterance therefore yields one command
  and no text paste after the scroll. A fired candidate's `rescue_burst` event
  in `events.jsonl` carries `held_s` and `released_by`, so the logs make the
  offer hold (≥ `rescue_offer_delay_s` of audio, never while the VAD still
  owns the audio) auditable. The candidate then goes through the command gate
  and **nothing else**: a match fires the command exactly like a normal gate
  hit, and a miss, `[unk]`, empty decode or gate error drops the candidate
  silently. Rescue never transcribes, never pastes text and never persists
  audio, and it logs count-only events (the
  matched map phrase or null, never user audio). Keys (read at startup,
  restart to apply): `energy_rescue = true` (bool, trial default ON; false
  = byte-identical pre-rescue behavior, no catcher built),
  `rescue_min_snr_db = 8.0` (clamped 4–16; the missed words measured
  12–18 dB over the floor), and `rescue_offer_delay_s = 0.5` (clamped
  0–2 s; the minimum hold on captured audio before a closed burst is
  offered. The VS-3.19 corpus audit halved the fixed 1.0 s once the
  `held_s`/`released_by` logs showed the in-utterance veto, not the
  timer, is what releases offers; 0 runs on the veto alone — clean on
  the corpus). Regression fixtures:
  `tests/audio/short-words/` (4 VAD-missed "up" windows + a noise-floor
  guard, from `debug-captures/session-20261124T203048`), proof
  `tests/test_rescue.py`; the same guard matrix (noisy 14/14, quiet 10/10, guards
  0/2 fired, a rescued "page down" never decodes as the new `down`) is frozen in
  those fixtures and the reports they cite under `tests/bench/results/`.
- **Audio cleanup (`[denoise]`, HS-76.11):** a streaming cleanup stage
  (noise-floor gate + ratio-preserving AGC, `src/linux_voice_access/denoise.py`)
  between the mic frames and the live pipeline: the VAD and the command
  gate see the cleaned audio, so quiet speech opens segments and short
  commands decode better. Default **off**; `[denoise] enabled = true` +
  optional `agc_target_dbfs` (clamped −24..−6, default −14.0); the daemon
  needs a restart because it reads the table at startup. The debug tee keeps
  recording RAW either way. Measured 2026-11-24 on the owner's quiet control
  session: ~4 dB noise-floor cut, speech level +8 dB, speech peaks untouched,
  3.9–5.6 ms CPU per 160 ms frame.
- **Debug mode (HS-76.8):** `--debug` or `[debug] enabled = true` captures
  full evidence per session under `debug-captures/` (`LINUX_VOICE_ACCESS_DEBUG_DIR`
  overrides the root): a **continuous WAV of the entire open session** —
  every frame the mic delivered, whether or not the detector ever fired —
  rotated every `[debug].chunk_s` seconds; a `run-<ts>.log` in the capture
  root holding the run's whole terminal output — daemon lines and every
  helper child's stderr included, so an overlay that paints nothing leaves
  its Qt errors in the capture (VS-8) —; `seg-gN.wav` files holding the
  exact audio handed to the engine; and `events.jsonl` with when the VAD
  triggered and ended (global sample offsets), what was emitted, and each
  transcription's latency/text and delivery route, a `dead_input` line
  naming the capture source when a whole session was digital silence
  (VS-53: a muted or mis-routed mic, diagnosable after the fact) — plus,
  for a named-activation
  command, one `atspi` line (the bus applications that matched the focused
  window, their states and which one won, the walked/considered counts, the
  verdict, the argument the resolver received) next to `atspi-<sid>-<g>.jsonl`,
  the full tree that decision was made from, in the node-dump schema
  `tests/bench/atspi_dump.py` reads. That
  file's own header self-dates (`ts`, ISO-8601 with offset) and names the
  walked windows (`frames`: which one was picked and why, its title match and
  its document scan) and the pages they show (`docs`: role, url and name of the
  first four document nodes, from a traced walk only). That
  is the corpus for "it never heard my first word":
  `.venv/bin/python -m linux_voice_access.missed_speech_audit debug-captures/session-<ts>`
  replays the session WAV through the production energy rescuer
  (percentile-noise floor + SNR margin) and ranks the bursts that carry
  **no** VAD event as CANDIDATE missed-speech clues with exact slice
  coordinates. A quiet room makes most top-ranked candidates speech, but
  candidates also include thumps and blips, so listen to a candidate before
  treating it as missed speech. Off = the default:
  no directory, no behavior change. On, the files contain everything said
  while a session was open — the only place transcripts are ever written,
  and only by this opt-in. The daemon deletes nothing automatically: copy
  keepers to safety as fixtures, and clean up with `rm` by hand.
- Degraded boxes (no clipboard tool/DISPLAY) print transcripts to a TTY
  instead of pasting; the daemon never logs or persists transcripts (the
  opt-in debug capture above is the only exception).

Tests run through `scripts/run_tests.sh` (every `tests/test_*.py` plus the
tracked-clip manifest scoring; `--bench` and `--e2e` add the corpus board and the
VM scenarios). All headless plain scripts, no framework: `tests/test_live.py` the
live pipeline (synthetic PCM + fakes); `tests/test_paste.py` the paste chord;
`tests/test_grammar.py` the map loader/audit/matcher; `tests/test_executors.py`
the argv builders; `tests/test_commands.py` the router wiring in the daemon;
`tests/test_debuglog.py` the capture writer (chunk WAVs, events);
`tests/test_missed_speech_audit.py` the missed-speech audit (production
detector replay, event join, crash tolerance);
`tests/test_debugwire.py` the daemon seams (off = byte-identical, missed
audio reaches the analyzer, segment == sample-offset slice);
`tests/test_activation.py` the Toggle service + client, the source config
and the shortcut-source listener skip (a real dbus-run-session round trip).

## Bound shortcut activation (Wayland-ready)

Voice activation has two sources (`[ptt] source`). The default `listener`
is the daemon's own pynput passive key listener — it reads the X11
keyboard and is blind to Wayland input. `shortcut` retires it (the
listener is not even built, so one press is exactly one toggle) and lets
the desktop own the key: a KDE global shortcut calls the daemon over the
session bus. The path needs no device permissions and no shell, sets nothing
setuid, is the sanctioned Wayland path, and works on X11 too.

The daemon always serves `org.linuxvoiceaccess.Activation` at `/Activation`,
whatever the source says. One method, `Toggle()`, replies one
human-readable line: `armed`, `disarmed` or `refused: screen locked`.
It drives the same press/release pair a physical key press drives, so
the screen-lock gate refuses fail-closed and the tray and debug events
update exactly as with the listener. The tray icon's "Toggle voice input"
menu item runs the very same wrapper object (VS-38: every door runs the
same object, so the physical gate stays in sync). Two clients, same call:

```bash
qdbus-qt6 org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle
.venv/bin/python -m linux_voice_access.daemon toggle    # prints "toggle: armed", exit 2 if no daemon
```

`qdbus-qt6` is Fedora's name for the Qt 6 qdbus (package `qt6-qttools`);
on other distros the binary is plain `qdbus`.

### Bind the key in KDE (Plasma 6.5)

Plasma 6 removed khotkeys and its Custom Shortcuts page. A command-bearing
global shortcut is now a `.desktop` file carrying `X-KDE-Shortcuts`; the
shortcut registry discovers it through ksycoca — from `applications/`, exactly
like a packaged app's global shortcut — and launches its `Exec` line through
the desktop-entry argument parser, NOT a shell. Pipes, redirections and `&&`
in a shortcut never work, so the command below is plain argv. On Plasma >= 6.5
the registry runs inside KWin (Fedora 44: `busctl --user status
org.kde.kglobalaccel` shows `Comm=kwin_wayland`), which is why live
registration goes through ksycoca instead of restarting anything.

1. Start the daemon, then check the call from a terminal: the qdbus line
   (or the `toggle` subcommand) above should print `armed`, then
   `disarmed`.
2. One command registers the shortcut and the key:

   ```bash
   scripts/install-toggle-shortcut.sh                  # binds Pause
   scripts/install-toggle-shortcut.sh ctrl+alt+v      # or any QKeySequence text
   scripts/install-toggle-shortcut.sh remove          # undo
   ```

   It writes `~/.local/share/applications/linux-voice-access-toggle.desktop`
   (`NoDisplay`, so it never shows in the application menu) with
   `X-KDE-Shortcuts` baked in, then refreshes ksycoca (`kbuildsycoca6`) —
   the same route dnf-installed apps use to get a live global shortcut
   without logout: the shortcut registry watches ksycoca and registers the
   key when the new file appears (verified over D-Bus by the script). The
   `Exec` line is plain argv because the runner is an argv parser, not a
   shell. Only if the session somehow misses it does the fallback apply:
   log out and back in once.
3. Press the key. To rebind later: System Settings → Shortcuts, search
   "linux-voice-access", press the new key, Apply — the KCM stores an override
   in `~/.config/kglobalshortcutsrc`; `remove` deletes ours.
4. Set `[ptt] source = "shortcut"` in `linux-voice-access.toml` and restart the
   daemon — on X11 that retires the pynput listener, so a Pause press can
   only reach the one Toggle.

A rename of the project or its D-Bus service name invalidates an existing
binding: the old component file and the key stored against it call a service
name nothing answers, so the key does nothing silently. Running the installer
again fixes it — it also removes the historical pre-rename component
(`voicectl-toggle.desktop`) and its stored binding so the dead entry cannot
hold the key hostage.

One Pause press arms, the next disarms; the daemon refuses arming at a
locked screen. `docs/linux-voice-access.kshortcutsrc` is a best-effort hand-written
import for the same binding; read its header — the GUI path above is the
documented default.

Hold-to-talk needs the B5 pedal on any stack: no Plasma 6 global-shortcut
API reports key release, so the shortcut path is toggle-only on Wayland and
on X11 alike (hold reads physical key state, through X11 pynput or the
pedal).

## Ground rules (see AGENTS.md)

Open code + open weights only. GPL/AGPL welcome. No root/system installs in dev
(venv inside the repo; model weights in <repo>/models, relocated via
[stt].models_dir in linux-voice-access.local.toml (machine-local overlay,
gitignored) or linux-voice-access.toml (the shared defaults), packaged
installs fall back to $XDG_DATA_HOME/linux-voice-access/models — owner
ruling 2026-12-18, was the offload disk 2026-11-05).
Nothing leaves the machine. No commits without explicit owner permission.

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md). AI-generated contributions are
welcome on one condition: the human submitting them has read and understood
every line and stands behind the result.

## License

![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)

GPL-3.0-or-later — see `LICENSE`. Owner stance: copyleft is a feature;
AGPL rejected for a local-only daemon (decision-37).

Last reviewed against decision-33 (2026-12-15).
