# voicectl — Design Spec (normative)

Distills the locked design. Evidence, benchmarks, and alternatives-trimmed live in the
research record: `docs/voice-control-plan.md` (2026-11-02 passes).
Changes here require a changelog line at the bottom.

## Target platform

Fedora 44, KDE Plasma 6, **Wayland session** — primary (decision-13,
2026-11-29, owner ruling after the Fedora 44 upgrade moved the host to
kwin_wayland; hygiene check `loginctl show-session <id> -p Type`). Zen-class
x86-64, CPU-only ASR, PipeWire, Python 3.14. X11 (kwin_x11) = secondary
regression stack, same both-stacks rule; uinput + wl-clipboard are the
primary delivery pair (decision-6), xdotool/xclip the fallback.

## Process model

One user-level daemon (`systemd --user`) + tray icon (mode state, engine/profile picker,
activation toggle, kill switch = `wpctl` mute-all + daemon suspend). No root services,
no setuid, no kernel modules. Everything below runs in this one process (threads);
engines are resident in-process behind the `transcribe` boundary (B1 measured 1 s cold
— no subprocess tax).

## Pipeline

1. **Wake:** **toggle — voice detection**, the only trigger (owner ruling
   2026-11-26; activation source switch `[ptt].source` since VS-33
   2026-11-27: `listener` = passive Xlib/pynput listener (X11 only),
   `shortcut` = the desktop's global shortcut calls the daemon's
   org.voicectl.Activation.Toggle() on the session bus — the Wayland door,
   listener never built; a third door since VS-38: the tray icon's
   "Toggle voice input" menu item — every door shares the ONE brain whose
   state is read from the live session (session_open predicate, no
   per-door bit) and syncs the key's gate after any non-physical toggle;
   either way one press arms, Silero VAD gates
   each utterance, a second press disarms; push-to-talk `hold` retired the
   same day by decision-7 — see changelog) · **hot-mic**
   (parked design idea, quiet room): mic live,
   Silero VAD v5 gates utterances (≈0.8 s trailing silence, 60 s cap);
   dictation behind a spoken wake prefix; commands matched on the grammar lane.
2. **Capture:** `pw-record` → 16 kHz mono s16le. Non-live: tmpfs wav, hard caps,
   never persisted. Live (HS-76.5, `[ptt] live` default): stdout pipe, no file at
   all, session length unbounded.
3. **Segment:** VAD segments 5–15 s (long audio = segment+stitch; unsegmented
   >15 s passes degrade). Live mode: streaming Silero segmentation — an utterance
   closes after `[ptt] end_silence_s` (1.5 s default, clamp 0.8–3.0) of trailing
   silence and goes straight to ASR+paste (one ordered paste worker); 15 s =
   per-segment force-end. Release only flushes the tail.
4. **ASR server:** resident in the daemon process (warm `get_engine()` at start),
   engines behind one `transcribe(wav|raw16k) -> text` boundary
   (`src/voicectl/stt/`, shipped 2026-11-23; profiles in `voicectl.toml`):
   - **parakeet-unified-en-0.6b int8** (ONNX/sherpa) — prose default. B1-measured:
     WER med 0.00 / mean 0.086, RTF 0.021, cold 1.05 s on the owner corpus.
     (tdt-0.6b-v3 = multilingual export, worse: mean 0.152. ctc-1.1b = older, worse
     AND slower: mean 0.214, RTF 0.069, cold 4.4 s — no bigger/better exists here.)
   - **faster-whisper large-v3-turbo int8** — equal-accuracy swap, no prompt: the
     glossary `initial_prompt` lane was retired 2026-11-26 (decision-5). Equal WER
     (mean 0.087) but RTF 0.677 — second-pass, never the core; glossary wins were
     tail-only and the prompt can echo back as fake dictation (measured 2026-11-23;
     VS-10 obsoleted by the ruling).
   - **sherpa-onnx KWS (streaming keywords)** — exact-phrase command lane. Chosen on
     hit/miss-path proofs; the planned Vosk A/B was cancelled by owner ruling
     (2026-11-23, no further recordings) — trigger tuning lands in B2 acceptance.
   - ~~Moonshine v2 streaming~~ rejected at B1 (WER mean 0.19–0.21, cold 25–47 s).
   Threads pinned 4–8 away from GPU-server cores (`cpus` profile key). Stack ~1–2 GB
   resident (parakeet ~0.5 GB; whisper pass +0.4 GB when active).
   **B4 streaming partials** attach as a `stream()` entry point on the same registry
   (unified-en is a non-streaming export — streaming lane = future model pick).
5. **Router:** exact-phrase match against versioned, sha256-audited TOML map
   (`grammar/`); match → named action; no match → dictation path. No LLM in execution.
6. **Executors (X11, zero privilege):** `keys` (xdotool; **per-app-class keymaps** —
   Konsole `Shift+Prior` vs browser `Prior`), `text` (clipboard via the
   session-specific tool — xclip on X11, wl-copy ≥ 2.2 on Wayland, chosen once
   at startup and logged — plus one synthetic paste
   chord, resolved per app by the focused window's app identity (VS-36): the
   `voicectl-identity` KWin script pushes KWin's own id on every activation
   and at load time — loaded from the repo by the daemon at every start,
   nothing installed on disk, KWin never reconfigured (owner ruling
   2026-11-27) — lower-cased WM_CLASS class on X11, app_id on Wayland —
   and tables resolve
   exact-id-then-reverse-DNS-short-name, so one entry `konsole` hits on both
   stacks — terminals swallow
   Ctrl+V, so the built-in table maps Konsole to Ctrl+Shift+V — plus clipboard
   save/restore; on the uinput backend the chord itself rides the virtual
   keyboard, so dictation is compositor-agnostic end to end),
   `kde` (kglobalaccel `invokeShortcut` via qdbus6/qdbus,
   component+internal-name addressing), `launch` (`systemd-run --user`).
   `[delivery].backend = "xdotool" | "uinput"` switches the `keys` door:
   uinput (`src/voicectl/uinput.py`, stdlib ctypes) injects through a virtual
   keyboard every compositor sees — the Wayland-surviving path, uaccess-gated,
   and it reaches the screen locker too, which makes the VS-13 lock guard the
   mitigation, not an option. `kde`/`launch` never touch the backend.
   v1 verbs: page/scroll, overview, grid
   view, switch window, desktop next/prev, move window to desktop
   <number>, press <key>, launch <app>, media.
7. **Feedback:** `spd-say` one word / plasma notification.

**v1.5:** AT-SPI menu-bar lane (`pyatspi`, `doAction` on menu items — app-agnostic,
keymap-free; Qt bridge flags; Plasma QML tree is weak — don't plan against it).
**Later:** qutebrowser `:hint` numbers (browser-owned hints, zero overlay). **Rejected:**
screen grids (slow).

## Command map contract

Row = `phrase(s) -> executor -> args -> confirmation`. The map is the attack surface:
human-readable, versioned, reviewed like a script. Wake-prefix + mode announcements per
EasySpeak's anti-injection pattern.

Executors: `keys` (xdotool / uinput), `kde` (kglobalaccel), `launch`
(systemd-run), `atspi` (VS-24 — the focused app's accessibility tree; `target`
is the sub-command `click`/`focus`/`list`). The seventh action, `mode`
(VS-4.4), is daemon-owned: `deliver()` intercepts it before `executors.run`
— which raises on the action by contract, so a router without the intercept
can never fall through to `launch` — and `target` is one of
`command|default|dictation`. `also = [...]` adds first-class
phrases to one entry; `args = true` makes the phrase a verb and captures the
rest of the utterance as its argument (`click save as` → `save as`). Exact
whole-utterance matches keep priority over every verb prefix, so a static
phrase is never swallowed by a verb; the loader still refuses a phrase claimed
twice, and nothing is fuzzy at the routing layer. An entry may add
`confirm = true` to require a spoken confirmation before it fires (VS-68,
decision-23); a typed map row is reviewed, a spoken second word is not, so the
flag is for irreversible actions and is off by default. An `args = true` verb
is always treated as flagged, because its argument is free text.

The `atspi` lane's safety net is inside the executor: one element fires or none
does, and a dangerous name is checked before any D-Bus call. The list is split
into two tiers (decision-23). Tier 2 (delete/close/quit/trash/…, extended by
`[atspi].extra_destructive`) arms the confirmation lane instead of firing: the
overlay panel names the action, the target and both gestures, `yes` or the
phrase shown on the panel presses the stored element, `no` or any other
utterance cancels, an unanswered arm expires, and `[exec] confirm = "off"`
lowers tier 2 back to first-contact firing. Tier 3 (shutdown, restart, reboot,
log out/off, format, erase, empty trash, force) stays refused on every path —
no config key reaches it, and the confirmation lane cannot lower it.

Router modes (VS-4.4, owner ruling 2026-12-13 — Windows Voice Access
parity): the three map phrases `command mode`, `default mode`, `dictation
mode` (plus their `switch to <name>` aliases) are reserved commands —
recognized from every mode and never passed through as text.
`command mode`: a map miss is LOGGED ONLY — never typed, never pasted, no
overview keystroke either (the hands-free-browsing safety mode).
`default mode`: hit fires, miss pastes — the shipped route, and the mode at
every daemon start (a restart can never come up silent). `dictation mode`:
the router is off, every utterance becomes literal text, map phrases and
verb arguments included. A switch takes a live confirmation arm down
(decision-23's rule, named). The mode is daemon-local state (`RouterMode`
holder, deliberately never bare `mode`); the live command gate routes only
the switch phrases while dictation mode holds, so transcription keeps the
words as heard; the tray tooltip names the current mode.

## Safety invariants

Transcripts: non-persistent, non-logged, non-networked. Mic muted outside sessions.
Tray = honest capture state. Kill switch one hotkey away. No credential entry via voice.
No destructive verbs (no `delete`/`confirm` verbs) in v1 maps without a spoken
confirmation: tier-2 names arm first (VS-68), tier-3 names never fire by voice,
and a `confirm = true` row arms whatever its action is.

## Confirmation panel visuals (VS-68, VS-81)

The armed window paints a Breeze confirmation dialog (`scripts/ConfirmPanel.qml`,
mockup of record `docs/mockups/vs81-confirm-panel.html`): fixed 430 px,
screen-centered, radius 8, solid background, 1 px border. Head = Breeze warning
triangle + the bold action as the heading; one secondary detail line = the
target only; foot = "expires in N s"
left, two button-shaped affordances right (`Say “No”`, primary `Say “Yes”`, mic
glyph — pure paint, no MouseArea, the surface stays input-transparent); a 3 px
countdown bar on the bottom edge, Breeze blue shrinking to red for the last 3 s
(same rule as the timer text). Palette follows the desktop color scheme: the helper
resolves it once at startup (`QStyleHints.colorScheme()`, Qt >= 6.8, fallback dark)
and logs `overlay: theme <dark|light>`; dark window #31363b, light #eff0f1, primary
#3daee9. Owner ruling 2026-12-12: the dialog paints no alternative phrase and no
instructions — `title`, `gesture` and `cancel` stay in the payload unpainted (the
lane still answers `yes`, `no` and `confirm <label>`), and a click arm's target is
the app id alone.

## Mode-state toast (VS-88)

Every resting state the daemon can sit in names itself on screen for a moment:
the router mode after a switch, the mic after an arm or a disarm, the daemon
once at startup, and a microphone failure while one is live. `scripts/ModeToast.qml`
is a Breeze dialog card in the confirmation panel's exact language (same palettes,
430 px, radius 8, 34 px glyph column, 16 px bold heading, 13 px detail line) with
a microphone glyph instead of a warning triangle — and no color coding: the only
state signal is a diagonal slash across the glyph when the mic is off. The card
reports, it does not ask: no countdown, no affordances, input-transparent like the
panel, embedded in both stack windows (layer-shell / plain Qt). `toast.py` owns
every hold — 2.0 s for the mode and startup cards, 1.2 s for the
mic pair, 3.0 s for the failure card, re-shown at most once per 30 s — and hooks
ONLY the daemon's existing failure lanes (press refused, stream error, zero
frames, dead input); it detects nothing of its own. Payloads are seven fixed
strings, so the log line `overlay toast shown: <heading>` records which state
reached the compositor without ever carrying a word of speech. When the helper
cannot draw, the card costs itself, not the route. Stock Plasma OSD
(`org.kde.osdService.showText`) was evaluated and rejected: one line, global
hold, fixed pill shape (owner ruling 2026-12-13); its `showText` remains a
candidate fallback channel for the failure card only, as a follow-up.

## Milestones

