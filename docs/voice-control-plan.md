# Voice / STT Control Plan — Research Notes

> **2026-11-02: project spun out to its own repo — `/project/voicectl/` (code, bench, normative
> spec in `docs/DESIGN.md`). This document remains the research record; new design changes go
> to the repo spec.**

_Last updated: 2026-11-23_
_Status: **research record — superseded by the running daemon.**_

The engine question this doc opened is closed: `parakeet-unified-en-0.6b` int8 on CPU, measured
on the owner's own corpus (`voicectl/bench/results/DECISION.md`, decision-322). Dictation is
live on the host — toggle and hold PTT, segment-wise live paste, tray kill switch, per-app paste
chord — owner-verified 2026-11-23. The engine ranking and scout payloads below are the
2026-08..10 research that led there: history, do not re-run. Open work is the `HIGH-stt` lane on
the board (`backlog task list --exclude-status Done --plain`); current behaviour is the repo's
`README.md` + `docs/DESIGN.md`.

## Goal

Stop typing and clicking so much. Concretely: get speech → text into whatever window has focus,
and eventually speech → "do this thing" for a small set of repeatable commands.

The user's framing is honest and this doc takes it seriously: **STT and agentic PC control are
moving fast right now, so the plan is written as a research plan, not a shopping list.** Anything
below marked `VERIFY` is a claim I have not confirmed against this host.

## Why this is not a one-evening project on *this* host

Four constraints from `docs/host-profile.md` and `docs/decisions.md` shape every option:

| Constraint | Fact | Consequence |
|---|---|---|
| **Privacy posture** | Local-only hardening on the host | Cloud STT = shipping raw audio to a third party. It contradicts the hardening plan. Local-only is the default assumption. |
| **GPU is spoken for** | The host GPU serves the local LLM server (large-context int8 KV) | STT must be **CPU-only** while the LLM server runs. Do not co-locate on the GPU. |
| **Commit accounting is tight** | `vm.overcommit_memory` is back at **0** → CommitLimit is below Committed_AS on a heavily-loaded box | Not the LLM server's problem (already committed, runs fine). It does mean a *new* multi-GB STT allocation can be refused. See "Live measurement" below. |
| **Root disk at 85%** | ~290 GB free on `/` | Model weights go to the dedicated offload volume under `/run/media/<user>/offload/agent-models`, same policy as the LLM server. |

### Live measurement (2026-10-04, read from the container's view of host `/proc/meminfo`)

```
vm.overcommit_memory = 0     vm.overcommit_ratio = 50
CommitLimit:   73,099,996 kB   (~69.7 GiB)
Committed_AS:  96,595,976 kB   (~92.1 GiB)   <-- already over the limit
MemAvailable:  52,630,352 kB   (~50 GiB)
```

**What this does not mean:** Strata is fine. The heuristic gates only *new* large allocations, and
Strata's ~45 GiB is already committed — it has been running on this host since 2026-10-03 with
`overcommit_memory=0`. See `docs/decisions.md` 2026-10-04 (podman-era memory constraints closed).

**What it does mean for this project:** a local STT model is a *new* multi-GB anonymous allocation,
which is exactly what the kernel refuses in that state. Resolve it before Phase 1 code: raise
overcommit (`outbox/archive/2026-10-03-raise-vm-overcommit-for-llm.sh`, archived 2026-10-10), pick a small model (Vosk-class,
~1 GB), or prototype with Strata unloaded.

Plus one ergonomic constraint that decides the architecture: **an always-on microphone is not
acceptable on a machine that also runs an agent with shell access.** Explicit trigger (push-to-talk)
is the design assumption, not a preference.

## The four architectures (these are different products, not one product)

