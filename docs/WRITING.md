# WRITING.md — the documentation and code-comment standard

The technical rules come from Python's standard style sources (PEP 8, PEP
257, the Google Python Style Guide, the CPython devguide, the unittest and
pytest docs, Django's style); the research notes with URLs are in
docs/research/. Naming rules are stricter than the sources: names favor full
words over brevity. Edit history belongs in git and in backlog decision
records, never in the text these rules govern.

## Voice and tone

- W1. Active voice. Name the actor: "the daemon rejects the row", not
  "the row is rejected". FAIL on a passive sentence whose actor is hidden.
- W2. One thought per sentence. No sentence over 35 words.
- W3. Paragraphs are at most 5 lines of prose and make one point.
- W4. Plain literal terms. FAIL on consulting and tech-blog jargon and on
  metaphors used as openings or pivots ("delve into", "leverage", "seamless").
- W5. No rhetorical padding: no rule-of-three lists, no aphoristic one-line
  closers, no antithesis turns ("not X, but Y") that add no information,
  no em-dash pivots in consecutive sentences.
- W6. State facts without hedging ("simply", "obviously", "it seems",
  "arguably"). Uncertainty is stated as uncertainty and named: "[INFERENCE]".
- W7. No "we" in docs or comments. Write "Loop over the rows", not
  "We loop over the rows".

## Terminology (fixed; do not invent synonyms)

- daemon — the single `linux_voice_access.daemon` process. Not "server", not "service".
- command map — `grammar/commands.toml`. A map row — one phrase/action entry.
- voice detection — the only trigger model: one press arms, VAD segments,
  second press disarms (`[ptt].mode = "toggle"`). Push-to-talk (`hold`) is
  retired; mention it only as retired.
- segment — one VAD-delimited utterance fed to the engine.
- utterance vs command — speech at least `long_after_s` is transcription
  class; current values live in the `[ptt]` table of `linux-voice-access.toml` and
  its readers in `src/linux_voice_access/ptt.py`.
- rescue lane — the energy-based re-decode of quiet tails (`rescue.py`).
- preroll — raw audio kept before a segment onset (`preroll_s`).
- tray state — what the tray shows about capture: idle, armed, live, degraded.
- stack — `kwin_wayland` (primary) or `kwin_x11` (regression); a stack gate
  is the code branch choosing per-stack implementations.
- card — a Backlog.md task; write its id as VS-NN.

## Code comments

- K1. Documentation belongs on the boundary, not on internals. Surface =
  what a reader outside Python source must honor: `python -m linux_voice_access.*`
  entry points, TOML knobs and clamps, D-Bus names and event shapes, files
  written to disk, subprocess wire protocols, user-visible strings. These
  keep contract docs (units, bounds, field meanings). Everything inside the
  app is internal: a function or class whose name starts with `_` gets no
  docstring (default; name it well instead), and any internal object whose
  purpose its name already states gets none either. A hazard or protocol
  fact about an internal object survives as a one-line `#` comment, never
  as a docstring block.
- K2. A comment inside the body is allowed only when it is needed to
  understand the code: it carries a reason, an outside-world constraint, or
  a hazard the code cannot show. FAIL on any comment that can be deleted
  without losing information.
- K3. No comment restates or narrates the code. `# increment the counter`
  above `n += 1` FAILS.
- K4. A comment that contradicts its code is a defect, not a style error.
  When code changes, fixing its comments is part of the same diff.
- K5. No comments about removed code, old revisions, task cards or edit
  history. No card-id breadcrumbs in code. Historical rationale belongs in
  git.
- K6. Format: complete sentences, first word capitalized (identifiers keep
  their case), sentence ends with a period. Block comments sit at code
  indent, lines start `# ` (hash plus one space), paragraphs split by a
  lone `#` line. Inline comments start two spaces after the code.
- K7. TODOs use one shape: `# TODO(VS-NN): text`. No person names, no prose
  essays.
- K8. Comment and docstring text wraps at 72 columns.
- K9. Docstring first line says what the object does in one sentence.
  Mood ("Returns" vs "Return") does not matter and must not be churned.
- K10. Script modules (`python -m linux_voice_access.ptt`, tests, tooling) document
  usage: what it does, how to run it, what it needs.

## Naming

