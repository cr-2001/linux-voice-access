# B1 ASR results

| engine | cold s | RTF med | RTF p95 | WER med | RSS MB* |
|---|---|---|---|---|---|
| parakeet-ctc-1.1b-int8 | 4.36 | 0.0686 | 0.0747 | 0.1667 | 1775.5 |

* RSS = whole-process peak (ru_maxrss), cumulative across engines — only
  the first row is a clean per-engine value. Per-utterance rows in asr.json.
  RTF med/p95 = percentiles of true per-file RTF.
- Whisper lane ran vad_filter=True (silence trimmed before decode); all other
  engines decode full audio — divide accordingly when comparing.
- Moonshine RTF is its one-shot convenience path; the library self-documents
  as not bulk-optimized (streaming is its tuned mode).
