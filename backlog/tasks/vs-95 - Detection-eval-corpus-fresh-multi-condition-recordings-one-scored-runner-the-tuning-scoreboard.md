---
id: VS-95
title: >-
  Detection eval corpus: fresh multi-condition recordings + one scored runner
  (the tuning scoreboard)
status: In Progress
assignee: []
created_date: '2026-12-14T01:08:00Z'
updated_date: '2026-12-14T06:56:00Z'
labels: []
milestone: m-10
dependencies:
  - VS-61
priority: high
type: feature
ordinal: 318000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a scored voice-detection test corpus recorded fresh on the current build, so tuning cards compete against a scoreboard instead of vibes. Ground truth on the tuning stakes (2026-12-14): the shipped detection stack already works really well in the field - any change that claims to improve it must beat the current build on measurement, which makes the measurement instrument the hard part. What exists today, from a full inventory 2026-12-14: bench/corpus = 18 clean single-condition prose/term utterances used for ASR model comparison only; the audio-replay e2e (scripts/e2e_replay.py + fake_pw_record shim) replays ONE stale 2026-11-25 owner session (~75 deliver events, predates overview-typing/up-down-split/tab commands) and asserts delivery order + only desktop-number and mute/volume probes; the b*/a* e2e scenarios inject exact text post-ASR and prove routing/execution, never detection; unit audio is synthetic state-machine frames plus a handful of owner fragments (tests/fixtures/short-words, pagedown-*); ad-hoc replay/score scripts keep getting written to /tmp (replay_fix.py) and bench/ (find_missed_utterances.py) instead of one committed tool. Net: most of the 85 shipped commands have zero guaranteed audio-level coverage. This card builds the missing instrument: the VS-61 fixture + prompt-sheet machinery extended into a condition matrix - conversational/quiet/whisper levels, normal and off-mic distance, bare short words (absorbing the VS-3.17 fixtures), every command spoken at least once, several takes, plus >=300 s quiet-room and keyboard/typing-noise captures for false-trigger scoring; ONE committed runner scores per condition: command recall %, false activations per hour of quiet, speech_end->deliver latency delta, dictation WER. VS-3.17/3.19/3.22 all measure against this scoreboard; its baselines are the bar any tuning must beat.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 One committed runner (scripts/, replacing the /tmp replay_fix.py pattern) replays any manifest row through the real daemon in the guest via the existing fake_pw_record shim and prints the scoreboard: per-condition recall, false activations, latency delta, dictation WER - a single command reproduces every number in any tuning card
- [ ] #2 A committed baseline scoreboard (bench/results/) recorded on the CURRENT build is the reference all detection tuning compares against; the three tuning cards cite it
- [ ] #3 The runner feeds on VS-61's e2e_fixture.sh canonical desktop state so command effects are assertable, and per-command OS-state probes replace the current desktop-number-only assertion
- [ ] #4 bench/find_missed_utterances.py's floor-relative detector is folded into the runner (owner-mic -30 dBFS floor compatible) instead of staying a one-off
- [ ] #5 Manifest supports all eight modes (repeat-count, transcript, must-not-fire, segment-split, ambient, attack, pause-sweep, rescue-quiet) and the runner prints, from one scoreboard JSON: recall per condition, lead_ms and tail_ms p50/p95, first-token accuracy, segmentation precision (N spoken -> N events), route confusion matrix, false activations/hour, dictation WER
- [ ] #6 Every manifest row carries onset/offset ground truth (forced aligner or recorded sync marker) so trigger-lead and tail times are measured against phoneme truth, never against the system's own output
- [ ] #7 A compare mode scores two configurations against each other and exits non-zero when the candidate regresses any metric beyond its declared bound - the tuning cards' adopt-or-reject rulings run through this gate
- [ ] #8 Corpus under bench/eval/ (wavs outside git, manifest + checksums inside) built from GENERATED PRINTABLE RECORDING SCRIPTS - each script is prompt text, utterance ids, takes-per-line and condition tags, handed to the owner before a recording sitting: one read-through pass covers every grammar/commands.toml command in sequence with detection confirmed per row (owner ruling 2026-12-14: full coverage via the read-through, NOT an exhaustive per-command matrix); a main-command subset gets deep coverage (xN repeats, conversational + quiet, attack variants); >=5 bare short-word utterances (VS-3.17 fixtures migrated in); dictation paragraph scripts; >=300 s quiet-room and typing-noise segments; >=3 takes per covered command so take-to-take disagreement marks flaky segments per the VS-61 rule
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. bench/eval/ layout + manifest.jsonl schema documented in bench/eval/README.md (row: id, mode[8], wav+sha256, condition tags, expected {action route|dictate|count, text}, takes, onset/offset/word-times ground truth, gap_ms for segment-split).
2. scripts/eval/make_scripts.py: generate printable recording scripts from grammar/commands.toml + authored text files - read-through pass (all 85 commands, one sitting, order randomized per take), main-command deep sheets (xN repeat, quiet level, attack variants), dictation paragraphs + pause-sweep marks (200/400/800/1500 ms authored into paragraph delivery notes), segment-split pairs with gap cadence, must-not-fire sentence list (command words in prose + phonetic neighbors), rescue-quiet list with gain-offset note, ambient block instructions; each sheet also emits its manifest rows (wav slots empty).
3. scripts/eval/align.py: per-row onset/offset + word timestamps from recorded wavs using vosk small EN model word timings (already in the gate dependency set - boring local tool, no new deps; fallback sherpa-onnx timestamps) written back into manifest.
4. scripts/eval/run.py: replay manifest rows through the guest daemon on the proven e2e_replay chassis (fake_pw_record shim, real-time chunks, fixture desktop), score all 8 modes, print/emit scoreboard JSON; compare subcommand with per-metric bounds; floor-relative detector folded in from bench/find_missed_utterances.py.
5. Prove runner end-to-end on a synthetic manifest (generated tone/word-shaped PCM with known windows, b11/b12 generate-wav pattern) before any recording exists; unit-test scoring logic standalone.
6. Owner records the generated scripts (his side of the card); fill checksums + alignment; commit baseline scoreboard; migrate tests/fixtures/short-words wavs into bench/eval/ (fixture stays, corpus gains a reference copy); VS-61 dependency lands as scripts/e2e_fixture.sh inside step 4's fixture work.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
TEST TAXONOMY (owner design session 2026-12-14): one manifest format, mode field per row, one runner. Modes: (1) repeat-count - one command word xN with gaps: event count must equal N, per-rep lead_ms, first_token_accuracy [owner archetype]; (2) transcript - dictation paragraphs vs expected text: WER + per-word timestamp alignment [owner archetype]; (3) must-not-fire - command words embedded in sentences, phonetic near-neighbors (dawn/bounce/clown vs down), trailing prose: expect transcript, ZERO actions; (4) segment-split - back-to-back commands at 200/400/800 ms gaps: expect N events not one merged segment (the failure surface of RESCUE_OFFER_DELAY_S and FRAME_S); (5) ambient - typing/TV/fan/cough/quiet-room segments: activations-per-hour, zero expected; (6) attack - soft onsets, word-immediately-after-click, whisper onsets, bare words at low gain: first_token_accuracy per attack class (the VS-3.17 failure mode with a permanent home); (7) pause-sweep - controlled intra-dictation pauses 200/400/800/1500 ms: pauses under threshold must not cut; prints tail_ms vs ground truth (the dynamic_end_silence measurement); (8) rescue-quiet - utterances calibrated below VAD threshold by known gain offset: rescue must recover, held_s histogram feeds VS-3.19. Ground truth: manifest stores per-utterance onset/offset from a forced aligner (or sync beep recorded with the session) - lead_ms/tail_ms are undefined without it. Scoreboard JSON per run: recall per condition, lead_ms/tail_ms p50+p95, first_token_accuracy, segmentation precision, route confusion matrix both directions, false activations/hour, WER. compare subcommand: candidate vs baseline fails if ANY metric regresses beyond its bound - optimization is only acceptable through the gate.

