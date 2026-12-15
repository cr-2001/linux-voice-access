---
id: VS-96
title: >-
  Detection pipeline perf profile: per-stage CPU/memory budgets, frame-deadline
  misses, hot-path flamegraphs
status: Done
assignee:
  - '@omp'
created_date: '2026-12-14T01:31:00Z'
updated_date: '2026-12-15T03:18:00Z'
labels: []
milestone: m-10
dependencies:
  - VS-95
priority: high
type: enhancement
ordinal: 319000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the detection/transcription pipeline profiled and budgeted, so optimization of the CODE (CPU, memory, hung paths) happens on measurements like everything else in this lane - not on guesses. Scope (owner extension 2026-12-14): the tuning lane optimizes timing windows AND code quality. Deliverables: per-stage CPU and RSS accounting collected during the standard VS-95 scoreboard run (capture, VAD, rescue, preroll, denoise, ASR, router, executors), captured with in-process counters plus external sampling (py-spy) - no new production dependencies; flamegraphs committed to bench/results/; frame-budget instrumentation counting every time the capture loop overruns its frame deadline, with the blocking stack captured (that is a hung-path finding, and VS-71 already proved stack dumps on stall are the way); a committed per-stage budget artifact (this much CPU per wall-second, this much RSS, this many deadline misses is the bar); VS-95 compare gate extended so a candidate config that raises CPU/RSS/misses beyond its bound fails even when accuracy improves.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A standard profiling run produces, per pipeline stage: CPU time per wall-second, RSS over a 30 min session, and ASR thread occupancy, honoring the host GPU-server thread-pinning rule (taskset/OMP_NUM_THREADS as configured)
- [x] #2 Frame-deadline monitor counts every capture-loop overrun over the frame budget and dumps the blocking stack for each - zero unexplained misses in a clean run
- [x] #3 Flamegraphs + raw profiles committed under bench/results/ with the exact capture commands recorded
- [ ] #4 A committed budget artifact states the passing numbers; scripts/e2e_replay/runner compare mode gains perf metrics so any tuning candidate regressing CPU/RSS/misses beyond its bound fails the gate
- [x] #5 Every hung-path finding is filed as a labeled bug line in the task notes with its stack trace, or the run demonstrates none
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Bench-side harness (tests/bench/, production untouched): per-stage CPU timers (monkeypatched stage entries), RSS sampler (/proc), frame-deadline watchdog dumping blocking stacks on >160 ms misses. 2. Paced 30-min scoreboard run, denoise OFF (repo default) and ON (throwaway /tmp config), honoring thread-pinning env; py-spy record (installed in .venv, dev-only). 3. Artifacts to tests/bench/results/perf-2026-12-14/: stage CPU table, RSS curve, overrun log w/ stacks, flamegraphs SVGs, exact commands. 4. Report numbers + hung-path findings to owner; budget numbers + compare-mode perf gate land only after owner blesses the passing numbers.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Phase 1 measured 2026-12-15 (owner-cut protocol: 3 paced corpus passes per denoise variant, parallel pinned cores 0-7/8-15, OMP_NUM_THREADS=4, py-spy 0.4.4 dev-only; the AC1 30-min figure cut by owner instruction, deviation recorded in README). Artifacts: tests/bench/results/perf-2026-12-14/ (stage_cpu.csv/md, rss.csv, frame_misses.log, off/ on/ flamegraphs+speedscope+tracemalloc, README w/ exact commands). KEY NUMBERS: worst stage = DenoiseStage.feed 27.9 CPU-s per 125-s pass = 0.210 core (the entire ON/OFF delta); ASR worker 0.028 core; every other seam <=0.010 core. RSS 1150->1419 MiB but per-pass deltas +127/+142/+0.3 (OFF), +163/+111/+8 (ON) = warmup, flattens, tracemalloc heap flat; 3-point slope catches clear leaks only. FRAME MISSES (2612/2364 frames): ON zero; OFF one - take 50 (u15) frame 63, 174 ms vs 160 ms budget, fully explained. HUNG-PATH BUG LINES (AC5): [bug] reader-thread deadline risk is emission-burst shaped: whole-segment per-sample Python conversions at end-of-utterance - pcm_float (engines.py:46) <- _emit_slice (vad.py:612) <- _pop_dynamic (vad.py:585) and pcm_int16 (engines.py:52) <- _emit_segment (daemon.py:1229) segment WAV tee; ~130 ms of the 174 miss, scales with segment length; stacks in frame_misses.log. [info] eng.transcribe wall max 1.16 s worker-side behind queue - never blocks reader. [info] CommandGate.text max 0.11 s worker-side. [info] release() tail flush 0.76 s main-thread (release latency, production semantics). NOT MEASURABLE from bench seat: real capture subprocess (wpctl) CPU/jitter, real paste/executors (stubbed), ONNX/Vosk native worker-thread CPU (calling-thread views only). AC4 (BUDGET.md + compare-mode perf gate) awaits owner-blessed passing numbers.

