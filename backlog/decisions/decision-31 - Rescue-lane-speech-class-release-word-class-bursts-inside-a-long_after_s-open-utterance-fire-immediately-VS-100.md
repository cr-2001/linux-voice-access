---
id: decision-31
title: >-
  Rescue lane speech-class release: word-class bursts inside a >=long_after_s
  open utterance fire immediately (VS-100)
date: '2026-12-14T22:25:00Z'
status: accepted
---
## Context

The owner's stress take `say-8-commands-as-fast-as-possible` fired 0 of 8
commands: all inter-word gaps sat under `end_silence_short_s`, so silero held
one open utterance for the whole run and the only emission was the flush
segment — 5.94 s of speech, gate-skipped as `speech_mode`, pasted as dictation
text. The rescue lane heard all eight commands individually (each burst
closed, gate-matched its map phrase, speech-mode latch False) but was
totally blocked: the `in_utterance` veto (True from 3.36 s to EOF) and the
offer floor (burst cadence 0.64–0.8 s < the hold, so candidates were replaced
un-offered; 7 replacements, 0 bursts). The take has stayed RED through every
baseline board; the owner's bar for acting on it was >=2/8 firing with zero
regressions, else revert.

## Decision

Speech-class release in the rescue offer gate. `StreamVad` gained
`open_speech_s()` — seconds the live detector has held its open utterance
(the popped-but-held dynamic candidate excluded; -1.0 guards unmeasurable
spans, since a sentinel that PASSES a >= threshold is the wrong polarity).
When `in_utterance()` AND `open_speech_s() >= long_after_s` AND the held
burst is word-class (`<= CommandGate.WORD_SPEECH_MAX_S`), the offer goes out
immediately, `released_by=utterance`. Soundness: an emission of an utterance
that long is gate-skipped by `decide.segment_route` forever, so no covering
emission can double-route the burst — the veto and floor protect nothing
there; every other path keeps the shipped rules byte-identical. Two
same-audio guards land worker-side: a segment fully contained in a delivered
rescue window is skipped as `delivered` even past the word cap, and a later
same-phrase candidate overlapping delivered audio drops as `dup_phrase`.
Rejected after analysis: detector micro-splitting (word-sized windows over
dictation text — maximal regression surface) and router phrase-splitting
(the merged decode is eight DIFFERENT phrases; the trap-sentence take exists
to fail exactly that matcher).

## Consequences

- The fast take fires 6/8 (`page down, page up, next desktop, switch window,
  show overview, new tab`); `down`/`up` still miss — they closed before the
  utterance reached speech-class and the single pending slot keeps only the
  newest burst (a multi-slot pending is the known follow-up lever). The
  merged-segment paste still lands, unchanged. Full report:
  `tests/bench/results/vs100-fast-speech-release-2026-12-14.md`.
- Board: 176/176 entries verdict-identical to the committed baseline (the
  fast take's entry rows stay positionally FAIL below 8/8), ambient silent,
  `compare.py` ACCEPT. `read-all-76`'s two `snap … two thirds` fires moved
  from the segment lane to the rescue lane — same phrases, same positions —
  held clean by the containment guard.
- Rescue timing forensics gain a third release reason on boards:
  `released_by=utterance` with `held_s≈0` marks the release path.
- Verification lesson (kept in `tests/test_rescue.py`): the first cut fell
  back to `inf` for unmeasurable spans, which PASSES the `>=` test — the
  pinned `t_rescue_offer_waits_for_utterance_release` caught it; guards must
  fail closed.


