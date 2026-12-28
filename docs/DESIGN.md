# linux-voice-access — Design Spec (normative)

This file states the locked design. Evidence, benchmarks, and the trimmed
alternatives are history: they live in git and in the backlog decision
records.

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
no setuid, no kernel modules. The pipeline below runs in this one process
(threads/lanes), and the engines stay resident in-process behind the `transcribe`
boundary (B1 measured 1 s cold, so a subprocess would add cost).

Two long-lived child processes sit outside the daemon, pipe-connected and
supervised with the same never-crash discipline:

- **AT-SPI walk helper** — `sys.executable -m linux_voice_access.atspi_host`
  (`atspi.py`'s `helper_argv`): the pyatspi/GI tree walk lives here behind a
  10 s request budget, so a wedged app cannot clog the utterance lane; a
  budget miss restarts the child and retries the walk.
- **Overlay helper** — `scripts/overlay_qt.py` (`overlay_helper.py` spawns and
  pipes it): the PySide6 surface process (layer-shell window on Wayland, plain
  Qt window on X11) that paints chips, pick/confirm panels, grid cards and
  mode toasts. The daemon is a pipe client; a dead helper loses surfaces,
  never routes.

One external state producer: the `linux-voice-access-identity` KWin script,
loaded into KWin from the repo at every daemon start (`kwinscript.py`,
nothing installed on disk), pushes activation identity and cursor geometry.

The e2e harness runs neither the daemon binary nor its ears:
`tests/e2e/lib/inject_main.py` builds the same routing chain from the same
production modules in its own process and speaks phrases at the
`daemon.make_deliver` seam (doctrine: `docs/VM-PLAYBOOK.md`).

## System overview

```mermaid
flowchart LR
    HOT[Hotkey or wake phrase] --> CAP[Capture + VAD]
    CAP --> ASR[ASR engine]
    ASR --> ROUTE[deliver: grammar, decide, router modes]
    ROUTE -->|command| EXEC[Executors: keys, paste, shortcuts, apps]
    EXEC --> APP[Desktop apps]
    ROUTE -->|click by name| WALK[AT-SPI walk helper]
    WALK --> APP
    ROUTE -->|chips, panels, toasts| OVER[Overlay window]
    KWIN[KWin script: which window is active] --> ROUTE
```

## Pipeline

1. **Wake:** **toggle — voice detection** and the **wake phrase** (VS-35)
   (owner ruling 2026-11-26 kept: the toggle's doors are the desktop's global
   shortcut calling the daemon's
   org.linuxvoiceaccess.Activation.Toggle() on the session bus, the Wayland door,
   and a third door since VS-38: the
   tray icon's "Toggle voice input" menu item. Every door shares the ONE
   brain, which reads its state from the live session (session_open
   predicate, no per-door bit). One press arms, Silero VAD gates
   each utterance, and a second press disarms). With
   `[activation].hotword_enabled = true` (default) the daemon starts and
   ends every session ASLEEP: the full live pipeline (capture, VAD, command
   gate) runs, but a routing gate in deliver() refuses every utterance except
   the four wake phrases (`voice access activate` and its word orders); the
   wake match routes into the SAME arm path a key press uses — one session,
   never a second — and on a locked desktop the routing gate refuses a
   spoken wake exactly like the guard refuses a key press. The four sleep
   phrases return a listening session to asleep; with the key lane armed
   they land on asleep
   too, so mic_off needs `hotword_enabled = false`, which restores the
   pre-lane behavior byte for byte (mic off until the first press) ·
   **hot-mic**
   (parked design idea, quiet room): mic live,
   Silero VAD v5 gates utterances (≈0.8 s trailing silence, 60 s cap);
   dictation sits behind a spoken wake prefix; the grammar lane matches
   commands.
2. **Capture:** `pw-record` → 16 kHz mono s16le. Non-live: tmpfs wav, hard caps,
   never persisted. Live (HS-76.5, the shipped mode): stdout pipe, no file at
   all, session length unbounded.
3. **Segment:** VAD segments 5–15 s (long audio = segment+stitch; unsegmented
   >15 s passes degrade). Live mode: streaming Silero segmentation — an utterance
   closes after `end_silence_long_s` (1.5 s default, clamp 1.0–3.0) of trailing
   silence and goes straight to ASR+paste (one ordered paste worker); 15 s =
   per-segment force-end. Release only flushes the tail.
4. **ASR server:** resident in the daemon process (warm `get_engine()` at start),
   engines behind one `transcribe(wav|raw16k) -> text` boundary
   (`src/linux_voice_access/stt/`, shipped 2026-11-23; profiles in `linux-voice-access.toml`):
   - **parakeet-unified-en-0.6b int8** (ONNX/sherpa) — prose default. B1-measured:
     WER med 0.00 / mean 0.086, RTF 0.021, cold 1.05 s on the owner corpus.
     (tdt-0.6b-v3 = multilingual export, worse: mean 0.152. ctc-1.1b = older, worse
     AND slower: mean 0.214, RTF 0.069, cold 4.4 s — nothing bigger or better
     exists here.)
   - **faster-whisper large-v3-turbo int8** — equal-accuracy swap, no prompt:
     decision-5 retired the glossary `initial_prompt` lane on 2026-11-26. Equal
     WER (mean 0.087) but RTF 0.677, so it stays a second-pass engine, never the
     core; the glossary wins were tail-only, and the prompt can echo back as fake
     dictation (measured 2026-11-23; the ruling obsoleted VS-10).
   - **sherpa-onnx KWS (streaming keywords)** — exact-phrase command lane. The B1
     selection rests on hit/miss-path proofs; an owner ruling cancelled the
     planned Vosk A/B (2026-11-23, no further recordings), and trigger tuning
     lands in B2 acceptance.
   - ~~Moonshine v2 streaming~~ rejected at B1 (WER mean 0.19–0.21, cold 25–47 s).
   The daemon pins ASR to 4–8 threads away from the GPU-server cores (`cpus`
   profile key). The stack is ~1–2 GB resident (parakeet ~0.5 GB; whisper pass
   +0.4 GB when active).
   **B4 streaming partials** attach as a `stream()` entry point on the same registry
   (unified-en is a non-streaming export — streaming lane = future model pick).
5. **Router:** exact-phrase match against versioned, sha256-audited TOML map
   (`grammar/`); match → named action; no match → dictation path.
6. **Executors (X11, zero privilege):** `keys` (xdotool; **per-app-class keymaps** —
   Konsole `Shift+Prior` vs browser `Prior`), `text` (clipboard via the
   session-specific tool that the daemon picks once at startup and logs — xclip
   on X11, wl-copy ≥ 2.2 on Wayland — plus one synthetic paste
   chord, resolved per app by the focused window's app identity (VS-36): the
   `linux-voice-access-identity` KWin script pushes KWin's own id on every activation
   and at load time; the daemon loads that script from the repo at every start,
   installs nothing on disk and never reconfigures KWin (owner ruling
   2026-11-27). KWin's id is the lower-cased WM_CLASS class on X11 and the
   app_id on Wayland,
   and the tables resolve
   exact-id-then-reverse-DNS-short-name, so one entry `konsole` hits on both
   stacks. Terminals swallow
   Ctrl+V, so the built-in table maps Konsole to Ctrl+Shift+V; the executor
   also saves and restores the clipboard. On the uinput backend the chord
   itself rides the virtual
   keyboard, so dictation is compositor-agnostic end to end),
   `kde` (kglobalaccel `invokeShortcut` via qdbus6/qdbus,
   component+internal-name addressing), `launch` (`systemd-run --user`).
   `[delivery].backend = "xdotool" | "uinput"` switches the `keys` door:
   uinput (`src/linux_voice_access/uinput.py`, stdlib ctypes) injects through a virtual
   keyboard that every compositor sees, so it is the Wayland-surviving path,
   uaccess-gated. It reaches the screen locker too, so the VS-13 lock guard
   is mandatory, not optional. `kde`/`launch` never touch the backend.
   v1 verbs: page/scroll, overview, switch
   window, desktop next/prev, move window to desktop <number>,
   open <app>, media.
7. **Feedback:** `spd-say` one word / plasma notification. On-screen state
   and outcomes ride the one session-bus status API (the Daemon status API
   and command toast section) into the overlay toast and the panel widget.

**v1.5:** AT-SPI menu-bar lane (`pyatspi`, `doAction` on menu items — app-agnostic,
keymap-free; Qt bridge flags; Plasma QML tree is weak — don't plan against it).
**Later:** qutebrowser `:hint` numbers (browser-owned hints, zero overlay).

## Event bus (VS-128, decision-48)

Every pipeline decision is published as a typed event before its side effect runs
(`src/linux_voice_access/events.py`): 17 frozen dataclasses mirroring the
`events.jsonl` contract, one reactivex `Subject` per kind, consumed via
`events.stream(events.Deliver)`. A subscriber consumes the kinds
it declares; there is no filtering in subscriber code. Families that share a full payload and
are consumed together are one kind with an enum variant; variant axes inside a kind are
`StrEnum` members (`LockAction`, `ConfirmOutcome`,
`ConfirmKind`, `DeliveryRoute`), so on-disk strings stay identical.

The pump is reactivex's `EventLoopScheduler` on one daemon thread (started lazily, the
first scheduled action): the only thread touching the Subjects,
because `Subject` is not thread-safe across publishers; it also fixes the one global order
every merged subscriber sees. `publish()` never blocks the pipeline. A raising dispatch is
reported once on stderr and never kills the bus. With no subscriber attached the bus
is inert and no thread starts.

`DebugLog` is a bus subscriber and still owns the file format: `events.jsonl` and
`orphan-events.jsonl` keep the same event names and field sets, since e2e tests and the
replay tool read them across the process boundary. `events.FILE_SHAPE` — derived from
the kinds themselves — is the vocabulary `debuglog` writes and validates against; the
writer composes its own bus subscription (`rx.merge` of the kind streams). Arguments and
pasted text exist on the in-memory
`Deliver` event only — nothing new reaches disk (privacy invariant).

Delivery is NOT routed through the bus: the bus is observation. Actions (executors, paste,
toast) stay direct calls, so a subscriber can never break voice control. Design and migration
phases: `docs/EVENT-BUS-REFACTOR.md`.

## Command map contract

Row = `phrase(s) -> executor -> args -> confirmation`. The map is the attack
surface: keep it human-readable and versioned, and review every change like a
script. Wake-prefix + mode announcements per
EasySpeak's anti-injection pattern.

Executors: `keys` (xdotool / uinput), `kde` (kglobalaccel), `launch`
(systemd-run), `open_app` (VS-22 — the spoken name resolves at fire time
against the installed apps' `.desktop` catalog; `[apps].aliases` words
resolve first), `focus_window` (VS-23 — the window lane below), `atspi`
(VS-24 — the focused app's accessibility tree; `target`
is the sub-command `click`/`focus`/`list`). The `mode` action
(VS-4.4) is daemon-owned: `deliver()` intercepts it before `executors.run`
— which raises on the action by contract, so a router without the intercept
can never fall through to `launch` — and `target` is one of
`command|default|dictation`. Three more actions are daemon-owned the same way:
`hotword` (VS-35 — a match opens the routing gate via the wake path),
`insert` (VS-19 — punctuation rows; `deliver()` pastes the `target` verbatim
through the dictation paste branch so the paste gate governs glyphs exactly
like dictated text), and `grid` (VS-131 — the voice-mouse grid session below;
`target` is `show|hide`). `also = [...]` adds first-class
phrases to one entry; `args = true` makes the phrase a verb and captures the
rest of the utterance as its argument (`click save as` → `save as`). Exact
whole-utterance matches keep priority over every verb prefix, so a static
phrase is never swallowed by a verb; the loader still refuses a phrase claimed
twice, and nothing is fuzzy at the routing layer. An entry may add
`confirm = true` to require a spoken confirmation before it fires (VS-68,
decision-23); a review catches a bad typed map row but not a bad spoken second
word, so reserve the flag for irreversible actions and leave it off by default.
The daemon always treats an `args = true` verb as flagged, because its argument
is free text.

`repeatable = true` (VS-87) declares an entry that also accepts a trailing
count: `up ten`, `page down five times`, `up 10`. It is consulted only when
neither the exact match nor a verb route took the utterance, and the longest
phrase-shaped head must equal one repeatable entry's phrase or alias —
so `move window to desktop two` stays a single-shot exact match forever. The
count parses through the same spoken-number table as the desktop numbers
(1..999); a ceiling (50) refuses an over-count by name, never clamps, never
dictates. The burst runs as one gesture: N paced dispatches through the
ordinary executor seam, one segment line naming the digit (`up 10`), one
outcome event carrying the count. The loader validates the flag as
incompatible with `confirm` and `args`: the confirmation lane never repeats.

The `atspi` lane's safety net is inside the executor: one element fires or none
does, and the executor checks a dangerous name before any D-Bus call. The list
has two tiers (decision-23). Tier 2 (delete/close/quit/trash/…, extended by
`[atspi].extra_destructive`) arms the confirmation lane instead of firing: the
overlay panel names the action, the target and both gestures, `yes` or the
phrase shown on the panel presses the stored element, `no` or any other
utterance cancels, an unanswered arm expires, and `[exec] confirm = "off"`
lowers tier 2 back to first-contact firing. The daemon refuses tier 3
(shutdown, restart, reboot, log out/off, format, erase, empty trash, force) on
every path: no config key reaches it, and the confirmation lane cannot lower it.

The `focus_window` lane (VS-23) rides KWin's own window list —
`org.kde.KWin` `/WindowsRunner` `Match`/`Run` over qdbus, both stacks, no
keystroke injection: `Run` activates. Candidates are filtered to the current
desktop and activity before the VS-22 normalized ladder (exact, unique
prefix, named refusal) runs over window captions and app names. Exactly one
qualifying window activates; two or more always raise the numbered pick card
(max 10) — never a guess; zero refuses by name, never by launching. While the
card is up the dialogue owns the utterance: a number within the shown range
activates through the map's own verb row, `cancel`/`escape` take the card
down and fire nothing, every other utterance is swallowed, and an unanswered
card expires on a timer. On X11 the card cannot be drawn (no layer-shell),
so ambiguity there refuses by caption. A name the runner misses is retried
space-and-punctuation-free, then under the app name the user's alias gives
it (`[apps].aliases`, which `open_app` resolves too).

Router modes (VS-4.4, owner ruling 2026-12-13 — Windows Voice Access
parity): the three map phrases `command mode`, `default mode`, `dictation
mode` (plus their `switch to <name>` aliases) are reserved commands that the
router recognizes from every mode and never passes through as text.
`command mode`: the router logs a map miss ONLY — it types nothing, pastes
nothing, and sends no overview keystroke (the hands-free-browsing safety mode).
`default mode`: hit fires, miss pastes — the shipped route, and the mode at
every daemon start (a restart can never come up silent). `dictation mode`:
the router is off, every utterance becomes literal text, map phrases and
verb arguments included. A switch takes a live confirmation arm down
(decision-23's rule, named). The mode lives in daemon-local state (a
`RouterMode` holder, never a bare `mode`); while dictation mode holds, the live
command gate routes only the switch phrases, so transcription keeps the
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
only reports: no countdown, no affordances, input-transparent like the
panel, embedded in both stack windows (layer-shell / plain Qt). `toast.py` owns
every hold — 2.0 s for the mode and startup cards, 1.2 s for the
mic pair, 3.0 s for the failure card — shows a card at most once per 30 s, and
hooks ONLY the daemon's existing failure lanes (press refused, stream error,
zero frames, dead input); it detects nothing of its own. The seven state
payloads are fixed strings, so the log line `overlay toast shown: <heading>`
records which state reached the compositor without ever carrying a word of
speech. A fired command can name itself on the same surface: the command
toast (the next section) is flag-gated and changes nothing about these
cards. When the helper cannot draw, the run loses the card and the capture
route keeps running.
Owner ruling 2026-12-13 rejected stock Plasma OSD
(`org.kde.osdService.showText`): one line, global hold, fixed pill shape; its
`showText` remains a candidate fallback channel for the failure card only, as a
follow-up.

