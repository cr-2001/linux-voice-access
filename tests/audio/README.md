# tests/audio — the audio universe of voicectl's test system

Every audio asset any test or bench reads lives here. This folder is a
closed world: no test or bench code may read `debug-captures/` (owner ruling
2026-12-14). Audio from an organic capture enters only through
`make_fixtures.py` (or a predecessor's committed output), as a tracked clip
with its expectations beside it.

## Tracking rule

| kind | in git? | examples |
|---|---|---|
| Authored/extraction clips with expectations | **tracked** | `corpus/`, `pagedown*/`, `short-words/`, `recordings/baseline-*/` |
| **Processed/cleaned audio** | **NEVER** | cleanup (denoise + level) is part of what tests measure - always derived at test time from the raw clip, never stored |
| Organic sessions | **never** | `debug-captures/` (privacy: everything heard, not just commands; plus GB scale) |
| New recording takes (VS-95) | outside git for size; checksummed in paired files | `recordings/wavs/` |
| Derived artifacts (manifests, expected.json, scoreboards) | tracked | anywhere under `tests/` |

## Layout

```
corpus/                     B1 utterance corpus + page-down extraction sets
                            (pdi_* carry onset/offset ground truth)
pagedown/ pagedown-noisy-raw/ pagedown-noisy-dspfloor/
                            vosk command-gate fixtures (expected.json per set)
short-words/                rescue-lane recovery clips + silence control
recordings/                 VS-95 material
  sheets/                   generated printable recording scripts
  wavs/                     owner takes - NOT tracked
  manifest.jsonl            the one corpus index: every clip, legacy included,
                            mode/expected/condition/ground_truth per row
  texts/  main_commands.txt generator inputs
make_fixtures.py            capture -> committed clip (the only bridge;
                            capture path is a runtime argument)
```

## Generating the corpus index

    <venv>/bin/python tests/bench/make_scripts.py

Rewrites `recordings/sheets/` and `recordings/manifest.draft.jsonl`
deterministically (grammar bytes seed it). Legacy clips are re-indexed from
the directories above with sha256 on every wav found. `manifest.jsonl`
(records only, never regenerate) is the live index the runner consumes:
copy the draft, fill `ground_truth` via align.py as recordings complete.

## Row schema

`wav` is repo-relative (legacy sets live outside `recordings/wavs/`).
`ground_truth.onset_s/.offset_s` are phoneme times; rows without them are
scored for count/route only, never for timing. See `recordings/README.md`
for the per-mode `expected` shapes.
