---
id: VS-3.19
title: >-
  Audit (and likely remove) the rescue offer-delay floor once held_s/released_by
  logs exist
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-14T01:08:00Z'
labels:
  - stt
  - commands
  - from-HS-76.19
milestone: m-10
dependencies:
  - VS-95
parent_task_id: VS-3
priority: medium
ordinal: 219000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want the rescue lane's 1.0 s minimum hold (RESCUE_OFFER_DELAY_S) audited with real field data and dropped as far as safely possible, so quiet-voice commands the VAD misses stop paying unnecessary latency.

CONTEXT 2026-11-24: the offer gate's real protection is StreamVad.in_utterance() (pipeline has released the audio); the 1.0 s floor is only insurance against detector close->segment-pop jitter and VAD doubles lacking in_utterance. First field run (session-20261124T2304xx): 5 quiet words fired through the rescue lane, so the floor demonstrably applied to them (~1.25 s added); the floor-trim idea (0.4 s) was deferred because the value interacts with the pending-replaced path and its tests. Logging now records held_s + released_by per rescue_burst (this round) — the audit runs on that data.

AUDIT: (1) collect 2-3 natural debug sessions (word drills at conversational + quiet voice, mid-sentence command sentences); (2) histogram held_s and released_by: any released_by=utterance case shows the floor is dead weight; any vad-miss word shows floor-only exposure; (3) test floor=0.4 (>=2 recorder frames) and floor=0 in full-pipeline replays (bench replay script pattern from HS-76.18: /tmp/replay_fix.py approach over owner sessions) checking for ANY double-fire or hijack regression; (4) pending-replaced path re-checked at the lower floor (bursts 0.4-1.0 s apart); (5) owner live drill both settings; (6) decision recorded via backlog decision, README updated. Acceptance: new RESCUE_OFFER_DELAY_S value shipped (possibly 0.0 with in_utterance as sole gate) with zero double-fires across the replay corpus + owner drill, or floor stays with the reasoning in the decision record.

---
Migrated from probe HS-76.19 2026-11-25 (plan HS-176). Original created 2026-11-24T23:18:00Z, last updated None.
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
Scope cross-ref 2026-11-26 (decision-7): push-to-talk hold is retired at migration end (retirement card under m-0, sequenced after VS-33). The held_s/released_by event fields this card audits will either retire or be redefined for toggle sessions; the retirement card must update this card before closing - if this audit has not started by then, re-scope it to toggle-session timing only.

UPDATE 2026-11-26 (VS-34 shipped the check): held_s/released_by are the RESCUE offer-delay fields ("utterance"/"floor" verdicts), NOT push-to-talk fields — VS-34 verified this and left them exactly as they were. This audits inputs are unaffected by the hold retirement; the earlier cross-ref concern is resolved.
<!-- SECTION:NOTES:END -->