OWNER RULING 2026-12-14 (coverage): exhaustive per-command recording is out - the full 85-command set is confirmed once by a single read-through script (commands spoken back to back, one sitting); only the main commands get the deep multi-condition treatment. All recording work is script-driven: the generator emits the printable prompt sheets ahead of time.

EXISTING AUDIO-TEST INVENTORY (verified 2026-12-14 at card start): audio->action integration = scripts/e2e_replay.py + scripts/e2e/fake_pw_record.py ONLY (real speech via pw-record shim, real-time chunks, guest daemon; asserts deliver sequence + desktop-number + mute/volume probes + screenshot; baseline session-20261125T043737 stale). Shim runs under b11/b20/b21 scenarios with SILENCE wavs (mic plumbing only, no speech). Committed real-speech fixtures = 45 clips all in two word families: tests/fixtures/pagedown/gate_g*.wav x12 + pagedown-noisy-{raw,dspfloor} x28 (test_gate vosk-gate 10/10 check), tests/fixtures/short-words x5 (test_rescue). bench/corpus 18 utterances single-condition, untracked. debug-captures/: 70 organic sessions, untracked, NO per-utterance text (deliver events carry no transcripts - privacy invariant) so word-level scoring is only possible on AUTHORED recordings with manifests - the design consequence that makes the script-driven corpus mandatory. Synthetic-PCM logic tests (test_live/denoise/preroll/dynamic_end_silence + synthetic halves of gate/rescue) stay as-is: logic proof, not detection proof.

