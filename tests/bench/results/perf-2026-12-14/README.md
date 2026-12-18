# VS-96 detection-pipeline performance — paced corpus runs, 2026-12-15

Per-stage CPU, RSS growth, frame-deadline misses and flamegraphs for the
real detection path (LiveSession: reader thread, denoise stage, StreamVad,
command gate, energy rescue, worker, deliver router), measured entirely
from the bench side. No production file was touched: every stage seam is
timed by wrapping its entry point from `tests/bench/perf_probe.py`.

## Deviation from card AC1 (owner instruction, 2026-12-15)

Card VS-96 AC1 asks for a 30-minute session. The owner cut that figure on
2026-12-15: shape metrics (per-stage CPU, allocator behavior, flamegraph
topology) converge within a few corpus passes, leak shape is read from the
per-pass RSS trend, and only the deadline check genuinely needs wall time —
which paced corpus passes provide at real 16 kHz frame supply. The
reference workload is therefore paced full-corpus passes in one process per
config: **3 passes denoise-OFF, 3 passes denoise-ON, in parallel on
disjoint pinned cores.**

## Workload and pacing

- Corpus: all 18 takes `tests/audio/corpus/u01.wav` … `u18.wav` (16 kHz
  mono s16le, 124.8 s of audio per pass), cycled full-corpus.
- Pacing: the fake mic (`PacedMic`) releases one 160 ms frame per 160 ms of
  wall clock, so a take takes its audio length plus a short release drain
  (~13–16 s each). Three passes complete in 397 s (ON) / 431 s (OFF) wall;
  the two runs overlap fully on disjoint cores.
- One `LiveSession` (press → streamed take → release) per take, fresh
  router mode per session — identical to the VS-95 scoreboard runner
  (`tests/bench/run.py`), including the debug tee (`DebugLog enabled`).
- ASR: production default engine `parakeet-unified-en-0.6b`
  (sherpa-onnx, int8); command gate: vosk small-en restricted grammar.

## Exact commands

```bash
# denoise OFF variant (cores 0-7)
taskset -c 0-7 unshare -Ur .venv/bin/python tests/bench/perf_probe.py \
    --passes 3 --denoise off \
    --out tests/bench/results/perf-2026-12-14/off

# denoise ON variant (cores 8-15), launched at the same time
taskset -c 8-15 unshare -Ur .venv/bin/python tests/bench/perf_probe.py \
    --passes 3 --denoise on \
    --out tests/bench/results/perf-2026-12-14/on

# merge into the top-level stage_cpu.csv/.md, rss.csv, frame_misses.log
.venv/bin/python tests/bench/perf_summarize.py tests/bench/results/perf-2026-12-14
```

`unshare -Ur` is not decoration: the container's yama `ptrace_scope=1`
without `CAP_SYS_PTRACE` denies py-spy's attach (`Permission denied`),
while inside a user namespace py-spy attaches fine (verified before the
run). `taskset` masks: OFF = `0-7`, ON = `8-15`, recorded in each
`stats.json` (`env.affinity_cores`); the two runs never share a core.

## Environment

- `OMP_NUM_THREADS=4` — the bench convention from `tests/bench/run.py`
  (AGENTS.md host rule: stay off the Strata cores). No repo script uses
  `taskset`; the disjoint masks here are this bench's own addition.
- Denoise OFF: copy of the repo `linux-voice-access.toml` with `[denoise].enabled`
  flipped to `false` in `/tmp` (written by the probe; pointed at via
  `LINUX_VOICE_ACCESS_CONFIG`). The repo config ships `enabled = true` (owner ruling
  decision-30, 2026-12-14), so "repo default" for this date is ON.
- Denoise ON: the repo `linux-voice-access.toml` as shipped (`LINUX_VOICE_ACCESS_CONFIG`
  pointed at it explicitly; same file the daemon would read).
- `[commands].energy_rescue` is ON in both variants (config default), so
  the EnergyRescuer RAW tap runs in every frame.
- py-spy 0.4.4 (dev-only, installed into `.venv`); Python 3.14.10.

## Stage seams (all harness-side)

Monkeypatched at import: `StreamVad.feed`, `EnergyRescuer.feed`,
`DenoiseStage.feed`, `LiveSession._emit_segment/_gate_slice/_append_raw/
_offer_rescue/_rescue_route`, `decide.segment_route`, `CommandGate.text`,
`DebugLog.frame/event`, `eng.transcribe` (instance). Harness-owned
callables wrapped at construction: `deliver`, `gate_match`. The mic seam is
wrapped directly (recorder read). `time.thread_time()` counts CPU so the
paced mic's sleeping does not count as work.

Nesting is intentional: `worker.gate_decode` runs inside
`worker.decide_route` and inside `worker.rescue_route`; `router.deliver`
contains the stubbed paste/executor edges. Do not sum table rows.

## What the numbers look like

Full table (all seams, both variants): `stage_cpu.md` / `stage_cpu.csv`.
Top rows, CPU seconds per full corpus pass (session wall 429 s OFF / 397 s
ON; whole-process CPU excluding the recorders: 72.8 s OFF / 157.5 s ON):

| stage | OFF s/pass | ON s/pass | comment |
|---|---:|---:|---|
| `reader.denoise_feed` | — | 27.86 | the ON variant's dominant reader cost: 0.21 of one core, 2364 calls, max 62 ms/call |
| `worker.asr_transcribe` | 4.05 | 3.17 | worker thread only — ONNX native threads add more (see process totals) |
| `reader.vad_feed` | 1.33 | 1.38 | includes segment-emission bursts (see frame misses) |
| `worker.rescue_route` | 0.73 | 0.77 | gate decode of raw bursts (96 offers/run) |
| `worker.gate_decode` | 0.72 | 0.69 | Vosk restricted-grammar decodes (nested in the rows above) |
| `reader.emit_segment` | 0.34 | 0.35 | incl. per-segment WAV tee writes; 0.76 s max call = release tail flush |
| `reader.rescuer_feed` | 0.31 | 0.33 | RAW energy catcher, every frame |
| `debug.tee_raw` | 0.04 | 0.03 | raw-frame disk tee |
| everything else | < 0.1 | < 0.1 | deliver/match/offers/slices/stubs |

