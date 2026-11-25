---
id: VS-3.9
title: Live dictation session goes silent after long use; toggle recovers it
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - bug
  - from-HS-HS-76.9
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: high
ordinal: 205000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want a long continuous dictation session to keep hearing me, so a full paragraph never dies mid-thought. Reported 2026-11-23: after a while in toggle/live mode voice activation stops responding; toggling the session off and on again restores it. Owner suspicion: many paste commands landing where there is no text box, or an edge case after many transcription events. Code reading of daemon.py LiveSession gives three concrete suspects, all consistent with toggle-recovery because press() respawns everything: (1) WORKER DEATH - _work() catches only transcribe exceptions and paste RuntimeError/OSError per segment; ANY other raise (emit/print path, unexpected executor error class, bug in the new deliver chain) exits the whole worker loop while the session stays open, so segments queue forever in silence; (2) MID-SESSION RECORDER DEATH - _read() breaks silently on pw-record EOF when frames > 0 (the zero-frame log only fires when it died BEFORE the first frame), so a PipeWire hiccup after thousands of frames = live-looking session capturing nothing; (3) WORKER STALL - a wedged clipboard owner makes each xclip call eat its 3 s timeout plus restore sleep (~7 s/segment): looks dead for a long time and the unbounded queue grows. Pasting into a target with no text box cannot by itself kill the loop (keystroke delivery is fire-and-forget), but the resulting rapid clipboard-ownership churn points at suspect 3.

---
Migrated from probe HS-76.9 2026-11-25 (plan HS-176). Original created 2026-11-23T22:33:00Z, last updated 2026-11-24T23:32:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Reproduced (owner session or scripted soak) with journalctl --user -u voicectl -f captured: the log shows which suspect it is (silence with no new lines = worker/recorder death; slow late pastes = stall)
- [ ] #2 Zero-progress watchdog: if a live session has queued segments but no completed delivery for > 10 s, one stderr line names the condition (count only, no content); mid-session recorder EOF gets its own log line regardless of frame count
- [ ] #3 Worker death is impossible to miss: the loop's last-resort except logs and flips session state so the tray shows the stall; a regression test raises inside a segment delivery and proves the session either recovers or reports, never goes silent
- [ ] #4 Owner soak test: 10-minute continuous dictation session with pastes into a text-less target keeps responding at the end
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
Owner observation 2026-11-23: when it goes silent there are ZERO new log lines - rules out suspect 3 (clipboard stall would show late deliveries). Narrows to the two silent-death paths: worker-loop exit or mid-session pw-record EOF (USB mic hiccup is a strong trigger - the bench mic is USB, and _read()'s 0-frame log cannot fire once frames>0). Discriminating evidence does not exist in any current build - the watchdog + EOF-log ACs are the fix-and-diagnose step; HS-76.8 debug events would timestamp exactly where segment flow stopped.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
CLOSED BY OWNER RULING 2026-11-24: symptom not observed anymore after the month's pipeline changes (dynamic end-silence, preroll, floor work, denoise, rescue lane, offer gate). Root cause never isolated; reopen if silence returns. Breadcrumb left in notes for any future hunt: queue-gap evidence (23 emitted vs 18 transcribe in one session) + empty-text paste events seen in session-20261124T220323.
<!-- SECTION:FINAL_SUMMARY:END -->
