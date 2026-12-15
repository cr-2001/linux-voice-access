# WRITING.md — the documentation and code-comment standard

Every document, commit message, board summary, code comment and name in this
repo follows the rules below. Each rule is decidable: a reviewer marks a
passage PASS or FAIL without judgment calls. VS-92 audits the existing tree
against this list; new text must comply at authoring time.

Sources for the technical rules: docs/research/vs89-python-comment-naming-standards-2026-12-15.md
(PEP 8, PEP 257, Google Python Style Guide, CPython devguide, unittest/pytest
docs, Django style). The naming rules go beyond those sources by owner ruling
2026-12-15: names favor full words over brevity.

## 1. Voice and tone

- W1. Write like an engineer telling a colleague what is true. No marketing,
  no audience address ("Whether you're a power user..."), no hype.
- W2. Active voice. Name the actor: "the daemon rejects the row", not
  "the row is rejected". FAIL on a passive sentence whose actor is hidden.
- W3. One thought per sentence. No sentence over 35 words.
- W4. Paragraphs are at most 5 lines of prose and make one point.
- W5. Plain literal terms. FAIL on consulting and tech-blog jargon and on
  metaphors used as openings or pivots ("delve into", "leverage", "seamless").
- W6. No rhetorical padding: no rule-of-three lists, no aphoristic one-line
  closers, no antithesis turns ("not X, but Y") that add no information,
  no em-dash pivots in consecutive sentences.
- W7. State facts without hedging ("simply", "obviously", "it seems",
  "arguably"). Uncertainty is stated as uncertainty and named: "[INFERENCE]".
- W8. No "we" in docs or comments. Write "Loop over the rows", not
  "We loop over the rows".

## 2. Banned words

FAIL on any of these in docs, comments, commit messages or board summaries,
except inside a literal identifier or a quote: seamless, leverage, empower,
delve, game-changer, robust, cutting-edge, intuitive, journey, ecosystem,
streamline, unlock, harness (as a verb), facilitate, utilize, "paradigm",
"best practice", "world-class", "state of the art".

## 3. Concrete over abstract

- C1. Every factual claim names its evidence: a file path, a command, a
  number, a date, or a decision/VS id. FAIL on a claim that names none.
- C2. Version, hardware and measurement claims must match what is in the
  tree. No claimed feature that has no code, no benchmark number without
  its artifact path.
- C3. Dates are absolute (2026-12-15), never "recently" or "this quarter".

## 4. Hard content rules (verbatim from docs/DESIGN.md §Safety invariants)

- H1. "Transcripts: non-persistent, non-logged, non-networked. Mic muted
  outside sessions." Docs describing capture must state this and may not
  soften it.
- H2. "No LLM in execution" (DESIGN.md §70): the voice path is voice, then
  the deterministic router over grammar/commands.toml, then the executor.
  An LLM may help author the map offline. Any doc that blurs this FAILS.
- H3. No invented features, no invented hardware, no version claims absent
  from the tree.

## 5. Terminology (fixed; do not invent synonyms)

- daemon — the single `voicectl.daemon` process. Not "server", not "service".
- command map — `grammar/commands.toml`. A map row — one phrase/action entry.
- voice detection — the only trigger model: one press arms, VAD segments,
  second press disarms (`[ptt].mode = "toggle"`). Push-to-talk (`hold`) is
  retired (decision-7); mention it only as retired.
- segment — one VAD-delimited utterance fed to the engine.
- utterance vs command — speech at least `long_after_s` is transcription
  class; see the `[ptt].long_after_s` row in DESIGN.md's knob inventory.
- rescue lane — the energy-based re-decode of quiet tails (`rescue.py`).
- preroll — raw audio kept before a segment onset (`preroll_s`).
- tray state — what the tray shows about capture: idle, armed, live, degraded.
- stack — `kwin_wayland` (primary) or `kwin_x11` (regression); a stack gate
  is the code branch choosing per-stack implementations.
- knob — one TOML key from DESIGN.md's runtime knob inventory.
- card — a Backlog.md task; write its id as VS-NN.

## 6. Code comments

- K1. Comments exist on the public API: modules, classes, functions and
  methods that other modules import. A private helper needs no docstring;
  when it is unclear, name it well instead.
- K2. A comment inside the body is allowed only when it is needed to
  understand the code: it carries a reason, an outside-world constraint, or
  a hazard the code cannot show. FAIL on any comment that can be deleted
  without losing information. (Owner ruling 2026-12-15.)
- K3. No comment restates or narrates the code. `# increment the counter`
  above `n += 1` FAILS.
- K4. A comment that contradicts its code is a defect, not a style error.
  When code changes, fixing its comments is part of the same diff.
