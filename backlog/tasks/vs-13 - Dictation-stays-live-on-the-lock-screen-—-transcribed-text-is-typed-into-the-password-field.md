---
id: VS-13
title: >-
  Dictation stays live on the lock screen — transcribed text is typed into the
  password field
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:36:00Z'
labels:
  - from-HS-HS-161
milestone: m-0
dependencies: []
priority: high
ordinal: 221000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want voicectl to stop accepting and delivering dictation while the screen is locked, so spoken words never end up in the kscreenlocker password box. Two harms today (field report 2026-11-25): junk input into the password prompt (failed-auth noise, lock-out risk) and private speech captured while the machine is sealed.

FINAL IMPLEMENTATION PLAN (owner-approved 2026-11-26, after a 3-scout source-level research pass; scout reports in this session's transcript):

Backbone: src/voicectl/lockgate.py — background thread polling `loginctl show-session auto -p LockedHint --value` at 1 Hz; 2 s subprocess timeout; on error keep last confirmed state; after 300 s of continuous failure the cached value expires to unknown (ActivityWatch aw-watcher-afk PR#88 semantics). Probe injectable for tests; the delivery path never blocks on logind.

Authority facts (verified in kscreenlocker/systemd source): kscreenlocker writes LockedHint on ALL KDE lock paths, sets it true at greeter spawn BEFORE the keyboard grab exists (so 1 s poll lag is structurally safe) and false only after the greeter exits; but the call is fire-and-forget and LockedHint is NOT persisted across a logind restart (locked-but-hint-false is real: logind restart, skipped SetLockedHint, frozen-greeter KDE bugs 506821/528681). logind Lock/Unlock signals are requests, not state — unusable. KWin's push watcher + the gdbus-monitor idea are REJECTED for v1 (no signal replay, service dies with kwin, child-proc/buffering complexity for zero safety gain); push is a documented upgrade path only.

Second independent gate: focused-window WM_CLASS == kscreenlocker_greet (reuse text.py focused_window_class(); greeter sets it via Qt setApplicationName; greeter holds the real xcb_grab_keyboard so injected keys land there regardless of what window we inspected). Checked at PTT press and at EVERY delivery route (keys, text/paste — before any clipboard write, the greeter replaces clipboard with dummy data while locked — and the rescue lane).

Policy: locked = poll OR veto. Disagreement -> refuse + log both readings (graceTime/greeter-crash states are real; a log line beats a silent refusal). Poll unknown/stale -> refuse delivery unless WM_CLASS positively identifies a non-locker window (fail-closed is deliberate; KWin fails open because its worst case is milder than ours).

Choke points: LiveSession.press() refuses (recorder never starts); _read() frames consult the cached flag and abort mid-hold sessions like the kill switch (discard audio); executors guard covers keys + paste + rescue routes. events.jsonl lines locked=refuse|abort|blocked|disagree so debug captures prove behavior. No config knob: this joins the privacy invariants.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 LockGate: 1 Hz loginctl poll (2 s timeout, keep-last on error, 300 s staleness expiry to unknown), injectable probe, background thread; delivery path never blocks on logind
- [x] #2 Locked = poll OR focused WM_CLASS==kscreenlocker_greet (checked at press + every delivery incl. rescue); disagreement refuses AND logs both readings
- [x] #3 Unknown poll: refuse delivery unless WM_CLASS positively shows a non-locker window; press refuses outright (recorder never starts); mid-hold lock aborts session and discards audio; nothing touches the clipboard while locked
- [x] #4 tests/test_lockgate.py deterministic (fake probes + mocked subprocess): press-refuse, mid-hold abort, keys/text/rescue refusal, staleness expiry, disagreement logging; full pytest suite passes
- [x] #5 Debug events locked=refuse|abort|blocked|disagree land in events.jsonl per debuglog contract
- [x] #6 Owner field drill on the host: Super+L -> PTT refused; speak-then-lock mid-hold -> nothing lands; unlock -> normal; xprop -focus while locked names kscreenlocker_greet; results in final summary + decision record + DESIGN.md changelog line
- [x] #7 Owner ruling 2026-11-26: after the guard ends a voice-detection (toggle) session — abort OR refused press — unlocking the screen AUTO-RESUMES it within 1 s, no keypress; gate stays in sync (next press stops); user stops and the kill switch are never rearmed; 'locked' event action=rearm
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
Impl complete 2026-11-26 by LockGateImpl agent, reviewed line-by-line by main. New lockgate.py (230) + test_lockgate.py (766/97 checks); daemon.py wired at press/_read/rescue/deliver + run() lifecycle; debuglog 'locked' event. pytest 7 passed exit 0; per-file runner 15/15. Deviations accepted: mid-hold reads cached poll only (veto still guards every delivery); disagree=reason not action; teardown self-join guard. pytest installed into host .venv + for-test->for-case rename approved. AWAITING OWNER FIELD DRILL before commit/DESIGN line/decision record.

FIELD BUG 1 fixed same day: after mid-hold abort, dictation never recovered post-unlock. Root cause (UnlockRecoveryFix agent, evidence in report): Ptt auto-repeat gate arms on press and only the keyup disarms; the locker's keyboard grab swallows that keyup (same event class as capture.py's cap watchdog), so every later press read as auto-repeat and died at the front door. VS-13's abort was the first teardown that survives with the key held — the kill switch never had this because it runs ptt.stop(). Fix: Ptt.disarm() (ptt.py:117) + ptt_disarm seam called from _locked_abort, wired in run(); regression test drives real Ptt callbacks (red pre-fix: 'press after unlock silently dropped', green post). Verified by main: pytest 7 passed exit 0, diff reviewed line-by-line. Owner must restart daemon once; then re-run drill.

ROUND TWO (LockWedgeRoundTwo agent + main, verified: pytest 7 passed exit 0, per-file runner 15/15, ~20 red pre-fix assertions quoted in agent report): (a) press-arrival telemetry — new 'press' debug event (poll, wm_class, allowed, reason) every guarded press emits; (b) orphan-events.jsonl — press/locked events persist when no session open (was: refusals vanished silently; allowlist SESSIONLESS keeps frozen debuglog contract intact); (c) _locked_abort: all six steps run even if one raises (a mid-abort raise was a permanent silent wedge); (d) Ptt gate rolls back on refused press — toggle _active desync made every 2nd post-unlock press a silent stop (owner mode), hold _held too; _down untouched. Stuck-hint policy flip DROPPED after field probe (LockedHint healthy). Main: DEFAULT_MODE hold->toggle + all mode docstrings/help reworded (owner ruling 2026-11-26, decision-2). Awaiting owner drill #3 with daemon restart; capture now cannot go silent.

DRILL #3 outcome: wedge fixed (post-unlock presses work). Remaining gap = design change per owner: armed state must restore itself on unlock. Agent UnlockAutoResume dispatched: lockgate on_unlock transition hook, LiveSession rearm-intent (toggle-only, set by _locked_abort + refused press, cleared by user stop/kill), Ptt.engage_session() gate sync, rearm event, red-green tests.

AUTO-RESUME implemented (UnlockAutoResume agent, verified by main: pytest 7 passed, lockgate file 192/192): confirmed locked->unlocked poll edge fires on_unlock -> rearm_after_unlock (intent armed ONLY by guard abort or refused press; cleared by user stop/kill/normal success; retry keeps intent across a refused rearm; poller thread raise-proof). Ptt.engage_session() syncs the toggle gate so the owner's next press is the stop. 'locked' action=rearm route=unlock event. Deviations accepted (teardown-clears + abort-rearms-after loop = observably identical; stop.is_set() guard for shutdown race).

AC6 remainder CLOSED 2026-11-26 by owner-run deferred probe while locked: the daemon's own focused_window_class() returned 'kscreenlocker_greet' through the greeter's keyboard grab (X input focus survives the grab — scout A's unverified claim now host-verified), LockedHint=yes in the same sample. All 8 ACs checked; no scoped remainders on VS-13.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
VS-13 shipped and owner field-verified on the host 2026-11-26 ("Finally, it works"). All 7 acceptance criteria checked.

Guard: lockgate.LockGate polls logind LockedHint 1 Hz (2 s timeout, keep-last, 300 s staleness); independent WM_CLASS==kscreenlocker_greet veto; fail-closed refuse at press, kill-shaped mid-session abort, refusal on every delivery route before any keystroke/clipboard write. Auto-resume (owner ruling): on a confirmed locked->unlocked edge the daemon re-opens the voice-detection session it ended — armed state restored within 1 s, no keypress; user stops and kill switch never rearmed. Observability: press + locked debug events, orphan-events.jsonl, action vocabulary refuse/abort/blocked/rearm.

Three mid-drill fixes each pinned by a red-first test: teardown self-join guard; raise-proof abort steps; Ptt gate rollback on refused press (+disarm/engage_session). Side deliveries: voice detection made built-in default (decision-2), pytest now installed in the host venv. Decision records: decision-2, decision-3. Proof: pytest 7 files / per-file 15/15 / tests/test_lockgate.py 192 checks.

Final claim closed same day by owner-run deferred probe while locked: the daemon's own focused_window_class() returned 'kscreenlocker_greet' through the greeter's keyboard grab, LockedHint=yes in the same sample — every mechanism host-verified, no remainders.
<!-- SECTION:FINAL_SUMMARY:END -->
