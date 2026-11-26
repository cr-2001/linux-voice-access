---
id: decision-5
title: Whisper glossary (initial_prompt) lane retired
date: '2026-11-26T17:26:00Z'
status: accepted
---
## Context

The B1 engine set (2026-11-23) kept faster-whisper large-v3-turbo int8 with a glossary
`initial_prompt` as the term-rich fallback lane: the only steerable ASR family, meant to
rescue rare proper nouns ("Redis and Postgres" class) as a second pass (B4 glossary routing).
The owner-corpus numbers showed no corpus-level win: whisper+glossary WER mean 0.087 vs
parakeet 0.086, at 32x the compute; the glossary wins were a tail of term-heavy takes
(`bench/results/DECISION.md`: "glossary wins are real but belong in a fallback, not the core").

The prompt mechanism itself is the hazard. `initial_prompt` is fed to the decoder in the slot
meant for previously transcribed text (openai/whisper `transcribe.py`; Whisper paper §2.3), so
generation continues from it and the model sometimes keeps writing the prompt instead of the
audio. Measured on this host 2026-11-23: the tail of `bench/glossary.txt` (`GGUF`, `GGML`,
`CUDA`, `VRAM`, `OOMKilled`) came back as transcript (`bench/results/page-down-tuning-2026-11-23.md`).
Same failure reported upstream: openai/whisper discussion #1150 (prompt replaces the whole
clip's text), collabora/WhisperLive issue #278 (prompt re-emitted every window in streaming).
In a dictation daemon that text would be pasted into the focused app — VS-10 was filed for it.

## Decision

Owner ruling 2026-11-26: retire the glossary lane. Remove the `[stt].glossary` config key,
the glossary-text plumbing in `src/voicectl/stt/engines.py`, and the `initial_prompt` argument
from the whisper engine call. No echo filter ships: an engine-specific output guard over an
engine-specific prompt hack was judged the wrong shape for a registry whose whole point is
engine interchangeability. The whisper engine stays registered as a swap/A-B option with no
prompt. VS-10 is obsoleted by this ruling — with no prompt there is no prompt to echo.

## Consequences

- Field mis-heard proper nouns would now have no rescue mechanism. If that pain is ever
  observed, re-bench steering: the candidate family is hotword-capable transducers (the
  2026-11-02 research notes hotwords are transducer-only), not the echo-prone whisper prompt.
- B4 ("streaming partials + glossary routing") reduces to streaming partials; the routing
  idea dies with the lane.
- Stale configs that still carry `glossary = ...` have the key silently ignored (it was a
  whisper-only consumer); nothing fail-closes on it.
- `bench/glossary.txt` and the B1 artifacts stay untouched as bench history.
- The upstream echo behavior stays unfixed upstream; it is irrelevant while no prompt is ever
  passed, and relevant again the moment any engine receives prompt text.

