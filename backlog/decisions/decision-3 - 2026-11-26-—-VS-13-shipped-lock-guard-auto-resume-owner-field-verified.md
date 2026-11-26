---
id: decision-3
title: '2026-11-26 — VS-13 shipped: lock guard + auto-resume (owner field-verified)'
date: '2026-11-26T03:17:00Z'
status: accepted
---
## Context

VS-13 (field report 2026-11-25): dictation kept running while the screen was
locked — transcribed text landed in the kscreenlocker password box, and private
speech was captured on a sealed machine. Three subagents + main implemented
across four field iterations; the owner field-verified the final build on the
host 2026-11-26 ("Finally, it works").

## Decision

Shipped design (research-backed, scouts' source reads of kscreenlocker/systemd):
1. State authority = logind `LockedHint`, polled 1 Hz (`loginctl show-session auto`),
   2 s subprocess timeout, keep-last on failure, 300 s staleness → unknown.
   Chosen over push: kscreenlocker writes the hint before the greeter exists
   (1 s lag structurally safe); logind Lock/Unlock signals are requests KDE never
   emits; the kwin-owned ScreenSaver mirror has no replay; stdlib rule bars a
   D-Bus dependency. Documented upgrade path: logind PropertiesChanged + poll fallback.
2. Independent veto: focused WM_CLASS == `kscreenlocker_greet` at press and every
   delivery (covers hint-holes: fire-and-forget SetLockedHint, no persistence across
   logind restart, greeter-crash KDE bugs). Fail-closed: disagreement refuses and
   logs both readings; unknown poll refuses unless a concrete non-locker window
   proves unlock. A stuck-hint override was researched, then DROPPED — the owner's
   live probe showed the hint healthy.
3. Chokes: press refuses before the recorder; per-frame cached-flag abort mid-hold
   (kill-switch-shaped teardown, audio discarded); keys/paste/rescue routes refuse
   before any injection; no clipboard touch while locked. No config knob — privacy
   invariant.
4. Auto-resume (owner ruling during drills): on a CONFIRMED locked→unlocked poll
   edge the daemon re-opens the voice-detection session it ended (or whose press it
   refused) and syncs the toggle gate via engage_session(); user stops and kill
   switch are never rearmed. Accepted consequence: the mic opens itself ≤1 s after
   unlock when a guard-ended session is owed.

## Consequences

- New modules/events: src/voicectl/lockgate.py, tests/test_lockgate.py (192 checks),
  debug events `press` + `locked` (refuse/abort/blocked/rearm) + orphan-events.jsonl
  (a refused press can no longer go silent — the lesson of drill #2).
- Ptt grew disarm()/engage_session() and rolls back on a refused on_press; press()
  returns bool. Voice detection (toggle) is the built-in default (decision-2).
- Three fixes shipped mid-drill that the design lacked: teardown self-join guard,
  raise-proof abort steps, gate rollback — each pinned by a test that failed first.
- The veto's last unproven claim was host-verified the same day by an
  owner-scheduled probe while locked: the daemon's own `focused_window_class()`
  returned `kscreenlocker_greet` through the greeter's keyboard grab, and
  `LockedHint=yes` in the same sample. All VS-13 acceptance criteria checked.
- pytest 7 files / per-file 15/15 green; pytest itself now installed in the host
  .venv (additive, pyproject untouched).

