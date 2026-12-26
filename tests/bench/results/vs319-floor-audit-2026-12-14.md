# VS-3.19 — rescue offer-delay floor audit (corpus evidence)

Date: 2026-12-14. Question: is `LiveSession.RESCUE_OFFER_DELAY_S = 1.0`
(src/linux_voice_access/daemon.py:283) dead weight (pure latency for rescued words)
or load-bearing (does lowering it cause double-fires/hijacks)? The value is
NOT finalized here; this card delivers the numbers and a recommendation.

## Methodology

- Measurement seam in `tests/bench/run.py` (the only file changed):
  - `--rescue-floor-s` option (default 1.0). Same pattern as `--frame-ms`:
    one harness write of the class attribute
    (`session.LiveSession.RESCUE_OFFER_DELAY_S = value`) before the first
    press governs every take; the session re-reads `self.RESCUE_OFFER_DELAY_S`
    per run loop. Default = production value, so default runs are unchanged.
  - Every board is self-describing: top-level key `rescue_floor_s`.
  - The board carries the histogram raw material: per take,
    `rescue_burst_detail` = one row per `rescue_burst` event
    (`held_s`, `released_by`, `burst_start_s`, `burst_end_s`), and
    `rescue_replacements` = count of the session-log line
    "live rescue: pending candidate replaced" (a replacement is logged only
    to the session log, never to the event stream). stdout format unchanged;
    `compare.py` ignores the added keys.
- Three full 17-take runs, default frame length (160 ms), one per floor:
  `/tmp/vs319-floor100.json` (1.0), `/tmp/vs319-floor040.json` (0.4),
  `/tmp/vs319-floor000.json` (0.0). `run.py` exit 1 each time is expected
  (the two known RED takes).
- Histograms/tables from `/tmp/vs319_analyze.py` over the three boards.

## Compare gate (zero-regression law)

| comparison | result | exit |
|---|---|---|
| committed baseline vs floor 1.0 board | ACCEPT 0 regressions 0 improvements | 0 |
| floor 1.0 vs floor 0.4 | ACCEPT 0 regressions 0 improvements | 0 |
| floor 1.0 vs floor 0.0 | ACCEPT 0 regressions 0 improvements | 0 |

So the default (1.0) board reproduces the committed baseline verdicts
exactly, and neither candidate regresses any entry. `compare.py` reported
burst-count growth only (more bursts get offered earlier; see below);
onset/close means and `rescue_fires` changed nowhere — notably
`say-up-eight-times` shows 7 bursts / 4 fires identical at all three floors.

## Verdict table

| floor | entries | GREEN takes | bursts offered | released_by utterance / floor | held_s median / max | pending-replaced | hijacks ("unexpected command") |
|---|---|---|---|---|---|---|---|
| 1.0 | 166/176 | 15/17 | 168 | 5 / 163 | 1.12 / 2.08 | 69 | none |
| 0.4 | 166/176 | 15/17 | 189 | 49 / 140 | 0.48 / 2.08 | 52 | none |
| 0.0 | 166/176 | 15/17 | 191 | 165 / 26 | 0.48 / 2.08 | 50 | none |

Same RED takes at every floor: `say-8-commands-as-fast-as-possible` (0/8)
and `say-up-eight-times` (6/8). Lowering the floor rescues neither, so the
floor is not what keeps those entries red (they are VAD-side; VS-100 owns
the fast-speech take).

## held_s histogram (all 168–191 bursts, grid = 160 ms frame)

`held_s` is quantized to the capture frame: floor 1.0 releases land at
1.12 s (7 frames, 1.0 s rounded up), floor 0.4 at 0.48 s (3 frames),
floor 0.0 at 0.00 s (offered on the closing frame). A burst released by
`utterance` waits until the pipeline lets go, on top of the floor.

| held_s | 1.0: floor/utt | 0.4: floor/utt | 0.0: floor/utt |
|---|---|---|---|
| 0.00 | — | — | 26 / 0 |
| 0.32 | — | — | 0 / 4 |
| 0.48 | — | 140 / 0 | 0 / 112 |
| 0.64 | — | 0 / 37 | 0 / 37 |
| 0.80 | — | 0 / 7 | 0 / 7 |
| 1.00 | 1 / 0 | — | — |
| 1.12 | 162 / 0 | — | — |
| 1.28–2.08 | 0 / 5 | 0 / 5 | 0 / 5 |
| mean | 1.14 s | 0.56 s | 0.49 s |

Read across the columns: a burst offered at floor 0.0 with `held_s` 0.48
waited exactly as long as one released by the 0.4 timer — at floor 0.0 the
in-utterance veto produced that same 0.48 s by itself (112 bursts). The
1.0 floor adds a fixed ~0.64 s on top of what the pipeline release alone
already imposes (median 1.12 vs 0.48).

## Per-take view (bursts offered, utterance/floor releases r=replacements)

| take | 1.0 | 0.4 | 0.0 |
|---|---|---|---|
| record-300s-silence-in-quiet-room | 5b 0u/5f r0 | 5b 0u/5f r0 | 5b 0u/5f r0 |
| record-180s-normal-keyboard-typing | 7b 0u/7f r2 | 8b 0u/8f r1 | 9b 0u/9f r0 |
| read-5-trap-sentences-none-may-fire | 1b 1u/0f (1.76 s) r2 | same | same |
| read-dictation-paragraphs | 6b 3u/3f (utt 1.92–2.08 s) r33 | 7b 4u/3f r32 | 7b 7u/0f r32 |
| read-all-76-commands-once | 71b 0u/71f r12 | 82b 24u/58f r1 | 83b 77u/6f r0 |
| say-up-eight-times | 7b 0u/7f, 4 fires | 7b 0u/7f, 4 fires | 7b 2u/5f, 4 fires |
| say-down-eight-times | 5b 0u/5f r3 | 8b 2u/6f r0 | 8b 8u/0f r0 |
| say-8-commands-as-fast-as-possible | 0b (never offered) r7 | 0b r7 | 0b r7 |