STEP 1-2 DONE (2026-12-14): bench/eval/ layout + schema (README.md); scripts/eval/make_scripts.py deterministic generator (grammar bytes as seed) -> 30 printable sheets + manifest.draft.jsonl, 596 rows across all 8 modes (read-through 85 cmds x3 takes shuffled, deep sheets for 22 main commands = rep/quiet/whisper/attack/offmic, dictation x2, must-not-fire 29 sentences x2 with embedded-command extraction verified, pause-sweep 200/400/800/1500 with cut_expected flag >=1500, segment-split 4 pairs x 3 gaps x2, ambient quiet/typing/tv). Authored texts/ + owner-curated main_commands.txt (22 seeded). Double-run byte-identical; rows parse as JSON; .gitignore += bench/eval/wavs/. NEXT: align.py (vosk word timestamps), run.py + compare on e2e_replay chassis, synthetic-manifest proof before any recording.

BENCH LAYER INVENTORY (completion of audio inventory 2026-12-14): committed-fixture consumers - test_gate (pagedown 12+28), test_rescue (short-words 5), rescue_guard_matrix, tune_page_down, vad_preroll_measure, probe_gate.py. debug-captures one-off scorers - find_missed_utterances, full_transcribe_page_down, analyze_page_down_run, denoise_page_down, measure_denoise, latency_breakdown, chunk_equivalence, gate_tune, simulate_pipeline. bench/corpus - bench_asr (WER/RTF/RAM engine compare). Synthetic generators - bench_number_words, bench_grammar_ab, verify_capture, b11/b12/b14/b20/b21. Verdict: ~12 hand-wired historical scorers, none scores detection windows, none reproducible on fresh build; VS-95 runner absorbs floor-relative detection, per-utterance reconciliation vs events, WER scoring onto a committed manifest.

DESIGN SIMPLIFIED (owner ruling 2026-12-14): the 8-mode taxonomy is dropped. One format for every recording: audio + paired .json listing the expected utterances IN ORDER (words; result = 'command <phrase>' or 'text'; start_s/end_s filled later by align.py). Counting, merges, false activations, routing, WER and timing are all the same comparison of pipeline output against that list on EVERY clip. Silence clips = empty list. Tolerance set once in runner. No central manifest: sidecar next to tracked clips (<name>.expected.json), recordings/expected/<id>.json for new takes; runner globs both. Generator rewritten (tests/bench/make_scripts.py): 596 take stubs + 81 legacy sidecars from existing expectations, deterministic; manifest.draft.jsonl deleted.

