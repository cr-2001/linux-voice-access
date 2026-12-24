# tests/audio/recordings — VS-95 recordings and expectations

One rule: a recording is an audio file plus a paired `.toml` that states
what the pipeline must produce from it. The runner (`run.py`, next to be
built) replays every audio file through the real daemon and compares the
pipeline's actual output against the paired file. Words, whether each
utterance fires a command or stays text, counts, and start/stop times are
checked on every single recording - silence, dictation, commands and traps
differ only in what their file says, not in how they are tested.

Read-through takes (`read-all-*`: the whole map once) grade exactly like
every other take, with two documented line forms. Matching is positional
and name-exact: the recording's phrase N must fire the command named on
line N of the paired file — a mishearing that fires a neighboring
command fails the take. Two exceptions live in the paired file, never in
the runner: a line with `arg = "<words>"` (an argument verb such as
`open <app>`) must route that spoken argument with the verb, and a line
`result = "paste <phrase>"` (a retired command) must arrive as dictation
instead of firing, with the take's one trailing dictation-mode paste
counted separately. When the map changes, update the affected lines of
the paired file; the recordings are never re-recorded.

## Paired-file format (TOML)

Names describe their content (`say-down-eight-times`, `read-all-85-commands-once`,
`record-180s-tv-or-fan-noise`). Every paired file is self-contained: it
carries its own one-line `description` and the printed `script` it was
recorded from, so no other file is needed to understand it.

```toml
audio = "say-page-down-eight-times.wav"   # the recording beside/below this file
description = "Say 'page down' 8 times: 5 at normal volume, 2 at half volume, 1 an arm's length from the mic."
tags = ["command", "main"]                # free labels, only used to group results
script_ref = "say-page-down-eight-times"  # which printed sheet produced it
sha256 = "..."                            # filled once the wav exists
script = '''                              # the printed prompt, verbatim
RECORD ONE CONTINUOUS WAV (say-page-down-eight-times.wav), working
through the blocks in order.
 1. Repeat 5 times, ~1.5-2 s between (rough guide)
'''

[[expected]]                              # what must come out, in order
text = "page down"
result = "command page down"
how = "normal volume"                     # optional: what the sheet asked for
start_s = 3.54                            # absent until align.py measured it
end_s = 3.96
```

- `result` is `command <phrase>`, or `text` (must not fire). An empty
  `expected` list means the recording must produce nothing at all (silence,
  room noise). `how` (where present) records what the sheet asked for on
  that utterance - delivery level, gap size - as context.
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
`<name>.expected.toml`. The legacy `expected.json` answer keys stay for
the two unit tests that read them directly.

## Workflow

1. `<venv>/bin/python tests/bench/make_scripts.py` regenerates sheets and
   paired-file stubs deterministically.
2. Record from a sheet: `tests/bench/record.sh <sheet-name>` - one
   continuous wav per sheet into `wavs/`, 16 kHz mono.
3. `align.py` fills `start_s`/`end_s` in the paired file.
4. `run.py` plays every recording through the guest daemon and compares;
   `run.py compare a.toml b.toml` says whether a change beat the baseline.
