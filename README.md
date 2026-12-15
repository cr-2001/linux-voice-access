# voicectl — voice control plane for KDE Plasma

Local, offline, FOSS voice control for the desktop: exact-phrase commands (`page down`,
`click ok`), dictation, named activation — CPU-only, no root, no setuid, no LLM in the
execution path, transcripts never persisted. Fedora 44, KDE Plasma 6 on Wayland
(kwin_wayland) is the primary platform (decision-13); X11 (kwin_x11) is the secondary
regression stack under the same both-stacks rule, uinput + `wl-copy` the primary
delivery pair, `xdotool`/`xclip` the fallback (decision-6).

**Status: live segment-wise dictation (HS-76.5), the command lane (exact-phrase map,
Vosk routing gate, energy rescue), named activation (VS-24) and the confirmation lane
(VS-68) are shipped; hot-mic and the B5 pedal stay parked (`docs/DESIGN.md`).**

## Design (normative)

- Architecture, decisions, and evidence: `docs/DESIGN.md` (normative spec) —
  full research record lives in
  [`docs/voice-control-plan.md`](docs/voice-control-plan.md); the tested
  platform profile in [`docs/target-host.md`](docs/target-host.md).
- Shape: one `systemd --user` daemon + tray icon (mode indicator, activation toggle, kill switch).
- Pipeline: toggle wake — voice detection, the only trigger since decision-7 →
  `pw-record` 16 kHz mono (live: piped, no file; VAD-segmented, caps) →
  resident ASR server (engine-swappable behind `transcribe(wav) -> text`) →
  exact-phrase router (versioned TOML, sha256-audited) → executors
  (the uinput virtual keyboard or `xdotool` / `wl-copy` or `xclip` + paste
  chord / `qdbus6`→`kglobalaccel` / `systemd-run --user`).
- Engines (open weights required, registry in `src/voicectl/stt/engines.py`):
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
| `src/voicectl/` | the daemon package |
| `grammar/` | the command map and its `SHA256SUMS` audit |
| `tests/` | headless proofs (plain scripts), the audio corpus, the `tests/bench/` tooling |
| `scripts/` | host setup, installers, `run_tests.sh`, the shipped overlay UI |
| `docs/` | DESIGN.md (spec), research, VM playbook |

## Setup (owner runs on the host)

```bash
cd ~/src/voicectl
scripts/fetch_models.sh      # models + weights to the offload disk (sha256-pinned)
scripts/setup_env.sh         # host-only: venv + pinned deps + engine import report
```

## Usage (daemon — owner runs on the host)

```bash
cd ~/src/voicectl
.venv/bin/python -m voicectl.daemon            # profile from voicectl.toml
```

The trigger is **voice detection** (the only mode since decision-7 retired
push-to-talk on 2026-11-26): press the key (`[ptt].key`,
default Pause) once to arm
the mic and just talk — each utterance the VAD detects is transcribed and
pasted into the focused app the moment you stop speaking (live segment-wise
dictation, HS-76.5), no keypress per sentence, so one session can carry a
whole paragraph. A second press flushes a mid-sentence tail and returns to
idle. The tray shows the live capture state;
its right-click menu carries "Toggle voice input" — the same toggle the
key and the D-Bus door run (VS-38) — above the kill switch that mutes the
mic. Dictation assumes headphones (owner ruling 2026-12-10, VS-55 closed):
loud speaker output during a session is transcribed as if it were speech,
and neither echo cancellation nor media auto-pause is planned — AEC would
degrade the measured transcript accuracy and auto-pause was rejected as UX.
The menu exists only on a real tray: with no session bus the tray is
a stderr-only backend and there is nothing to click.

- `[ptt] live = true` (default): segment-wise pasting. `false` (or
  `--no-live`) restores the original one-clip-per-session path: capture
  until the stop press, one paste, 15 s cap.
- `[ptt] end_silence_s = 1.5` (clamped 0.8–3.0): the trailing silence that
  closes an utterance. Lower pastes faster but splits sentences on thinking
  pauses; higher waits longer for the next word.
- `[ptt] vad_threshold = 0.5` (clamped 0.1–0.9): how sure the streaming VAD
  must be that a window is speech. Lower catches quieter speech, too low lets
  room noise open segments, and those go to the engine as if they were words.
  Measured on the host mic: 0.3 recovered 5 utterances the default dropped,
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
  breath — that is the fast close doing its job.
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
  from its repo at every start — nothing is installed and KWin is never
  reconfigured, and `uninstall-kwin-script` just unloads it from the
  running KWin.
