---
id: VS-35
title: >-
  Optional hotword lane: spoken wake phrase arms voice detection (Windows-VA
  sleep-state style)
status: To Do
assignee: []
created_date: '2026-11-26T19:04:00Z'
updated_date: '2026-12-13T08:37:00Z'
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
- [ ] #1 Privacy invariant amendment recorded as a backlog decision BEFORE any code (owner): scope, mic-indicator visibility, lock-screen behavior (LockGate: asleep lane must never arm through the lock screen)
- [ ] #2 Detector choice justified by on-box numbers in bench/results (CPU cost of the always-on lane while idle, false-wake rate over recorded room audio, wake latency) - Vosk micro-lane vs openWakeWord A/B per the bench-first rule
- [ ] #3 Wake -> engaged session -> stop -> sleep cycle reuses the existing toggle gates unchanged (no second session implementation); false wake consumes at most one empty VAD window
- [ ] #4 Tray shows the three states distinctly (asleep / listening-session / mic-off) so live capture state stays provable (AGENTS.md invariant)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