## Voice-mouse grid (VS-131; intentional clicks ruled 2026-12-26, VS-127)

`show grid` covers the output under the pointer with nine numbered zones;
a bare spoken number drills one zone into nine and hovers the pointer at
the new sub-grid's center — it never fires a button. Clicks in the grid
are intentional only (owner ruling 2026-12-26): the grid's click grammar
is identical to the number overlay's, so `click <n>` / `right click <n>`
/ `middle click <n>` act at zone n's center at the CURRENT drill level —
any level, a coarse zone included — with that row's button, and end the
session; a button that cannot be delivered is refused, never degraded to
left. When a subdivision would fall under the drill cap (short edge
under 60 px, or the depth cap), the bare number hovers that zone's
center instead of drilling, and repeated numbers re-hover to other zones.
The route to content the accessibility tree never exposes is therefore
two utterances where the old auto-click used one, and the speaker always
knows which point will be clicked. `hide grid`, `cancel` and `escape`
dismiss with nothing fired; a competing overlay command (`show numbers`
and its family, or a new grid) replaces the grid after a clean teardown.
An open grid stays up unattended — there is no timeout, because the grid
is a slow, deliberate interface and `show numbers` has none either
(owner ruling 2026-12-26). The dialogue is decide's rule 5, ahead of the
focus-pick rule and the mode gates: while a grid is up it owns the
utterance — the nine numbers drill and hover, the click family naming a
number acts grid-internally (it never dismisses-and-routes to the
element ladder), the cancel words dismiss, the replacing commands route
after teardown, and every other utterance is swallowed before any
executor sees it.

