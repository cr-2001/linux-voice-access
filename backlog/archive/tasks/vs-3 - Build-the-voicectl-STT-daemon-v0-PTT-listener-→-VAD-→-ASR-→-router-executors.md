---
id: VS-3
title: Build the voicectl STT daemon v0 (PTT listener → VAD → ASR → router/executors)
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-08T16:50:00Z'
labels:
  - stt
  - h
  - direct
  - from-HS-76
milestone: m-0
dependencies: []
priority: medium
ordinal: 76000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Build the push-to-talk voice daemon v0, so press-to-talk dictation lands in any app with zero persistence, zero network, zero LLM in the path.

Legacy B2 pilot build, umbrella deliverable: one user-level daemon + tray icon as the whole footprint — passive PTT listener (Xlib/pynput, no root, no EVIOCGRAB; KDE global-shortcut fallback) → pw-record tmpfs 16k mono (15 s cap) → Silero VAD v5 trim → resident ASR server behind one transcribe(wav)→text boundary → exact-phrase router over a versioned sha256-audited TOML map → keys/text/kde/launch executors. Transcript never persisted, never networked; no LLM in the execution path. Design locked Option A (own daemon; neru not adopted).

---
Migrated from probe HS-76 2026-11-25 (plan HS-176). Original created 2026-11-08T05:12:00Z, last updated 2026-11-10T20:21:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 One user-level daemon + tray icon is the whole footprint: hold-to-talk capture, Silero VAD trim, resident ASR server behind one transcribe() boundary, exact-phrase router, keys/text/kde/launch executors; transcript never persisted, never networked.
- [ ] #2 One user-level daemon + tray icon is the whole footprint: PTT capture, Silero VAD trim, a resident ASR server behind one transcribe() boundary, an exact-phrase router, keys/text/kde/launch executors; the transcript is never persisted and never networked.
- [ ] #3 Resource rule holds: 4-8 threads pinned away from the Strata cores, STT off the GPU, ~3 GB resident.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Target architecture (final shape, replaces the Phase-1/2 sketches): user-level daemon = passive PTT listener (Xlib/pynput, press=start release=stop, no root, no EVIOCGRAB → no lockout; KDE global-shortcut fallback) → pw-record tmpfs 16k mono (15 s cap) → Silero VAD v5 (1.3 MB, MIT, <1 ms/30 ms) trim → resident ASR server, engine-agnostic transcribe(wav)→text (Parakeet int8 tier-1, Moonshine streaming for live partials, whisper.cpp steering tier-2) → router: exact-phrase match vs a versioned sha256-audited TOML command map (Vosk closed-grammar front for the command lane) → executors keys / text (clipboard+paste) / kde (kglobalaccel, kdotool) / launch (systemd-run --user); no match = dictation paste; no LLM in the execution path; transcript never persisted, never networked; spd-say one-word ack.
Decision lock 2026-11-02 (user): Option A CONFIRMED = own daemon; neru NOT adopted (parked, MIT, re-addable in a day); EasySpeak = donor only; base case = commands that just work, no grids/hints.
Recording modes (three, user-toggleable): PTT hold (privacy default), hot-mic/command mode (user-chosen primary, VAD gates: 0.8 s trailing silence, 60 s cap, spoken wake prefix for dictation), toggle press/press. Kill switch = wpctl mute-all + daemon suspend; tray shows capture state (red while mic live).
B2 prerequisites (remaining host VERIFY, 4 one-liners): dnf list installed xdotool xclip kdotool; wpctl status source name; ls ~/.config/kglobalshortcutsrc; loginctl show-session <id> -p Type (session type unconfirmed in the record).
Resource rule: 4–8 threads pinned away from Strata cores (AllowedCPUs/taskset), keep STT off the GPU; full stack ~3 GB resident.

Split 2026-11-08: the B2 host VERIFY, the capture/VAD slice, the router/executors slice and the ASR-tier slice are children. The pilot needs owner GO (it is the first install). Evidence: docs/voice-control-plan.md (B2 target architecture, decision lock 2026-11-02); state.md §Priority project lanes → STT bullet ("Command layer = vibed X11 daemon, zero privilege elevation"); decision-113.

CLOSED by owner ruling 2026-12-08: shipped long ago and hardened since. AC1/2: single daemon process (daemon.py) + tray (tray.py), VAD trim (vad.py), resident ASR behind one transcribe() boundary (stt/), exact-phrase router (grammar.py/commandgate.py), keys/text/kde/launch executors (executors.py), transcript-never-persisted invariant (AGENTS #3, debug lanes carry routing metadata only). AC wording predates decision-7: capture is voice-detection toggle (hold retired). AC3: thread pinning (taskset/OMP_NUM_THREADS in the host unit) + CPU ASR are live config, ~3 GB resident observed on the host. Follow-up work lives in its own cards (VS-3.17/3.19/3.21/3.22).
<!-- SECTION:NOTES:END -->
