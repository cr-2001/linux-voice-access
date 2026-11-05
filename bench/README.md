# B1 — on-box benchmark protocol

First code of this project. Decides engine ranking, routing thresholds, and command-lane
engine on **owner voice**, not leaderboards. Output also fills Moonshine's empty Linux-x86
README table (upstream PR target #1).

## Constraints
- venv **inside the repo** (`.venv`, gitignored) — deps and build stay in the project
  (owner ruling 2026-11-05); **model weights + HF cache** on the offload disk
  (`/run/media/<user>/offload/voicectl/`); no system installs, Strata/GPU untouched.
- Corpus audio + transcripts live in `bench/corpus/` (gitignored); audio is owner's, private.

## Corpus (owner records, ~20 utterances + 1 session)

- 10 daily dictation sentences (chat/notes prose)
- 10 term-heavy utterances containing the owner glossary (CLI terms, project names,
  "Redis and Postgres" class)
- 1 continuous ~60 s dictation (tests VAD-segmented stitching)
- Command phrases for the grammar lane (the v1 verb list spoken naturally, ~10 reps each)

## Matrix

| Lane | Candidates | Metrics |
|---|---|---|
| Prose dictation | Parakeet TDT v3 int8 (sherpa-onnx, onnx-asr), Moonshine v2 s/m, whisper.cpp turbo-q5_0 | WER on corpus, RTF med/P95, RAM, cold+warm load |
| Term-rich | whisper.cpp turbo-q5_0 + glossary prompt vs unprompted; Parakeet (expect degradation) | term hit-rate, WER |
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
