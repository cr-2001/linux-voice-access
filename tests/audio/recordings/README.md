# tests/audio/recordings — VS-95 recordings and expectations

One rule: a recording is an audio file plus a paired `.json` that states
what the pipeline must produce from it. The runner (`run.py`, next to be
built) replays every audio file through the real daemon and compares the
pipeline's actual output against the paired file. Words, whether each
utterance fires a command or stays text, counts, and start/stop times are
checked on every single recording - silence, dictation, commands and traps
differ only in what their file says, not in how they are tested.

## Paired-file format

```
{
  "audio": "page-down-x5-take1.wav",     # the recording beside/below this file
  "tags": ["quiet", ...],                 # free labels, only used to group results
  "script_ref": "main-page_down",         # which printed sheet produced it
  "sha256": "...",                        # filled once the wav exists
  "expected": [                           # what must come out, in order
    {"text": "page down", "result": "command page down", "start_s": null, "end_s": null},
    ...
  ]
}
```

- `result` is `command <phrase>`, or `text` (must not fire). An empty
  `expected` list means the recording must produce nothing at all (silence,
  room noise).
- Counting is implicit: N entries must produce N segments. Wrong count is a
  miss (fewer) or a false activation (more); a merged pair shows up here too.
- `start_s`/`end_s` are filled in once by `align.py` after recording (you
  know the words while recording; the exact seconds come from the aligner).
  Until they exist, words and routing are still checked - only the timing
  comparison waits.
- Timing tolerance is set once in the runner, not per file.
- Pacing is never graded: stated gaps on sheets are rough guides, the real
  timings are measured from the take afterwards, and a merged or split
  utterance is recorded as system behavior, not as a pacing failure.

## Where files live

```
recordings/
  sheets/          printable scripts (generated - do not edit)
  wavs/            your takes; NOT in git (size), guarded by .gitignore
  expected/        the paired files for takes (generated stubs; align.py fills times)
  texts/  main_commands.txt   inputs to the generator
```

Recorded clips that are tracked in git (`corpus/`, `pagedown*/`,
`short-words/`) carry their paired file next to them as
`<name>.expected.json`. The legacy `expected.json` files stay for the two
unit tests that read them directly.

## Workflow

1. `<venv>/bin/python tests/bench/make_scripts.py` regenerates sheets and
   paired-file stubs deterministically.
2. Record from a sheet: `tests/bench/record.sh <sheet-name>` - one
   continuous wav per sheet into `wavs/`, 16 kHz mono.
3. `align.py` fills `start_s`/`end_s` in the paired file.
4. `run.py` plays every recording through the guest daemon and compares;
   `run.py compare a.json b.json` says whether a change beat the baseline.