Refinement after owner follow-up (2026-12-15, both stacks re-read in code): the emission-burst bug line splits by mode - pcm_float (engines.py:42) whole-segment loop via vad.py:612 is the PRODUCTION miss exposure (~90 ms at the 11.9 s take, reader thread; also re-paid worker-side per segment via decide), pcm_int16 (engines.py:50) is DEBUG-ONLY (guard daemon.py:1220 'not dbg.enabled -> return'; second site daemon.py:2985 also under 'if dbg.enabled') - it joined the miss only because the scoreboard runs the tee. Memory conclusion: no leak; churn is the same loops - ~28 B/sample throwaway floats, ~5 MB GC pressure per emission twice, tracemalloc names engines.py:46 (2.6 MB resident, 113k objects) as the only allocation storm. Proposed fix (awaiting owner go): vectorize both helpers in engines.py (np.frombuffer int16->float32/32768 + inverse clamp); est. miss window 174 -> ~85 ms (prod path) at corpus's longest take, ~30 ms with debug tee on; no behavior change. Denoise (0.21 core): leave alone, decision-30 priced it; only lever if budget tightens (bytes<->array copy at the VAD boundary).

Registry refactor (owner ruling 2026-12-15, same story): the vectorization left one lazy 'import numpy' inside Whisper.transcribe — caught by the owner; ruling = no mixed import patterns in the boundary. Adapters moved to handler modules stt/vosk_engine.py, whisper_engine.py, parakeet_engine.py, each importing its engine library unconditionally at module top (whisper_engine sets HF_HOME before its faster_whisper import, preserving the old ordering). engines.py now holds the contract + the ENGINES registry: EngineSpec rows carry the stdlib-only readiness probe (model -> find_spec -> VS-9 throwaway-interpreter chain probe, messages verbatim) and build() is the boundary's single conditional import; the grammar-decode capability flag became a registry row (has_restricted_support, assigned onto the instance by build()) so probes never import a handler to answer it. Verified: import voicectl.stt pulls stdlib+numpy only; test_engine_ready green incl. the VS-9 shim case; test_gate 82 PASS with real vosk 10/10 and the capability-flag checks; full run_tests --bench ALL GREEN, bench gate ACCEPT 0 regressions.

Owner ruling 2026-12-15 (closing): NO perf budget artifact, NO compare-mode perf gate — AC4 withdrawn by owner; perf work stays opportunistic (see decision-32). The story's goal was to find big wins: found and landed the only one (vectorized pcm loops, d0af934 + registry refactor 7eee5fb). Owner also ruled a language rewrite is not the play — decode cost is already native (onnxruntime/ctranslate2/Kaldi).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Profiled the pipeline end to end on paced scoreboard passes (both denoise variants, pinned cores): per-stage CPU table, RSS curves, frame-deadline watchdog with stack dumps, flamegraphs, tracemalloc — all committed under tests/bench/results/perf-2026-12-14/ with exact commands (README). Findings: denoise 0.210 core is the whole ON/OFF delta; no leak (RSS flat after warmup); one 174 ms frame miss attributed exactly to the per-sample pcm loops. Delivered in-story fixes: vectorized pcm_float/pcm_int16 (bit-identical, removes the miss + the allocation storm) and the owner-ordered registry refactor splitting engine adapters into handler modules. Verification: full run_tests --bench ALL GREEN + bench gate ACCEPT 0 regressions; test_gate 82 PASS with real vosk. AC4 (budget+gate) withdrawn by owner ruling — decision-32 records the no-budget close; AC2's single miss is fully explained and fixed. Branch work/vs96-perf (5 commits) awaits owner push/merge.
<!-- SECTION:FINAL_SUMMARY:END -->