The session is daemon-local state in `grid.py`, written only on the
utterance lane: one holder, and every way the session ends (cancel,
replacement, click, daemon dismissal) calls the same dismiss_grid()
teardown on that lane — no locks, no timers, no second piece of state.
Teardown always restores the pointer to its session-start position — the
one point `show_grid` recorded, which no hover ever re-arms (the
one-origin rule, pinned by a drill-hovers-then-cancel test) — a warp
only; a teardown never fires a button. Every failure before the button
refuses by name and fires nothing; a refused grid click keeps the zones
up, while a fired or refused button always ends the session. Hover,
drill and click each log one self-reporting line (coordinates and zone
numbers, never words). The `grid` action is daemon-owned like `mode`:
`deliver()` intercepts it and `executors.run` raises on it by contract.

The pointer rides one seam per stack behind the same interface, shared
with the named-element buttoned click lane (VS-127: the daemon wires one
backend instance into grid.py and executors.py). The read is the one-shot
KWin script channel extended with a `SetCursor` push
(`workspace.cursorPos` plus `workspace.screenAt(...).geometry`, both proven
on kwin_wayland and kwin_x11); the output rectangle for the zones comes from
the same push. Wayland motion is relative batches on the daemon's own uinput
device (EV_REL and BTN_LEFT — joined at the device's one UI_DEV_CREATE, with
BTN_RIGHT and BTN_MIDDLE since VS-127, one device still), closed-loop
against the read — KWin applies pointer acceleration to the device, so the
daemon sends the measured delta, re-reads, and sends the remainder; a warp
that has not converged in the bounded reads refuses and clicks nothing. X11
warps, reads and clicks (`xdotool click 1/2/3`) through xdotool, with the
KWin push only for the output rectangle. `scripts/GridCard.qml` draws the
zones in the panels' Breeze language (same palettes, hairline zone borders,
large outlined numbers), input-transparent, embedded in both stack windows
through the helper's existing pipe (`show_grid`/`hide_grid` beside `pick`).
Self-report lines per the listener-lane rule: the first cursor read, the
grid shown, the first drill, and one line per hover.

