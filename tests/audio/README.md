# tests/audio — the audio universe of linux-voice-access's test system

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
| Derived artifacts (paired `.toml` files, expected.json answer keys, scoreboards) | tracked | anywhere under `tests/` |

## Layout

```
corpus/                     B1 utterance corpus + page-down extraction sets
                            (pdi_* carry onset/offset ground truth)
pagedown/ pagedown-noisy-raw/
                            vosk command-gate fixtures (expected.json answer
                            keys for the unit tests; raw clips only)
short-words/                rescue-lane recovery clips + silence control
recordings/                 VS-95 material (see recordings/README.md)
  sheets/                   generated printable recording scripts
  wavs/                     owner takes - NOT tracked
  expected/                 paired .toml files for the owner's takes
  texts/  main_commands.txt generator inputs
make_fixtures.py            capture -> committed clip (the only bridge;
                            capture path is a runtime argument)
```

## Generating the paired files

    <venv>/bin/python tests/bench/make_scripts.py

Rewrites `recordings/sheets/` and `recordings/expected/*.toml`
deterministically (grammar bytes seed it) and regenerates the
`<name>.expected.toml` paired files beside every tracked legacy clip.
Timing fields (`start_s`/`end_s`, `sha256`) are filled by
`tests/bench/align.py` once a recording exists; rows without times are
scored for count/route only, never for timing.
