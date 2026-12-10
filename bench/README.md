# B1 — on-box benchmark protocol

First code of this project. Decides engine ranking, routing thresholds, and command-lane
engine on **owner voice**, not leaderboards. Output also fills Moonshine's empty Linux-x86
README table (upstream PR target #1).

## Constraints
- venv **inside the repo** (`.venv`, gitignored) — deps and build stay in the project
  (owner ruling 2026-11-05); **model weights + HF cache** on the offload disk at
  `/run/media/<user>/offload/agent-models/voicectl/` (the container bind exposes this same
  dir as `/offload/voicectl` — the bind omits the `agent-models/` segment); no system
  installs, Strata/GPU untouched.
- Corpus audio + transcripts live in `bench/corpus/` (gitignored); audio is owner's, private.

## Run order

1. `./b0_hostfacts.sh | tee results/hostfacts.md` — read-only host facts (done 2026-11-22)
2. `./fetch_models.sh` — stage all model weights + caches to offload (idempotent;
   runs from host OR container; ~3.5 GB, network). Each download is sha256-checked
   against `models/SHA256SUMS` before it is published; bless a reviewed fetch with
   `VOICECTL_BLESS_SUMS=1 ./bench/fetch_models.sh` (rewrites that model's line there)
3. `./setup_env.sh` — host-only: venv + pip + model-presence check (`SETUP OK`)
4. `./record_corpus.sh` — record the corpus (below)
5. `../.venv/bin/python bench_asr.py` + `python bench_grammar_ab.py`

Engine adapters were runtime-verified against the staged models (all six decode) and
then doc-reviewed upstream 2026-11-23 (sherpa-onnx, moonshine, faster-whisper, vosk
docs). What the review pass fixed: KWS hit path (2.x `get_result` returns a plain str;
results must be polled INSIDE the decode loop — a latched keyword auto-resets after
~1.5 s of silence; 0.66 s tail padding + `input_finished` or the final sub-chunk is
never decoded; `num_trailing_blanks=8` for our overlapping keywords), Vosk command
lane (`"[unk]"` rejection token in the grammar — without it every utterance
force-decodes to the closest command), whisper label int8-not-q5 + honest stats
(per-file RTF percentiles, untimed warm-ups, RSS footnote). Parakeet loads need
`model_type="nemo_transducer"`; KWS keywords need `sherpa-onnx-cli text2token`
(`sentencepiece`/`pypinyin` pip deps). Whisper prompt cap: faster-whisper silently
keeps only the LAST 223 BPE tokens of `initial_prompt` — glossary.txt measured 150
tokens on 2026-11-23, and every run logs the count into asr.md, so a future over-cap
glossary cannot pass silently.

`parakeet-tdt-0.6b-v3` turned out to be the **25-European-languages** export; the
English model `parakeet-unified-en-0.6b-int8` is staged and benched alongside
(`--engines ...,parakeet-en`), DECISION.md picks. Moonshine small + medium streaming
both staged; license check (2026-11-23, upstream LICENSE): the English **streaming** STT
models are plain **MIT** — the non-commercial Community License covers only legacy
non-streaming non-English models, so publishing bench numbers or shipping these weights
is unencumbered (HS-144 note closed).

## Corpus (owner records, ~20 utterances + 1 session)

- 10 daily dictation sentences (chat/notes prose)
- 10 term-heavy utterances containing the owner glossary (CLI terms, project names,
  "Redis and Postgres" class)
- 1 continuous ~60 s dictation (tests VAD-segmented stitching)
- Command phrases for the grammar lane (the v1 verb list spoken naturally, ~10 reps each)

## Matrix

| Lane | Candidates | Metrics |
|---|---|---|
| Prose dictation | Parakeet TDT v3 int8 (sherpa-onnx, onnx-asr), Moonshine v2 s/m, faster-whisper turbo int8 | WER on corpus, RTF med/P95, RAM, cold+warm load |
| Term-rich | faster-whisper turbo int8 + glossary prompt vs unprompted; Parakeet (expect degradation) | term hit-rate, WER |
| Live partials | Moonshine streaming; FastConformer-RNNT int8 | per-segment partial latency, WER |
| Command lane | Vosk small dynamic-vocab vs sherpa-onnx KWS keyword file | command accuracy, false-trigger count, latency |
| Loop latency | full pipeline key-release → text-on-screen | target ≤ 500 ms |

## Side smokes

- **EasySpeak on X11** (`pip install easyspeak-linux` in venv, ydotool absent → observe):
  expect clipboard dictation + apps/media on KDE; grid/keystroke NO. Record reality.
- **AT-SPI verify:** Accerciser sees Dolphin menu tree? `QT_ACCESSIBILITY` state;
  `busctl --user status org.a11y.atspi.Registry`.

## Deliverables

`results.md` (this dir): ranking tables, routing thresholds, chosen stack, PR-ready
Moonshine numbers, EasySpeak/AT-SPI observations. Feeds B2 build.