## Daemon status API and command toast (VS-74, decision-41)

One daemon-side session-bus interface feeds every caption surface:
`org.linuxvoiceaccess.Status` at `/org/linuxvoiceaccess/Status`
(`src/linux_voice_access/statusbus.py`, dbus-fast, activation.py's
never-crash discipline). Surfaces are thin consumers: they compute
nothing, and the daemon carries no per-surface code. A late joiner reads
the truth once, then follows the stream:

- `GetStatus() -> ssss`: capture state (the tray's names
  `idle|rec|think`), the current router mode
  (`command|default|dictation`), the last segment's text, and its kind
  (`command|dictation`; text and kind are empty until the first
  segment).
- `CaptureStateChanged(s)` on every capture-state transition,
  `ModeChanged(s)` on every router-mode switch, `SegmentShown(ss)` on
  every finished segment. A fired command carries the map's canonical
  `say` phrase, never the utterance; a dictation carries the paste
  attempt's text whatever the paste's outcome.

Privacy (decision-41): segment text crosses the session bus — same
user, machine-local, accepted. Outside debug logging it is never logged or
persisted (owner ruling 2026-12-25: debug mode logs everything verbatim by
design; with debug off nothing is written). A statusbus line may name a
signal, a kind and a character count, never the text.

Self-report (the AGENTS.md listener-lane rule): the lane logs its
registration on the bus, names the first signal sent, and names the
silence once when capture has been `rec`/`think` for 30 s with nothing
emitted. A dead or absent bus lane downgrades to one logged warning per
miss streak; no route ever loses a segment to a surface.