- N1. Names are full words that describe what the thing is or does.
  Multi-word names are expected: `raw_window`, `speech_probability`.
  Brevity is never a justification for a vague or clipped name. This code
  is written and read by machines: character count costs nothing, clarity
  is everything.
- N1a. The name answers "what?" without the body: a reader can predict
  the arguments and the outcome from the name alone. Verb-only or
  subject-less names FAIL (`_check`, `_matches`, `_tally_states`,
  `_handle`); the object belongs in the name (`_frame_name_matches_window_title`,
  `_tally_atspi_state_reads`). Renames follow N6.
- N2. One- and two-character names FAIL. Exceptions: standard mathematical
  symbols inside a pure formula, and loop indices in a loop body under 5
  lines. Anything carrying state across more than one statement gets a word.
- N3. No type-tag suffixes (`id_to_name_dict` → `id_to_name`). No
  abbreviations unless the abbreviation is the domain word (`vad`, `wav`,
  `xid`).
- N4. Shape follows PEP 8: modules `lower_with_under`, functions/variables
  `lower_with_under`, classes `CapWords` (errors end in `Error`), module
  constants `UPPER_CASE`, internals one leading underscore.
- N5. A test function name is a true-or-false sentence naming the
  behaviour the run disproves: Action, Condition, Expectation (after
  Arundel, "Test names should be sentences"). `test_` stays as the
  collection prefix; the rest is the sentence in snake_case:
  `test_clicking_no_cancels_the_action`, not `test_box_gate`. Length
  costs nothing. If the honest sentence needs "and" between unrelated
  behaviours, the test is a split candidate - report it, split
  separately. The failing name is the first line of the failure
  message; it must make sense standalone. Files `tests/test_*.py`;
  helper modules stay invisible to the glob (`_support.py`).
- N6. Renaming is a code change: run the affected suite and
  `scripts/run_tests.sh`; it never rides in a wording-only pass.

## Templates

Feature section (README/DESIGN): what it does (1 sentence, user-visible) —
how to run it (exact command) — what it needs (package, setting, hotkey) —
what breaks it (failure modes with log line text).

How-to: title states the task ("Arm the mic from the keyboard"). Numbered
steps, each one command or one click, absolute paths, shown output for the
verification step.

Error/troubleshooting entry: symptom (exact log line or tray state) — cause
(one sentence) — fix (command). No "something may have gone wrong".

## Worked examples (existing passages, wrong vs right)

Commit/board summary, WRONG (as filed):

> Batch mode retired; one release path remains. daemon.py net -101 lines:
> --no-live flag, every args.live conditional, the press-handler batch
> branch (Recorder/session rec/on_cap), the whole batch release() body
> (wav tee -> vad.trim -> transcribe -> deliver), the session dict and
> startup/cleanup branches, and CAP_S deleted; ...

Violates W5 (aphoristic opener "one release path remains") and W2 (fragment
chain, not one thought per sentence). RIGHT:

> Removed the batch capture path from daemon.py (101 fewer lines). The
> daemon now has one release path: press arms the mic, VAD segments, each
> segment is transcribed and pasted. Removed: the --no-live flag, the
> args.live branches, the batch release() body, and CAP_S. `[ptt].live =
> false` raises ValueError at startup, like the retired `hold` mode.

Commit message body for a code change, WRONG (as filed):

> VS-103 config single source — src/linux_voice_access/config.py now owns the profile
> search order ... the five reader copies and the daemon's 0.25 fallback
> literals are gone (the drift class: ptt shipped 0.10 ...). Tests pin it:
> tests/test_config_single_source.py.

Violates W5 (em-dash pivot, slogan "config single source", "drift class"
private coinage) and reads as narration. RIGHT:

> 2026-12-15: src/linux_voice_access/config.py holds the config file search order,
> the TOML table reader, and the shipped [ptt] defaults. Before this, five
> modules had their own copy of the search and the daemon's fallback for
> min_speech_duration was 0.25 while ptt.py shipped 0.10; config-less
> callers segmented on a different floor than the daemon.
> tests/test_config_single_source.py pins the values.

## Applying the guide

Judge one passage against one rule at a time; cite the rule id (W5, K2, N2).
A rewrite changes wording and names only where the rule demands it; facts,
numbers, paths and dates must survive. Renames follow N6.
