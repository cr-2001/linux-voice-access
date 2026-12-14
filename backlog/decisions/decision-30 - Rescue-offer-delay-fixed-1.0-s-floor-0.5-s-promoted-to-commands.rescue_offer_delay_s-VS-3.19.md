---
id: decision-30
title: >-
  Rescue offer delay: fixed 1.0 s floor -> 0.5 s, promoted to
  [commands].rescue_offer_delay_s (VS-3.19)
date: '2026-12-14T22:25:00Z'
status: accepted
---
## Context

The rescue lane held every closed candidate for a fixed `RESCUE_OFFER_DELAY_S
= 1.0` s (HS-76.19) before offering it, so the VAD's covering emission could
reach the suppression ring first. VS-3.19 instrumented `held_s`/`released_by`
into the `rescue_burst` event and replayed the 17-take corpus at floors 1.0 /
0.5 / 0.4 / 0.0 (`tests/bench/run.py --rescue-floor-s`; full tables and the
held_s/released_by histograms in
`tests/bench/results/vs319-floor-audit-2026-12-14.md`). Facts: 163/168
offers at 1.0 s sat out the whole timer
while the `in_utterance` veto had already released the audio — the veto, not
the timer, is the guard that waits for the segmentation pipeline. Danger cases
hold longest on the veto alone (trap sentence 1.76 s, dictation bursts up to
2.08 s, `released_by=utterance`). The entry table was identical at all floors
(166/176, zero hijacks or double-fires, ambient takes silent); lowering the
floor additionally turned 69 swallowed rescue replacements into ~53 (the
pending slot's replace-window is floor-sensitive), recovering near-miss
commands that were invisible before. The value also had no config knob — the
audit needed a harness seam to sweep it.

## Decision

The offer delay becomes `[commands].rescue_offer_delay_s`, validated and
clamped 0.0–2.0 s by `commands_rescue_config()` like its `rescue_min_snr_db`
neighbour, **default 0.5 s** — the audited value the owner ruled (round half
of the old floor; the corpus is entry-identical from 0.5 down, and 0.5 keeps
one frame of margin above the measured 0.48 s natural veto hold).
`LiveSession` takes it as a constructor arg; the class constant is gone.
0.0 is legal: the veto-only regime (clean on the corpus, the owner's
judgment).

## Consequences

- Every rescue offer lands ~0.5 s earlier on average; the fast-word cadence
  (bursts 0.3–0.8 s apart) now fits inside fewer holds, so fewer candidates
  are replaced before offer.
- `tests/test_rescue.py` pins the old frame arithmetic by passing
  `rescue_offer_delay_s=1.0` explicitly (the hold value IS the contract in
  those fixtures); the production default is pinned by the accessor tests.
- The bench harness `--rescue-floor-s` flag now overrides the config value
  (default: follow config), so future sweeps need no seam work; boards carry
  the effective `rescue_floor_s`.
- Latency comparison across boards must read `rescue_floor_s` — a 0.5 board
  and a 1.0 board are not comparable timing-wise.
- Decision-31 (VS-100) removed the veto's reason to hold word-class bursts
  inside transcription-class utterances entirely; that lane bypasses both
  veto and floor, so this floor now governs only pre-speech-class offers.