The command toast is the overlay surface's one consumption: with
`[overlay].command_toasts = true` (the shipped default is false), a
fired command shows its canonical `say` phrase as a ModeToast card
pinned to the top edge of the primary screen for 3.0 s. A dictation
segment never toasts, and the flag gates no other card: the VS-88
mode, mic, startup and failure cards behave exactly as before. The
toast wire payload gains an optional `placement` field (`"center"` is
the QML default, `"top"` the command card); a card without the field
paints as it always did, on every screen. The Plasma panel widget
(VS-74.1) is the second surface: it subscribes to the same bus and
adds no daemon code.

## Static analysis toolchain (VS-110, 2026-12-17)

Decision: the whole pass/fail surface runs in `scripts/run_tests.sh` — Gate 0
`ruff check` over `src/`, `scripts/` and `tests/`; Gate 0b the typecheck
ratchet; then the unit suite, in which `tests/test_style.py` enforces the
WRITING.md naming rules by AST. A missing gate tool fails the run; gates never
skip silently.

ruff (pinned `ruff==0.17.7`, `pip install --group dev`): formatter first,
`line-length = 100`, then lint families E4/E7/E9/F (defaults), B (bugbear), UP
(pyupgrade), SIM, C90, N (pep8-naming), PERF, C4, RET, RUF, plus the individually
adopted VS-112 rules `T201` (no bare print in production; the daemon logs via
`sys.stderr.write`), `PLR2004` (named values over magic comparisons), `PLW1510`
(every `subprocess.run` declares whether a non-zero exit matters), and the
mechanical `PLR0402`/`PLC0207`/`PLC0206`/`PLW3301`. Deliberate exemptions, each
with its reason in `pyproject.toml`: `C901` complexity (the daemon/resolver
state machines are dense by design; owner confirmed it off 2026-12-17) and the
never-selected rejects — `TRY003` (raise-site messages are the K1 boundary
doctrine), `TRY004` (config validation raises ValueError: bad input, not a
caller bug), `PLW0603` (module globals are the documented test seams),
`PLC0415` (lazy imports keep optional host bindings off module load), `PLR09xx`
(the C901 ruling). The `N818` exception-naming check is ON: the two classes it
flagged took the `Error` suffix (`ConfirmRequiredError`, `HelperDownError`)
by owner ruling 2026-12-17. Per-file: `denoise.py` N806 (WRITING.md N2 math symbols),
`capture.py` SIM115 (the stream-mode wav handle outlives the open call by
design), `tests/fakepkg/pyatspi.py` naming rules (the fake must speak the real
camelCase AT-SPI API), `tests/**` + `scripts/**` + `stt/cli.py` print/
magic-value/subprocess waivers (CLI output and harness inspection are their
product).

