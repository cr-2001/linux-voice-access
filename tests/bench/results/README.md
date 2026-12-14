# B1 results

Drop artifacts here (they get committed — they're the evidence):

- `hostfacts.md`      ← paste of scripts/b0_hostfacts.sh output
- `asr.md` / `asr.json` ← bench_asr.py (engine ranking on owner voice)
- `grammar-ab.md`     ← bench_grammar_ab.py (Vosk vs sherpa KWS)
- `easyspeak-x11.md`  ← smoke_easyspeak.sh observations matrix
- `atspi.md`          ← probe_atspi.py matrix + findings (runbook: ../ATSPI-PROBE.md)
- `DECISION.md`       ← the chosen stack + routing thresholds (written last)

Corpus audio + raw transcripts stay OUT of git (gitignored: `corpus/`).