OWNER CAPS 2026-12-14: one sheet = one recording (30 recordings total: readthrough once in grammar order - shuffle dropped, no repeats needed; per-command file max 10 utterances = loud x5 quiet x2 whisper x1 after-keypress x1 off-mic x1; traps 5 sentences active, spare pool commented; back-to-back single file pairs x1 per gap; 3 room clips). 342 expected entries total; worst command across corpus 14 (10 main + 1 readthrough + 3 pairs), never >10 in one file. Deterministic; gate+rescue unit tests green.

RAW-ONLY RULE: runner replays raw wavs through the full daemon pipeline (capture->cleanup->VAD->ASR->gate); paired files judge end-to-end output. No processed intermediates anywhere.

PACING RULE (owner 2026-12-14): sheet gap guidance is a rough guide only; nothing in grading may depend on the spoken pacing matching it. pause-marks expected splits marked provisional-timing - align.py re-derives them from MEASURED gaps before grading. merge/split outcomes record as system behavior (end-of-silence physics, 1.5s), never pacing failure. Sheets reworded (rough guide / approximate / predicted).

END-SILENCE FACT (verified 2026-12-14): owner config has dynamic_end_silence=true (voicectl.toml:73). Speech <2.0s closes 0.5s after end-of-speech (command fast path, merge floor ~0.5s); >=2.0s held to 1.5s window with hold-and-merge. pause-marks provisional splits must be re-derived by align.py from measured gaps against this live short/long rule (NOT the static 1500ms).

FAST-COMMANDS sheet (owner 2026-12-14): one recording, mains[:8] spoken as fast as natural, zero spacing guidance. 8 entries, every command must fire; merges expected RED at first - this is the latency/segmentation baseline feeding VS-96 (action latency vs end-of-speech measured from aligned times later). 31 recordings total now.

FIRST TAKE IN (main-down): align.py built (vosk word timestamps -> start_s/end_s + sha256 into paired file; greedy sequence match; unmatched entries + extra words reported). 8/8 words heard, all timed, zero extras. Gate check (live 85-phrase grammar, restricted decode, raw AND in-test cleaned): 8/8 fire 'down' incl quiet + off-mic. Spacing 0.66-3.0 s, all above the 0.5 s command merge floor.

NAMING + SELF-DESCRIPTION (owner 2026-12-14): all sheet/sidecar/wav names descriptive (say-down-eight-times, read-all-85-commands-once, say-8-commands-as-fast-as-possible, record-180s-tv-or-fan-noise...); paired files embed description + verbatim script lines + per-entry how tag. Owner take migrated to say-down-eight-times.wav, re-aligned 8/8. Unit suite green.

SIDECAR FORMAT = TOML (owner ruling 2026-12-14): paired files are <name>.toml (takes) / <name>.expected.toml (legacy 67), written by shared tests/bench/sidecar.py (fixed field order, multiline literal script block, unset optional keys omitted; read_sidecar for align/run). align round-trip byte-stable; regeneration of all 97 files byte-identical; unit suite green. READMEs updated.

MAIN LIST CUT (owner ruling 2026-12-14): deep sheets only for down, up, page down, page up, next/previous desktop, switch window, show overview, new/close tab, close window, command mode (12). Dropped: left, right, play, mute, volume up/down, maximize, minimize, lock, dictation mode - covered once by read-through only. 21 recordings total now; fast-commands list follows the new head of main_commands.txt (down...show overview).

MAIN LIST v3 (owner 2026-12-14): drop close window; previous desktop -> special sheet say-desktop-one-through-ten (grammar word-numbers 'desktop one'..'desktop ten', one recording, 10 entries). 20 recordings total.

OWNER SPEAK-FORMS (2026-12-14): sheets print owner words via OWNER_SPEAKS - switch window->cycle (alias existed), show overview->overview (added also=['overview'] to commands.toml, SHA256SUMS re-sealed per audit gate); expectation keeps canonical command. fast sheet prints/spoken same forms.

MAIN TAKES IN (all 11): production-path check (energy windows + restricted gate + in-test cleanup) fired 8/8 (10/10 desktop) on EVERY take; aliases cycle/overview fire their commands. align.py gained speech_windows() fallback: open-vocab mishear (tab->ten, mode->man, 'desktop one'->'does to a point') no longer blocks timestamps; aligned_by=words|energy-windows per file; all 11 fully timed.