Type checker: `basedpyright==1.40.2`, mode `recommended` — that is the full
pyright-strict error surface; basedpyright's extra implicit-Any rules
(`reportUnknown*`) stay ungated warnings as the later tightening list.
`pythonVersion = "3.14"` is load-bearing: unparenthesized multi-exception
`except` (PEP 758) is legal here and was syntax errors under the default
target. Host-only bindings (`gi`, PySide6) are excused by file-level pragma,
never by weakening the rule globally. The ledger lives in
`tests/typecheck-baseline.json` as per-(file, rule) counts;
`scripts/pyright_ratchet.py` fails on any growth, and a clean full pass banked
the seed at 379 down to 17 (the 17 are `reportConstantRedefinition`: uppercase
module state whose rename ripples into tests — separate card). Plain pyright
was rejected after probing: no rule can flag a redundant local annotation, so
`tests/test_style.py` locks that ruling instead.

`tests/test_style.py` (AST, runs inside the unit suite): N3 type-tag suffixes
fail hard with a documented vocabulary whitelist (`state_set`, `tab_list`,
`allow_list`, ...); N2 short names are a ratchet ledger keyed
`file::name -> count` in `tests/style-naming-baseline.json`, so line moves
never re-anchor it; redundant local annotations (`x: int = 5`) fail hard,
function bodies only — class-level AnnAssign are NamedTuple/dataclass fields.
