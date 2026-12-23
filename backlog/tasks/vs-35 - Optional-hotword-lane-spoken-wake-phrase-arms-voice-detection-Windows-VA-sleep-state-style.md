---
id: VS-35
title: >-
  Optional hotword lane: spoken wake phrase arms voice detection (Windows-VA
  sleep-state style)
status: Done
assignee:
  - '@owner'
created_date: '2026-11-26T19:04:00Z'
updated_date: '2026-12-23T04:27:00Z'
labels: []
milestone: m-2
dependencies: []
priority: low
ordinal: 244000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner story request 2026-11-26: the wake-phrase model from the flagship audits is genuinely useful - Windows Voice Access cycles sleep/listening/mic-off and wakes to 'voice access wake up'; macOS Voice Control is always listening with spoken Sleep/Wake. Propose a voicectl equivalent: while 'asleep', a cheap always-on detector listens ONLY for a wake phrase (e.g. 'voicectl wake up'); hitting it engages the existing toggle session (mic unmute, VAD, ASR, tray state - everything decision-2/3 built); the session's existing stop paths return it to sleep. NOT part of the Wayland migration - independent optional lane. Design basis already in repo: windows gap-analysis G6 (Vosk small-model micro-lane while sleeping) and macos gap-analysis M17 (openWakeWord-class trained trigger). PRECONDITION: AGENTS.md privacy invariant #3 ('mic is muted outside active sessions') forbids always-open capture - implementing this lane REQUIRES an explicit owner amendment of that invariant (transcripts never persisted/networked still holds; the mic would stay open for the detector). Decide detector tech on benches: Vosk small restricted-grammar micro-lane (already a dependency, command-gate pattern exists) vs openWakeWord-class model (new dep, needs bench/ numbers per bench-first rule).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Privacy invariant amendment recorded as a backlog decision BEFORE any code (owner): scope, mic-indicator visibility, lock-screen behavior (LockGate: asleep lane must never arm through the lock screen)
- [x] #2 Detector choice justified by on-box numbers in bench/results (CPU cost of the always-on lane while idle, false-wake rate over recorded room audio, wake latency) - Vosk micro-lane vs openWakeWord A/B per the bench-first rule
- [x] #3 Wake -> engaged session -> stop -> sleep cycle reuses the existing toggle gates unchanged (no second session implementation); false wake consumes at most one empty VAD window
- [x] #4 Tray shows the three states distinctly (asleep / listening-session / mic-off) so live capture state stays provable (AGENTS.md invariant)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Mode machine in daemon: mic_off <-> asleep <-> listening. hotword_enabled=true -> capture+VAD+Vosk gate live while asleep; routing gate refuses every command/dictation except the 4 wake phrases (named-refusal log); wake routes through existing Toggle gates (LockGate, wpctl, tray) unchanged (AC3).
2. Sleep phrases as command-map entries -> disarm-to-asleep; key toggle still wakes; hotword_enabled=false -> exact pre-VS-35 behavior (mic_off).
3. Tray three states (AC4): asleep / listening-session / mic-off.
4. Config [activation] hotword_enabled default true + comments + README/manual.
5. Verification (owner ruling 2026-12-23): deterministic unit tests incl. handoff races; at most ONE e2e if cheap. No VM functional testing, no audio rigs - toggle+commands already proven by the suite.
6. Bench AC2 minimal, process-level: asleep-pipeline idle CPU/RSS, wake latency, false-wake via wav files fed straight into the recognizer chain -> bench/results/hotword-2026-12-23.md.
7. Docs + description example fix. No commits until owner confirms.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Owner rulings 2026-12-23 (final): engine = Vosk only (openWakeWord A/B dropped from AC2 - single constrained-grammar model handles all phrases; AC2 still requires on-box numbers for CPU/latency/false-wakes). Phrase table locked: WAKE 'voice access activate', 'activate voice access', 'turn on voice access', 'voice access turn on'; SLEEP 'voice access deactivate', 'deactivate voice access', 'turn off voice access', 'voice access turn off'. Config: hotword lane default ON, off switch required. Semantics reconfirmed: 'off' = transcription + command execution off; wake lane keeps listening. Stale 'voicectl wake up' example in description is superseded by this table (product name is Linux Voice Access).

Implementation complete (HotwordLane agent, verified by parent): 37 new unit tests in tests/test_hotword.py, full suite ALL GREEN (614 passed/12 skipped, manifest 29/0). Bench artifact tests/bench/results/hotword-2026-12-23.md: asleep idle CPU 3.11% vs listening 3.09% (delta ~0.02 pts; disarmed 0.00), RSS +6 MiB, wake latency audio-end->door 0.89 s (half of it VAD trailing-silence), false wakes 0/94 segments over 10.5 min corpus (incl. near-misses + sleep phrases) - PASS. Phrase table live in grammar/commands.toml (wake row + sleep row, 4 aliases each). VM/audio testing skipped per owner ruling (toggle+commands already proven). Synthetic-TTS caveat: bench corpus is espeak-generated and decode-sensitive; owner's real-voice wake on the host is the definitive test, not yet run. Uncommitted pending owner confirmation.

Owner host test 2026-12-23: 'seems to work perfectly' - real-voice wake/sleep confirmed, resolving the bench's synthetic-TTS caveat. E2E: owner capped verification at unit tests (toggle+commands already proven by suite); deferred scenario left uncreated by ruling.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Hotword wake lane shipped (uncommitted at time of note, committed same session): daemon starts ASLEEP with [activation].hotword_enabled=true - the full live pipeline runs, a routing gate refuses everything but the four wake phrases; sleep phrases close the gate back to asleep via grammar entries; amber tray/widget state; LockGate applies to spoken wake. Reuses the existing arm path (decision-45). 37 unit tests, full suite ALL GREEN, bench artifact tests/bench/results/hotword-2026-12-23.md (asleep idle 3.11% CPU vs 3.09% listening, +6 MiB RSS, wake latency 0.89 s, 0/94 false wakes), docs updated across README/manual/DESIGN. Owner confirmed on real hardware.
<!-- SECTION:FINAL_SUMMARY:END -->