RULING (owner 2026-12-14, after valid critique): processing/testing of recorded audio DEFAULTS to the production closed-grammar path - no open-vocab-first grading. align.py reworked: speech_windows default locator (aligned_by=windows), word trace demoted to fallback for must-not-fire text audio (dictation/traps); all 11 takes re-timed via windows. Report discipline: gate path is the verdict, dictionary trace is garnish.

NAMING (owner 2026-12-14): sidecar field aligned_by renamed timestamp_determined_by; values voice-detection / voice-detection+dictation-decode (self-describing ruler, no 'windows' shorthand). align.py final shape: energy windows always locate boundaries; production vosk transcribe() (the daemon's own engine API, (rate, pcm) tuple) attributes dictation paragraphs to window spans - open-vocab word trace deleted entirely. Smoke-proved branch on forced-mismatch sidecar (decoded 'down'/'damn' per window, greedy spans timed 6/7 before exit-1).

PRODUCTION-PATH ALIGN (owner 2026-12-14): align.py now drives the daemon's OWN StreamVad over the cleaned file, built through voicectl.ptt config accessors (live vad_threshold 0.3, min_speech 0.10, dynamic end-silence, preroll) - energy-threshold segmentation DELETED. timestamp_determined_by values: production-voice-detection (segments 1:1) / production-voice-detection+dictation-decode (rescue). Gate verdict at live config: 10/11 takes fire 1:1 in order incl desktop 10/10. FINDING RED: say-up opens only 2/8 segments - six utterances gate-decodable from audio but Silero<0.3; genuine detection gap, corpus's first RED line. Runner must flag 2/8; do NOT tune threshold to make the take pass.

RULING (owner 2026-12-14, final): single production path for EVERY file - production-voice-detection segments + production dictation-decode attribution ALWAYS; positional 1:1 shortcut deleted. Mishears surface as NOT ATTRIBUTED/UNTIMED (align exit 1); optimizing the artifact for green is banned - corpus optimizes for correctness. FIRST FULL SINGLE-PATH RESULTS: dictation text quality on quiet speech = 75/84 detected segments attributed; RED: command-mode 6/8 (man/mad, commander, commandments), down 5/8 (damn x3), cycle 7/8 (psycho), new-tab 7/8 (newton), page-down 7/8 (pitcher), page-up 7/8 (pager), up 2/8 (VAD gap). GREEN: close-tab, desktop 10/10 (head-word matching absorbs tab->ten), next-desktop, overview. Contrast: CLOSED GRAMMAR fired 84/84 detected segments - routing robust where dictation is fragile; that contrast is VS-95's headline dataset for VS-96 tuning.

FIELD REMOVED (owner 2026-12-14): timestamp_determined_by deleted (sidecar writer + align + all 11 files, stripped on rewrite) - with one production path the value was constant, constant metadata is noise. Re-align deterministic: same RED/GREEN, rc 4x0 / 7x1, 15 unattributed entries.

TAKE 12: read-dictation-paragraphs (117.6 s) - faithful to script (all three paragraphs present, none skipped); attributed 3/3, spans 2-3 / 4-5 / 6-7. Findings: VAD split paragraphs mid-read at breaths (para1 at '...owned it.', para2 after '...in the morning'); one empty leading segment (breath opened VAD, decoded nothing). Production dictation garbles technical prose worst ('die stood up'=the dog stood up, 'bt or fs'=btrfs, 'gp bikes heat head headroom in swat'=gpu box keeps headroom and swapped, 'the to me as'=the tomatoes) - exact text grade is the runner's. ALIGNER FIX (not green-tuning): dictation_spans rewritten two-pass - head anchor starts, span window ends at next entry's start, tail anchor picks last matching segment in window; content-word anchors only ('the'/'over' as anchors cut paragraph 1 short at its internal split). Regression: all 11 say takes byte-identical outcomes (attributed 8/6/7/10/5/7/8/8/7/7/2).
<!-- SECTION:NOTES:END -->
