---
id: VS-132
title: 'Gate misfire: noisy ''page down'' clip fires ''paste that'' (VS-18 regression)'
status: In Progress
assignee:
  - '@agent'
created_date: '2026-12-27T01:30:00Z'
updated_date: '2026-12-27T04:51:00Z'
labels:
  - bug
milestone: m-2
dependencies: []
priority: high
ordinal: 359000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Repro (container or host, with the models root resolved - scripts/run_tests.sh
does this automatically now): ./scripts/run_tests.sh fails the audio manifest:
"FAIL: tests/audio/pagedown-noisy-raw/n00.wav: fired 'paste that'" with
exit 1. n00.wav is a Dec-14 recording of "page down" spoken in room noise
(lane gate, expects command page down).

Expected: the clip fires 'page down' or, failing that, nothing - never a
different command. Actual since 2026-12-26: the Vosk command gate decodes
the noisy clip as "paste that" - which shipped in bd855ad (VS-18) - and
the router fires Ctrl+V. A user saying "page down" in a reverberant room
pastes their clipboard.

Cause: no code change broke this; the map grew a phrase the noisy decode
lands on. The corpus caught it on first honest scoring - the gate lanes
were unscored in the container before the 2026-12-27 models fix.

Work: bench the gate score margin (n00's 'paste that' score vs clean
'page down' scores across the corpus); then choose: a risk gate where
low-margin matches for state-changing verbs get confirmed by the
second-pass engine before firing, or a threshold change if the margin is
wide. Bench artifact in tests/bench/results required (bench-first).

Related findings from the same first honest scoring (pre-existing, not
VS-18): u03.wav (dictation sentence, lane none) decodes to 'close the
window' and arms the confirmation lane; up-04.wav (short word, lane
rescue) is not rescued. Triage alongside.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 n00.wav no longer fires 'paste that': align.py --manifest is green for the clip (it fires 'page down' or stays off)
- [ ] #2 A bench artifact in tests/bench/results records the gate score margin for n00 and the clean-command corpus before and after the change
- [ ] #3 No clean corpus clip loses its command firing (manifest full-lane green)
- [ ] #4 docs/manual notes any behavior change the chosen fix introduces
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
