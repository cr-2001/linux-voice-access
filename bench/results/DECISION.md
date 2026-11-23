# B1 decision — STT engine stack (2026-11-23)

**Chosen dictation engine: `parakeet-unified-en-0.6b` int8** (sherpa-onnx
`OfflineRecognizer`, `model_type="nemo_transducer"`, CPU, 4 threads).

WER med **0.00** / mean **0.086**, RTF med **0.021** (≈48× realtime), cold load 1.05 s,
on the owner's 18-take voice corpus (`bench/corpus/`, table in `asr.md`).

## Why not the others

| candidate | WER mean | RTF med | rejected because |
|---|---|---|---|
| whisper-large-v3-turbo int8 | 0.087 | 0.677 | equal accuracy, 32× slower; cold 1.1 s; glossary wins are real but belong in a fallback, not the core |
| parakeet-ctc-1.1b-int8 (bigger sibling) | 0.214 | 0.069 | **worse, slower, 4.4 s cold** — the 1.1B is the older 55k-hour CTC model; the 0.6B unified-en is newer and far better trained. Bigger ≠ better here |
| parakeet-tdt-0.6b-v3 (multilingual) | 0.152 | 0.020 | same cost as unified-en, clearly worse English — use the English export, not the European one |
| moonshine streaming small/medium | 0.19–0.21 | 0.066–0.088 | accuracy gap and 25–47 s first cold loads in this environment |
| vosk-small | 0.362 | 0.096 | prose WER unacceptable for dictation; kept only as a lightweight command-grammar option |

## Routing

- **Default lane:** parakeet-unified-en-0.6b, everything on CPU. At RTF 0.021 the engine
  idles ≥97% of the time — a whisper-glossary second pass (only when a term-match or
  low-confidence heuristic fires) stays affordable later; B2 does not need it on day one.
- **Command lane:** sherpa-onnx KWS (KeywordSpotter, gigaspeech 3.3M). Chosen on runtime
  evidence — hit path proven 1/1 on spoken keyword, miss path proven, documented
  `[unk]`-free keyword design — **not** on the planned A/B voice bench: the owner ruled
  (2026-11-23) no further recordings, so the Vosk-grammar arm was never measured.
  Risk accepted: KWS trigger tuning on the real mic happens inside B2 acceptance.

## Method + honest caveats

- 18 takes from one voice; medians of 18 numbers, not confidence intervals.
- Transcripts corrected post-hoc where 6/6 engines agreed against them (u10, u12, u13,
  u16) — recorded in `asr.md` footnote; scores computed from stored transcripts
  (`asr.json`), no audio re-decoded.
- No `long.wav`: VAD-segmented stitching of continuous speech is **untested**.
- Command reps never recorded: command-accuracy/false-trigger numbers **do not exist**.
- `parakeet-ctc-1.1b-int8` measured in a separate process (its RSS 1.8 GB is clean;
  the other rows share one cumulative RSS column).
- Whisper row used `vad_filter=True`; other engines decode full audio.

## Consequences for B2

Daemon can assume: single CPU engine, ~1 s cold load (warm it at start), RTF budget is
effectively free, text-out pipeline (PTT + injection) is where the remaining engineering
risk lives — not recognition.
