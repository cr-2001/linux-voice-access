# B1 ASR results

| engine | cold s | RTF med | RTF p95 | WER med | WER mean | RSS MB* |
|---|---|---|---|---|---|---|
| parakeet-ctc-1.1b-int8 | 4.36 | 0.0686 | 0.0747 | 0.1667 | 0.2137 | 1775.5 |
| vosk-small | 0.34 | 0.0957 | 0.1661 | 0.3846 | 0.3619 | 207.5 |
| whisper-turbo-int8 | 1.07 | 0.6773 | 1.055 | 0.0714 | 0.0872 | 2024.7 |
| parakeet-tdt-v3-int8 | 1.05 | 0.0203 | 0.0218 | 0.0833 | 0.1515 | 2024.7 |
| parakeet-unified-en-0.6b | 1.05 | 0.0214 | 0.0228 | 0.0 | 0.0865 | 2024.7 |
| moonshine-streaming-small | 25.2 | 0.066 | 0.0725 | 0.1538 | 0.2087 | 2024.7 |
| moonshine-streaming-medium | 46.8 | 0.0877 | 0.1074 | 0.1538 | 0.19 | 2035.1 |

- parakeet-ctc-1.1b-int8 ran as a separate process 2026-11-23 (row inserted in
  place); its RSS is that isolated run. Export: RunAnywhere HF (CC-BY-4.0).

* RSS = whole-process peak (ru_maxrss), cumulative across engines — only
  the first row is a clean per-engine value. Per-utterance rows in asr.json.
  RTF med/p95 = percentiles of true per-file RTF.
- Whisper lane ran vad_filter=True (silence trimmed before decode); all other
  engines decode full audio — divide accordingly when comparing.
- Moonshine RTF is its one-shot convenience path; the library self-documents
  as not bulk-optimized (streaming is its tuned mode).
- WER recomputed 2026-11-23 from stored transcripts after 4 transcript fix-ups
  (u10 tweet, u12 gfx eleven hundred, u13 seeps, u16 sherpa onyx — 6-engine
  consensus of what was actually spoken; no audio re-decoded).

- **whisper-turbo-int8**: glossary prompt = 150 BPE tokens
