# voicectl — Design Spec (normative)

Distills the locked design. Evidence, benchmarks, and alternatives-trimmed live in the
research record: `../../probe/docs/voice-control-plan.md` (2026-11-02 passes).
Changes here require a changelog line at the bottom.

## Target platform

Fedora, KDE Plasma 6, **X11 session** (re-confirmed 2026-11-02; hygiene check
`loginctl show-session <id> -p Type`). Zen-class x86-64, CPU-only ASR, PipeWire, Python 3.14.
Wayland = supported appendix (ydotool + one udev `uaccess` rule; wtype dead on KWin).

## Process model

One user-level daemon (`systemd --user`) + tray icon (mode state, engine/profile picker,
kill switch = `wpctl` mute-all + daemon suspend). No root services, no setuid, no kernel
modules. Everything below runs in this one process (threads), plus engine subprocesses
behind the `transcribe` boundary.

## Pipeline

1. **Wake:** PTT hold (passive Xlib/pynput listener, press/release) · toggle ·
   **hot-mic** (owner-chosen primary; quiet room): mic live, Silero VAD v5 gates
   utterances (≈0.8 s trailing silence, 60 s cap); dictation behind a spoken wake
   prefix; commands matched on the grammar lane.
2. **Capture:** `pw-record` → 16 kHz mono s16le → tmpfs, hard caps, never persisted.
3. **Segment:** VAD segments 5–15 s (long audio = segment+stitch; unsegmented
   >15 s passes degrade).
4. **ASR server:** resident (cold load ~7 s kills UX), engines behind one
   `transcribe(wav) -> text` boundary:
   - **Parakeet TDT 0.6B v3 int8** (ONNX/sherpa) — prose default (~RTF 0.024, ~1.5 GB)
   - **Moonshine v2 streaming small/medium** — live partials (MIT weights)
   - **whisper.cpp large-v3-turbo-q5_0 + persistent glossary `--prompt`** — term-rich
     dictation (only steerable family; "Redis and Postgres" class)
   - **Vosk small-en-us (dynamic vocabulary) vs sherpa-onnx KWS (streaming keywords)**
     — exact-phrase command lane; A/B at B1. Grammar-locked = zero-hallucination path.
   Threads pinned 4–8 away from GPU-server cores. Full stack ~3 GB resident.
5. **Router:** exact-phrase match against versioned, sha256-audited TOML map
   (`grammar/`); match → named action; no match → dictation path. No LLM in execution.
6. **Executors (X11, zero privilege):** `keys` (xdotool; **per-app-class keymaps** —
   Konsole `Shift+Prior` vs browser `Prior`), `text` (xclip + one synthetic Ctrl+V,
   clipboard save/restore), `kde` (kglobalaccel `invokeShortcut`, kdotool windows/
   desktops), `launch` (`systemd-run --user`). v1 verbs: page/scroll, overview, grid
   view, switch window, desktop next/prev, press <key>, launch <app>, media.
7. **Feedback:** `spd-say` one word / plasma notification.

**v1.5:** AT-SPI menu-bar lane (`pyatspi`, `doAction` on menu items — app-agnostic,
keymap-free; Qt bridge flags; Plasma QML tree is weak — don't plan against it).
**Later:** qutebrowser `:hint` numbers (browser-owned hints, zero overlay). **Rejected:**
screen grids (slow).

## Command map contract

Row = `phrase(s) -> executor -> args -> confirmation`. The map is the attack surface:
human-readable, versioned, reviewed like a script. Wake-prefix + mode announcements per
EasySpeak's anti-injection pattern.

## Safety invariants

Transcripts: non-persistent, non-logged, non-networked. Mic muted outside sessions.
Tray = honest capture state. Kill switch one hotkey away. No credential entry via voice.
No destructive verbs (no `delete`/`confirm` verbs) in v1 maps without typed confirmation.

## Milestones

- **B0** host facts via owner one-liners (session type record, `dnf` presence, mic source).
- **B1** bench (this repo's `bench/`): WER on owner utterances incl. glossary terms,
  RTF, RAM, latency loop, 1-min segmented dictation, KWS/Vosk A/B, EasySpeak X11 smoke,
  AT-SPI verify (Accerciser). Output doubles as Moonshine README table (upstream PR).
- **B2** daemon MVP: PTT → Parakeet → clipboard-paste; tray; hotkeys.
- **B3** command lane + hot-mic + map v1. **B4** streaming partials + glossary routing.
  **B5** pedal (udev hwdb, owner-run) / Stream Deck.

## Changelog

- 2026-11-02: spec distilled from locked design (Option A, own daemon; neru parked;
  grids rejected; AT-SPI v1.5 lane; engine set + modes as above).