| # | Architecture | What you get | Risk | My read |
|---|---|---|---|---|
| **A** | **Dictation** — PTT hotkey → transcribe → text injected at cursor | 80% of the typing relief | Low | **Start here.** No PC control, no LLM, offline, reversible. |
| **B** | **Command grammar** — PTT → local intent match → run a script / hotkey | "open Obsidian", "start Strata", "run the collector" | Medium | Second. Deterministic, offline, auditable. This is where the agent-harness handoff lives. |
| **C** | **Voice → pi** — dictation feeds the agent harness directly | Voice-driven sysadmin session | Medium | Falls out of A for free (A injects text where the cursor is; pi's editor is a window). Worth testing explicitly, not building separately. |
| **D** | **Agentic PC control** — LLM sees the screen, moves the mouse, clicks | Actual automation of GUI apps | **High** | **Defer.** See "Why D is not ready here" below. |

Recommendation: **A → B → (evaluate C) → D last, in a sandbox, with a hosted model.**

## Why D is not ready here

Three grounded reasons, not vibes:

1. **The local model is not a computer-use model.** Strata is serving `swift-1.5-iq3_s` (since
   2026-10-10; was iq3_xxs) — a 3-bit quant of a Flash-Next-class MoE, tuned for text coding and
   tool calls. Computer-use agents need strong vision + long-horizon GUI grounding. Vision is
   **on** since 2026-10-04 (1024 image tokens, CPU encoder), so screen-reading is technically
   possible; the quantization targets text quality, not visual grounding, and the *acting* half
   is what this model is not suited to.
2. **The good computer-use stacks are cloud stacks** (Anthropic computer-use tool, OpenAI's
   agent/GPT-5-class computer control, UI-TARS-style open agents). Feeding a screen capture of a
   LUKS-encrypted, hardened personal workstation to a hosted model is a direct conflict with
   `docs/security-hardening-plan.md`. If we do D, it happens in a throwaway VM with a scrubbed
   profile, not on the desktop session.
3. **Failure mode is hostile.** A mispredicted click on a real desktop session hits the real
   filesystem. This is the same class of risk as running an unreviewed outbox script, and we do not
   do that here.

Field is moving fast — that is an argument for **staying in A/B, which are stable**, and
re-evaluating D on a schedule rather than adopting it now.

## Component candidates (all `VERIFY` against the live host before we commit — OS version unverified since the 2026-08-16 collection; fc43 kernel observed 2026-10-05)

### Audio capture
- Fedora desktop audio is **PipeWire + WirePlumber** (fc42-era claim; host OS unverified since
  2026-08-16). `VERIFY`: `wpctl status`, `pactl list short sources`.
- Need: the actual mic device, sample rate, whether the mic is USB/analog, and whether any echo
  cancellation is already in the signal path (WirePlumber may already insert filters).

### STT engine (local, CPU)
| Candidate | Class | Notes | Status |
|---|---|---|---|
| **whisper.cpp** (ggml) | C/C++, CPU, quantized GGUFs | Best quality-per-watt for local CPU; streaming demo exists; Fedora packaging `VERIFY` (`dnf repoquery --installonly '*whisper*'`) | **Top candidate** |
| **faster-whisper** (CTranslate2) | Python, CPU int8 | Easy to script, good throughput; host Python is 3.14 — `VERIFY` wheel availability for 3.14 | Strong runner-up |
| **Vosk** | C, tiny models, true streaming | Very light, real-time, noticeably weaker on names/accents/code | Fallback for low-resource |
| **Moonshine** | C, streaming, English | Small and fast; English-only, young project | Watchlist |
| **NVIDIA Parakeet / Canary** | NeMo, int8 CPU possible | Excellent EN-US scores; heavier stack, GPU-leaning | Research only |
| **Cloud** (OpenAI/Deepgram/Google) | API | Best quality, zero local load | **Conflicts with privacy posture — opt-in only, explicit header** |

Decision axis that matters more than the leaderboard: **your vocabulary.** Filenames, `llama-server`,
`gfx1100`, `/run/media/<user>/offload`, CLI flags, and shell punctuation are what break STT, not prose.
We need a 10–20 utterance corpus from real usage before picking an engine.

### VAD / trigger
- `silero-vad` (ONNX, tiny, CPU) for endpointing; `webrtcvad` as the boring alternative.
- Trigger options: KDE global shortcut (PTT on keyboard), **hardware button** (USB foot pedal,
  Stream Deck — Linux support `VERIFY`). A physical PTT button is the single highest-value
  ergonomics purchase in this whole plan; it removes the "is it listening?" ambiguity entirely.

### Text injection (the risky part — session type decides everything)
`docs/host-profile.md` says **X11 session via Xorg**. Fedora + Plasma defaults to Wayland
(fc42→fc43, OS unverified), so
this is the first thing to confirm: `VERIFY` with `loginctl show-session $(loginctl | awk '/c/ {print $2}') -p Type`.

| Path | Works on | Notes |
|---|---|---|
| `xdotool type` | X11 only | Simple; breaks on non-US layouts and some Unicode |
| `ydotool` + `ydotoold` | X11 **and** Wayland | Needs `/dev/uinput` access (`VERIFY` perms) — system-wide input capability, treat as privileged |
| `wtype` | Wayland | Wayland-native typing |
| **Clipboard + paste** | Both | Write text to clipboard (Klipper), then simulate one paste keystroke. Far less invasive than keystroke injection; my default choice for dictation |

Clipboard-paste-first is the conservative call: one keystroke, no synthetic keystream into
arbitrary windows, easy to audit.

### Optional feedback
- TTS for confirmation ("done", "failed"): `speech-dispatcher`/`spd-say`, or **Piper** (local, low CPU).
  Do not build this before A works; audio output before audio input is a good way to learn what you
  actually want.

## Risks (name them before writing code)

1. **Mic as an attack surface.** Voice is an unauthenticated command channel. TV audio, other
   people, and your own phone calls become instructions. PTT-only, no wake word, no always-on
   capture. Any component that can execute commands must require an explicit held-key trigger.
2. **Prompt injection via speech.** If a transcript is handed to an LLM that can call tools, anyone
   who can speak near your mic can prompt your agent. Mitigation: B (deterministic grammar) for
   anything that acts; LLM only for text shaping, never for command execution, until we have
   reviewed outbox-style gating for voice too.
3. **Transcript data is sensitive.** You will dictate filenames, URLs, health details, half-read
   credentials. Default: no transcript logging, no persistence, nothing to the network. If we log,
   it goes on an encrypted volume with a retention window.
4. **Input injection is root-adjacent.** `uinput` can type into a root shell or a password dialog.
   Scope it: a dedicated user-level daemon, no setuid binaries, no sudoers entries without a header.
5. **Latency kills adoption.** If dictation takes >1 s to land after you release the key, you will
   go back to typing. Measure end-to-end latency in Phase 1 before optimizing quality.
6. **Resource contention with the LLM server.** CPU STT steals cores from the inference engine (decode is
   already 73–94 tok/s on the host CPU). Pin the STT process to a core subset (`taskset`/systemd
   `AllowedCPUs`) and keep it off the GPU.
7. **Commit accounting is tight.** `Committed_AS` exceeds `CommitLimit` with `overcommit_memory=0`
   (see "Live measurement" above). Strata is unaffected — it is already committed. A *new* multi-GB
   STT allocation is the thing that gets refused, so settle this before Phase 1 code.

## Research questions to answer (in order)

1. **Session type: X11 or Wayland?** Decides the entire injection layer. (one command)
2. **What is the mic, and what does PipeWire see?** Decides capture path. (collector below)
3. **How much commit/RAM/VRAM headroom exists with Strata loaded and a normal desktop session
   running?** Decides model size. (collector below)
4. **What do you actually say?** Collect 10–20 real utterances (commands + dictation) and score
   candidate engines against them. This is the real benchmark.
5. **PTT trigger: keyboard shortcut or hardware button?** Budget question, ~$0 vs ~$40–150.
6. **Is dictation into pi (C) enough, or do you need GUI automation (D)?** Answer this *after* A
   has been used for two weeks. Most "I need PC control" needs turn out to be dictation + a handful
   of B commands.
7. **If D is ever adopted: which model, and where does the screen go?** Hosted frontier model in an
   isolated VM, or not at all. This is a privacy decision, not a technical one.

## Phased plan

**Phase 0 — facts (no cost, no changes).** Run the collector below. Confirm session type, mic,
PipeWire, headroom. Answer research questions 1–3.

**Phase 1 — dictation MVP (A).** PTT held key → capture ~5 s → local transcribe → clipboard write +
paste. One script, one model, CPU-only, pinned cores. Acceptance test: end-to-end latency < 1 s,
transcription of your own utterances ≥ 90% usable without editing.

**Phase 2 — command grammar (B).** 5–10 deterministic intents mapped to scripts
(`start strata`, `stop strata`, `run collector`, `open <app>`, `focus <window>`). Local matcher, no
LLM in the execution path. Each intent is a reviewed script — same outbox discipline as host changes.

**Phase 3 — evaluate C.** Use A against pi's editor for real sysadmin work. Report: does voice
input survive contact with a terminal? (Terminal input methods, bracketed paste, and multiline
editors are where this usually breaks.)

**Phase 4 — D, only if 1–3 earned it.** Isolated VM, hosted model, screen capture of the VM only.
Re-read the field first: this doc will be stale in weeks. Track: Anthropic computer-use tool,
OpenAI's computer-use/agent line, UI-TARS / OSWorld-line open agents, Screenpipe-style screen
memory, and MCP desktop-control servers. `VERIFY` all of these; I have not checked their current
state, licensing, or self-hosting status.

**Phase 5 — ergonomics.** Hardware PTT button, TTS confirmation, layout tuning.

## What I need from you to make the next decision

Run the collector and drop it in `inbox/`:

```bash
./scripts/collect-voice-input.sh
```

Then, no tooling required — just answers:

1. Which 3 activities eat your typing time today? (be specific: "writing these outbox scripts",
   "chat in pi", "Dolphin file renaming", "browser form filling")
2. Keyboard PTT, or are you willing to buy a foot pedal / Stream Deck?
3. Would you send audio to a hosted STT API if it were dramatically better, or is local a hard rule?

## Explicit non-decisions (deliberately not decided yet)

- STT engine choice — needs the utterance corpus (question 4).
- Injection method — needs the session type (question 1).
- Whether agentic PC control happens at all.
- Any systemd unit, udev rule, sudoers, or setuid component. None proposed, none approved.

---

# 2026-11-02 RESEARCH RESOLUTION (supersedes sections above where marked)

_Two scoped scouts (engines / command layer) + user-answered facts. Research only — nothing
installed. Full scout payloads: `agent://SttEngines`, `agent://SttCommands` (expire; the numbers
below are the durable copy)._

## Facts resolved
- **Session = X11 (user re-confirmed 2026-11-02; host-profile:33 agrees).** Hygiene one-liner to
  pin it on record at next collection: `echo "$XDG_SESSION_TYPE"; loginctl show-session <id> -p
  Type`. Consequences: zero-privilege injection (xdotool/XTEST) is PRIMARY; Wayland branch
  (ydotool+ydotoold + one udev uaccess rule; wtype dead on KWin; portal buggy) stays as the
  migration appendix. Engines/modes/router/VAD are session-independent.
- **RAM: ~30 GB free with Strata loaded** (user) → the commit-refusal constraint is empirically
  dead; model class is unconstrained (footprints still reported).
- **Mic: USB, working** (user) → capture = `pw-record` 16 kHz mono; mic is not a selection factor.
- License rule clarified (user): **open weights mandatory; open training data NOT required** →
  CC-BY-4.0 model weights PASS (attribution only). OSI-strict reading retired.
- `scripts/collect-voice-input.sh` has a `2>&dev/null` typo (writes a file named `dev/null`);
  collector never ran cleanly — gate superseded by the answers above. Fix when next touched.

## Engine ranking (CPU-only, Zen5-class numbers)
1. **Parakeet TDT 0.6B v3 int8 (ONNX, sherpa-onnx / onnx-asr)** — dictation #1.
   WER: LS-clean 1.93 (fp) / 0.91–2.72 (int8 across benches); OpenASR avg 6.34.
   RTF: **42× realtime (RTF ≈0.024) on EPYC 9575F (Zen5, AVX-512)** — same CPU class as the
   9950X; 0.028–0.05 on 9800X3D/EPYC; RSS 1.1–1.7 GB; weights ~670 MB CC-BY-4.0, runtimes MIT/Apache.
2. **Moonshine v2 streaming small/medium** — MIT code AND MIT weights; streaming partials;
   RTF 0.038–0.063 (Xeon 4c ggml); WER LS-clean 2.61/2.17, OpenASR avg 7.84/6.65; ≤1.2 GB.
   **No published Linux-x86 latency numbers exist** (README column empty) → local bench mandatory.
   Alt for live partials: NeMo FastConformer-RNNT 0.6B int8 (WER 4.4%, RTF 0.248, sherpa).
3. **whisper.cpp large-v3-turbo-q5_0** — vocabulary-steering tier ONLY (547 MiB; fc43 rpm exists;
   ~3.5 s per short clip = far too slow for the PTT hot path). Only Whisper family has steerable
   prompting/biasing; Parakeet+vocab = 5× slower + over-correction.
4. **Vosk small-en-us (40 MB, Apache-2.0)** — command-lane engine: dynamic-vocabulary =
   **closed-grammar recognition** (zero-hallucination commands). WER 9.85 = unsuitable for dictation.

## Cross-engine hard constraints
- **CLI vocabulary breaks every engine** ("Redis and Postgres" mis-heard by ALL in the i5-11600K
  command-suite) → the whisper.cpp steering tier is the answer for term-rich utterances.
- **Keep the ASR resident**: cold model load measured **7.19 s** → warm server process mandatory.
- **>15 s utterances degrade** all tested engines → hard 15 s PTT cap.
- **Thread pinning 4–8** (`taskset`/`OMP_NUM_THREADS`): encoder = 97.75% of Parakeet time, thread
  efficiency collapses to 44% at 8 threads; pin away from Strata's cores.
- Python 3.14: cp314 wheels exist for onnxruntime / sherpa-onnx / faster-whisper; moonshine-voice
  is py3-none → **no source build needed** for any candidate.

## Command layer verdict: vibed daemon (nothing off-the-shelf fits)
- ArchSpeakr and GNU Eyes-Free Linux **do not exist** (0 repos, 0 hits — hallucination-grade
  citations purged). Talon = closed-source freeware → FOSS rule out. Voice Control Kit = Windows.
  **EasySpeak** (GPL-3.0, Alpha, Parakeet+wakeword, tested-on-F43, **Wayland-only**) = best design
  donor (vocabulary.toml layout, exact-phrase grammar incl. `page down`/`press down five`,
  wake-word anti-injection). voxd/vocalinux/Dictee = PTT apps, no user command grammar.
  ibus-speech-to-text (fc43 dnf, Vosk+Whisper) = zero-build starter tier.
- **X11 = ZERO privilege elevation for the entire layer**: typing/keys/wheel = `xdotool` (XTEST),
  dictation = `xclip`/klipper + one synthetic Ctrl+V (clipboard save/restore),
  windows/focus = **kdotool** (fc43 pkg, Apache-2.0, KWin scripting),
  `overview` = `qdbus org.kde.kglobalaccel /component/kwin org.kde.kglobalaccel.Component.invokeShortcut "Overview"`;
  `page down` = keysym per app class (Konsole needs Shift+Prior); `scroll` = wheel buttons 4/5.
- Wayland appendix: wtype is DEAD on KWin (no zwp_virtual_keyboard), portal RemoteDesktop buggy
  (KDE 489021/517270) → ydotool+ydotoold + udev `TAG+="uaccess"` = the single privilege item.
- PTT: passive Xlib/pynput listener (press=start, release=stop; no root, no EVIOCGRAB → no
  lockout); KDE global shortcut (`~/.config/kglobalshortcutsrc`) fallback. Pedal path: systemd-hwdb
  `KEYBOARD_KEY_<scancode>=` remap → pedal becomes a modifier keysym (one-time root edit, no
  daemon privilege). Stream Deck: streamdeck-linux-gui (MIT) + one uaccess rule.
- Mic privacy: `wpctl` mute the source outside the PTT window (no always-on capture, provable).

## Target architecture (final shape, replaces Phase-1/2 sketches above)
User-level daemon: passive PTT listener → `pw-record` tmpfs 16k mono (15 s cap) → Silero VAD v5
16k (1.3 MB, MIT, <1 ms/30 ms) trim → resident ASR server (engine-agnostic `transcribe(wav)→text`;
Parakeet int8 tier-1, Moonshine streaming tier for live partials, whisper.cpp steering tier-2) →
router: **exact-phrase match vs versioned sha256-audited TOML command map** (Vosk closed-grammar
front for the command lane) → executors: `keys` / `text` (clipboard+paste) / `kde` (kglobalaccel,
kdotool) / `launch` (systemd-run --user) — no match = dictation paste. No LLM in the execution
path; transcript never persisted, never networked; `spd-say` one-word ack.

## Next steps (research → pilot, pilot needs user GO: it is the first install)
1. **On-box benchmark protocol** (venv under /run/media/<user>/offload, no system installs): 20 of
   YOUR real utterances (≥5 CLI-vocabulary) → score Parakeet-TDT-int8 (sherpa), Moonshine
   streaming s/m, whisper turbo-q5_0, Vosk small: WER on your corpus, RTF med/P95, warm/cold,
   RAM. Ranking by YOUR vocabulary, not leaderboards.
2. Whole-loop latency harness: key-release → text-on-screen (target ≤500 ms; commercial pack
   reference 189–1149 ms).
3. Command-map v1 (5–10 phrases incl. overview/page-down/scroll) as a reviewed TOML.
4. Pedal purchase decision (~$30–40 HID pedal) after keyboard PTT works.
Remaining host VERIFY (4 one-liners, ride any future collection): `dnf list installed xdotool
xclip kdotool` presence, `wpctl status` source name, `ls ~/.config/kglobalshortcutsrc`,
`loginctl show-session <id> -p Type` (**now the FIRST thing B0 answers — session type unconfirmed**).

## Mode refinements (user, 2026-11-02, post-report)
- **Technical-term dictation is the primary use** ("Redis and Postgres" class). Only Whisper-family
  prompting is steerable: persistent `--prompt` glossary (~100–300 personal terms) on
  whisper.cpp turbo. Parakeet/Moonshine have NO prompt mechanism (Parakeet+vocab ≈5× slower,
  over-corrects). Routing: prose → Parakeet (fast); **term-rich dictation → whisper.cpp turbo with
  the glossary prompt** (~1–2 s on 9950X, measured 3.46 s on i5); optional verify pass =
  re-transcribe low-confidence spans with the prompted tier. Benchmark must include
  term-heavy utterances to set the routing heuristic.
- **Recording modes: three, user-toggleable (2026-11-02 final).** (1) PTT hold = privacy default
  for shared spaces. (2) **Hot-mic / command mode = user-chosen primary** (quiet room, sole
  occupant — the consent condition is met): mic live, Silero VAD gates utterances (0.8 s trailing
  silence end, 60 s per-utterance cap); commands matched on the closed-grammar lane, dictation in
  hot-mic gated by a spoken wake prefix. Tray indicator shows capture state; `wpctl` mute-all +
  daemon suspend = kill switch. (3) Toggle (press/press).
- **Long audio = VAD segmentation, not one-pass.** >15 s degradation applies to unsegmented
  single passes beyond training length. Standard pipeline: continuous capture → Silero VAD
  segments 5–15 s → per-segment ASR → stitch. Proof: 164.5 s LS test-clean at **0.91% WER**
  (segmented Parakeet int8); Moonshine docs measure +1.5–2% WER penalty when VAD is left enabled
  on pre-segmented clips → tune segmentation per engine in the local bench.
- Benchmark protocol additions: 1-minute continuous dictation (segmented stitch) + term-heavy set
  through all tiers; measure per-segment partial latency (target: text lands <1 s after each
  speech pause).

## Operational UX spec (v1, 2026-11-02 — user-approved shape)
- One user-level daemon (`systemd --user`) + tray icon = the entire footprint. Tray = mode
  indicator (grey = mic off; **red while mic live**), engine/profile picker, kill switch.
- Hotkeys (KDE global shortcuts): hold Right-Alt (TBD) = PTT; Super+V = cycle off→PTT→hot-mic;
  Super+Shift+E = engine/routing profile (fast / accurate / terms); Super+Shift+X = kill
  (`wpctl` mute-all + daemon suspend).
- Hot-mic flow: "overview" → Vosk grammar lane → action ~100 ms (grammar-locked = zero
  hallucination path); "note:" wake prefix → dictation: Moonshine streams partials under cursor,
  Parakeet finalizes on 0.8 s silence, glossary terms route via whisper+prompt, paste on end.
- Engines = profiles behind one `transcribe()` boundary; full stack ~3 GB resident (non-issue);
  4–8 threads pinned away from Strata's cores.
- **vocalinux verdict (user question, 2026-11-02):** NOT needed as a base/component — AGPL-3.0
  app on whisper.cpp/Vosk, commands limited to punctuation + `delete that` (user command map is
  roadmap-only, i.e. it lacks exactly what we are building), Wayland-centric UX. Its value is
  purely reference: PTT plumbing (Right-Alt hold, pynput+evdev backends), backend matrix,
  Silero-when-present pattern, `post_processing.script_path` hook design. Cited where borrowed.
  AGPL = fine to read, not to link.
- **Base-vs-own decision (2026-11-02, user-approved direction): roll our own daemon.**
  vocalinux-as-base rejected: it covers only the trivial slices (PTT listener, injection calls)
  and lacks every value-bearing component (multi-engine resident server, grammar router, hot-mic,
  partials, steering tier) → adoption = full core rewrite + AGPL coupling + GUI/Wayland-first
  architecture mismatch. Zero-cost bridge: `post_processing.script_path` + whisper.cpp-CLI shim
  lets vocalinux's UI drive OUR server as an experiment (no fork). Contribution ladder:
  (1) moonshine docs PR = our B1 Linux-x86 latency numbers (their table is empty placeholders);
  (2) EasySpeak X11 backend (GPL; they are Wayland-only; closest living grammar project);
  (3) vocalinux command-map PR when their roadmap item opens (file an issue early, not a
  surprise PR). AGPL = distribution-only obligation; personal use unconstrained.
- **Scope framing (user, 2026-11-02):** vocalinux et al. = **dictation tools** (speech→text at the
  cursor, cross-app; voxd/Dictee same class). Our target = a **voice control plane** (DE command
  surface, window/compositor ops, closed-grammar command lane, hot-mic modes, multi-engine
  server). Category difference, not quality difference.
- **User stance: copyleft (AGPL/GPL) is welcome, not an obstacle** (2026-11-02). License was NOT
  the reason vocalinux-as-base was rejected (coverage/architecture was) — verdict unchanged. It
  DOES raise **EasySpeak (GPL-3.0) from "design donor" to the one real base candidate**: it ships
  wake-word + Parakeet + vocabulary.toml grammar + plugin layout. Its injection layer is
  Wayland-only; we are X11-first → adopting EasySpeak = writing its X11 backend (≈ our executor
  layer) on top of their grammar/engine core. Option B recorded: (A) roll our own daemon
  [recommended — spec diverges: resident multi-engine server, streaming partials, Vosk grammar
  lane, X11-first], (B) EasySpeak + our X11 backend as an upstreamable fork. B1 benchmark output
  feeds either path.
- **EasySpeak-on-X11 smoke test (B1, user point 2026-11-02: don't assume it can't work).**
  "Requires Wayland" = the project's tested/support boundary, not a physical law. Component-wise:
  PTT hotkey = evdev (compositor-free → works), injection = ydotool = **kernel uinput → works on
  X11** (X ingests uinput like any device); wtype/portal-dependent features (grid, screen
  capture, browser mode) = no compositor side on X11 → expected to fail. Ten-minute venv smoke
  run at B1: which features actually function on this X11 Plasma. If core (hotkey+PTT+injection+
  grammar+Parakeet) works → Option B viable with zero new backend code; portal-feature gaps
  become the upstreamable X11 patches. KDE compat is asymmetric (X-on-Wayland via XWayland; NOT
  Wayland-protocol-on-X11) — the ydotool/uinput path is the loophole that makes this worth testing.

# 2026-11-02 SECOND-PASS FIELD SURVEY (payload: agent://VoiceControl2)
- **EasySpeak mechanics resolved:** numbers-on-links = **qutebrowser `:hint` IPC** (browser's own
  keyboard hints — NOT Vimium, NOT an extension); grid/scroll/drag = **GNOME Shell extension**
  (private D-Bus `org.easyspeak.Desktop` + Clutter virtual pointer); keystroke vocabulary =
  **Mutter RemoteDesktop D-Bus, 12 flat keysyms, ZERO per-app-class maps** — shallow; demos run
  on GNOME. Wake = openWakeWord `hey_jarvis` (Apache-2.0); ASR default = **Parakeet TDT v3
  (onnx-asr)** — our engine pick, independently validated by this project.
- **GNOME-centrism: REAL, self-documented.** Compat matrix on KDE: apps/files/media/wake/PTT
  work; **grid NO, keystroke commands NO, dictation = clipboard only**. ydotool generalization
  PR #236 CLOSED UNMERGED (2026-10-20); open issue #234 requests a non-GNOME grid backend.
  KDE gaps get filled contributor-by-contributor (#209/#210/#212/#226/#230). Health: 163 stars,
  pushed 2026-11-02, ~single maintainer, Alpha.
- **X11 ≠ blocker (user was right):** issue #242 = EasySpeak runs on Mint 22.3 Cinnamon **X11**
  with ydotool 0.1.8; dictation rides AT-SPI. But KDE+X11 = its least-covered path (GNOME-only
  output paths for the demo features). **Option B DEMOTED**: adopting EasySpeak on this box =
  writing its KDE/X11 output layer = the executor layer we'd write anyway. Donor value stays:
  openWakeWord config, Parakeet/onnx-asr wiring, vocabulary.toml, plugin layout.
- **NEW GRID LAYER: `y3owk1n/neru`** (MIT, Go, 890★, pushed 2026-11-02): recursive 3×3 grid,
  bisect, hints from **AT-SPI / tesseract / contour / segment**, vim-key scroll; **Linux X11 and
  KDE Wayland = Beta/daily, all modes green**; X11-native injection, overlay class
  `neru-overlay`; **CLI == hotkey commands + `neru watch` JSON events + versioned IPC — README
  invites voice tools to drive it**. → number-grid clicking on KDE/X11 with ZERO overlay code.
  Caveats: Chromium/Electron hints need `--force-renderer-accessibility`; GTK4 position limits;
  X11 = no modifier passthrough, whole-notch wheel; CGO build.
- **Field verdict:** EasySpeak = the ONLY full FOSS voice-control plane; no new comparable
  2023–2026. GNOME Voice Access = not distributable, not a platform feature (absent 47–51 notes,
  0 Fedora/AUR). Headwinds = NXDOMAIN/dead. Mycroft archived 2024. SphinxCMD/Handsome Sloth/
  CHatterBox/WADE = dead. Adjacent layers thick: **hex** (MIT Rust, 4,075★, Fedora .rpm, PTT
  dictation only, no PRs), whisrs (Rust, uinput, KDE X11+WL), VoxInput (Go, OpenAI-endpoint →
  LocalAI), speedofsound (Kotlin, sherpa-onnx Parakeet), voicsh (small multi-backend injection
  reference), voice-typing-linux (IBus streaming + Parakeet CTC). None has a grammar/command layer.
- **Grammar-lane upgrade candidate:** **sherpa-onnx KWS** — open-vocabulary keyword spotting,
  streaming Zipformer, custom keyword file, CPU, open weights = exact-phrase command lane with
  live partials; hotwords/contextual biasing = transducer models only. pocketsphinx 5.x alive
  (JSGF→FSG grammars). Rhino (commercial) disqualified → intent-API shape precedent only.
  B1: A/B test sherpa KWS vs Vosk dynamic-vocabulary.
- **Design converges to Option C:** own daemon (Option A) + **neru as grid/hints shim** +
  EasySpeak as pattern donor. Contribution ladder v2: (1) Moonshine README bench table;
  (2) EasySpeak issue #234 — ship the non-GNOME (KDE/X11) executor backend (note #236 friction:
  maintainer closed the ydotool generalization); (3) vocalinux command map; (4) neru — voice-
  integration example/docs PR.
- **B1 additions:** sherpa-KWS vs Vosk grammar A/B; EasySpeak X11 smoke expectations adjusted:
  clipboard dictation + apps/media yes, grid/keystroke no on KDE. (neru smoke CANCELLED by the
  decision lock below.)

# 2026-11-02 DECISION LOCK (user)
- **Option A CONFIRMED: own daemon.** neru NOT adopted (grid = slow UX; parked, MIT, re-addable
  in a day via its CLI/IPC if ever wanted). EasySpeak = donor only (as surveyed).
- **Base case = commands that just work, no grids/hints.** Command set v1 (all zero-privilege
  X11/KDE): `page up/down` (per-app-class keymap: Konsole Shift+Prior, browser Prior, reader
  space), `scroll up/down` (wheel 4/5), `overview` / `grid view` (kglobalaccel invokeShortcut),
  `switch window` (alt+Tab XTEST), `desktop next/prev` (KWin: kdotool or kglobalaccel),
  `press <key>`, `launch <app>` (systemd-run --user), media play/pause. The per-app-class keymap
  table IS the "just works" layer — EasySpeak's 12 flat keysyms prove the shallow version fails.
- **Numbers-direction (deferred, not adopted):** qutebrowser `:hint` = free win (browser owns
  hints; we speak/keys them). Firefox/KDE-app hints = real project: AT-SPI action extraction +
  overlay = exactly what neru does; ONLY sensible path is reuse (neru) later, not a rewrite.
- **User thesis recorded: DEs lag Android for voice/AI interaction.** Precise framing: the
  abstraction layer EXISTS on Linux — AT-SPI2 (per-widget actions, text, structure), D-Bus
  services (kglobalaccel, kdotool/KWin scripting), portals — what's missing is (a) a curated
  SEMANTIC COMMAND REGISTRY (Android: AccessibilityService actions + AppActions + app shortcuts;
  the DEs expose raw primitives, nobody publishes a "voice-callable action catalog"), (b) a
  maintained consumer/front door. Our daemon IS (b) in miniature: router → executor = a
  hand-curated registry. Long-term correct shape = KWin/Plasma shipping an action catalog over
  D-Bus consumable by voice/agents; contribution ladder item (5): upstream a command-catalog
  proposal (Plasma-mobile/desktop a11y sig) once v1 proves the pattern.

# 2026-11-02 AT-SPI AS THE APP-LEVEL SURFACE (user insight: menu bars)
- AT-SPI2 = standard D-Bus a11y protocol (present on Fedora by default): typed per-widget
  interfaces — `Action` (named actions, `doAction(i)` executes WITHOUT keystrokes), `Text`,
  `Value`, `Component` (extents/focus), `Selection`, `Table`, `DocumentWeb`. Python client =
  pyatspi (packaged; fits the py3.14 daemon). Inspector: **Accerciser** (dnf).
- **Menu-bar voice lane (v1.5):** Qt-Widgets apps (Dolphin, Konsole, KWrite) expose the menu bar
  (mnemonics = same strings Alt shows). Design: `file menu` → walk children (names from live
  tree) → `new tab` → `doAction`. App-agnostic, keymap-free, overlay-free — the Android
  AccessibilityService model on Linux primitives.
- Design refinement: TOML map = curated INTENT layer (overview/page-down/…); **AT-SPI = runtime
  app-action surface** — the missing DE "catalog" generated from the apps themselves.
- VERIFY on box (B1, cheap): Accerciser sees Dolphin menu tree? Qt bridge state
  (`QT_ACCESSIBILITY` / `QT_LINUX_ACCESSIBILITY_ALWAYS_ON`), `busctl --user status
  org.a11y.atspi.Registry`; Chromium/Electron need `--force-renderer-accessibility`; Firefox
  auto-enables Gecko a11y when an AT-SPI client appears; Flatpak needs a11y socket permission;
  Plasma shell (QML) tree = weakest, don't plan against it.
