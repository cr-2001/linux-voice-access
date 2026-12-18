---
id: decision-36
title: 'Dictation owns its audio: no rescue offer inside an open utterance'
date: '2026-12-18T02:19:00Z'
status: accepted
---
## Context

On 2026-12-17 the host showed eight command fires in the middle of dictation
(`backlog` VS-113; the three debug captures, owner-local under
`tests/audio/vs113-dictation-misfires/` — organic sessions are never
tracked). The
VS-100 fast path (`speech_class` release, commit d032a55) let the energy
rescue offer a word-class burst while the VAD still owned the audio, using
only the rescuer's energy latch as a guard. The latch decays during
continuous speech (one 7.4 s sub-floor stretch unlatched mid-utterance;
re-latching needs 2.0 s of merged loud frames), so dictation sentences whose
energy dipped below the floor became command candidates: "hit enter",
"go forward", "previous tab", "save" were pasted into the user's text while
they dictated. The energy latch cannot separate a loud word inside someone's
sentence from an isolated command.

## Decision

Dictation owns its audio. The rescue offer gate is an unconditional veto:
while `StreamVad.in_utterance()` is true, no candidate is offered, no matter
how short the burst, how loud, or what class the ASR gives it. The
`speech_class` release and its `open_speech_s()` seam are deleted from the
offer path. After the utterance pops, a candidate may be offered, and the
emission-overlap ring still suppresses anything whose burst overlaps audio
the transcription already delivered. Owner ruling 2026-12-18: the cost — the
`say-8-commands-as-fast-as-possible` merged train regressing from 6/8 fires
to 0/8 (the take pastes as one dictation text) — is explicitly accepted.

## Consequences

- The fast-command ceiling on a merged train is 0/8; commands inside
  continuous speech always land as dictation text. Isolated words after a
  real utterance boundary still rescue normally (capture-replay control test
  proves the lane fires when no utterance holds).
- `tests/audio/recordings/expected/say-8-commands-as-fast-as-possible.toml`
  flips all eight entries to defect entries; the say-8 timing counts in
  `tests/bench/results/board-baseline.json` need an owner host re-baseline
  (`--bench`), the container cannot measure them.
- Regression coverage: `tests/test_vs113_misfires.py` replays the three
  captured sessions through the real pipeline (fidelity of burst windows
  sample-exact, zero in-utterance fires, every in-utterance offer
  suppressed, no-veto control fires); the suite skips with a reason where
  the owner-local captures are absent. `tests/test_rescue.py` pins the
  removed seam as a decoy so it can never come back.