- **Activation source (`[ptt] source`, VS-33):** beside the key listener the
  daemon always serves `org.voicectl.Activation.Toggle()` on the session
  bus — the same press/release pair a physical press drives. `shortcut`
  mode builds no listener at all and arms/disarms through a KDE global
  shortcut (the Wayland-ready path; section "Bound shortcut activation
  (Wayland-ready)"). The `toggle` subcommand is its human client.
- **Overview dictation is typed, not pasted (2026-11-25):** while kwin's
  Overview effect is open, the paste chord never lands — its search field
  lives in kwin's overlay window, where the Ctrl+V shortcut does not fire but
  keystrokes do (the field is keyboard-focused on open). The daemon asks kwin
  (`qdbus org.kde.KWin /Effects org.kde.kwin.Effects.activeEffects` — the
  effects KCM's own call; the list contains `overview` exactly while the
  effect is shown) and dictates with `xdotool type --clearmodifiers --delay
  12` — one XTEST injection carrying the whole transcript, so a spoken window
  or app name filters the overview live; `enter` activates the match. The
  search box gets the NAME, not the sentence: trailing `" ."`/`","`/`"…"`
  from the transcript (a dictated stop transcribes as a period) would filter
  every window title out, so trailing whitespace and punctuation are stripped
  before typing; the paste route keeps dictation byte-identical. pynput
  is deliberately NOT used for typing: its Xorg backend sends characters via
  XSendEvent (send_event flag set) and kwin ignores synthetic-flagged events. If the
  probe fails — no qdbus, no session bus — dictation falls back to the paste
  route and says so once; every dictation debug event carries the probe
  outcome and the focused window class. `tests/test_overview_type.py` covers
  the probe, the typer and the routing.
- **`open console` never fires while the overview is open (2026-11-25):**
  the owner in overview says "console" to narrow the search to the consoles
  already open; the command gate fuzzy-matches the word onto the map phrase
  `open console` (difflib 0.74 ≥ its 0.7 floor), and opening a new Konsole
  there killed the overview. So while the probe reports the overview active,
  the router declines that one command (keyed on action+target `launch` +
  `konsole`, not on the phrase — a rename must not rearm it) and the
  worker's command gate declines its phrase match too, sending the utterance
  to transcription so the spoken word itself lands in the search field.
  Every other command — the overview toggle, arrows, `enter` — fires normally
  in overview mode; only this launch is suppressed.
- **Commands (HS-76.3):** every finished utterance is first matched against
  the command map (`grammar/commands.toml`, default on). The match is exact
  after normalization — the whole utterance must equal a mapped phrase, so a
  dictated sentence can never fire a command. Three phrases are reserved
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
  `[delivery].backend` — the Wayland-ready door, see `voicectl.example.toml`),
  `kde` (kglobalaccel), `launch`
  (`systemd-run --user`), `atspi` (the focused app's accessibility tree —
  see the named-activation bullet), with per-app target overrides by WM_CLASS. An
  entry can add `also = ["refresh"]`: extra phrases (HS-77.5), each
  normalized and matched exactly like `say`, and the loader refuses any
  phrase a map entry already claims — `say` and `also` are one match space,
  so no utterance ever has two actions. The map is the attack surface: the daemon
  refuses to start unless its bytes match `grammar/SHA256SUMS`, so every
  edit — aliases included — is reviewed like an outbox script and then
  blessed (`cd grammar && sha256sum commands.toml > SHA256SUMS`). Sample
  map (85 commands, 114 phrases): page up/down (Konsole-aware) and the
  single-word arrows `left`/`right`/`up`/`down` plus `enter` with the aliases
  `hit enter`/`press enter` — `up`/`down` used to be the one-word aliases of
  the page commands and are the arrow keys themselves now (owner ruling
  2026-11-25), so a rescued word moves the cursor and only a full
  `page up`/`page down` pages — browser/file-manager history
  `back`/`forward` with the aliases `go back`/`go forward`
  (Alt+Left/Alt+Right), the navigation keys `escape`/`home`/`end`
  (HS-76.12–15), `reload` with the alias `refresh` (Ctrl+r, Konsole and
  Dolphin resolve to F5), media — one `play` entry with `pause` as its alias
  plus `mute`/`volume up`/`volume down`, because the consumer key and the
  MPRIS/KDE action are a single toggle (probe decision-332), and the
  focused-window play/pause `space` with the aliases `space bar`/`pause
  this`/`play this` — a plain Space to the focused window, whose own binding
  runs, because the media key answers Plasma's sticky last-played player
  whatever is focused (decision-20) — window
  switching `switch window` with the alias `cycle` (Alt+Tab), the Plasma
  desktops `desktop one` … `desktop ten` (number WORDS: vosk transcribes
  digits as words) with `next desktop`/`previous desktop` and their aliases
  `desktop next`/`desktop previous`/`desktop back`, the app chords
  `save`/`find`/`new tab`, tab switching `previous tab` with the alias
  `cycle tab` (Ctrl+Tab) / `next tab` (Ctrl+Shift+Tab) — owner-convention
  pair, the inverse of the browser default, ruled after field drills — and
  `tab right`/`tab left` (Ctrl+Next/Ctrl+Prior), `show overview`, `lock`,
  `open console`, and the three verb entries `click <name>`,
  `focus on <name>` and `what can I click` (aliases `what can you click`,
  `list clickable`). No map file = commands off.
