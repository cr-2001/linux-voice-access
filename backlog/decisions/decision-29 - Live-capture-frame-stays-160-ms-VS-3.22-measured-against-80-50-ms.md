---
id: decision-29
title: Live capture frame stays 160 ms (VS-3.22 measured against 80/50 ms)
date: '2026-12-14T21:18:00Z'
status: accepted
---
## Context

VS-3.22 asked whether halving the live capture frame (160 ms -> 80 ms,
optionally 50 ms) buys end-of-speech latency. Experiment 2026-12-14: the
full 17-take corpus replayed at all three frame sizes through the
production LiveSession via tests/bench/run.py --frame-ms, judged with
tests/bench/compare.py under the owner no-trade rule, with per-take CPU
accounting; evidence in tests/bench/results/frame-quant-2026-12-14.md.
All three sizes: 166/176 entry verdicts pass, zero regressions, zero
false activations on the ambient takes. Close latency moved by 1-9 ms on
four ground-truthed takes at 80 ms and was identical elsewhere; the
largest shift anywhere was -0.13 s at 50 ms (where the cleaned stream
also trails the raw feed by under a denoise hop, wobbling rescue
bookkeeping). Replay CPU dropped ~8-9% at smaller frames - replay-path
only, live pacing unmeasured. The end-silence hold, not the frame tick,
dominates close latency.

## Decision

Keep the live capture frame at the 160 ms default. The default measured
against the alternatives and matched them on every user-visible axis -
verdicts, latency, and false activations were identical; the
one measured gain is a small replay-side CPU drop whose live mechanism
is unproven, and quantization risk grows as frames shrink. Owner ruling
2026-12-14: "if the default is just as good as any other configuration,
sticking with the default is the simplest approach."

## Consequences

- src/voicectl/capture.py FRAME_S stays 160 ms - recorded here as the
  measured-and-kept default, not an unexamined constant.
- tests/bench/run.py keeps --frame-ms and the per-take cpu_s/audio_s/
  cpu_per_audio_s columns, so a future perf story (VS-96) can re-test
  without rebuilding the harness.
- Reopen only if VS-96's live profile shows frame-deadline misses or the
  loop-latency budget (DESIGN target ≤ 500 ms) gets tight.
