# VS-100 results — back-to-back commands merge, 0/8 fire (fast take)

Date 2026-12-14. Worker: FastSpeechFix2. Gate used throughout:
`PYTHONPATH=src .venv/bin/python tests/bench/run.py --out /tmp/vs100-*.json`
then `compare.py tests/bench/results/board-baseline.json <board>`.
Baseline: 15/17 GREEN, 166/176 entries.

## Merge anatomy (say-8-commands-as-fast-as-possible)

- Ground-truth window 2.22–9.314 s; detector onset 3.19 s (raw_start 51520).
- Energy bursts (floor p20 + 8 dB, 250 ms close), one per command, gap
  0.32–0.64 s: down [3.20–3.52], up [3.84–4.00], page down [4.48–4.96],
  page up [5.28–5.60], next desktop [6.08–6.72], cycle [7.20–7.36],
  overview [7.84–8.32], new tab [8.80–8.96]. All eight burst windows
  individually decode AND match in the restricted-grammar gate
  (down/up/page down/page up/next desktop/cycle/overview/new tab),
  every burst duration <= 1.3 s word cap, every burst closed with the
  speech-mode latch False (several gaps >= 0.4 s break the merged run,
  so the latch never spans 2.0 s).
- Silero never pops: all gaps < 0.5 s `end_silence_short_s`, so one
  open utterance for the whole take; the only emission is the release
  flush at 9.76 s (vad_offset why="flush", one segment g0, speech span
  5.94 s).
- Worker: dur 5.94 s >= long_after_s 2.0 s -> decide rule 3
  speech_mode -> gate skipped -> dictation engine -> perfect 69-char
  paste "Down, up, page down, ... new tab." (paste stays in all runs).
- Rescue lane: 0 bursts offered. Two independent blocks, both total:
  the `in_utterance()` veto (detector mid-utterance 3.36 s to EOF) and
  the RESCUE_OFFER_DELAY_S 1.0 s floor (burst cadence 0.64–0.80 s <
  1.0 s, so each closed candidate was replaced before its floor
  expired — 7 "pending candidate replaced"). The last pending dies at
  EOF by design.

## Designs considered

### Design 1 (adopted): speech-class release in the rescue offer gate

Invariant: the veto exists so the covering VAD emission can claim its
audio on the command lane first. Once the open detector utterance has
held >= long_after_s of speech, that emission is transcription-class —
decide.segment_route will skip the gate for it unconditionally — so the
veto and the offer floor protect nothing, and word-class bursts inside
it can be offered immediately.

Changes (src only):
- vad.py StreamVad.open_speech_s(): detector clock minus the
  in-progress segment's back-filled onset; 0.0 when no utterance open;
  inf when unmeasurable; the popped-but-held dynamic candidate is
  excluded (its emission can reach the ring any time — the floor path
  stays byte-identical for it).
- daemon.py LiveSession._read: if `in_utterance()` and
  `open_speech_s() >= long_after_s` and the held burst is word-class
  (burst span <= CommandGate.WORD_SPEECH_MAX_S — the gate's own cap;
  rejects dictation fragments such as the 1.76 s `close window` burst
  in read-dictation-paragraphs), offer now with released_by
  "utterance"; otherwise the shipped veto/floor rules run unchanged.
  Test doubles without open_speech_s see inf -> old rules, so
  tests/test_rescue.py paths are untouched.
- daemon.py _work / _contained_delivered: a segment whose raw bounds
  are fully contained in a delivered rescue window is skipped as
  "delivered" even past the 1.3 s word cap (one utterance, one
  command). This is what keeps read-all-76-commands-once clean where
  the release fired 'snap left two thirds'/'snap top two thirds'
  (1.28 s bursts) whose 1.3–2.0 s segments would otherwise
  gate-fire the same phrase a second time.
- daemon.py _rescue_route / _rescue_fired: a later candidate that
  matches the SAME phrase as an already-delivered window it overlaps
  is dropped (reason "dup_phrase") — two energy bursts of one spoken
  command must not fire it twice. No corpus take exercises it; it
  guards the class for real dictation ("close" + "tab" inside one
  long sentence).

Fast take: 6/8 commands fire (page down, page up, next desktop, cycle,
overview, new tab), rescue bursts 0 -> 6, fires 0 -> 6. Misses: down
and up — they closed (3.84 s / 4.32 s) before the utterance reached
speech-class at ~5.2 s and the single pending slot held the newest
burst only, so they were replaced pre-release. The merged-segment
paste still lands (baseline behavior, unchanged).
Board: 15/17 GREEN (same REDs), compare.py exit 0, 176/176 entries
verdict-identical, deterministic across two full runs. read-all-76:
commands sequence identical (2 fires moved from segment lane to rescue
lane, same phrases, same positions).

### Design 2 (rejected pre-implementation): detector micro-split

Force-split an open utterance at sustained RMS dips. Rejected: splits
would create word-sized windows over dictation text — exactly the
command shape the single-word-strict gate rule and the whole corpus's
paste expectations are built against; every take's segment bounds,
close-latency rows and paste chunking would move. Largest regression
surface of the three, no offsetting safety.

### Design 3 (rejected pre-implementation): router-level split of the merged decode

The merged segment decodes perfectly ("Down, up, page down, ... new
tab."), but that is a sequence of eight DIFFERENT map phrases, not a
pure repetition of one phrase — outside the sanctioned router-split
class. A comma-run matcher over the dictation engine's free-text
decode would fire commands from paragraphs that enumerate directions;
read-5-trap-sentences-none-may-fire exists precisely to fail that
shape. Not implemented.

## Numbers table

| metric | baseline | candidate |
|---|---|---|
| takes GREEN | 15/17 | 15/17 (same two RED) |
| entries pass | 166/176 | 166/176 (fast-take entries stay positionally FAIL; 6 of 8 commands now fire) |
| fast-take commands fired | 0/8 | 6/8 |
| fast-take rescue bursts/fires | 0/0 | 6/6 |
| fast-take pastes | 1 (70 chars) | 1 (70 chars) |
| ambient takes | silent | silent (no utterance -> release unreachable) |
| compare.py | — | exit 0, 0 regressions, twice |
| unit-suite reach | — | no test defines open_speech_s; inf fallback keeps every test_rescue.py path on the shipped rules |

## Pinned contracts that legitimately want updating (not edited)

- tests/test_rescue.py needs no change for this design (verified: the
  doubles lack open_speech_s, so the release branch is unreachable
  there). If a future iteration multiplies the pending slot,
  `t_rescue_pending_replaced_by_newer_candidate` ("exactly one gate
  decode", the replacement log line) is the card to renegotiate.
- tests/bench/run.py: none. compare.py: none. The board JSON's
  informational `rescue_replacements` key drops 7 -> 2 on the fast
  take (not graded).

## Final diff summary (uncommitted, src/linux_voice_access/ only)

- src/linux_voice_access/vad.py: +26 — StreamVad.open_speech_s().
- src/linux_voice_access/daemon.py: +64/-4 — _read release branch + comments;
  _open_speech_s duck-typed accessor; _contained_delivered + widened
  overlap_delivered computation in _work; _rescue_route dup_phrase
  guard + _rescue_fired ledger (declared in __init__, cleared in
  press()); RESCUE_OFFER_DELAY_S and class docstrings updated.
- tests/ untouched; no git operations performed.