No stage reaches even a quarter of one core; per-wall-second ratios are all
< 0.25, far under the 8 pinned cores.

## RSS / leak shape

Per-pass RSS deltas (rss.csv, 1 Hz):

| | start | pass 1 | pass 2 | pass 3 |
|---|---:|---:|---:|---:|
| OFF MiB | 1150 | +127 | +142 | **+0.3** |
| ON MiB | 1115 | +163 | +111 | **+8** |

The growth front-loads (ASR/gate model arenas, numpy buffers, glibc arenas)
and flattens to ~0 by pass 3 in both variants. Cross-check: the tracemalloc
Python-heap total moves 9.3 → 9.4 MiB (OFF) and 10.7 → 11.0 MiB (ON)
between pass 1 and pass 3 — flat. Verdict: **flattens, not leak-shaped**.
Honest limit: three RSS points catch a clear leak (tens of MiB/pass of
linear growth); they would not resolve marginal creep under ~10 MiB/pass,
which would hide inside the allocator warm-up. The tracemalloc cross-check
narrows this: a Python-side leak would have shown in the heap total.

## Frame deadline

Watchdog active on every reader frame: 2,612 frames fed (OFF) / 2,364 (ON),
≈ 2,340 real audio frames per run (780/pass) plus short end-of-take silent
spins. **ON: 0 misses. OFF: 1 miss over the whole run** — take 50 (= u15,
the 11.9 s take, pass 3), frame 63, processing 174 ms vs 160 ms budget.
The stack samples attribute it precisely, and it is explained, not
unexplained: the dynamic segment emission at end-of-utterance runs
whole-segment per-sample Python conversions on the reader thread —

- `pcm_float (engines.py:46) <- _emit_slice (vad.py:612) <- _pop_dynamic
  (vad.py:585) <- feed (vad.py:327)` ≈ 20–100 ms of the window, and
- `pcm_int16 (engines.py:52) <- _emit_segment (daemon.py:1229)` ≈ 100–150 ms
  (the segment WAV tee re-encodes the same ~190k samples in Python).

The same emission point ran under budget in the ON run (0 misses) and in
the two earlier passes — it is a boundary case whose cost scales with
segment length, so a longer sentence than the corpus's longest would widen
the miss. Stacks of every miss are in `frame_misses.log` (and per-variant
copies).

## Flamegraphs

- `off/flame-whole-run.svg` + `.speed` — py-spy record `-i 20ms`, whole
  OFF run, 191k samples (speedscope JSON alongside).
- `off/flame-focus-window.svg` — `-i 1ms`, 60 s, triggered at t=198.8 s
  (the 25th ASR call, deep inside take 15). The matching `.speed` JSON is
  MISSING for this one window: its recorder process failed interpreter
  identification at attach (`No python processes found`, py-spy
  interpreter-detection race — the sibling SVG recorder launched at the
  same instant succeeded; all three other windows produced both files).
- `on/flame-whole-run.svg` + `.speed` and `on/flame-focus-window.svg` +
  `.speed` — same pair, complete, focus triggered at t=180.2 s.
- `py-spy-*.log` — per-recorder logs with sample and error counts
  (native-call sampling errors: ~0.6% at 20 ms, ~1.3% at 1 ms).

## Limits — what this bench seat cannot measure

- **Real capture**: `capture.Recorder` (wpctl subprocess) is replaced by the
  paced fake mic. Capture-subprocess CPU, ALSI/PipeWire wake-up latency, and
  real device jitter are NOT in any number here. The frame-deadline monitor
  times the pipeline's per-frame work, not device supply jitter.
- **Real paste/executor**: `paste_text` / `executors.run` are the
  scoreboard's recording stubs (no X, no clipboard). The real effect edges
  run xdotool/AT-SPI in production; their CPU is absent by design.
- `worker.asr_transcribe` counts the worker thread only. sherpa-onnx runs
  recognition on native threads (`threads = 4`), which no Python-side timer
  or py-spy stack sample sees — cross-check with
  `stats.json:process_cpu_s_self_only` for whole-process CPU.
- py-spy cannot sample inside native calls (ONNX/Vosk decode): those
  windows appear as gaps or as the Python caller frame.
- The `reader.*` loop-body bookkeeping (dead-input check, loop overhead,
  `queue.put`) is not a seam; it is the small residue between frames.
- The tail flush of a `release()` runs `_emit_segment`/`_gate_slice` on the
  calling (main) thread — production semantics, visible in the threads
  column.
- **3-pass RSS slope**: three points catch a clear leak (linear MiB/pass
  growth), not marginal creep. A slow leak under ~10 MiB/pass would hide in
  allocator warm-up. tracemalloc top-10 at pass 1 / middle / pass 3 is the
  allocator-churn cross-check; note tracemalloc itself is enabled for the
  whole run (nframes=1), which the production daemon does not pay.
- Debug tee (`DebugLog enabled`, the scoreboard path) writes ~6 MB of raw
  WAV per pass per run to `/tmp`; that disk I/O is in `debug.tee_raw`.

## Reproducing without flamegraphs

py-spy and `unshare` are optional: `perf_probe.py` runs the same session
and still writes stage_cpu/rss/frame_misses/tracemalloc if py-spy is absent
(watch the recorder logs for its failure; the numbers stay valid).
