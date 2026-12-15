# voicectl — Design Spec (normative)

Distills the locked design. Evidence, benchmarks, and alternatives-trimmed live in the
research record: `docs/voice-control-plan.md` (2026-11-02 passes).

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
   same day by decision-7) · **hot-mic**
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
