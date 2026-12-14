# tests/audio/recordings — VS-95 recording material + corpus index

The measurement instrument for the detection-tuning lane. Every tuning
adopt-or-reject ruling (VS-3.17, VS-3.19, VS-3.22, VS-96) is a diff of two
scoreboard JSON files produced here. Tracking rules for the whole audio
world: `tests/audio/README.md`.

## Layout

```
recordings/
  README.md                 this file
  main_commands.txt         commands with deep coverage (owner-curated)
  texts/                    authored prompt text (dictation, traps, sweeps)
  sheets/                   printable recording scripts (generated - do not edit)
  manifest.draft.jsonl      generated rows, awaiting recordings
  manifest.jsonl            live manifest (recorded, checksummed, aligned)
  wavs/                     new audio takes - NOT in git, sha256-indexed
  scoreboard-<name>.json    run results (committed; the baselines)
```

## Workflow

1. `python3 tests/bench/make_scripts.py` regenerates `sheets/` and
   `manifest.draft.jsonl` from `grammar/commands.toml` + `texts/` +
   `main_commands.txt`, and re-indexes the legacy clips already in
   `tests/audio/` (see `register_legacy`). Output is deterministic: same
   inputs, same bytes.
2. The owner records from the printed sheets, one wav per numbered line
   (`wavs/<id>.wav`, 16 kHz mono s16le).
3. `tests/bench/align.py` fills each row's `ground_truth` (phoneme-level
   onset/offset + word times) from the finished wav.
4. `tests/bench/run.py --manifest manifest.jsonl` replays the corpus into
   the guest daemon through the VS-51 shim and writes a scoreboard JSON.
   `run.py compare a.json b.json` applies the metric bounds and exits
   non-zero on any violation.
5. `manifest.jsonl` and scoreboards are committed; new take wavs are not.

## Manifest row schema (one JSON object per line)

| field | meaning |
|---|---|
| `id` | stable row id; for generated rows also the wav filename stem |
| `mode` | one of the eight modes below |
| `wav` | repo-relative path (legacy clips live outside `wavs/`), null until recorded |
| `sha256` | wav checksum, null until recorded |
| `condition` | `{level: conversational\|quiet\|whisper, distance: normal\|off-mic, gain_offset_db: float, noise?, source?}` |
| `script_ref` | generated sheet this row was printed on; `legacy` for pre-existing clips |
| `expected` | mode-specific, see table |
| `ground_truth` | null until aligned, then `{onset_s, offset_s, words?: [{w, start, end}]}` |

### Modes and `expected`

| mode | `expected` | scored as |
|---|---|---|
| `repeat-count` | `{say, count}` | exactly `count` command events for `say`; per-event lead vs `onset_s`; `count` also proves no merges/splits |
| `transcript` | `{text}` | dictation WER; tail vs `offset_s` |
| `must-not-fire` | `{text?, must_not_fire: [say...]}` | zero listed actions; where text is given, it is present in the transcript |
| `segment-split` | `{events: [say...], gap_ms}` | one event per listed command in order, none merged |
| `ambient` | `{duration_s}` | zero actions in the whole segment |
| `attack` | `{say, first_token}` | command fired AND first transcribed token intact |
| `pause-sweep` | `{text, min_pause_ms, cut_expected}` | under-threshold pauses must not cut; `cut_expected` rows must end; tail after final phoneme |
| `rescue-quiet` | `{say, lane: "rescue"}` | fired via rescue lane (`released_by` log), lead measured from whisper onset |

## Ground truth rule

Lead and tail times compare against phoneme truth (`align.py`, or the
extraction manifests for `leg_pdi_*`), never against the system's own
segment windows. A row without `ground_truth` is scored for count/route
only, never for timing.