Other eight-times takes show the same shape (all 8 commands fire at every
floor; `rescue_fires` = 0 everywhere except `say-up-eight-times`).

## Double-fire / hijack check

- Zero `unexpected command` entries at any floor on any take.
- Ambient takes fire nothing at every floor (their extra bursts at low
  floors are the session-tail candidates the 1.0 hold used to discard
  un-offered; they decode to non-commands — 0 fires).
- Dictation and read-through takes are identical across floors: same entry
  verdicts, same paste counts, same transcribed text
  (`record-*`, both `read-*` dictation takes, `read-all-76-commands-once`).
  The one burst on the trap-sentence take was held 1.76 s by the utterance
  veto at every floor and never decoded — the veto already outlasts the
  1.0 floor in exactly the long-window case the floor was written for.
- Rescue decode outcomes are floor-independent: `say-up-eight-times`
  4 fires at 1.0/0.4/0.0; every other take 0 fires at every floor.

## Mechanism reading (why the corpus says "dead weight")

The offer time is `max(floor expiry, pipeline release)`: once the floor
expires the reader still refuses to offer while `StreamVad.in_utterance()`
is true, and `in_utterance` is defined as "the segmentation pipeline still
owns the live audio: detector mid-utterance or a popped candidate pending
hold/emission" (src/linux_voice_access/vad.py:329). The floor can never preempt a
veto; it only delays bursts whose audio the pipeline had already released.
Measured: at floor 1.0 that covers 163 of 168 bursts (97% released by the
timer at exactly 1.12 s). At floor 0.0 the veto alone reproduces a median
0.48 s hold, and the three existing guards — veto at offer time, emitted-
bounds overlap ring, delivered ledger — produced zero double-fires, zero
hijacks, and zero entry-level movement over 176 entries.

## Pending-replaced interaction

Bursts 0.4–1.0 s apart exercise the replacement rule (a new close inside
the hold drops the older held candidate). Observable and floor-sensitive:

- `read-dictation-paragraphs`: 33 replacements at every floor (continuous
  prose closes the rescuer faster than any hold completes — floor does not
  change the count; the veto holds across it).
- `read-all-76-commands-once`: 12 → 1 → 0 replacements as the floor drops;
  offers finish before the next ~2 s close, so candidates stop dying as
  stale and offered bursts grow 71 → 83.
- `say-down-eight-times` 3 → 0, `say-overview-eight-times` 1 → 0: burst
  spacing ~0.6–1.0 s sits inside the 1.12 s hold at floor 1.0 and outside
  the 0.48 s hold below it.
- `say-next-desktop` (5) and `say-desktop` (4) never change: those closes
  are faster than any offer can complete.
- `say-8-commands-as-fast-as-possible`: 7 replacements, 0 bursts ever
  offered, identical at 0.0 — every candidate is replaced or dies pending
  because the VAD is mid-utterance the whole take (veto, not floor, is
  why this take rescues nothing).

Net effect of a lower floor: fewer candidates discarded as stale
(69 → 50 replacements), more actually offered (168 → 191), zero change in
outcomes.

## Recommendation

The corpus verdict is unambiguous: at every tested floor the scoreboard is
entry-identical (166/176, same REDs, no hijacks, ambient and dictation
untouched), so the 1.0 s floor is measurably dead weight in replay — a
fixed ~0.64 s of latency added to every rescued word (median hold 1.12 s
vs 0.48 s) that never once outraced a covering emission, because the
`in_utterance` veto is the guard that actually waits for the pipeline and
it holds long enough on its own (median 0.48 s; 1.76–2.08 s on the
long-window dictation cases).

Recommendation: **drop to 0.4 s** as the ruled-safe step (it halves the
fixed latency and is indistinguishable from 0.0 on every corpus metric),
with the note that the corpus puts no floor under the 0.0 result either —
if the owner prefers 0.0, the numbers do not object; what objects is only
that 17 replays cannot prove the race is dead in live audio.

Owner live drill must verify what the replay cannot:

1. The HS-76.19 scenario itself: dictate a >= 2 s sentence containing a
   command phrase ("open console") at the candidate floor — the held
   dynamic-window emission must win, the rescue must stand down
   (`released_by=utterance`), no command fires.
2. Real single-word command rescue (mumbled "new tab"): measure delivered
   latency — expect ~0.6 s gain versus 1.0; confirm no second delivery of
   the same audio when the VAD also catches the word (ring + ledger).
3. Keyboard-typing near the session (ambient class): no command from a
   typing-noise burst at the candidate floor (the extra immediate offers
   at 0.0 all died in the gate in replay; confirm live).
4. Bursts ~0.5–1.0 s apart (`say-down`-class): confirm replacements still
   cost nothing and both words deliver.

## Files

- Changed: `tests/bench/run.py` (+25 / -2 lines: option, class-attribute
  seam, `rescue_burst_detail`, `rescue_replacements`, board metadata).
- Boards: `/tmp/vs319-floor100.json`, `/tmp/vs319-floor040.json`,
  `/tmp/vs319-floor000.json` (each carries its own `rescue_floor_s`).
- Compare transcript: `/tmp/vs319-compare.log`; run stdout:
  `/tmp/vs319-floor*.log`; table generator: `/tmp/vs319_analyze.py`.
- src/ untouched; tests/ other files untouched; nothing committed.
