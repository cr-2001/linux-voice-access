---
id: decision-33
title: >-
  Detection stack stays as-is - no rescue-lane or denoise retirement (VS-97
  close direction)
date: '2026-12-15T04:13:00Z'
status: accepted
---
## Context

VS-97 reviewed whether the detection stack — Silero segmenter, energy rescuer, preroll,
dynamic end-silence, denoise, command gate — is a convolution reducible to a simpler
detector. The review (docs/research/vs97-architecture-review.md) found the layers
complementary rather than redundant: the neural segmenter misses 100-200 ms command
words at every threshold and the energy rescuer catches exactly those (rescue.py:3-6);
preroll and rescue share only ring code, not behavior. The two structural reductions on
offer were (a) deleting rescue.py plus the offer gate and three ledgers, ~530 lines, if a
swapped-in detector demonstrated word recall on this mic's fixtures, and (b) retiring the
DenoiseStage, whose A/B is measured verdict-neutral and which costs ~85% of detection-path
CPU, whose retention argument (decision-30 DESIGN) is one take deep pending VS-99's
noisy-room take.

## Decision

Owner ruling 2026-12-15: neither reduction happens now. The rescue lane and the denoise
stage stay exactly as they are. The reduction work that does land is behavior-neutral
tidying only — one transcription-class predicate (three copies consolidated), one bounded
raw-ring helper (three copies), one test pinning long_after_s's four consumers, plus the
stale-path and README sweeps — as VS-102. The config consolidation (VS-97 finding R1, the
min_speech_duration default drift) is its own card, VS-103. The neural-VAD swap stays a
framed option behind the VS-95 compare gate (VS-97 §4.1), and the denoise question stays
open to VS-99's scoreboard result; neither is scheduled.

## Consequences

Every detection line stays load-bearing, including the rescue arbitration machinery; the
next field failure follows the existing pattern — a new knob or, at worst, a new layer —
because no consolidation of the detectors themselves happened. The tidy work must keep
every pinned test green unmodified (the research doc §4.4 acceptance bar), which is the
proof it stayed behavior-neutral. Reopening either reduction now requires new scoreboard
evidence: word recall beyond the current detector for the rescue retirement, a VS-99
noisy-take regression for the denoise retirement.
