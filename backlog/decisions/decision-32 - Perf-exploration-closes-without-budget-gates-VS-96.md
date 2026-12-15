---
id: decision-32
title: Perf exploration closes without budget gates (VS-96)
date: '2026-12-15T03:18:00Z'
status: accepted
---
## Context

VS-96 profiled the detection pipeline to find big, findable performance wins:
per-stage CPU, RSS, and a 160 ms frame-deadline watchdog over paced scoreboard
passes (tests/bench/results/perf-2026-12-14/). The profile localized the only
big win — the per-sample pcm_float/pcm_int16 loops on the reader thread — and
the vectorization commit (d0af934) removed the sole frame-deadline miss and the
allocation storm tracemalloc named. Everything else is small: worst remaining
stage is denoise at 0.210 of one core, ASR decode lives in native libraries
(onnxruntime, ctranslate2, Kaldi), RSS settles flat around 1.4 GiB. The card's
plan was to freeze these numbers as a budget and extend the bench gate to fail
regressions; the owner ruled against that when asked (2026-12-15).

## Decision

No perf budget artifact and no compare-mode perf gate (VS-96 AC4 withdrawn by
owner). Performance and memory work stays opportunistic: profiled findings are
committed under tests/bench/results/ for reference, and hot-path improvements
land as part of the stories that touch the hot path (the VS-96 vectorization
refactor being the model). A language rewrite for performance is out — the
decode cost is already native code, and the remaining Python is frame glue
that has been vectorized.

## Consequences

The suite keeps guarding correctness only; a future change that slows a hot
path is caught by re-profiling, not by a failing gate. This is cheap now
(pipeline duty cycle leaves an 0.8-core margin on the pinned cores) and it
keeps run_tests --bench's gate list small. The number of record for future
optimization debates stays the committed profile artifacts, not a frozen
budget.
