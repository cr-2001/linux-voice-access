# tests/bench — measurement and eval tooling

One home for every measurement, matching VS-98's ruling: audio assets live
under `tests/audio/`, the scripts that score them live here, and results
live in `results/`. The old top-level `bench/` and `scripts/eval/` are
gone (git history `2026-12-14`); the retired scripts and their successors
are listed at the bottom.

## The pass/fail surface

    scripts/run_tests.sh              # unit files + manifest scoring
    scripts/run_tests.sh --bench      # + corpus board gated vs the baseline
    scripts/run_tests.sh --e2e        # + tests/e2e scenarios (needs a booted guest)

## Tools

| script | what it does |
|---|---|
| `make_scripts.py` | regenerates `tests/audio/recordings/sheets/`, `expected/`, legacy sidecars, and `manifest.jsonl` deterministically from the grammar |
| `record.sh` | records the owner's takes for the sheets (checksums into the paired files) |
| `align.py <sidecar>` | fills `start_s`/`end_s`/`sha256` in a paired expectation from the take's audio, via the daemon's own pipeline |
| `align.py --manifest tests/audio/recordings/manifest.jsonl` | scores every tracked clip with no new recording: gate rows fire on one production gate decode, none rows stay off, rescue rows run the EnergyRescuer seam, timing rows verify complete onsets, take rows report wav presence/sha. `known_gap` rows (page-down-missed windows) print and pass until fixed - drop the marker when one fires |
| `run.py` | replays the owner takes through the production LiveSession, prints per-take verdicts, writes a scoreboard JSON (`--out`) with per-entry pass/fail |
| `hotword.py` | measures the VS-35 hotword lane through the production pipeline: asleep-idle CPU/RSS (engine-warm child), wake-phrase latency at 1x pace, and zero-false-wake over the synthesized espeak-ng corpus (`results/raw/hotword-wavs/`, generated, not committed); exit code is the false-wake verdict |
| `compare.py BASELINE CANDIDATE` | entry-table diff of two scoreboards; ANY baseline-pass → candidate-fail entry exits 1 (owner no-trade rule); timing counts as a regression only past `--timing-bound` |
| `sidecar.py` | the paired-`.toml` reader/writer shared by all of the above |
| `check_map_vocab.py` | audits `grammar/commands.toml` say-phrases for vocabulary the ASR could hear differently |
| `atspi_dump.py` | parses recorded AT-SPI node dumps (used by `tests/test_atspi.py`) |
| `results/board-baseline.json` | the committed corpus scoreboard the `--bench` gate diffs against |

## Rules that keep the corpus honest

- Processed audio is never committed: cleanup runs at test time from the
  raw clip (see `tests/audio/README.md`).
- Every tracked clip has a row in `manifest.jsonl`; `make_scripts.py`
  regenerates the manifest together with the sidecars.
- New measurement = new row here; a script reading an organic capture is
  only allowed to take the path as a runtime argument, never a committed
  default.

## Retired with the merge (successor, or why none)

| old `bench/` | successor / reason |
|---|---|
| `bench_asr.py`, `bench_grammar_ab.py`, `simulate_pipeline.py` | `run.py` + `compare.py` (production pipeline, entry-level table, no simulated seams) |
| `gate_tune.py`, `tune_page_down.py`, `rescue_guard_matrix.py`, `vad_preroll_measure.py`, `measure_offview.py`, `latency_breakdown.py` | findings frozen as fixtures + unit tests (`tests/test_gate.py`, `tests/test_rescue.py`, `tests/test_preroll.py`) and the pinned `results/` reports they cite |
| `analyze_page_down_run.py`, `find_missed_utterances.py`, `full_transcribe_page_down.py`, `verify_capture.py` | one-off debug-capture analyses whose outputs are committed as `results/` + the `page-down-missed` clips; closed-world rule (VS-98 AC#7) ends organic-path defaults |
| `measure_denoise.py`, `denoise_page_down.py` | A/B absorbed by run.py + compare.py (decision-30 keeps the stage ON; latency + rescue counts are board columns now) |
| `bench_number_words.py` | number-word coverage is in the command map + `check_map_vocab.py` |
| `chunk_equivalence.py` | chunk-shape invariants pinned by `tests/test_rescue.py` frame tests |
| `probe_atspi.py` | REVIVED 2026-12-16 at `tests/bench/probe_atspi.py` as the in-guest AT-SPI dumper (VS-109: `tests/e2e` probes/helpers run it; `atspi_dump.py` is only its offline parser) |
| `states_probe.py`, `probe_bus_census.py`, `probe_focus.py`, `probe_menu_focus_walk.py` | findings recorded in `ATSPI-STATES.md`/`ATSPI-PROBE.md` and pinned by `tests/test_atspi.py` |
| `bench_atspi_resolve.py` | REVIVED 2026-12-16 at `tests/bench/bench_atspi_resolve.py` (VS-109: a2/a7 artifact replay commands invoke it) |
| `record_corpus.sh`, `commands.toml`, `glossary.txt`, `long_passage.txt`, `utterances.example.txt`, `models/` | B1 corpus era, superseded by the sheet/sidecar system (`make_scripts.py` + `record.sh`); `models/` held only downloaded denoiser weights |
| `setup_env.sh`, `fetch_models.sh`, `model_sums.py`, `requirements.txt`, `b0_hostfacts.sh`, `smoke_easyspeak.sh` | moved to `scripts/` (they set up the environment; they measure nothing) |
| `bench/results/` | already `tests/bench/results/` |

## B1 protocol history

The tooling started (2026-11) as the B1 on-box benchmark protocol: decide
engine ranking, routing thresholds, and the command-lane engine on owner
recordings, never on leaderboards; venv in-repo, model weights in the models
root (`scripts/setup_env.sh`, `scripts/fetch_models.sh` still do
that); engine facts learned the hard way (vosk needs the `[unk]` token in
restricted grammars, faster-whisper keeps only the last 223 prompt tokens,
parakeet needs `model_type="nemo_transducer"`) are recorded in
`results/asr.md` and pinned by `tests/test_gate.py` and
`tests/test_model_sums.py`. The corpus definition (owner voice,
glossary-rich utterances, one continuous dictation read, command reps)
survives as the sheets in `tests/audio/recordings/sheets/`.