- K5. No comments about removed code, old revisions, task cards or edit
  history. No "(VS-103)" breadcrumbs. Historical rationale belongs in
  DESIGN.md's changelog, linked by decision number.
- K6. Format: complete sentences, first word capitalized (identifiers keep
  their case), sentence ends with a period. Block comments sit at code
  indent, lines start `# ` (hash plus one space), paragraphs split by a
  lone `#` line. Inline comments start two spaces after the code.
- K7. TODOs use one shape: `# TODO(VS-NN): text`. No person names, no prose
  essays.
- K8. Comment and docstring text wraps at 72 columns.
- K9. Docstring first line says what the object does in one sentence.
  Mood ("Returns" vs "Return") does not matter and must not be churned
  (owner ruling 2026-12-15).
- K10. Script modules (`python -m voicectl.ptt`, tests, tooling) document
  usage: what it does, how to run it, what it needs.

## 7. Naming

- N1. Names are full words that describe what the thing is or does.
  Multi-word names are expected: `raw_window`, `speech_probability`.
  Brevity is never a justification for a vague or clipped name.
  (Owner ruling 2026-12-15; this code is written and read by machines,
  character count costs nothing, clarity is everything.)
- N2. One- and two-character names FAIL. Exceptions: standard mathematical
  symbols inside a pure formula, and loop indices in a loop body under 5
  lines. Anything carrying state across more than one statement gets a word.
- N3. No type-tag suffixes (`id_to_name_dict` → `id_to_name`). No
  abbreviations unless the abbreviation is the domain word (`vad`, `wav`,
  `xid`).
- N4. Shape follows PEP 8: modules `lower_with_under`, functions/variables
  `lower_with_under`, classes `CapWords` (errors end in `Error`), module
  constants `UPPER_CASE`, internals one leading underscore.
- N5. Tests: files `tests/test_*.py`; every test function starts with
  `test_` and names behavior plus condition: `test_gate_rejects_while_live`.
  Helper modules stay invisible to the `test_*.py` glob (`_support.py`).
- N6. Renaming is a code change: run the affected suite and
  `scripts/run_tests.sh`; it never rides in a wording-only pass.

## 8. Templates

Feature section (README/DESIGN): what it does (1 sentence, user-visible) —
how to run it (exact command) — what it needs (package, setting, hotkey) —
what breaks it (failure modes with log line text).

How-to: title states the task ("Arm the mic from the keyboard"). Numbered
steps, each one command or one click, absolute paths, shown output for the
verification step.

Error/troubleshooting entry: symptom (exact log line or tray state) — cause
(one sentence) — fix (command). No "something may have gone wrong".

## 9. Worked examples (existing passages, wrong vs right)

Commit/board summary, WRONG (VS-106 final summary, first sentences as filed):

> Batch mode retired; one release path remains. daemon.py net -101 lines:
> --no-live flag, every args.live conditional, the press-handler batch
> branch (Recorder/session rec/on_cap), the whole batch release() body
> (wav tee -> vad.trim -> transcribe -> deliver), the session dict and
> startup/cleanup branches, and CAP_S deleted; ...

Violates W6 (aphoristic opener "one release path remains"), C3/W3 style in a
fragment chain. RIGHT:

> VS-106 removed the batch capture path from daemon.py (101 fewer lines).
> The daemon now has one release path: press arms the mic, VAD segments,
> each segment is transcribed and pasted. Removed: the --no-live flag, the
> args.live branches, the batch release() body, and CAP_S. `[ptt].live =
> false` raises ValueError at startup, like the retired `hold` mode
> (decision-7).

DESIGN changelog entry, WRONG (2026-12-15 VS-103 entry, abridged):

> VS-103 config single source — src/voicectl/config.py now owns the profile
> search order ... the five reader copies and the daemon's 0.25 fallback
> literals are gone (the drift class: ptt shipped 0.10 ...). Tests pin it:
> tests/test_config_single_source.py.

Violates W6 (em-dash pivot, slogan "config single source", "drift class"
private coinage) and reads as narration. RIGHT:

> 2026-12-15: src/voicectl/config.py holds the config file search order,
> the TOML table reader, and the shipped [ptt] defaults. Before this, five
> modules had their own copy of the search and the daemon's fallback for
> min_speech_duration was 0.25 while ptt.py shipped 0.10; config-less
> callers segmented on a different floor than the daemon.
> tests/test_config_single_source.py pins the values.

## 10. Applying the guide

Judge one passage against one rule at a time; cite the rule id (W5, K2, N2).
A rewrite changes wording and names only where the rule demands it; facts,
numbers, paths and dates must survive (VS-92 AC3). Renames follow N6.
