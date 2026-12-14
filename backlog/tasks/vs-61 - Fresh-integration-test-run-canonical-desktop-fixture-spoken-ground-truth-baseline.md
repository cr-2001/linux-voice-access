---
id: VS-61
title: >-
  Fresh integration test run: canonical desktop fixture + spoken ground-truth
  baseline
status: Done
assignee: []
created_date: '2026-11-29T07:34:00Z'
updated_date: '2026-12-14T19:44:00Z'
labels: []
milestone: m-10
dependencies: []
priority: high
type: feature
ordinal: 271000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a developer, I want a canonical, scripted desktop state and a fresh spoken ground-truth debug session recorded on the CURRENT build, so that the VM audio-replay harness (VS-51) becomes a real regression gate that agents run against the Wayland bench while implementing features.

Context: replay run #1 (session-20261125T043737) delivered 75/75 deliver events, but every divergence was ground-truth build skew (the recording predates overview-typing, down/up split, and tab commands) — a stale baseline flags progress as failure. The desktop is an input to routing (focus drives per-app behavior), so the baseline is only valid together with a reproducible desktop state.

Scope:
- scripts/e2e_fixture.sh: versioned fixture asserting the canonical state from snapshot e2e-ready — 5 virtual desktops; Konsole focused with 2 tabs + scrollback; Firefox on a local long HTML fixture page; Dolphin; mpv --idle (MPRIS target so 'play' is observable); Transmission; audio sink unmuted at a known volume; readiness gates (kdotool waitwindowactivated etc.), never sleeps. Run identically before recording and every replay.
- Prompt sheet generated from commands.toml: every command once + edge cases (isolated fast words for rescue, dictation with terminators, mute/unmute sequence, overview typing, lock with harness auto-unlock, one deliberately non-command sentence). Three takes per session; take-to-take disagreement = known-flaky segment, not an alarm.
- Baseline artifact: baseline-<date>/events.jsonl (deliver events carry no transcript text — privacy invariant holds) committed to repo; audio wavs live outside git.
- Harness: per-command OS-state probe table (desktop number, active window, tab count, mute flag, ...) asserting effects, not just deliveries.

Acceptance: from a fresh snapshot, the fixture reaches the identical state twice in a row (probed, not slept); a recorded baseline replays 100% against itself; a deliberately reverted build change flips the verdict to FAIL with the divergent segment identified (wav path handed to the owner, per the tiebreaker rule — agents never adjudicate transcripts).

Standing capability (the point): once landed, any feature PR touching routing/execution/delivery is verifiable by the agent in the VM without owner hand-steps — implement, replay the baseline, report.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
DEFERRED by owner ruling 2026-11-29: the spoken-baseline re-record is a different, lower-priority story; the high-value VM capability is FUNCTIONAL testing (versioned desktop state + command injection, no audio) tracked as VS-62 with scenario subtasks VS-62.1-11. Keep the recording story for later regression gating; VS-62's fake-mic smoke reuses existing captures meanwhile.

OWNER RULING 2026-12-14 (supersedes 'audio wavs live outside git'): the scripted baseline is AUTHORED material - commit its audio under tests/audio/recordings/baseline-<date>/ together with events.jsonl. Only organic debug-captures stay out of git; no test may read debug-captures directly (see VS-98 closed-world rule).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Closed by owner ruling 2026-12-14: the spoken-ground-truth audio baseline does NOT move into the VM. The audio corpus shipped offline instead (VS-95: tests/bench/run.py replays recorded takes through the production LiveSession in-process; VM excluded because detection tests need no desktop, and full-daemon VM replay would click/paste real state). The VM harness (scripts/e2e_replay.py, VS-51) keeps its lane: desktop-action integration WITHOUT audio ground truth — different thing under test, per owner: separate audio-only tests from audio-free VM tests. e2e_fixture.sh / prompt-sheet / baseline-events scope dies with this card; OS-state probes remain where they live today.
<!-- SECTION:FINAL_SUMMARY:END -->