- **B0** host facts via owner one-liners (session type record, `dnf` presence, mic source). **Done 2026-11-22** (`bench/results/hostfacts.md`).
- **B1** bench (this repo's `bench/`): WER on owner utterances incl. glossary terms,
  RTF, RAM, latency loop, 1-min segmented dictation, KWS/Vosk A/B, EasySpeak X11 smoke,
  AT-SPI verify (Accerciser). **Done 2026-11-23** as 18-take corpus + 6-engine run:
  `bench/results/asr.md` + `DECISION.md` (decision-322). Trimmed by scope ruling: no
  long-read/command-rep audio (owner: no further recordings) → no VAD-stitch or
  command-accuracy numbers; EasySpeak smoke and AT-SPI verify moved to B2/B5 lanes.
- **B2** daemon MVP: PTT → Parakeet → clipboard-paste; tray; hotkeys.
- **B3** command lane + hot-mic + map v1. **B4** streaming partials (glossary routing
  retired 2026-11-26 by decision-5). **B5** pedal (udev hwdb, owner-run) / Stream Deck.

## Runtime knob inventory (VS-97)

Every key the daemon reads, its shipped default (clamp where bounded), and the
failure it exists to control. Clamps and defaults are code truth
(`config.py` for `[ptt]`, `daemon.py` for `[exec]`/`[denoise]`/`[commands]`/
`[debug]`); this table names what goes wrong at the bounds so a knob change is
a reviewed act, like a command-map change.

Detection (segmentation and rescue):

| Knob | Default (clamp) | Failure it guards |
|---|---|---|
| `[ptt].mode` | `toggle` (only value) | anything else, incl. retired hold (push-to-talk), is a startup error — decision-7 |
| `[ptt].key` | `"pause"` | the trigger hotkey; a wrong name simply never arms — the tray shows armed state |
| `[ptt].source` | `"listener"` | `shortcut` routes the trigger through KGlobalAccel (Wayland); unknown value = startup error (decision-8) |
| `[ptt].live` | `true` (only value) | `false` = the retired end-paste batch mode, startup error — 2026-12-15 |
| `[ptt].end_silence_s` | `1.5` (0.8–3.0) | pause that closes a segment; lower splits sentences at commas, higher delays every paste |
| `[ptt].vad_threshold` | `0.5` (0.1–0.9) | Silero speech probability; higher misses quiet words (the rescue-lane class), lower turns breath into speech |
| `[ptt].preroll_s` | `1.0` (0.5–2.0) | raw audio kept before onset (HS-76.7); lower clips first words |
| `[ptt].min_speech_duration` | `0.10` (0.05–0.5) | speech-confirmation floor; higher drops isolated short words (VS-3.19 finding) |
| `[ptt].dynamic_end_silence` | `false` | off = static path above; on switches the close window by utterance class below |
| `[ptt].end_silence_short_s` | `0.5` (0.3–1.5) | close window for short utterances when dynamic is on (HS-76.16) |
| `[ptt].end_silence_long_s` | `1.5` (1.0–3.0) | close window for long utterances when dynamic is on |
| `[ptt].long_after_s` | `2.0` (0.5–5.0) | utterance-vs-command boundary (one rule: `decide.is_transcription_class`); wrong value holds commands as dictation or executes words |
| `[commands].energy_rescue` | `true` | HS-76.18 energy rescuer; off loses quiet tail words the VAD missed |
| `[commands].rescue_min_snr_db` | `8.0` (4.0–16.0) | rescue trigger SNR; lower admits noise bursts as speech |
| `[commands].rescue_offer_delay_s` | `0.5` (0.0–2.0) | wait before offering the rescue decode (decision-30); higher delays the fix |
| `[denoise].enabled` | `false` | optional AGC stage (HS-76.11); on trades CPU for fewer rescue rides in noisy rooms |
| `[denoise].agc_target_dbfs` | `-14.0` (−24…−6) | AGC target; louder amplifies room noise into the ASR |

Delivery (paste and confirmation):

| Knob | Default (clamp) | Failure it guards |
|---|---|---|
| `[exec].restore_ms` | `750` | clipboard-selection restore window after Ctrl+V; too short pastes a stale selection |
| `[exec].paste_keys` | `"ctrl+v"` | paste chord; `[exec].paste_keys_by_class` overrides per WM_CLASS |
| `[exec].paste_gate` | `"off"` | focus gate before pasting (focusgate); `[exec].paste_gate_allow` lists exempt classes |
| `[exec].confirm` | `"on"` | confirmation panel for destructive commands (VS-68) |
| `[exec].confirm_timeout_s` | `10.0` (floor 10) | panel auto-dismiss (decision-23) |
| `[exec].backend` | `"xdotool"` | delivery backend picker — the stack gate (`kdotool`/`kglobalaccel` on Wayland) |
| `[exec].command_map` | `grammar/commands.toml` | the command map the router loads (every edit reviewable as a diff) |
| `[debug].enabled` | `false` | rotating debug capture (HS-76.8); `[debug].chunk_s` `300` bounds crash loss to one chunk |
| `[atspi].enabled` | `true` | desktop-hints helper; `[atspi].extra_destructive` / `[atspi].aliases` extend action safety and names |

## Changelog

- 2026-11-02: spec distilled from locked design (Option A, own daemon; neru parked;
  grids rejected; AT-SPI v1.5 lane; engine set + modes as above).
- 2026-11-23: B1 results rewrite §4 engine set — parakeet-unified-en-0.6b default
  (measured), moonshine rejected, whisper.cpp→faster-whisper int8 glossary fallback,
  KWS command lane (Vosk A/B cancelled by owner ruling); boundary shipped
  (`src/voicectl/stt/`, resident in-daemon, profiles + pinning); B4 streaming noted
  as `stream()` entry on the same registry.
- 2026-11-23: HS-76.5 live segment-wise dictation shipped (`[ptt] live` = true
  default, `end_silence_s` 1.5 s clamp 0.8–3.0): pw-record stdout pipe + streaming
  StreamVad (`src/voicectl/vad.py`), per-segment paste worker in speech order,
  release = tail flush; the 15 s cap becomes the per-segment force-end, sessions
  unbounded. `live = false` keeps the pre-HS-76.5 clip-per-session path.
  Proof: `tests/test_live.py` (headless, synthetic PCM).
- 2026-11-23: HS-76.6 paste chord — the `text` executor picks the synthetic
  paste chord per paste from the focused window's WM_CLASS class
  (`[exec].paste_keys` global, `[exec].paste_keys_by_class` per-app overrides
  merged over the built-in seed `konsole = ctrl+shift+v`; terminals ignore
  Ctrl+V — Konsole silently swallowed dictation). Focus read live with
  python-xlib (pynput's own X backend; no new package); a failed query or an
  unknown class degrades to the global Ctrl+V. Chords parse-validated at
  startup like the [ptt] table. Proof: `tests/test_paste.py` (headless).
- 2026-11-23: HS-76.3 command router shipped — `deliver()` seam on every
  finished utterance (live worker + non-live path): exact normalized phrase
  in the audited map (`grammar/commands.toml` + `SHA256SUMS`, fail-closed at
  startup) → `executors.run` (keys/xdotool, kde/qdbus6→qdbus invokeShortcut,
  launch/systemd-run --user, argv-only, per-app `[command.in]` overrides);
  any miss → the paste path unchanged. A matched-but-failed command logs
  loudly and consumes the utterance — never an emit or paste fallback.
  Empty/absent map = commands off. Proof: `tests/test_grammar.py`,
  `tests/test_executors.py`, `tests/test_commands.py` (all headless).
- 2026-11-26: VS-13 screen-lock guard shipped + voice detection made the default
  input mode (decision-2): `lockgate.LockGate` polls logind `LockedHint` 1 Hz
  (2 s timeout, keep-last, 300 s staleness → unknown) as the single authoritative
  writer's value (kscreenlocker sets it before the greeter grabs; logind
  Lock/Unlock signals are requests, unusable), with an independent WM_CLASS veto
  (`kscreenlocker_greet`); fail-closed refusal at press, mid-session abort, and
  every delivery route before any keystroke or clipboard write; on a CONFIRMED
  locked→unlocked poll edge the daemon auto-resumes the voice-detection session
  it ended (owner ruling — the armed session is the resting state; user stops
  and the kill switch are never rearmed); `press`/`locked` debug events with
  orphan-events.jsonl so refusals cannot go silent; Ptt gate rolls back on a
  refused press and `engage_session()` keeps the toggle gate in sync.
  DEFAULT_MODE = "toggle". Proof: `tests/test_lockgate.py` (192 checks) + owner
  field drill on the host 2026-11-26 (decision-3).
- 2026-11-26: Whisper glossary (`initial_prompt`) lane retired by owner ruling
  (decision-5): corpus-level WER tied parakeet (0.087 vs 0.086) at 32x the compute,
  glossary wins were tail-only, and the prompt can echo back as fake dictation —
  measured here 2026-11-23 (bench/results/page-down-tuning-2026-11-23.md), reported
  upstream (openai/whisper#1150, WhisperLive#278). `[stt].glossary`, the Profile
  plumbing, and the whisper `initial_prompt` call are removed; no echo filter ships
  (engine-specific output guards rejected); whisper stays registered prompt-free;
  VS-10 obsoleted. B4 reduces to streaming partials.
- 2026-11-26: Wayland migration rulings (decision-6, owner): key injection =
  uinput under a single `uaccess` udev rule (seat-scoped write door only; no
  `input` group, no evdev keyboard read; installer `scripts/install-uinput-rule.sh`);
  activation = KDE-bound Pause shortcut → voicectl toggle entry (press-only;
  hold-mode lives with the B5 pedal — no Plasma 6 shortcut API reports key
  release); clipboard = runtime per-stack backend (`XDG_SESSION_TYPE`: xclip vs
  wl-copy ≥ 2.3.0); screen capture (ScreenShot2/OCR targeting tier) dropped
  from the plan — no-a11y apps unsupported. Cards: keys backend on VS-14,
  new m-0 clipboard-switch and bound-activation cards.
- 2026-11-26: Push-to-talk (`hold`) retired by owner ruling (decision-7):
  the gap audits show neither Windows Voice Access nor macOS Voice Control
  offers hold — toggle is the parity model — and no Plasma 6 shortcut can
  carry release anyway (decision-6). Migration end state = toggle-only; a
  retirement card runs FIRST in the migration (owner ordering — it shrinks
  the single-mode surface for the bound-activation card; toggle-on-X11
  survives via pynput, so removal never strands the stack) and removes the
  hold paths from config/docs/code; historical cards and research records
  keep their wording. A hotword wake lane (Windows-VA sleep-state style)
  added as a separate optional card — its always-open mic conflicts with
  privacy invariant #3, so it carries an invariant-amendment precondition.
- 2026-11-26: VS-14 key delivery backend shipped — `src/voicectl/uinput.py`,
  a stdlib-ctypes uinput virtual keyboard (KEYCODES table covering the whole
  live map vocabulary incl. media keys and chords; event-batch send proven
  byte-exact headless via an injected pipe fd) behind
  `[delivery].backend = "xdotool" | "uinput"` (daemon `delivery_backend`,
  unknown value fails startup like `[ptt].mode`). Default stays `xdotool`
  until the host runs `scripts/install-uinput-rule.sh`; flip to `uinput` at
  the Wayland cutover. The `keys` executor routes the per-app-resolved chord
  through the selected backend; `kde`/`launch` never touch it. No python-evdev
  dependency (host install unverified; stdlib-first).
- 2026-11-26: VS-32 clipboard seam shipped — the dictation clipboard tool is
  chosen once at startup from `XDG_SESSION_TYPE` (`clipboard_tool()`: x11 ->
  xclip, wayland -> wl-copy >= 2.3.0 else the paste route is DISABLED with a
  visible install message, unknown -> xclip + warning) and named in one
  startup line. wl backend: `wl-paste -n` / `wl-copy -t text/plain` (`-p`
  for PRIMARY, keeping the save/restore invariant; wl-copy's default
  both-selections write is documented in `_wl_argv`). With the uinput backend
  the paste chord and overview typing ride the VS-14 virtual keyboard
  (`send_chord`, `type_text` with honest unicode skip counts) — pynput and
  `xdotool type` stay the X11 paths, unchanged. No Wayland live drill
  (owner ruling: acceptance = X11 no-regression; Wayland bugs get filed at
  cutover). Wayland app-identity (WM_CLASS via xprop is dead there) moved to
  VS-36.
- 2026-11-26: VS-36 app identity shipped — per-app key tables (paste chords,
  per-app command targets) now resolve against a PUSHED window identity, one
  mechanism on kwin_x11 and kwin_wayland. The DBus pull an earlier plan
  assumed never existed: `org.kde.KWin /KWin` has no active-window method or
  signal in any release — both questions source-verified against KWin v6.5.0
  and committed as evidence (`docs/research/kwin-identity-api.md` §Q1-Q2,
  `docs/research/kwin-push-mechanisms.md` §1.4, §5). Push mechanism: the
  daemon self-installs the `voicectl-identity` KWin JS package into
  `~/.local/share/kwin/scripts/` and enables it via
  `kwriteconfig6 --file kwinrc --group Plugins --key
  "voicectl-identityEnabled" true` (group/key casing pinned at
  scripting.cpp:709,720 v6.5.0), then pokes `org.kde.KWin /KWin reconfigure`;
  on `workspace.windowActivated` the script pushes
  `desktopFileName || resourceClass` via `callDBus` to
  `org.voicectl.Identity /Identity org.voicectl.Identity.Set(s)`, which the
  daemon owns (dbus-fast; a silent-drop asyncCall, so a dead daemon costs
  nothing and the next activation re-pushes). Owner rulings: deployment
  option 1 — self-install at startup, no manual step, with
  `install-kwin-script` / `uninstall-kwin-script` CLI subcommands;
  dbus-fast approved as the one new dependency; keep-last — a null activation
  or an empty Set never clears the cached identity. `python-xlib`'s
  focused_window_class is deleted (X11-only pull); the name now returns the
  cached lower-cased push, so Konsole still matches its chord on X11 (exact
  WM_CLASS class) and on Wayland (app_id short name). KWin (re)start: a
  NameOwnerChanged watch clears the cache and re-verifies the install —
  KWin reloads the enabled script itself (configChanged -> Scripting::start,
  scripting.cpp:637). Proof: `tests/test_identity.py` (units + a
  dbus-run-session transport test that reads the four callDBus literals from
  the JS asset and issues exactly that call; asset/contract drift fails it).
- 2026-11-27: VS-36 v3 — the identity script's deployment and activation
  rebuilt around ONE ruling: never reconfigure KWin, and install nothing
  on disk. `reconfigure` was host-proven (window uuid + pid stable across a
  manual call, so no KWin restart; Alt+Tab recency lost between) to wreck
  the session through an upstream bug: slotReconfigure -> evaluateWindowRules
  per window -> applyWindowRules (window.cpp:4379-4382) re-applies
  unconditionally -> setOnActivities calls updateActivities even when the
  list did not change (the guard at window.cpp:3207 covers
  doSetOnActivities only, the :3214 call is outside it) -> updateActivities
  does focusChain()->update(this, MakeFirst) per window (window.cpp:3251)
  — the whole Alt+Tab MRU chain rewritten into management order
  (docs/research/kwin-finegrained-load.md §7; the black flicker is
  decoration-suspect, DecorationBridge::reconfigure, unproven).
  Replacement (finegrained §8): `/Scripting` only — unloadScript (reply
  ignored) -> loadScript <ABS repo main.js> -> /Scripting/Script<N> run.
  Owner ruling 2026-11-27 extends this to persistence itself: nothing is
  staged under ~/.local/share, no metadata.json requirement, no kwinrc
  [Plugins] key — KWin never re-reads an external [Plugins] write without
  a reconfigure (kwin-reconfigure-scope §1), a persisted script outliving
  the daemon only pushes into a void (no bus name owner => silent drop),
  and KWin restarts are watched via NameOwnerChanged. So kwinscript.py
  ensure_loaded() reloads `src/voicectl/kwin_script/main.js` from the repo
  at every daemon start (running content == repo content, always) and the
  kwriteconfig6 dependency is retired. The launch-focus gap ("no identity
  until first activation change") closes at the source: main.js pushes
  workspace.activeWindow once at load time (global bound before body
  eval, scripting.cpp:229-231), and the fresh per-start load makes that
  push the daemon-start refresh; the daemon starts identity.Service
  BEFORE loading (a push with no name owner is silently dropped).
  `identity-probe` CLI: owns the bus name (refuses, exit 2, when a daemon
  holds it), injects a one-shot script that answers Set + Probe(uuid + tab
  + id) and prints what KWin reports. `install-kwin-script` = manual re-load,
  `uninstall-kwin-script` = unloadScript only. Status taxonomy: loaded /
  disabled: <why>. Proof: tests/test_identity.py greps every recorded
  subprocess argv — one mention of reconfigure, /Compositor, kwriteconfig
  or kreadconfig anywhere fails the suite; the fake-runner conversation
  pins ListNames->unload->load->run order and the -1 retry; the
  dbus-run-session peer serves the new Probe(s) member.
- 2026-11-27: VS-33 bound activation (`src/voicectl/activation.py`):
  org.voicectl.Activation /Activation `Toggle() -> s` served IN the daemon
  (identity.py's bus-thread pattern; no session bus = one log line, never
  fatal), handler = the daemon's own press/release closures through
  activation.make_toggle — lockgate fail-closed refusal, tray state and
  press/locked debug events are then press() internals, gate parity by
  construction; replies `armed` / `disarmed` / `refused: screen locked`
  so qdbus shows the state. Config `[ptt].source` = listener (default) |
  shortcut; shortcut => daemon.build_trigger builds NO Ptt (AC#2: one
  press, exactly one toggle), the service starts under both sources. CLI
  `toggle` subcommand: the same call with a `toggle: <state>` line, exit
  2 + visible reason when nothing answers — no engine, no config load.
  KDE binding (Plasma 6.5): no khotkeys Custom Shortcuts page anymore —
  a command shortcut is a .desktop under ~/.local/share/kglobalaccel
  executed through the desktop-entry argv parser (NOT a shell: pipes and
  redirections never work), bound in the Shortcuts KCM, stored by
  kglobalacceld in kglobalshortcutsrc (not kshortcutsrc); README carries
  the steps, docs/voicectl.kshortcutsrc is best-effort import only.
  Proof: tests/test_activation.py — dbus-run-session round trip (raw wire
  call + production client, refusal and error: replies, exactly-one
  callback per Toggle), the listener-skip seam, pynput-free headless
  import, and the no-daemon CLI walk (exit 2, no traceback).
- 2026-11-27: VS-38 tray menu toggle (owner request: a mouse door beside
  the D-Bus one, never trusting one binding alone). The tray's right-click
  menu carries "Toggle voice input" above the kill item (`tray.py`,
  `Tray(name, on_kill, on_toggle=None)`; handler on the tray loop thread,
  result one stderr line, a raise is one visible line and the tray stays
  up — `_fire_kill`'s honesty shape; the no-bus fallback backend has no
  menu at all). ONE toggle brain, no per-door bit: `make_toggle` now takes
  a `session_open` predicate and keeps no state — the decision reads live
  session reality (`LiveSession.is_open`, the same reader gate press()
  uses; non-live: the session dict's rec slot), so a session the physical
  key opened is stopped by the next menu click and vice versa (the old
  internal flag was a second brain that no-op'd "armed" against a
  key-opened session). `daemon.build_synced_toggle` wraps it:
  ARMED → `Ptt.engage_session()`, DISARMED/REFUSED → `disarm()` — the
  physical door's `_active` auto-repeat gate stays honest after any
  non-physical toggle, same two seams the VS-13 guard uses; no try/except
  (pure flag sets) and no sync on a raise (nothing definite to sync to).
  run() builds the wrapper ONCE and feeds the same object to the
  activation Service and the tray — so the tray starts after the
  press/release closures now (set_state reads parts["tray"] at call time,
  nothing before needed it). Proof: tests/test_tray.py (injected fake
  pystray: both items in order, kill stays default, handler fires once
  and survives a raising on_toggle, fallback --test-toggle walk) and
  tests/test_activation.py re-pinned (predicate adapter incl. a raising
  predicate answering error: over a live dbus-run-session bus, the
  gate-sync seam headless, text pins: exactly one make_toggle call site
  feeding both doors).
- 2026-11-27: Wayland PORTING CLOSED by owner ruling (decision-9): the
 stack-coverage pieces (bound activation VS-33/tray VS-38, uinput keys
 VS-14, session-aware clipboard VS-32, pushed identity VS-36) are all
 shipped; the owner stays on X11 and the cutover drill waits for the
 first Wayland session (then: drill, file bugs). Rule from today
 (AGENTS.md non-negotiable 7): every new feature works on both stacks
 or ships per-stack implementations behind a gate; pynput-style passive
 key listening is banned for new features; X11-only needs a recorded
 exception.
- 2026-11-27: AT-SPI coverage ruled (decision-10, VS-6 closed): trees read
 and actions fire on Qt/GTK/Gecko/Electron on the host (named 94–100% on
 main apps, web content included; data in `bench/results/atspi.md`).
 Contract: daemon writes `org.a11y.Status IsEnabled=true` at start and
 keeps an event-listening AT client (also VS-7's focus source);
 Chromium-family apps get a frame `getAttributes()` wake-poke before the
 first walk; no `QT_ACCESSIBILITY` wrapper. VS-24 names-first GO, VS-8.2
 overlay needs generated labels + region scoping, list-row clicks go via
 the Selection interface.
- 2026-11-28: VS-24 shipped — named activation on the accessibility bus:
  `click <name>`, `focus on <name>`, `what can I click` (`action = "atspi"`,
  `target` = click/focus/list) plus the grammar's first argument capture,
  `args = true`: a verb entry routes on a phrase prefix AFTER the exact
  match missed, so `press enter` stays the `enter` chord. New
  `src/voicectl/atspi.py` holds the whole lane (duck-typed pyatspi/gi
  backends copied from `bench/probe_atspi.py`, a 1500-node/1.5 s walk with
  the Chromium `getAttributes` poke, the deterministic name ladder +
  `[atspi].aliases`, the destructive-name blocklist, `IsEnabled` written at
  startup, `[atspi]` config); the executor reports in element names and
  never quotes the spoken argument. One program is one application node per
  window on the bus (three konsole, six dolphin rows measured), so the walk
  takes only the node whose own or frame state set carries `active`/`focused`
  — a name that lives in a background window is not clicked there; where no
  toolkit exposes those states, every same-named window is walked and a name
  found twice is an ambiguity, never a guess. Proof: `tests/test_atspi.py`
  (120 headless checks on a fake node tree), `bench/probe_atspi.py
  --dump-nodes` (records each window's title and state set, which is what
  settles how much of that preference is real per toolkit) +
  `bench/bench_atspi_resolve.py` for the host replay.
  Live-host proof (GTK/Qt/Firefox) is the owner's remaining step; the
  Selection-interface list rows stay VS-25.
- 2026-11-28: VS-24 debug trace (owner ruling: an atspi decision must be
  reconstructable from the opt-in capture, not from a bench run) — every
  named-activation command now writes one whitelisted `atspi` event and one
  `atspi-<sid>-<g>.jsonl` node dump (probe `--dump-nodes` schema, so it
  replays in `bench/bench_atspi_resolve.py`) into the same session directory:
  bus candidates with their states and the window pick reason, the picked
  frame, the resolution ladder run, the verdict and the fired action.
  `atspi.interactive`/`resolve` and the executor take a `trace` dict (pure
  data, no logging, results pinned identical with and without it); `DebugLog`
  gained `write_text()`, sessionless-safe like `event()`. Debug mode off
  writes nothing and the production stderr lines are unchanged.
- 2026-11-28: VS-24 browser fix, found in that capture's first real session:
  the walk visited a window's children backwards, so a capped Firefox walk put
  all 1500 nodes on web content and never offered the tab strip or toolbars
  (`click <tab>` was impossible, `click home` fired a citation link by fuzzy
  accident). Children are now visited in toolkit child-index order, a window
  whose tree holds a `document*` role walks under a measured 6000-node / 3 s
  allowance (`_CAP_DOCUMENT`: 1500 nodes cost 255-300 ms on the host), and
  `hamburger` / `hamburger menu` / `app menu` alias Firefox's "Open menu".
  `bench/probe_atspi.py` walks in the same order so a capture cannot lie about
  it again.
- 2026-11-28: VS-24 frame exclusivity (owner ruling): the active-window rule now
  applies INSIDE one application node, whose children are that program's
  frames. When any frame exposes `active`/`focused`, only the marked frames are
  walked — a background window's elements never reach the pool, the debug dump
  or a click, whatever the cap. All frames of a node are walked only when no
  state is readable anywhere (then a name in two frames is an ambiguity), or
  when the node itself is the marked one and no frame is, which leaves no finer
  signal. The debug trace gains `frames`: one row per window — name, states,
  `walked`, and reason `active-state` / `background` (not walked) /
  `no-states-fallback` — so a capture shows the frame choice, not just the
  picked one.
- 2026-11-28: VS-24 state-constant fix. Every node on the host read `states:[]`,
  Qt included: `PyAtspiBackend.states` looked `STATE_ACTIVE` & friends up on the
  pyatspi module INSIDE a per-constant `try`, so a build that keeps them
  elsewhere made every lookup raise and every read come back empty — silently,
  and every window rule degraded to walk-all. The four constants are now resolved
  once per client across `pyatspi` → `pyatspi.state` → the `Atspi` typelib
  through gi, a client with none logs one line, and the trace records
  `states_api` (`"unknown"` explains a capture where nothing has states). The
  probe carries the same resolution so its dumps cannot lie either.
- 2026-11-28: VS-24 AT-SPI subprocess isolation. The owner's daemon died of a
  SIGABRT double-free inside libatspi 2.58.9 (`_atspi_dbus_handle_event` during a
  role read; core dump analysed) — a native abort, uncatchable from Python, so a
  walk took the daemon, ASR and every key command with it. The client library now
  lives in a child process, `src/voicectl/atspi_host.py` (JSON-lines over
  stdin/stdout: `ping`, `ensure_enabled`, `interactive`, `activate`, `focus`),
  started lazily by `AtspiHub` as `sys.executable -m voicectl.atspi_host` and
  restarted once per request when it dies or stops answering within 10 s; the
  restart is named at most once per 30 s and counted in the trace
  (`helper_restarts`), and node handles stay in the child (the client gets ids).
  Public hub API, executor call sites, the debug capture's shape and every rule
  above are unchanged — they moved into the child, which is the only process that
  imports pyatspi or gi at runtime. An injected backend (tests) still walks
  in-process.
- 2026-11-28: VS-45 document hunt, deepened and made to speak. The owner's
  Firefox capture (session-20261127T182722) walked 1500 nodes and stopped
  `truncated: true` at ~225 ms on every command: the 6000-node document
  allowance never engaged, so no article link was ever reachable. Cause: the
  per-window hunt that sizes the walk looked only at the frame's first 16
  children, and a Gecko frame keeps `document web` one level below that — it
  answered False and said nothing about why, the same silence as the
  `STATE_`-constants bug. The hunt (`AtspiHub._scan_document`) now goes three
  levels down, 24 children per level, inside one budget of 800 role reads
  shared by that app's windows, and it answers in words: every window gets a
  `document: true/false` row in the capture, a hunt that could not finish adds
  `doc_scan_error` ("<Class>: <message>", or "scan budget exhausted (800 role
  reads)"), and the allowance decision moved into `_collect`, where the windows
  and the window-choice result are both known (the old pre-hunt could see
  neither). The pre-scan pass and `_DOCUMENT_SCAN_WINDOWS` are gone. The
  sidecar header also carries `states_api` (VS-45's other half: a capture full
  of `no-states-fallback` had no way to say whether the state-constant resolver
  found nothing or was never asked). Proof: `tests/test_atspi.py`.
- 2026-11-28: VS-43 the active window's title picks the window. Owner ruling:
  what the speaker cannot see is never interactable. The same capture (group
  g14) had two Firefox windows whose frames expose `states: []`, so the rule
  fell back to walk-all, both tabs merged into one pool, and `click` fired in
  the window nobody was looking at. The toolkit's own `active`/`focused` state
  still wins when it exists; when it does not, the window KWin says is active
  decides, matched by caption: `identity` keeps a second cache beside the
  identity, fed by `SetTitle(s)` from the same activation push
  (`kwin_script/main.js`), cleared with it on a KWin restart, and
  `AtspiHub.interactive(..., active_title=...)` walks only the frames whose
  names prefix-match it (frame names are truncated to 48 characters, so the
  shorter normalized string must be a prefix of the longer). A caption naming
  none of them is normal — KWin pushes on activation, a browser renames on
  every page load — so the hub re-reads it once per 30 s
  (`kwinscript.refresh_title`, the same one-shot injection as identity-probe;
  over the subprocess pipe the child reports `title: no-match` rows and the
  client re-asks once) and uses the fresh caption only if it really names one
  of those windows. No caption, or still no match: today's walk-all, with
  `title: matched|no-match|no-title` on every frame row so the capture explains
  itself. Proof: `tests/test_atspi.py`, `tests/test_atspi_host.py` (the wire
  handshake), `tests/test_identity.py`.
- 2026-11-27: VS-47 states fix + the VS-47 visibility gate. Every AT-SPI state
  read on the host returned empty (557/557 pool nodes, frames included) while
  `states_api` reported the constants resolved — because
  `PyAtspiBackend.states()` called `Accessible.getStates()`, then `queryState()`,
  and NEITHER EXISTS in the gi-based pyatspi 2.58.2 this box ships: the only
  state accessor is `get_state_set()` (aliased `getState()`); the `STATE_*`
  constants were always fine, which is why the trace looked healthy. Both names
  raised `AttributeError`, both were swallowed, so the window-preference rule
  silently degraded to walk-all for the whole life of the feature
  (`bench/ATSPI-STATES.md` has the live probe and the numbers). Fixed to the one
  real accessor with nothing caught, so a future rename raises into the reader
  instead of into silence — and the reader now tallies every read on the
  backend: once a walk has read states for 20+ nodes and not one answered, the
  hub logs it once per process (`atspi: every state read came back empty ...`),
  because an all-empty read is otherwise indistinguishable from a toolkit that
  publishes nothing. `bench/probe_atspi.py`, which duplicates the resolver, and
  `tests/fakepkg/pyatspi.py`, which had invented the phantom name and so hid the
  bug from every fake-tree test, speak the real surface now. With states
  finally readable, the same capture showed the other half of the problem: 14
  hidden-tab documents and 417 closed-menu rows among 4293 interactive nodes of
  one two-window Firefox dump (`bench/results/firefox-full.jsonl`), all pooled
  as if visible. Owner ruling: what the speaker cannot see is never
  interactable, so `_collect` gates two masses — a role starting `document` that
  does not report SHOWING+VISIBLE is not descended into at all, and a `menu`
  that is not showing keeps its own node (the named menu-bar entry a click
  opens) but none of its unrealized items, an unnamed parked context menu
  vanishing entirely. States first, component extents (`rect()` on both
  backends, zero area = hidden) where a toolkit publishes no states, and
  NEITHER signal means today's walk unchanged — with the counts and the signal
  in the trace (`prune`, `gate`) and in the debug capture header, because a
  gate that says nothing is a gate that is not working. Proof:
  `tests/test_atspi.py` (`t_visibility_gate`, `t_states_selftest`,
  `t_backend_rect`, rewritten `t_backend_states`).
- 2026-11-28: VS-49 bus observability + the orphaning lesson (owner ruling: if
  the owner can measure it and the logs cannot, that is a logging bug). An empty
  candidate list had been hiding two different failures — app absent from the
  accessibility bus vs present-but-unmatched — and only a manual host probe told
  them apart. Now a no-match walk traces `bus_apps` (every bus app with its child
  count, ghosts included, cap 40 + total) into the capture header; startup logs
  the resolved a11y bus address (`org.a11y.Bus GetAddress`); the failure speech
  gained the actual remedy. Operational truth measured on this host (VS-50 open):
  a Qt/GTK app that was running when the accessibility bus last restarted is
  invisible forever — fresh instances register, orphans never do — so "nothing
  clickable for X" with X missing from `bus_apps` means relaunch the app.
- 2026-11-28: decision-11 — voxtype mining (VS-12) closed research-bench (m-6).
  peteonrails/voxtype (MIT, local-first Linux dictation) read area by area into
  `docs/VOXTYPE-MINING.md`, every claim cited both sides. Six harvest candidates
  adopted-for-consideration: spoken-punctuation table on the dictation route,
  `[dictation] replacements` phrase map (the deterministic successor to the
  retired glossary prompt lane, decision-5), sha256-pinned model verification
  before atomic publish, a dead-input guard for silent captures, MPRIS
  pause/resume around dictation (resume only what we paused), and a
  `status --follow` JSON line for external panels. Rejected with the conflicting
  file named: every persisted artifact (voxtype ships history ON by default —
  direct conflict with no-transcript-persistence), cloud engines and the LLM
  post-process pipe (FOSS + no-LLM-in-execution invariants).
- 2026-11-28: VS-31 `move window to desktop <one..ten>` (split from VS-17).
  Mechanism facts verified against kdotool v0.3.0 + KWin sources, recorded here
  because they bite the next window op: kdotool's id space is KWin's internalId
  — a foreign X11 hex id is a SILENT no-op — so the active window is read with
  `kdotool getactivewindow` itself (runner seam, no X connection); and KWin's
  x11DesktopNumber is position+1 (virtualdesktops.cpp), so the spoken number
  passes verbatim, no xdotool 0-based shift. MOVE ONLY shipped (view stays put,
  Meta+Shift+Num muscle memory); follow-switch is one extra argv, pending the
  owner's stay-put/follow ruling. Map blessed (66 phrases, vocab 66/66, rescue
  matrix unchanged), `t_move_window` covers argv shape, live-resolver order,
  out-of-range/no-window failing loud.
- 2026-11-29: VS-60 — the Wayland clipboard floor drops 2.3.0 -> 2.2.0. The
 owner's Fedora 44 Wayland boot ran wl-clipboard 2.2.1^git20251124.e808203
 (dnf: already installed) while the VS-32 gate demanded >= 2.3.0, so
 clipboard_tool() disabled the dictation paste route on the one stack the
 host now runs. The floor was never justified against the pinned argv: the
 2.2.0 manpage documents -p/--primary and -t/--type for both tools and
 wl-paste -n predates 2.0; 2.3.0 (2026-03-22) adds only ext-data-control-v1
 and --sensitive (password-manager hint), neither invoked here — every flag
 _wl_argv emits exists since 2.2.0. Fedora 44, Debian trixie and Ubuntu
 resolute ship 2.2.1, so 2.2.0 is also the newest floor every target distro
 satisfies. Proof: `tests/test_paste.py` decision table re-pinned at 2.2.0
 and 2.1.9, plus the host's exact `wl-copy --version` string shape as the
 regression check; live proof = owner restart: startup line flips to
 `clipboard: wl-copy (wayland)` and dictation lands.
- 2026-11-29: decision-13 — Wayland-first. The Fedora 44 upgrade put the
owner's session on kwin_wayland (VS-60 fixed the paste route there the same
evening); the owner ruled Wayland the primary target and primary test
environment. X11 demotes to the secondary regression stack; the
both-stacks rule and decision-9 stand, the default flips. Consequences:
the VS-51 wayland VM clone is the default bench and the cutover drill
becomes routine; uinput+wl-copy are the no-opt-in primary delivery path;
the decision-6 uaccess rule is a standard install step. Guest naming
pinned tonight: on Fedora 43/44 `plasma.desktop` IS the Wayland session,
X11 is `plasmax11.desktop`, and X11 autologin needs sddm
`DisplayServer=x11` (rootless user-X has no Xwrap path).
- 2026-11-29: VM test bench recorded (decision-14, VS-51 closed): the agent-drivable
KDE bench is bare QEMU/KVM inside the dev container — qcow2 golden (Fedora 43, Plasma
versionlocked: upstream deletes the X11 session at 6.8), SeaBIOS + aio=threads (no
io_uring/pflash — snapshot-savevm constraints), QMP snapshot-save/load control plane,
SLIRP hostfwd SSH (:2201 x11 / :2202 wayland), linked per-stack clones, internal
snapshots for the break/revert loop. Owner-granted host prereqs (kvm group,
container_use_devices) per docs/VM-HOST-SETUP-PLAN.md. The audio-replay harness
(scripts/e2e_replay.py + fake pw-record) replayed a real debug session on the Wayland
guest: 75/75 deliver events, divergences only build skew — no defects. The functional
feature suite (versioned desktop state + deliver() text injection, no audio) continues
as VS-62 (+scenario subtasks); baseline re-recording deferred (VS-61 Low); parity drill
and VS-50 repro parked (VS-63/VS-64). Playbook: docs/VM-PLAYBOOK.md.
- 2026-11-29: the VS-45 hunt retires — the walk decides its own allowance (VS-62.2).
The VM gap-suite caught the pre-scan's death mode live: Firefox's frame lists 31
children, 25 collapsed menus first, and keeps `document web` under child ~26 — past
the pre-scan's 24-child breadth, so it answered `document: false` in silence and
every Firefox walk got 1500 nodes for a 3000-node page; the citations stayed
unreachable. Owner ruling: no second tree-model at all. `_scan_document`,
`_DOCUMENT_SCAN_CHILDREN` and `_DOCUMENT_SCAN_READS` are deleted; the walk pops
nodes in the sighted user's order already, so the first ON-SCREEN document node it
reaches raises that walk to `_CAP_DOCUMENT`/`_BUDGET_DOCUMENT` mid-stride — a
pruned (hidden-tab) document never buys the room. The frames-row `document` answer
now comes from the walk itself (background windows: null — unknown, not a False
never earned); role reads that raise are counted (`role_read_errors`, also in the
sidecar header), keeping VS-45's no-silent-False doctrine without any scan words.
Proof: `t_document_allowance` in `tests/test_atspi.py` pins the 31-children shape
and the hidden-tab contrast; the A2 VM scenario's `hunt-answered` is the live
regression test. Same owner ruling opened VS-66: showing|visible does not mean
inside the window's box — element-vs-box culling for all window kinds is the third
visibility axis, to be measured first (the corpus dump recorded no rects).
- 2026-11-30: decision-15 — off-view box culling ships (VS-66). The pool now keeps
only nodes whose component rect intersects the walked window's frame box — the box
read from AT-SPI itself (frame component extents), never KWin geometry, so the
daemon's coordinate space stays single-sourced; a failed box read culls nothing and
counts `boxes_unjudged`. The cull is counted (`prune.out_of_view`, `box` on the
frames row) and never silent: culled names stay commands (`click <off-view name>`
= verdict NONE + loud executor error; scrolled into view it FIRES — the a2 scroll
step). Floors re-derived live on the repo fixture, both stacks (walked 105-111,
pool 5-9, out_of_view 32-33): the 470-row bench dump of 2026-11-29 measures a
richer page that never existed in git — recorded dumps stay unit-fixture evidence,
scenario floors come from the 2026-11-30 measurement (provenance note in
bench/results/offview-2026-11-29.md). Guest screensaver/DPMS off + triple inhibit
joined the measurement contract: a blanked wayland session strips document
`showing` and silently fakes a thin tree (docs/VM-PLAYBOOK.md).
- 2026-11-30 (same day): decision-15 correction — the box verdict judges CLICKABLES
only, containers are never box-judged (VS-66.1). Live repro both stacks: scrolled,
Gecko reports Wikipedia's article wrapper section with lying extents
([0,-5113,1280,669], showing=false) while its links stay correct; the all-nodes gate
blackened the article at that container (pool 71→5, walked 269→66). VS-47's states
gate owns subtree cuts; geometry owns the fold. Floors are clickables-only now
(fixture top 3, scrolled wiki 51); a7 gained a live-Wikipedia regression leg — no
local page reproduces the lying rects (measured, seven wrapper variants).
- 2026-11-30: decision-16 — the tab-structure pool gate ships (VS-67). Hidden browser/file-manager
tabs pool as clickable when the toolkit lies: the live Dolphin repro (a8, 2026-11-30, wayland)
showed hidden-tab file cells reporting states (active,focused,showing,visible) AND an in-window
rect — both the VS-47 states axis and the decision-15 box axis are blind to that shape. The gate
judges structure instead: a `page tab list` with >=2 `page tab` children (the strip's own
Selection interface, nSelectedChildren == 1, is the only selection truth — Qt tab widgets expose
no `selected` state anywhere), and the stacked container is the strip-parent's child whose
child_count equals the role-filtered tab count, paired positionally page i <-> tab i. Judgement
runs at the CONTAINER's own pop (parent-strip peek over its first 4 children, cached per parent)
so the skip applies before any hidden page is ever pushed — order-blind by construction, because
Qt orders [container, strip] and Gecko [strip, container]: a first cut that registered at the
strip pop counted `off_tabs` while the DFS had already pooled the hidden tab's 500 rows (19:00
run: 2 file-a rows survived with off_tabs:1 — a counter can only be trusted next to a pool
assertion, which is why a8 gates the pool itself). No usable signal (no interface, 0 or 2
selected, no count-matching child — the latter audited after the walk as one `no-container` row)
counts `tabs_unjudged` and the walk proceeds unchanged: never a guess. Trace: `prune.off_tabs` /
`prune.tabs_unjudged`, `pages` rows (one per page, named by tab i, reason selected-tab/off-tab/
axis leg). Live both stacks (a8): 0 hidden-tab rows pooled, tab-switch by name then click there
FIRES, and the walk gets cheaper (Dolphin out_of_view 1002->536 — the hidden subtree is no
longer descended at all); Firefox stays the state gate's business — the axis honestly declines
there (`tabs_unjudged: 1` with its row) and the a-suite floors are unchanged.
- 2026-11-30: decision-17 — Selection-based activation ships (VS-25 increment 1): `click <name>`
on a named row that exposes no Action at all moves the parent list's Selection interface
(selectChild at the row's own index) and reports the fired lane by the pseudo-action name
"Selection" — one thing fired, it is named, the trace records `action: "Selection",
action_index: null`. Roles: list item, table cell, page tab — so `click <tab dir>` SWITCHES the
tab and the next click lands there (a8's tab-switch leg, both stacks). Press beats Selection
always: selection only replaces the old no-action ERROR site; the blocklist refuses destructive
names BEFORE any selection attempt; a failed selection raises (old message + "cannot be selected
via its list"), never falls back. The subprocess wire answers
{"ok":true,"action":"Selection","index":<child index>}. Measurement note for the doctrine:
selectChild SUCCEEDS on a hidden tab's list — the refusal of off-tab names is the decision-16
pool gate's job, not the toolkit's; past-fold names stay refused via decision-15 (a8 fold leg:
AMBIG/NONE, never fire). Remaining VS-25 scope: taskbar lane, "click item N" ordinals,
breadcrumb disambiguation.
- 2026-11-30 (same day): decision-17 increment 2 — click OPENS (VS-25.1). Live use showed
selectChild ADDs to the selection (consecutive Voice clicks accumulated a multi-selection) and
"selected but not opened" is half a click. The lane now clears the parent selection before
selecting (clear-raise = "could not clear", never an aborted select) and, on a `list item` only,
presses Return through the daemon's uinput keyboard — gated on CERTAINTY read back from the bus:
`selection_count == 1` (null/unreadable blocks, never a guessed 1) and the row took focus; skips
name their reason (`selection count unreadable` / `N items selected` / `row not focusable` /
`no keyboard`). page tab and table cell never receive Return. Trace + atspi debug event carry
selection_count/key/open_note (the debuglog event contract is strict — new event fields must
extend it AND ship a real-DebugLog leg, learned from the first live run's ValueError). Live
frictions pinned in a8: openers map 1-3 s ASYNC (cleanup must poll, never snapshot-diff),
xdg-mime defaults don't steer Dolphin's open same-session, and the opener holding focus steals
later phrase resolution (Kate's persisted recent-files menu items can match spoken names) —
scenario order is refusals-first. a8 PASS both stacks (43/43, 5 Vision screenshots).
- 2026-12-08: VS-7 shipped per decision-18, ladder corrected by the same-day
  ruling — `focusgate.FocusGate` runs the raw AT-SPI focus listener in the
  daemon's dbus-fast block (AddMatch + one RegisterEvent, keep-last verdict,
  freshness anchored on the identity activation push);
  `[exec] paste_gate = off|block` (default off) gates the dictation paste in
  `deliver()` — paste only on the EVIDENCE pair
  (`org.a11y.atspi.EditableText` interface + EDITABLE state; FOCUSED, not
  DEFUNCT/STALE/READ_ONLY), every unknown answers with one visible stderr
  line and no clipboard touch. Gecko quirk measured live: its StateChanged
  variant carries no object — the source rides on the signal's sender+path.
  LADDER CORRECTION (ruling 2026-12-08): decision-18's role allowlist
  {entry, text} contradicted its own AC "measured, never assumed" — the
  toolkits name one widget class four ways (Qt `text`, Gecko `entry`, GTK
  `text box`, Firefox URL bar `combo box`), so role names may not decide;
  `password text` and `terminal` still refuse before the evidence check,
  and `[exec] paste_gate_allow = [app-id, …]` (startup-validated, resolved
  like the paste-chord ids — exact lower-cased id then reverse-DNS short
  name) force-allows a listed app
  while the focused object reports FOCUSED — the Konsole terminal hatch
  pending the owner's final ruling. OWNER RULINGS THE SAME DAY close both
  loose ends: (A) paste-time focus RE-VERIFICATION — before check() allows,
  ONE GetState round trip on the cached source must show FOCUSED present
  and DEFUNCT/STALE absent; a raise/timeout/dead object refuses (this
  amends decision-18's "cache reads only, zero round trips at paste time"
  clause; the decision file stays as recorded, the delta lives here);
  (B) paste_gate_allow DEFAULTS to ["org.kde.konsole"] — konsole ships
  allowed, the caret-trusts-the-terminal stopgap (stray transcript lands
  on the prompt line; no Enter, nothing executes) until a better terminal
  mechanism is designed. Probe + 73 gate unit checks +
  `tests/e2e/scenarios/b13_paste_gate` (vision-verified, both stacks);
  per-app truth in bench/results/focus-gate-2026-12-08.md. The lane
  self-reports per the VM-PLAYBOOK doctrine (2026-12-08):
  "listening (RegisterEvent accepted)" at startup, a line naming any
  registration failure, the first focused event with its source and role,
  and one silence-watchdog line when a paste is refused after 30 s of zero
  events. The first-reported "gate hears nothing inside the e2e harness"
  proved a lifetime artifact, not bus routing: the inject run exited and
  dictated before the armed focus move landed; b13 now pads pacing between
  warm-up and dictation so focus moves land inside the listening window.
- 2026-12-08: decision-18 — the VS-7 paste gate's mechanism ruled (card restated,
 not yet implemented). Focus source: a raw AT-SPI D-Bus event listener in the
 daemon's existing dbus-fast bus block — one
 `RegisterEvent("object:state-changed:focused")` on `org.a11y.atspi.Registry`,
 keep-last `(bus, path)` cache fed by `Event.Object.StateChanged`, invalidated
 by the identity activation push; the
 editable verdict is three single-property reads of the event's source object
 (`GetRoleName`, `GetState`, `GetInterfaces`) run at focus-change time, never a
 walk. No libatspi/pyatspi in the lane: the event API is libatspi dispatch
 (GLib-main-loop bound) and `atspi_host` answers one request at a time, so a
 gate read there would queue pastes behind tree walks — the placement follows
 from process shape, not from the VS-42 bug (owner ruling: known bugs must not
 steer unrelated design). Policy `[exec] paste_gate = off|block`: while on,
 paste ONLY on a positive editable verdict; UNKNOWN (no event, stale cache, app
 off the a11y bus, query raise/timeout) refuses with a named reason — no caret,
 no paste is a security posture (background speech and misheard commands drop);
 the flag off is the escape hatch. Role `password text` refuses before the
 editable check (no-credential-entry invariant). The card's `ask` mode needs
 the confirmation popup, so its criteria move to VS-68 (new AC #5, same
 gesture/expiry rules). VS-7 AC #1 probe measures the open facts: per-toolkit
 focused-event emission, Konsole `terminal`-role editable truth, query latency.
- 2026-12-08 (same day, host test): VS-7 PARKED by owner ruling — host config runs
 `paste_gate = "off"`. Block mode works as specified on the host (named refusal
 reasons, clipboard untouched), but two false-refusal classes block daily use:
 Konsole has no editable evidence at all (the `paste_gate_allow` stopgap papers
 over it), and the Dolphin location bar refuses — AT-SPI reports the outer
 `combo box` as focused, with no `EditableText` on it, not the inner editable
 child. All code, tests and the both-stack b13 scenario stay merged; un-parking
 needs focused-combo-box child evidence and a real terminal mechanism.
- 2026-12-08: VS-46 shipped — the destructive-NAME blocklist guard is
  skipped only for the tab-qualified phrase `click tab <name>` landing on a
  page tab (owner ruling: the phrase names the target kind, so the
  Close-button risk the guard answers for is absent; `click tab` consults
  no name blocklist). Bare `click <name>` on a tab whose title contains a
  block word stays refused until the VS-68 confirmation lane replaces
  refusal with confirm; the action-name guard applies to every request,
  qualified or not.
- 2026-12-08: VS-53 shipped — dead-input guard. A live session whose every
  captured frame sat at digital silence (|sample| peak <= 4 over >= 1 s of
  audio) logs one `DEAD INPUT` line — frames, seconds, peak, and the
  `wpctl` source name — and writes a `dead_input` debug event; every other
  session shape is untouched (recorder-dead keeps its 0-frames line, any
  loud frame clears the verdict). Counts and device only: no audio, no
  transcript, no behavior change (owner ruling 2026-11-28, voxtype
  input_guard donor).
- 2026-12-08: VS-71 shipped — `space` command play/pauses the FOCUSED app
  (owner ruling after the VS-30 finding: keep keyboard parity, add the
  missing capability as its own command). One map entry (`say = "space"`,
  aliases `space bar`/`pause this`/`play this`, `action = keys`,
  `target = Space`), zero executor code: Space binds to no global shortcut,
  so KWin delivers it to the focused window and the app's own play/pause
  binding runs — focus-bound by construction, unlike the consumed
  `XF86AudioPlay` (decision-20). Real-daemon guest pilot ("space"/"pause
  this" over STT) and scenario `b14_space_toggle` PASS on both stacks:
  focused player pauses within 10 s, the unfocused player verifiably does
  not move (`b14_space_toggle-20261208T162152` wayland,
  `b14_space_toggle-20261208T162230` x11). Map counts 54 commands / 70
  phrases; `t_shipped_map` + `t_uinput` coverage updated; SHA256SUMS
  regenerated.
- 2026-12-08: VS-30 CLOSED not-a-bug (owner ruling, decision-20 supersedes
 decision-19; the same-day MPRIS-routing experiment is reverted, code back to
 the plain keysym). Voice "play"/"pause" was reported to reach the wrong
 player. Measurement with dbus-monitor attribution plus upstream sources
 shows the desktop, not the daemon, decides — identically for a physical key
 and an injected one (no device branch in KWin's key path; a raw uinput
 press reproduced the exact misroute): KWin's shortcut registry consumes
 `XF86AudioPlay` (a bound global shortcut never reaches the focused window),
 and kded's `MprisService` toggles the sticky last-played player
 (plasma-workspace `libkmpris` `Multiplexer::activePlayer` — window focus has
 no role by design). A physical keyboard behaves the same way once its
 last-played player differs from the focused one; the field reports came
 from voice media commands re-pointing that sticky player. Since the daemon
 already delivers exactly what the hardware delivers, keyboard parity is the
 shipped behavior (`grammar/commands.toml` keys → `XF86AudioPlay`, nothing
 else); a focused-window toggle is a separate usability ask (space-bar
 option piloted: focus-bound, zero routing code). Measurement and
 attribution tables stay in `bench/results/vs30-media-routing-2026-12-08.md`,
 including the flatpak service-name finding (`mpv.instance-<rand>`).
- 2026-12-08: VS-8.2 spike verdict GO (decision-21) — the hint overlay is a
  layer-shell surface drawn by a distro-python3 PySide6 helper (org.kde.layershell
  QML, no compile, no C++ helper): one full-output transparent Overlay-layer
  window, `Qt.WindowTransparentForInput` for pointer pass-through (Qt 6.10
  Wayland turns that flag into an empty input region; `QWindow.setMask` is
  ignored on Wayland) and keyboardInteractivity None. Chips are display-only;
  every activation stays a voice/daemon action. The chain proved on the
  wayland guest end-to-end: `voicectl.atspi_host` walk with new `with_rect`
  rows → numbered chips at element rects (Firefox tabs/links, Dolphin grid —
  rects exact) → `activate click` fired the right element (tab `switch`,
  link `jump`, folder `Selection`); the helper refuses stale node ids after
  a re-walk, the guard the click-time validation rides on. Findings for
  VS-8: Firefox's hidden GTK menubar tags at y=0 must be gated out; the
  walk needs KWin's `active_title` on Gecko; a cap=60 walk truncated
  before the document popped while 400 reached content. X11 stays behind
  the stack gate (owner ruling).
  Evidence and measurements: `bench/results/vs82-overlay-spike-2026-12-08.md`.
- 2026-12-08: VS-8 reopen ruling recorded retroactively (owner requests of
  2026-11-23/12-01, decision-12; the changelog line itself was never written):
  the 2026-11-02 "screen grids rejected" ruling is SUPERSEDED for hint labels —
  labels go on the elements themselves, spoken to activate. Letter codes were
  deprecated (letter words collide in the STT vocabulary); digit words are the
  scheme; both `show numbers` and `show names` modes, macOS-Voice-Control
  style, dismissed by voice/hit or focus change. Grid coordinates stay
  disfavored and unimplemented.
- 2026-12-08: decision-22 (owner rulings): chips not a grid; tag count is not
  a legibility cap — the number is read off the chip, the ceiling is ASR
  decode accuracy measured on-model; the spoken-number resolver folds
  "a"/"an"->one, drops "and", accepts digit transcriptions, and refuses
  anything else rather than guessing; synthetic-pointer coordinate clicking is
  NOT planned. VS-8 In Progress on this plan (`backlog task view VS-8`).
- 2026-12-08: VS-8.2 spike verdict GO (decision-21) — the hint overlay is a
  layer-shell surface drawn by a distro-python3 PySide6 helper (org.kde.layershell
  QML, no compile, no C++ helper): one full-output transparent Overlay-layer
  window, `Qt.WindowTransparentForInput` for pointer pass-through (Qt 6.10
  Wayland turns that flag into an empty input region; `QWindow.setMask` is
  ignored on Wayland) and keyboardInteractivity None. Chips are display-only;
  every activation stays a voice/daemon action. The chain proved on the
  wayland guest end-to-end: `voicectl.atspi_host` walk with new `with_rect`
  rows → numbered chips at element rects (Firefox tabs/links, Dolphin grid —
  rects exact) → `activate click` fired the right element (tab `switch`,
  link `jump`, folder `Selection`); the helper refuses stale node ids after
  a re-walk, the guard the click-time validation rides on. Findings for
  VS-8: Firefox's hidden GTK menubar tags at y=0 must be gated out; the
  walk needs KWin's `active_title` on Gecko; a cap=60 walk truncated
  before the document popped while 400 reached content. X11 stays behind
  the stack gate (owner ruling).
  Evidence and measurements: `bench/results/vs82-overlay-spike-2026-12-08.md`.
- 2026-12-08: VS-8 reopen ruling recorded retroactively (owner requests of
  2026-11-23/12-01, decision-12; the changelog line itself was never written):
  the 2026-11-02 "screen grids rejected" ruling is SUPERSEDED for hint labels —
  labels go on the elements themselves, spoken to activate. Letter codes were
  deprecated (letter words collide in the STT vocabulary); digit words are the
  scheme; both `show numbers` and `show names` modes, macOS-Voice-Control
  style, dismissed by voice/hit or focus change. Grid coordinates stay
  disfavored and unimplemented.
- 2026-12-08: decision-22 (owner rulings): chips not a grid; tag count is not
  a legibility cap — the number is read off the chip, the ceiling is ASR
  decode accuracy measured on-model; the spoken-number resolver folds
  "a"/"an"->one, drops "and", accepts digit transcriptions, and refuses
  anything else rather than guessing; synthetic-pointer coordinate clicking is
  NOT planned. VS-8 In Progress on this plan (`backlog task view VS-8`).
- 2026-12-10: VS-16 geometry verbs shipped — `snap left/right/top/bottom`
  (+`snap up`/`snap down`), the four corners, eight thirds/two-thirds
  bands, `maximize`/`restore`, `center`, `minimize` (+`minimize this`):
  20 entries, 23 phrases; map blessed at 77 commands / 97 phrases, vocab
  97/97 (`unmaximize` was NOT aliased — the vosk model drops the word,
  OOV). Moving between screens is NOT part of this card (VS-76 owns it).
  Mechanism per the owner ruling, every internal name read off BOTH VM
  guests, never guessed: halves and corners ride `kde` invokeShortcut on
  KWin's "Window Quick Tile <side>[ <corner>]" (the corners are
  registered unbound — an invoke on an unbound action fires it,
  guest-proven); `maximize` is "Window Maximize", a TOGGLE on both
  stacks (a second invoke restores); `minimize` is "Window Minimize"
  (Meta+PgDown on both stacks — the pilot's restore-back leg activates
  the window by its kdotool id, the executors' own tool). Thirds and
  `center` have no native action, so the sixth executor `geometry` does
  the arithmetic: active id through the VS-31 seam, window size via
  kdotool getwindowgeometry, the screen rect via `kscreen-doctor -o`
  (kdotool v0.2.3 has NO getdisplaygeometry — guest-proven "Unknown
  command"; the tool colorizes even piped, so SGR codes are stripped
  before parsing; one enabled output or a loud refusal), then kdotool
  windowsize + windowmove, `center` move-only to keep the window's own
  size. KWin's unbound "Window Move Center" exists on both stacks; the
  ruling keeps center on the thirds' mechanism anyway. One stack gate:
  "Window Restore" is kwin_wayland-only (no [kwin] entry on kwin_x11,
  and a live invoke left a maximized AND a tiled window in place —
  invokeShortcut answers unknown names with exit 0, a silent no-op), so
  the daemon's XDG_SESSION_TYPE gate (mirroring the overlay gate) makes
  `restore` name the refusal on X11 instead. No-geometry-guessing
  invariant: verified action names only, one reported screen rect or a
  raise, a raise on any unparseable tool answer. Proof: t_geometry
  argv-pins every rect against a fixed 1920x1080 fixture (offset outputs
  included) plus the no-window and zero/two-output refusals,
  t_kde_fallback pins the shortcut argv by name, t_wayland_only_gate
  pins the gate, t_shipped_map pins the names and alias shapes;
  both-guest real-daemon pilots (deliver() lane, screenshots read back)
  under /project/voicectl-vm/e2e-runs/vs16-geometry-{wayland,x11}-*.
- 2026-12-11: VS-16 fractional scaling parsed — at a fractional Wayland
  scale kdotool answers DECIMALS ("Geometry: 1846.4x1676" from the host's
  failing stderr; "340.79999999999995x640" at scale 1.25 on the wayland
  guest) and the integer-only regex rejected the line, so every thirds,
  two-thirds and center verb died with 'no "Geometry: WxH" line'. The
  Geometry and Position numbers now take an optional fractional part,
  parsed as float and rounded with round() before any argv goes out, so
  one read yields one placement; a non-numeric or missing line still
  raises the same loud message. The gap stayed invisible because BOTH
  guests run scale 1: the integer output is all the VS-16 pilots could
  see. kscreen-doctor keeps the output rect integral at every scale
  measured on the guest (1.1 -> 1164x728, 1.25 -> 1024x640,
  1.5 -> 854x534, 1.75 -> 732x458), so the decimals it accepts are
  readiness for a KWin that rounds the layout rect differently, not a
  live workaround. Proof: the captured host read as a verbatim fixture
  plus fractional thirds/two-thirds/center argv pinned to the rounded
  ints, a negative fractional Position, float noise, and the unparseable
  raises, all in t_geometry; and a live scale-1.25 run (the host's
  message reproduced first, then the three verbs, screenshots read back
  over QMP) under /project/voicectl-vm/e2e-runs/vs16-frac-wayland-*.
- 2026-12-11: the geometry chain is move-then-resize, and it reads back
  what it wrote — KWin re-positions a window while resizing it and drops a
  windowmove issued in the same burst as a windowsize, with exit 0 (guest
  probe: 3 of 12 size-then-move pairs kept the old position, 0 of 12
  move-then-size pairs did), so the move goes first and the chain now ends
  with getwindowgeometry checking position AND size within 2 px (one
  fractional-scale rounding step either side is the placement the speaker
  asked for). A mismatch retries the dropped op once and re-reads, then
  raises naming the wanted rect and the geometry read before and after; an
  empty read-back — kdotool answers nothing in that same burst sometimes —
  is polled through for the settle window instead of being taken as a
  verdict. Proof: 20 consecutive runs per moving verb at scale 1.25 and at
  1 through the deliver() lane, plus the argv-pinned drop, retry and
  tolerance cases in t_geometry, in the same vs16-frac-wayland-* artifacts.
  Left undone on purpose: the mechanism comment in grammar/commands.toml
  still names the old size-then-move order — that file is sha256-audited, so
  re-word it together with `sha256sum commands.toml > SHA256SUMS` the next
  time the map changes.
- 2026-12-11: VS-77 — the idle/quiet policy is baked into the golden guest, not a
  runtime step (docs/VM-PLAYBOOK.md "Idle & quiet policy"): the golden now boots
  incapable of DPMS blank, idle auto-lock, or suspend, with the update stack,
  crash popups, baloo, session restore, Night Color, and notification sounds off
  and sshd keepalive set — every key measured on this image (the auto-lock lever
  is kscreenlockerrc [Daemon] Autolock/Timeout, NOT the old Autostart knob; the
  powermanagementprofilesrc DPMS timers have no reader here at all). Single source
  vm/provision/apply-policy.sh: run by the build recipe, by `vm.sh up` at a fresh
  clone's first boot, by `vm.sh provision <stack>`, and by `sync_repo` each
  scenario; the runtime triple inhibit stays as belt-and-braces only. Snapshots
  older than the bake (clean/e2e-ready/apps-20261130) still freeze a live locker
  and land locked on revert — take `vs77-off`-class snapshots from the baked
  golden instead (fresh boot + savevm/restore + 10 min idle probe outputs in
  /project/voicectl-vm/e2e-runs/vs77-20261211T003354/).
- 2026-12-11: VS-68 confirmation lane shipped (decision-23). `[exec]
  confirm = "on"|"off"` (default on) plus `confirm_timeout_s` (default 10 s,
  floor 1); `src/voicectl/confirm.py` owns the armed window (one arm at a
  time, one consumption per nonce, revalidation of the stored element before
  any fire, `ARMED/FIRED/FAILED/CANCELLED/EXPIRED` in the event log, counts and
  fixed words only). `Command.confirm` in the map loader; `atspi.name_tier`
  splits the dangerous-name list into tier 2 (arm) and tier 3 (never). The
  overlay grows a `confirm` op and `ConfirmPanel.qml` (countdown bar + both
  gestures), `overlay_panel.qml` carries it to the stacks without layer-shell.
  `no` also cancels a locked delivery; the gate is consulted before the router,
  so `yes` is a confirmation while an arm is up and an ordinary phrase otherwise.
- 2026-12-11: VS-15 ships the first destructive verb — `close window` (+
  `close the window`/`close this window`), the map's first `confirm = true`
  row: 78 commands / 100 phrases, vocab 100/100. The first utterance never
  closes anything; it arms the VS-68 lane, and the stored row runs only on
  `yes` or the shown `confirm close window` inside `confirm_timeout_s`. The
  target is KWin's own close action, `kde` invokeShortcut on
  "kwin/Window Close" — read off BOTH VM guests (kglobalshortcutsrc [kwin]
  `Window Close=Alt+F4,Alt+F4,Close Window`, the only close-shaped kwin
  action there) and closed a uniquely-titled window on each stack by the same
  invoke path the other `kde` rows use, before the row shipped. It closes the
  ACTIVE window, the same one Alt+F4 closes. `arm_command` now puts the
  resolved target in the gate's log_line, so the ARMED line and the FIRED
  line carry the same action identity (the target was already in
  `run_command`'s line). Proof: t_shipped_map pins the resolver
  (phrase/aliases -> kde kwin/Window Close, confirm=True, the map's only
  flagged row) and proves no other phrase shadows it; t_shipped_close_row_lane
  routes the audited shipped bytes through make_deliver (arms, never fires on
  the first utterance; the confirmation runs the stored row; gate-less fires
  directly); scenario b16_close_window, both stacks, drives the REAL lane on
  a dedicated `konsole --nofork` window uniquely titled VS15CLOSE (guest has
  no xterm and konsole has no --caption — setTitle(1, ...) through
  org.kde.konsole.Session is the proven path), with presence read two ways
  (KWin window list AND ps of the dedicated pid): ARMED with the panel
  painted (baseline-vs-armed framebuffer grabs) then `yes` -> FIRED and the
  window GONE both ways, `no` and silence -> CANCELLED/EXPIRED with the
  window still present, and confirm=off closing on first contact with no
  confirm event. Artifacts in /project/voicectl-vm/e2e-runs/
  b16_close_window-20261211T180708 (wayland) and -20261211T180859 (x11).
- 2026-12-11: b15 confirm-lane scenario re-made onto a REALISTIC fixture
  (owner ruling: no backwards workarounds; process/window presence is the
  oracle, screenshots where presence is not enough). The mpv instance, the
  tone WAV and the guest-side map are gone: every arm is now a named click
  on a dedicated `konsole --nofork` window's own `Close Window` menu item
  (element name measured on both guests via bench/probe_atspi.py --dump-nodes
  and re-pinned every run), yes/`confirm close` closes it verified by window
  list AND ps, and the new dead-surface / dead-element legs prove fail-closed
  (overlay helper killed mid-arm, or fixture process killed mid-arm ->
  EXPIRED, never a substitute). Wayland run #1 caught a real bug first: the
  panel DISPLAYED `confirm Close` (blocklist word as the element spells it)
  while the gate compared the casefolded transcript to the raw phrase, so the
  shown phrase was unanswerable on every click arm — pinned by a failing unit
  check, fixed in confirm.py by normalizing both sides. b15 PASS 42/42 both
  stacks (e2e-runs/b15_confirm_lane-20261211T185229 wayland, -185515 x11).
- 2026-12-11: VS-3.21 ships the withheld HS-76.22 pair — `close tab` (+
  `close the tab`, keys `Ctrl+w` with a konsole `in` override
  `Ctrl+Shift+w`) and `quit` (+ `quit app`/`exit app`, kde kwin/Window
  Close) — both `confirm = true`: 80 commands / 105 phrases, vocab 105/105,
  guard matrix on the live map 14/14 + 10/10 + guards 0/2. Every binding and
  the quit path were measured on BOTH guests first: konsole 26.04.3 closes
  the active tab on Ctrl+Shift+W (last tab -> window AND process gone) and
  IGNORES Ctrl+W (bash erase-word) and Ctrl+Q (silent no-op — the card's
  Ctrl+q suggestion is rejected: a quit that fails silently is refused);
  firefox 161.0 (`/usr/bin/firefox`) closes the tab on Ctrl+W and does not
  bind Ctrl+Shift+W, both stacks; the quit path for the focused window —
  `kdotool windowclose` AND invokeShortcut `Window Close` — closed a
  dedicated single-window konsole cleanly (window + pid gone) on kwin_x11
  AND kwin_wayland, and konsole with multiple tabs REFUSES a silent window
  close (its own dialog keeps the window up, RC=0, present=1), so nothing
  closes more than the panel showed. The tab oracle is the AT-SPI page-tab
  rows of the fixture window (probe_atspi --app konsole, both stacks):
  konsole 26 carries two constant extra `page tab` rows `Command`/
  `Warnings` (1 tab -> 3 rows, 2 tabs -> 4), so only marker-titled tabs
  count. The first b17 x11 run FAILED and caught a real bug: KWin pushes
  konsole's identity as the desktopFileName `org.kde.konsole` on BOTH
  stacks, and the daemon's exact-only `resolve_target` printed the
  UNRESOLVED default (`keys Ctrl+w`) in the ARMED line while executors.run
  delivered the OVERRIDE chord — line and keystroke must not diverge on a
  destructive row. Fixed by deleting `grammar.resolve_target` and arming/
  logging through `text.chord_for_app`, the very resolver the executor
  applies (exact lower-cased identity, then the reverse-DNS short name —
  the paste-chord table's existing rule); the failing check is pinned in
  t_resolve_target and the map header documents the identity shape. Proof:
  t_shipped_map pins the rows/aliases/flags and proves no phrase shadows any
  of the three flagged rows (and none is a click-verb prefix);
  t_shipped_close_tab_row_lane + t_shipped_quit_row_lane route the audited
  bytes through make_deliver (arms, the confirmation runs the stored row
  with the konsole chord RESOLVED in the ARMED/FIRED line, gate-less fires
  directly, and the click blocklist still claims `quit`/`close` as element
  NAMES while the command route stayed a command); scenario
  b17_close_tab_quit PASS 23/23 both stacks on a dedicated `konsole
  --nofork` with `setTitle(n, VS321TAB<n>)` + injected Ctrl+Shift+T and the
  tab count read from the AT-SPI tree: `close tab` ARMED (panel visible in
  the baseline-vs-armed grabs — Run 'close tab', org.kde.konsole — keys
  Ctrl+Shift+w, both gestures, countdown) then `yes` -> tab count 2 -> 1
  with window AND pid STILL present, `no` -> count stays 2, `quit` `yes` ->
  window AND pid GONE both oracles, silence -> EXPIRED present, and
  confirm=off closing a tab on first contact with no confirm event.
  Artifacts in /project/voicectl-vm/e2e-runs/b17_close_tab_quit-
  20261211T194056 (wayland), -20261211T193937 (x11), and the failing
  first x11 run -20261211T193158 that reproduced the identity bug.
- 2026-12-11: VS-78 — numbered clicks share the dangerous-name tier
  decision with named clicks, and chips reach page tabs. The numbered path
  in `executors` now runs the same `name_tier` decision the named path
  runs: a tier-3 (never-permit) name is REFUSED outright —
  `DestructiveActionError`, the chip session survives, the number is not
  consumed; a tier-2 (arm) name dismisses the chip session ("armed" — the
  panel replaces the chips, so fired-once is structural) and raises
  `ConfirmRequired`, which the daemon's gate arms with the RESOLVED element
  and its role, revalidates at fire time, and fires once (tab = select,
  link = navigate: the element's OWN action, owner ruling — no close
  semantics on numbers); `confirm = "off"` fires the arm tier directly,
  safe targets are untouched. `show numbers` gains `tagged` rows
  (num/role/name in chip order) in its trace, written by the daemon into
  the atspi sidecar header for machine-readable proof, and the injector
  wires the daemon's own overlay stack gate so an X11 guest measures the
  production refusal (decision-21 stands; the X11 chips-parity gap is
  recorded on the VS-78 card for the owner). Pinned by the role x path x
  tier matrix in tests/test_hint_session.py (14 failures before the fix).
  Scenario b18_numbered_confirm PASS on both stacks: wayland proves chips
  and tagged rows on konsole AND Firefox tabs, numbered selects read back
  through the frame-title oracle (konsole tabs expose Press, Firefox tabs
  switch, links jump), arm -> `yes` selects the named tab and navigates
  the named link, `no`/silence leave everything still, and the catalog
  name stays refused on a tab chip and a link chip; x11 pins the unchanged
  refusal at the deliver seam plus the named-path tier decision (ARMED
  names the tab with its role, `no` cancels, catalog refused, safe click
  fires). Measured boundaries, reported not built around: a Gecko web
  `<button>` exposes the AT-SPI role `button`, which is not in
  INTERACTIVE_ROLES, so no chip sits on a web button; a fresh Gecko page
  can answer the first walk short (lazy tree), so the scenario warms the
  tree before censusing; konsole menu items enumerate only while a menu is
  realized. The map is untouched (80 commands, sha unchanged). Artifacts
  /project/voicectl-vm/e2e-runs/b18_numbered_confirm-20261211T205200
  (wayland), -20261211T205530 (x11), and the failing runs
  -20261211T204610 (chip census before the fixture name fix) and
  -20261211T204724 (lazy-tree chip shift) that reproduced both.
- 2026-12-12: VS-78 owner-review round — the chip wall was konsole's
  phantom surfaces, and chips now sit ON the elements. The owner read the
  first wayland grabs: step-2 showed zero chips (a fixed 7.0 s grab beat
  the draw — the walk finished after it), and step-4 showed a wall of
  chips down the window's left edge with the tab chips stranded above the
  visible box. Raw guest probe (konsole, kwin_wayland, three tabs): Qt
  answers SHOWING|VISIBLE for a hidden menu bar, for every never-realized
  popup, for a decoy tab strip, and for collapsed combos with unrealized
  lists — all seven surfaces report a [0,0,0,0] own-rect while their
  children carry popup-local phantom extents (75 invisible rows; the
  greedy de-overlap descent stepped every colliding chip down 24 px, the
  phantom mass pushed the tab chips off the screen). Fix, pinned by
  tests/test_atspi.py `t_zero_area_surfaces`: the walk now gates the
  SURFACE roles (`menu bar`, `popup menu`, `page tab list`, `combo box`,
  `list`) on their OWN extents before the state flags — a definite
  zero-area answer is an unmapped surface and its subtree is never
  descended (counted as menus_closed; a pruned surface keeps only its own
  nameable node, the VS-47 rule; no answer keeps the subtree, the VS-66
  doctrine). The chip anchor moved inside: `hints._free_slot` places the
  chip at the top-left INSIDE the element's rect (was 24 px above — that
  band is the title bar on a translated walk) and the de-overlap descent
  may not leave the visible box; a row whose chip finds no slot inside the
  box drops before numbering, so numbers stay contiguous and every drawn
  chip is on-screen. `executors` now records the clamped rect on the
  `tagged` trace rows (num/role/name/rect), so a capture alone answers
  "which number is which element and where". b18 grabs are event-driven:
  each waits for the daemon's proof line in the live injector's stderr
  (the chip payload line, the overlay helper's panel-shown line — the
  gate's ARMED line sits on stdout and cannot anchor a grab) with a 25 s
  cap that fails the step instead of shooting blind, and the arm legs add
  a shot of the chips sitting on the DANGEROUS tabs after the rename,
  before the numbered click. Final artifacts
  /project/voicectl-vm/e2e-runs/b18_numbered_confirm-20261211T214222
  (wayland: 3 chips = 3 tabs on konsole, 7 on Firefox = 2 tabs + urlbar
  + 3 links, every chip ON its element) and -20261211T214225 (x11), with
  the pre-fix wall capture -20261211T205200 and the intermediate
  -20261211T212935 (menu gate only: 7 of 20 rows still carried konsole's
  phantom decoy tabs and combo list items, and its step-2 grab proved the
  timing defect — the draw lands after a fixed delay) that drove the
  surface-role extension and the raw probe behind it). Konsole now
  enumerates 3 chips from 14 rows, not 82 from 177; the map is untouched
  (80 commands, sha unchanged).

- 2026-12-12: VS-82 ships per the owner ruling of 2026-12-12 — the paste
  focus gate moves behind `[exec] paste_gate = off|on` (default `off`),
  retiring the value word `block`: the flag now parses like
  `[exec] confirm` (on/off, case-insensitive, anything else raises at
  startup). Off (default): the deliver route never calls `paste_gate.check`
  — the daemon builds no FocusGate at all, dictation pastes directly, and
  the screen-lock guard is untouched. On reproduces the VS-7 lane
  byte-identically (definite not-editable/password verdicts refuse loudly,
  the UNKNOWN caret arms the confirmation panel, counts only, via
  `arm_paste`). Startup self-reports the mode next to the confirm line:
  "paste gate: off — dictation pastes directly, the focus gate is never
  consulted (…)" / "paste gate: on — dictation pastes only into a focused
  editable text field (…)"; a listener that cannot listen still names
  itself and refuses by name (fail-closed on `on` unchanged).
  Owner-accepted risk of the default: a dictation aimed at an app whose
  focus reads unwritable or unknown pastes wherever the keys land. Units
  pin both modes at the deliver seam (`t_deliver_default_off_pastes_without_the_gate`,
  `t_paste_gate_off_skips_the_lane`; the retired word `block` raises like
  a typo); b13's guest config and its wiring-proof grep move to
  `paste_gate = "on"`, so its legs keep asserting on-mode. No host runs
  yet: the on-mode scenario re-run (b13, both stacks) belongs to the main
  session after the VM guests free up.

- 2026-12-12: VS-79 fixed — a confirmed click on a close-named web link
  opens it (owner host, Firefox + Wikipedia 'Close'). Measured cause: on
  a Gecko document the walk pooled the list entry's `list item` row —
  bullet-prefixed name, no action of its own or only Gecko's
  clickAncestor, which presses an ancestor and no-ops on this shape —
  while the actionable `link` (action jump) inside it lost the chip to
  build_tags' rect containment. The panel armed the row and YES fired
  the row: loudly when the row had no action at all (outcome FAILED,
  "exposes no action to fire and cannot be selected via its list"),
  silently when it offered only clickAncestor (outcome FIRED, "clicked
  ... via clickAncestor", the window title never moved). The fix is at
  the walk's admission: inside a `document *` a `list item` is pooled
  only if it carries a real action of its own (ARIA options answer
  'select'); rows with no actions, or only `_INERT_ACTIONS`
  (clickAncestor), leave the pool exactly as the paragraph text around
  them does — role eligibility, not visibility, so no new prune axis —
  and outside a document the VS-25 selection lane is untouched. Chips,
  name resolution and the stored confirmation now land on the link
  itself. Pinned red-first by the unit `t_web_list_rows`
  (tests/test_atspi.py) and by the new scenario b18b_close_link: fixture
  legs W/C/S/L on the numbered path, leg E recorded as the build_tags
  clip measurement, and the real page under WIKI (wayland: chip 28 link
  'Close (Kim Wilde album)' -> [ARMED, FIRED] -> title moved to the
  target article; X11, where the stack gate refuses the overlay and b18
  pins that refusal, the same decision is pinned on the named path,
  legs N1/N2/N-WIKI). Both stacks PASS, b18's danger-link legs stay
  green on both, units 29/29; the map is untouched.

- 2026-12-12: VS-81 ships the confirmation panel's Breeze-dialog re-composition
  (owner-approved mockup of record `docs/mockups/vs81-confirm-panel.html`).
  `ConfirmPanel.qml` paints: warning triangle + the bold action as the heading,
  the target as the one detail line (indented to the text column), `Say “No”`
  and primary-blue `Say “Yes”` button-shaped mic affordances (pure paint — a
  unit fails if a MouseArea appears), and an "expires in N s" label with a 3 px
  bottom-edge countdown bar, Breeze blue shrinking to red in the last 3 s (same
  threshold as before). Fixed 430 px, screen-centered (owner follow-up the same
  day — Breeze dialogs center; the 12 %-from-top y of the VS-68 original is
  gone, b15's PANEL_BAND re-pinned to 0.30-0.75 of height), radius 8, solid
  fill; the repaintTick 0xf2/0xf3 damage trick survives. Palette follows the
  desktop: `overlay_qt.py`
  resolves `QStyleHints.colorScheme()` ONCE before any QML load (missing hint or
  any error -> dark, the helper must never die over it), registers the context
  property `theme`, and logs `overlay: theme <dark|light>` at startup. Owner
  ruling the same day: the dialog paints NO alternative phrase and NO
  instructions — `title`, `gesture`, `cancel` stay in the payload unpainted (the
  lane still answers `yes`/`no`/`confirm <label>`), and `arm_click`'s target is
  the app id alone ("say nothing until it is confirmed" is gone). QML gotcha
  pinned by the offscreen smoke: `Font.pixelSize` is int — a 13.5 kills the
  whole surface load. Re-pins: b15 PANEL_PAYLOAD target + prose, and the
  test_overlay_qt QML contract (paints action/target/seconds; must NOT paint
  title/gesture/cancel; guarded `theme`; 430 px). Proof: offscreen grab renders
  in both palettes; units 29/29 under `.venv` 3.14 (the container `/opt/venv`
  is 3.11 and cannot run this suite — its failures are environment, proven at
  pristine HEAD); b15 `panel-renders-on-this-stack` green both stacks
  (e2e-runs/b15_confirm_lane-20261212T200430 / T200434); b18 27/27 wayland +
  6/6 x11 refusal-pin (e2e-runs/*-20261212T201219 .. T201642); after the
  centering change, b16 22/22 and b17 23/23 re-passed on BOTH stacks
  (e2e-runs/*-20261212T203042 .. T203508). Two harness truths recorded on the
  way: (1) `pyside_installed()` never ran its install branch on a fresh guest
  (its `package ` prefix test misses sh_try's ERR reply, and a reverted
  vs77-off guest has no PySide6) — fixed in b15; scenarios 12-11 passed only
  because the guests had the package live, both clones now carry
  `python3-pyside6-6.10.3-1.fc43` baked into the new `vs81-b15` snapshot (take
  future snapshots from it); (2) the rest of b15 is UNPASSABLE at HEAD since
  `4bfc368` (VS-78): the zero-area-surface gate prunes konsole's hidden menu
  bar, so the arm's `Close Window` item never reaches the pool (`menus_closed`
  0 -> 6, last green b15 2026-12-11 18:52 predates the gate) — the fixture must
  arm through a realized control. The owner-ruled fixture update was then
  MEASURED out (2026-12-12, wayland guest, QMP screenshots): konsole
  26.04.3's `popup menu` containers report [0,0,0,0] extents even while their
  items are SHOWN (File menu opened through its own ShowMenu action; QMenu
  items report no state flags at all), so the surface gate prunes every menu
  subtree shown or not — no profile key brings the legacy menu bar back — and
  no reachable close-named control exists in konsole's tree. The arm target
  awaits an owner product decision; b15's arm legs fail closed until then.

- 2026-12-12: VS-58 ships numbered disambiguation for multi-match names: an
  ambiguous `click <name>` becomes an in-dialogue choice instead of the old
  dead end. `executors._run_atspi` sends a 2..10-candidate click to
  `_disambiguate`, which re-walks ONCE with rects (the AT-SPI child keys node
  handles to its last walk, so the first walk's handles cannot be activated —
  the same reason `click <number>` is decoded before any walk) and resolves
  the same words against the FRESH nodes: one fresh match continues the
  ordinary single-match path (the tree settled — no chips), zero takes
  today's no-match sentence, more than ten or an overlay that will not draw
  keeps today's `that name is ambiguous` refusal, and only a dialogue that
  really drew sets the session (`_show_hints` lost its body to a shared
  `_draw_hints(mode, label, ...)`, which owns rect translation, the
  visible-box cull, the `chips`/`tagged` trace fields and the session set —
  `show numbers`/`show names` behaviour is byte-identical). The session
  carries a mode: `pick` for the dialogue, `numbers`/`names` as before, and
  `executors.hint_session()` is the daemon's whole branch. Candidates go
  through the SAME ladder as named clicks because they are fired by
  `_activate_hint`: never-permit stays REFUSED with the chips up for a safer
  number, blocklist-tier dismisses ("armed") and raises `ConfirmRequired` so
  the VS-68 panel arms with that element, `confirm = off` fires on first
  contact. In `deliver`, after the router resolved the utterance: a
  whole-utterance number word answers the dialogue and is routed as the map's
  own `click` row with that number as the argument (so `click two` needed no
  new path), and any OTHER utterance calls
  `dismiss_hint_session("another utterance")` before routing as it always
  did. `show numbers` sessions keep decision-22 exactly — a bare number stays
  prose there. Two scope rulings, both the owner's: the dialogue is a CLICK
  lane (`focus on <name>` keeps the plain refusal, because the dialogue FIRES
  what it numbers, which is not what a focus asked for), and it is
  kwin_wayland-only — on X11 the existing overlay stack gate leaves an
  ambiguous name with today's unchanged sentence and no second walk. Ten
  candidates is the ceiling (Windows Voice Access's list size; past it the
  speaker cannot read chips faster than they stack).
  Not done, on purpose: pointer-move dismissal. KWin 6 scripting does expose
  `workspace.cursorPosChanged`, so this is a design call, not a capability
  gap — the `org.voicectl.Identity` bridge is a last-write cache of the
  FOCUSED WINDOW's identity (Set/SetTitle/SetGeometry, one string per
  activation, `tests/test_identity.py` pins the wire literals), and
  cursor-position-changed is neither identity nor activation-rate (it fires
  per motion event, so it needs a new throttled lane plus the VS-49
  self-report treatment, and a fourth method on a pinned interface). The
  dialogue already dies on focus change, on any other utterance and on any
  new walk; a motion push is the owner's call, and the hook would be
  `main.js` connect → new `identity` method → `dismiss_hint_session("pointer
  move")` gated on `hint_session().mode == PICK_MODE`.
  Evidence: 11 new check groups in `tests/test_hint_session.py` over the fake
  tree and fake overlay, including the whole router leg (a bare `two` fires
  exactly the chip-2 candidate once through the map's click row, arms the
  stub VS-68 gate for a blocklist candidate, and ends on `another
  utterance`); `tests/test_atspi.py`'s FakeHub grew the `frames`/`with_rect`
  kwargs the re-walk asks for, and its ambiguity pins (message, `AMBIG` +
  `2 candidates`) pass unchanged. 29/29 unit files green standalone under
  `.venv` 3.14; `pytest tests/ -q` still aborts at collection in
  `test_debuglog.py` (that file writes to fd 2 and pytest captures it — the
  same INTERNALERROR at pristine HEAD). Scenario
  `tests/e2e/scenarios/b19_disambiguate.py` plus fixtures
  `tests/e2e/pages/vs58a.html`/`vs58-target.html` are WRITTEN, NOT RUN: this
  container has no VM access, so no leg is measured. The fixture pairs the
  marker on a LINK and a CHECKBOX rather than two same-text links, because
  `atspi.resolve` de-duplicates identical name+role pairs on purpose (a3
  documents that shape as the shipped contract), so same-role links are ONE
  candidate and would fire without asking; the census step records which
  roles Gecko actually pooled.
- 2026-12-13: VS-85 fix #1 (owner ruling 2026-12-13, "I don't want
  hallucinated numbers. I'd rather have nothing."): an app with several
  windows, no `active`/`focused` state anywhere and a KWin caption naming
  none of them is now REFUSED by the window chooser (`atspi.py`
  `_collect`, reason `no-window-match`) instead of walking every window.
  The host capture session-20261213T003127 is the evidence for why: the
  shown "BigDownloads" Dolphin window was absent from the AT-SPI bus, the
  fallback walked two BACKGROUND windows (178 rows), the box cull ran
  inert without a picked frame, and 88 chips landed on two folders nobody
  was looking at — chrome chips matched only because all three windows
  share geometry, and `click <name>` for the visible folder answered
  "nothing matches" because its rows were never pooled. Unchanged on
  purpose: a single window with no state is still walked (no guess to
  make), `active`/`focused` states and title matching outrank everything,
  the stale-caption refresh still re-reads once, and the app-candidate
  reason `no-states-fallback` stays. `click`/`list`/`focus`/`show numbers`
  name the refusal in their own sentence and trace verdict NONE with
  detail `no window match`; the VS-58 dialogue falls back to the old
  ambiguity refusal if the windows vanish between its two walks. Units:
  four contract checks in test_atspi updated to the new contract, new
  t_no_window_match in test_executors (refusal sentences, trace fields,
  and that an empty-but-walked app keeps the old sentence); suite 29/29.
  Root cause of the bus absence is still open ON THIS CARD — the guest
  could not reproduce it — with a read-only bus census (`vs85_busdump.py`)
  ready for the owner to run on the host while the bug is live. Related,
  recorded not fixed here: the VS-67 tab gate pays no probe beyond 64
  page-tabs and then pools hidden tabs' rows silently (guest-measured),
  and a shown tab in dolphin's "Loading canceled" state pools zero file
  rows.
- 2026-12-13: VS-86 (owner ruling 2026-12-13) — the walk now awaits
  layout through the placeholder itself. While a page lays out, Gecko
  answers interactive elements it has not placed yet with the rectangle
  `(-1,-1,-1,-1)`; every load-completeness signal on the bus (frame
  busy, document busy, element showing+visible, document load
  attributes) is already green at that instant, measured 30 ms-granular
  on the guest — there is no load flag to await. The owner's ruling:
  the COUNT of placeholder rows is itself the readiness signal — it
  moves while layout lands and stops moving when it is done, and it
  does not have to reach zero (parked dropdowns answer the placeholder
  until opened, holding the count steady). So: the box gate treats any
  NEGATIVE extent as a non-answer (never culled, counted `unplaced`),
  and the walk re-walks every 50 ms while that count moves, returning
  the first pool whose count held (cap 6 polls). Elements still
  unplaced at the return are clickable by name and carry no chip —
  `hints` draws nothing without a rect, which was already the rule.
  Counters are re-counted per poll from a per-app snapshot, so a
  re-walk replaces the tally instead of doubling it. Pool change, by
  ruling: placeholder rows are kept — on the recorded offview fixtures
  that is 54 parked-popup rows per Firefox page (28 named: `Back menu`,
  the language items), so `click english` can now reach a parked menu
  item; measured totals recompute 26/444 -> 80/390. First walk of a
  fresh page load now returns the marker link placed (`settle=1`,
  guest pilot); a settled page never wakes the loop (55 ms walk
  unchanged). Units: t_unplaced_settle + fixture replay recompute;
  suite 29/29; b19_disambiguate PASS both stacks. Measurements
  bench/results/vs86-settle-2026-12-13.md.
- 2026-12-13: VS-4.4 ships the three voice-switched router modes (owner
  ruling — Windows Voice Access parity; see §Command map contract).
  `deliver()` intercepts the reserved switch phrases before every other
  route — recognized from every mode, never text, an unknown map target
  fails loud-and-consumed — and a switch takes a live confirmation arm
  down. `executors.run` raises on the `mode` action by contract, so no
  router can fall through to `launch`. The live gate routes only switch
  phrases while dictation mode holds. New map rows went through the audit
  bless like any phrase change. Units: 15 new checks in
  tests/test_commands.py (through the real `make_deliver`) + 6 tray
  checks; no existing test re-pinned — without a holder, deliver is
  byte-identical to the pre-VS-4.4 route. Real-daemon audio pilot
  (wayland guest, espeak chunks through the fake-mic shim, kwrite
  readback): all three switches, the log-only refusal, literal map-phrase
  typing and the default-mode paste — bench/results/vs44-pilot-2026-12-13.md.
  Scripted b20_three_modes (inject seam, kate document witness): PASS
  wayland 2026-12-13 09:45 UTC and x11 09:46 UTC; the scenario setup now
  masks the Xwayland Video Bridge and pre-clears the clipboard (restoring
  an X11-owned clipboard wakes the bridge and it steals activation —
  measured 2026-12-13, the whole cause of the first failed runs).
- 2026-12-13: VS-88 ships the mode-state toast (owner ruling — the VS-4.4
  modes and the capture state had no at-a-glance indicator; the tray
  tooltip is hover-only). One Breeze card in the confirmation panel's
  language (§Mode-state toast) names, on screen, the router mode after a
  switch, the mic after an arm or disarm, the daemon once at startup, and
  a microphone failure through the EXISTING failure lanes only, throttled
  30 s; the daemon owns every hold, the QML only fades in. Lessons, all
  pinned by needles in tests/test_overlay_qt.py: a manually
  restarted NumberAnimation left the card permanently at opacity 0 with
  every binding claiming it was shown (a surface that compiles clean and
  paints nothing — only a screenshot sees it), so the fade is one implicit
  Behavior; and the mic glyph went through two lessons — a Canvas repaint
  armed on the payload swap raced binding propagation (re-armed on the
  state it reads, `muted`), then the owner's real-GPU host lost Canvas
  repaint requests outright and froze every card's glyph on the slashed
  mic while the software-GL guests never reproduced it, so the toast has
  NO Canvas at all: the glyph is bound Rectangles, and a bound color or
  visibility cannot go stale (onPaint/requestPaint banned by test). Stock
  Plasma OSD rejected (see §Mode-state toast). Real-daemon pilot wayland + x11 with
  fb screenshots of every card: bench/results/vs88-pilot-2026-12-13.md.
  Scripted b21_mode_toast (heading-named log lines + b15 changed_band
  pixel leg + helper `grab` PNG + qml-error absence): PASS wayland
  2026-12-13 21:34 UTC and x11 21:34 UTC — x11's band measured the card's
  exact footprint (428x98 centered). Test-audio lesson: a true-zero wav
  IS the dead-input shape (peak 0/32767), so b21 runs on peak-1 wobble.
- 2026-12-14: decision-28 — the two-screen proof for VS-76 is the
  `VM_HEADS=2` guest boot (one virtio GPU device per head; the only qemu
  10.2 topology where every head connects and owns a render node). The
  move itself is the shipped KWin actions through the `kde` executor with
  the `_KDE_NEEDS_ACTIVE` loud-refusal gate; the silent no-op that ate a
  day of debugging was KWin 6.7 auto-MIRRORING identical-EDID outputs
  (Number of Screens: 2, both at 0,0) — b22's preflight un-mirrors via
  kscreen-doctor (which needs the session environment) and verifies via
  KWin's `supportInformation`. x11 exception recorded: rootless Xorg
  cannot merge two sink-only providers, so the pixel-move witness is
  wayland-only in the VM; route + registration proven on both stacks.
  Evidence: scenario b22_screen_move PASS wayland 2-head (move trail +
  per-console screendumps) / wayland 1-head / x11 1-head;
  bench/results/vs76-two-screen-2026-12-14.md.
- 2026-12-14: decision-29 — `[denoise]` stage DISABLED and DEPRECATED
  (owner ruling: it costs processing and buys measurable nothing).
  Evidence, config-only A/B via the VS-98 compare mode: the 17-take
  quiet corpus (176 entry verdicts) shows 0 regressions, 0
  improvements and an identical 7.1% dictation WER with the flag on
  versus off; the 14 room-noise page-down clips
  (`tests/audio/pagedown-noisy-raw/`) fire `page down` 14/14 RAW and
  14/14 CLEANED at the gate decode — the six-phrase restricted grammar,
  not the DSP stage, recovers the four clips that historically decoded
  empty, which closes the HS-76.17 ASR-input hazard that kept the stage
  re-enabled (decision-328 follow-up). Flag off; the code stays behind
  `[denoise].enabled` until a removal card retires it. Unmeasured
  residue: VAD/rescue detection under noise — VS-99's 180-s take is
  that data. Tooling: per-entry verdicts + `--out` in
  `tests/bench/run.py`, new `tests/bench/compare.py` (no-trade rule:
  any baseline-pass → candidate-fail is exit 1). Notes: VS-3.17.
- 2026-12-14: decision-30 — `[denoise]` stage RE-ENABLED, decision-29's
  deprecation withdrawn (owner ruling, same day). The follow-up latency
  measurement (per-take onset/close lateness, VAD opens, rescue counts
  now recorded by `tests/bench/run.py` and diffed by `compare.py`)
  showed the flag is neutral on detection timing, but ON the stage keeps
  two of eight `command mode` words on the VAD lane where OFF they fall
  to the RESCUE lane - and rescue exists only to recover detection
  failures, so trading the DSP pass for fewer rescue rides is the owner's
  call. Honest limits, recorded with the ruling: one take shows the
  lane shift; the VS-99 noisy-room take and more takes re-test it. The
  ASR-input hazard question (HS-76.17) stays closed: the restricted
  grammar, not the stage, recovers the noisy clips (14/14 raw == ON).
- 2026-12-14: decision-31 (board decision-30) — rescue offer delay is now
  `[commands].rescue_offer_delay_s`, default **0.5 s**, clamped 0–2
  (VS-3.19 audit). The `held_s`/`released_by` forensics showed 163/168
  corpus offers sat out the old fixed 1.0 s while the `in_utterance` veto
  had already released the audio — the veto is the guard, the floor was
  latency. Boards at 1.0/0.5/0.4/0.0 are entry-identical (zero hijacks,
  ambient silent); the lower hold also un-swallows ~16 floor-replaced
  near-miss commands. Constant deleted; `LiveSession` takes the config
  value; harness seam `--rescue-floor-s` kept. Full tables:
  `tests/bench/results/vs319-floor-audit-2026-12-14.md`.
- 2026-12-14: decision-32 (board decision-31) — rescue lane SPEECH-CLASS
  RELEASE (VS-100): while the open detector utterance holds >=
  `long_after_s` of speech (`StreamVad.open_speech_s()`), its emission is
  gate-skipped forever, so a word-class burst inside it is offered
  immediately (`released_by=utterance`) — veto and floor protect nothing
  there. Back-to-back fast commands: 0/8 -> 6/8 fired, board
  verdict-identical, ambient silent, merged paste unchanged; containment +
  `dup_phrase` guards keep the fired windows one-utterance-one-command.
  Guards fail CLOSED: the first cut's `inf` fallback passed its own >=
  test and died in `t_rescue_offer_waits_for_utterance_release` — the
  sentinel is -1.0. Report:
  `tests/bench/results/vs100-fast-speech-release-2026-12-14.md`.
- 2026-12-15: VS-103 config single source — src/voicectl/config.py now owns the
  profile search order (explicit, else $VOICECTL_CONFIG, else repo voicectl.toml;
  explicit/env-pointed missing raises, repo default optional), the TOML table
  reader, and the shipped [ptt] default constants; the five reader copies and
  the daemon's 0.25 fallback literals are gone (the drift class: ptt shipped
  0.10 as min_speech_duration while config-less callers segmented on 0.25).
  Tests pin it: tests/test_config_single_source.py.
- 2026-12-15: VS-106 batch transcription retired — `[ptt] live = false` and
  `--no-live` (one clip per session: capture until the stop press, one paste
  at the end) are gone; the daemon has one capture path. The owner walked
  every user-visible case and ruled the batch path unusable: commands must
  execute at once and dictation delivers a chunk per pause — an
  end-of-session paste does neither — and nobody runs it. `live = false`
  now raises at startup, named in the error, exactly like the retired
  `hold` mode (decision-7); `live = true` or an absent key stay valid.
  `CAP_S`, the single-temp-wav capture branch in the daemon's press/release
  closures, and the debug-config "live" field are deleted.