- **Named activation (VS-24):** `click ok`, `focus on url bar` and
  `what can I click` work on the FOCUSED APP'S accessibility tree
  (`src/voicectl/atspi.py`) instead of on keys: the name is resolved against
  the app's interactive elements and that element's own action is fired, so
  one phrase works in Qt, GTK and browser trees alike and the door is the
  same under kwin_x11 and kwin_wayland (the tree is session-bus D-Bus).
  Resolution is a deterministic ladder — exact name, exact normalized
  (so `save as` finds `Save As…`), name-prefix, all-words-in-name, then
  difflib at 0.8 — over one walk capped at 1500 nodes / 1.5 s, with
  `[atspi].aliases` bridging what people say to what toolkits name
  (`address bar` → `url bar` …). The walk visits children in the toolkit's own
  order, so a browser's tab strip and toolbars are in the pool before the web
  page behind them, and a window holding a document gets 6000 nodes / 3 s
  instead — that is what makes `click <tab>`, `click home` and the hamburger
  menu work in Firefox at all. Whether a window hosts a web page is not
  guessed up front by a separate hunt — the walk itself decides: the first
  on-screen `document` node it reaches raises that walk's allowance from
  1,500 to 6,000 nodes, and a document nobody can see (a background tab)
  is pruned without buying room for it. A role read that raises is counted
  in the capture (`role_read_errors`), never skipped in silence. The window
  is picked, not guessed: a program
  reaches the bus as several application nodes and, inside each one, several
  frames, and only those whose state set says `active`/`focused` are walked —
  a background window's widgets are never pooled, listed or clicked. Where no
  state is readable — which is exactly what Firefox frames do here — the window
  KWin says is active decides: only the frames whose names match that caption
  are walked, and a caption that matches none of them (the window renamed
  itself since the last focus change) is re-read from KWin once before the walk
  falls back to every window, so a name living in two of them is reported as an
  ambiguity instead of being guessed. The capture carries both answers per
  window (`title`: matched / no-match / no-title) — and when the client library
  does not expose its state constants at all, it says `states_api: unknown`
  rather than pretending no window is active. Being on the focused window is
  still not being on the screen: a `document` whose state set lacks
  SHOWING+VISIBLE — a browser tab the speaker is not looking at — is never
  descended into, and a menu that is not showing keeps only its own node (the
  named menu-bar entry a click can open), never its unrealized items. Where a
  toolkit publishes no states, the component extents decide (zero area is not
  on screen), and with neither signal the walk keeps everything it always kept;
  the capture says what was dropped (`prune`) and which signal judged the walk
  (`gate`).
  Exactly one element fires; several print the candidates and fire nothing;
  none reports and says to ask `what can I click`. Nothing fires without a name,
  `SetFocus` is never
  chosen as a click, and the destructive-name blocklist (delete / remove /
  empty trash / close / quit / force / kill / format / shutdown / restart /
  log out / clear / revert / cancel …, extendable with
  `[atspi].extra_destructive`) refuses both the element and the action
  before any D-Bus call. One skip (VS-46, owner ruling 2026-12-08): the
  spoken phrase **`click tab <name>`** names the target kind, so for a
  **page tab** it consults no name blocklist at all — a tab titled "...close
  to your users" switches. A **bare** `click <name>` resolving to the same
  tab stays refused until the VS-68 confirmation lane replaces refusal with
  confirm; the action-name guard applies to every request. The accessibility client
  library never runs in the
  daemon itself: the walk and the activation happen in a child process
  (`src/voicectl/atspi_host.py`, one JSON object per line over a pipe), because
  libatspi 2.58.9 aborts on this box — measured as a double-free core dump in
  `_atspi_dbus_handle_event` during a walk — and a child the daemon restarts
  turns that crash into one failed utterance instead of a dead session. Startup
  writes `org.a11y.Status IsEnabled=true`
  once (required on this box's at-spi2 2.58.9 — `tests/bench/ATSPI-PROBE.md`), logs
  the accessibility-bus address it resolved, and
  a Chromium-family tree is poked once with `getAttributes` and re-walked.
  An app that was already running when the accessibility bus last restarted
  stays invisible forever (VS-50): when a capture's header shows no candidates
  and its `bus_apps` list lacks the app, the fix is relaunching the app.
  Accepted tradeoff: dictation that STARTS with `click` is a command
  ("click the link in the mail" tries to click "the link") — a wrong guess
  fires nothing and is reported like any failed command, never pasted.
  The spoken name is never logged (it is transcript content); the reports
  quote the app's element names. A recorded node dump replays through
  `.venv/bin/python tests/bench/atspi_dump.py <dump>`; the resolver is pinned by
  `tests/test_atspi.py`, findings in `tests/bench/ATSPI-STATES.md`.
- **Vosk command gate:** live sessions with a non-empty command map arm a
  second, routing-only decoder. Its grammar is the full command map (every
  `say` and `also` phrase + `[unk]`), it decodes each segment's ±0.5 s
  *continuous* cleaned context slice, and its transcript decides routing
  only: a decode
  matching a map phrase exactly (after normalization) or fuzzily
  (`difflib` ratio ≥ 0.7) fires that command instead of reaching parakeet,
  and any decode that matched nothing is dropped without ever being pasted.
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
  A verb entry (`args = true`) gains nothing from the gate and needs nothing
  from it: `click ok` is not a map phrase, so the gate drops it and the full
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
  `tests/audio/pagedown-noisy-raw/` (rebuild the slices with
  `tests/audio/make_fixtures.py`, checked by `tests/test_gate.py`). A missing
  vosk model or module degrades to router-only with one startup line —
  dictation never depends on the gate.
- **Energy rescue (`[commands]`, HS-76.18, trial):** the VAD misses
  isolated 100–200 ms words ("up") entirely — no onset at any threshold —
  and audio cleanup attenuates them further, so an energy catcher
  (`src/voicectl/rescue.py`) taps the **raw pre-denoise** mic frames (the
  debug tee's tap point; VAD/ASR stay on the cleaned stream) and finds
  floor-relative bursts: per-frame RMS dBFS, floor = p20 of a rolling 30 s
  window, no decision during a 2 s warmup, a burst opens at floor +
  `rescue_min_snr_db` and closes after ~250 ms below; bursts over 2.5 s are
  treated as dictation and dropped. A completed burst is rescued only if no
  VAD-emitted segment's window overlaps it, and the guard runs both ways: a
  command the rescue fires also records the audio it consumed, so the VAD's
  later segment for that same word (it always closes ~0.5 s after the
  rescue fires) is skipped outright — one utterance, one command, no text
  paste after the scroll. A fired candidate's `rescue_burst` event in
  `events.jsonl` carries `held_s` and `released_by`, so the offer hold
  (≥ `rescue_offer_delay_s` of audio, never while the VAD still owns the
  audio) is
  auditable from the logs. Then it goes
  through the command gate and **nothing else**: a match fires the command
  exactly like a normal gate hit; a miss, `[unk]`, empty decode or gate
  error drops the candidate silently — rescue never transcribes, never
  pastes text, never persists audio, and logs count-only events (the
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
  (noise-floor gate + ratio-preserving AGC, `src/voicectl/denoise.py`)
  between the mic frames and the live pipeline: the VAD and the command
  gate see the cleaned audio, so quiet speech opens segments and short
  commands decode better. Default **off**; `[denoise] enabled = true` +
  optional `agc_target_dbfs` (clamped −24..−6, default −14.0), and a
  restart is needed — the table is read at startup. The debug tee keeps
  recording RAW either way. Measured on the owner's quiet control session:
  ~4 dB noise-floor cut, speech level +8 dB, speech peaks untouched,
  3.9–5.6 ms CPU per 160 ms frame (`tests/bench/results/
  audio-cleanup-2026-11-24.md`).
- **Debug mode (HS-76.8):** `--debug` or `[debug] enabled = true` captures
  full evidence per session under `debug-captures/` (`VOICECTL_DEBUG_DIR`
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
  `.venv/bin/python -m voicectl.missed_speech_audit debug-captures/session-<ts>`
  replays the session WAV through the production energy rescuer
  (percentile-noise floor + SNR margin) and ranks the bursts that carry
  **no** VAD event as CANDIDATE missed-speech clues with exact slice
  coordinates — a quiet room makes most top-ranked candidates speech, but
  candidates include thumps and blips, so a candidate becomes a fact only
  when you hear it. Off = the default:
  no directory, no behavior change. On, the files contain everything said
  while a session was open — the only place transcripts are ever written,
  and only by this opt-in. Nothing is auto-deleted: keepers get copied to
  safety as fixtures, cleanup is `rm` by hand.
- Degraded boxes (no clipboard tool/DISPLAY) print transcripts to a TTY instead of
  pasting; transcripts are never logged or persisted (the opt-in debug
  capture above is the only exception).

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
session bus. No device permissions, no shell, nothing setuid — this is
the sanctioned Wayland path, and it works on X11 too.

The daemon always serves `org.voicectl.Activation` at `/Activation`,
whatever the source says. One method: `Toggle()` — it replies one
human-readable line, `armed`, `disarmed` or `refused: screen locked`.
It drives the same press/release pair a physical key press drives, so
the screen-lock gate refuses fail-closed and the tray and debug events
update exactly as with the listener. The tray icon's "Toggle voice input"
menu item runs the very same wrapper object (VS-38 — one brain for all
doors, physical gate synced). Two clients, same call:

```bash
qdbus-qt6 org.voicectl.Activation /Activation org.voicectl.Activation.Toggle
.venv/bin/python -m voicectl.daemon toggle    # prints "toggle: armed", exit 2 if no daemon
```

`qdbus-qt6` is Fedora's name for the Qt 6 qdbus (package `qt6-qttools`);
on other distros the binary is plain `qdbus`.

### Bind the key in KDE (Plasma 6.5)

Plasma 6 removed khotkeys and its Custom Shortcuts page. A command-bearing
global shortcut is now a `.desktop` file that kglobalacceld loads from
`~/.local/share/kglobalaccel/`, and the runner executes the `Exec` line
through the desktop-entry argument parser — NOT a shell. Pipes,
redirections and `&&` in a shortcut never work, so the command below is
deliberately plain argv.

1. Start the daemon, then check the call from a terminal: the qdbus line
   (or the `toggle` subcommand) above should print `armed`, then
   `disarmed`.
2. Run the installer:

   ```bash
   scripts/install-toggle-shortcut.sh          # undo: ... remove
   ```

   It writes only the kglobalacceld component
   `~/.local/share/kglobalaccel/voicectl-toggle.desktop` — our command,
   our file. The `Exec` line is plain argv because the runner is an
   argv parser, not a shell. The key itself belongs to
   `~/.config/kglobalshortcutsrc`, which is the Shortcuts KCM's property:
   bind it there in step 3 rather than scripting it (`kwriteconfig6`
   mangles the nested `[services][…]` group name — host-observed).

3. Log out and back in (kglobalacceld scans that directory when it
   starts), then System Settings → Shortcuts, search "voicectl", press
   Pause, Apply. One-time; the entry stays bound from then on.
4. Set `[ptt] source = "shortcut"` in `voicectl.toml` and restart the
   daemon — on X11 that retires the pynput listener, so a Pause press can
   only reach the one Toggle.

One Pause press arms, the next disarms; arming at a locked screen is
refused. `docs/voicectl.kshortcutsrc` is a best-effort hand-written
import for the same binding; read its header — the GUI path above is the
documented default.

Hold-to-talk needs the B5 pedal on any stack: no Plasma 6 global-shortcut
API reports key release, so the shortcut path — Wayland or X11 — is
toggle-only by design (hold is the physical-key state lane, X11 pynput or
the pedal).

## Ground rules (see AGENTS.md)

Open code + open weights only. GPL/AGPL welcome. No root/system installs in dev
(venv inside the repo; model weights on the offload disk — owner ruling 2026-11-05).
Nothing leaves the machine. No commits without explicit owner permission.

## License

AGPL-3.0-or-later — see `LICENSE`. Owner stance: copyleft is a feature.

Last reviewed against decision-33 (2026-12-15).
