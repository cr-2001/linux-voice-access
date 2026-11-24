# Page-down missed-utterance audit — session-20261123T233329

Floor-relative speech detection over `chunk-000.wav` (16 kHz mono s16le),
missed-window proof via the live parakeet engine, and a StreamVad
recovery grid. Reproduce with:

```
.venv/bin/python bench/find_missed_utterances.py debug-captures/session-20261123T233329
```

## Floor and detector

- 20 ms RMS envelope: 13002 windows; floor (median) **-30.4 dBFS**, p5 -35.74, p95 -26.6.
- Candidate windows: env > F + 6 dB, sustained >= 0.12 s, merging gaps <= 0.15 s; COVERED when a
  vad_onset falls in [start - 0.25 s, start + 0.5 s].
- Counts: **4 windows = 1 covered + 3 missed** (3 missed); **4 grid-discovered missed utterances** (see the dedicated section — the real misses).

## Per-missed-window table

| window (s) | dur s | peak dBFS | slice (sha256-verified) | parakeet transcript | norm -> cmd? | default pops | recovery combos (page-down pop) |
|---|---|---|---|---|---|---|---|
| 102.58-102.72 | 0.14 | -23.5 | `bench/corpus/page-down-missed/pmd_1641280.wav` | 'Uh' | 'uh' -> False | 0 | fired: 0; page-down: NO combo recovers (page-down) |
| 106.46-106.76 | 0.30 | -18.7 | `bench/corpus/page-down-missed/pmd_1703360.wav` | 'Okay.' | 'okay' -> False | 0 | fired: 0; page-down: NO combo recovers (page-down) |
| 108.56-108.70 | 0.14 | -23.5 | `bench/corpus/page-down-missed/pmd_1736960.wav` | 'Uh' | 'uh' -> False | 0 | fired: 0; page-down: NO combo recovers (page-down) |

Repro proof per missed window: replaying [start-1.5 s, end+1.5 s] through
the real StreamVad at live defaults (threshold 0.5, min_speech 0.25,
end_silence 1.5) must pop zero segments; every grid row above is the same
replay with the combo's parameters.
- 102.58s: default pops = 0 (zero segments — confirmed missed)
- 106.46s: default pops = 0 (zero segments — confirmed missed)
- 108.56s: default pops = 0 (zero segments — confirmed missed)

These F+6 energy windows fired in NO grid combo and their verbatim
transcripts are not the phrase: they are vocal blips, not missed
commands. The actual missed utterances sit BELOW the F+6 threshold
(~F+3.5..F+5 dB peaks) and are identified by the grid itself:

## Grid-discovered missed utterances (the real misses)

Discovery rule: a full-session offline pop with no aligned vad_onset
whose popped audio OR raw [pop ± 1.2 s] no-VAD context normalizes to
the phrase. Each such utterance gets the same proof chain.

| utterance (s) | dur s | slice | raw context (no VAD) | slice transcript | default pops | combos fired | combos popping the phrase |
|---|---|---|---|---|---|---|---|
| 31.17-31.70 | 0.54 | `bench/corpus/page-down-missed/pmd_498656.wav` | 'Page down.' | 'Page down.' | 0 | 6/8 | t0.3/m0.25/e1, t0.3/m0.25/e1.5 |
| 61.53-62.14 | 0.60 | `bench/corpus/page-down-missed/pmd_984544.wav` | 'Page down.' | 'Page down' | 0 | 6/8 | t0.3/m0.25/e1, t0.3/m0.25/e1.5 |
| 83.77-84.34 | 0.57 | `bench/corpus/page-down-missed/pmd_1340384.wav` | 'Page down' | 'Page down.' | 0 | 6/8 | t0.3/m0.25/e1.5 |
| 163.90-164.50 | 0.60 | `bench/corpus/page-down-missed/pmd_2622432.wav` | 'Page down' | 'Page down' | 0 | 4/8 | — |

default pops counts the LIVE-FAITHFUL repro: the full-session offline
pass at defaults (t0.5/m0.25/e1.5) reproduces the daemon exactly — all
29 real segments, nothing else — and opens no segment at
any of these times. A short [start-1.5 s, end+1.5 s] window replay at
defaults instead pops one segment at each: with a fresh reset and
re-phased 160 ms frames these borderline pops squeak over threshold —
recorded as repro_window_replay in the manifest; the live session
proved it heard nothing (no vad_onset, no daemon line).
All land in dead zones between live segments, >= 4.5 s from any onset.

### Per-window recovery matrix (full-session pass)

| combo | utterances fired | popped-as-page-down | segments uncovered | noise-only pops |
|---|---|---|---|---|
| t0.3/m0.1/e1 | 4/4 | 0/4 | 0 | 0 |
| t0.3/m0.1/e1.5 | 4/4 | 0/4 | 0 | 0 |
| t0.3/m0.25/e1 | 4/4 | 2/4 | 0 | 0 |
| t0.3/m0.25/e1.5 | 4/4 | 3/4 | 0 | 0 |
| t0.5/m0.1/e1 | 3/4 | 0/4 | 0 | 0 |
| t0.5/m0.1/e1.5 | 3/4 | 0/4 | 0 | 0 |
| t0.5/m0.25/e1 | 0/4 | 0/4 | 0 | 0 |
| t0.5/m0.25/e1.5 | 0/4 | 0/4 | 0 | 0 |

### Recommended combo

- **t0.3/m0.25/e1.5**: fires on 4/4 missed utterances, pops
  the phrase audibly on 3/4 (the rest pop with
  empty/short audio -> no daemon line, never a wrong command), keeps
  every live segment, and opens 0
  noise-only pops in 260 s.
- No false-trigger cost from the noisy floor shows up at threshold 0.3
  here: every unaligned pop it opens is one of these utterances (see the
  noise-only column). min_speech 0.25 matters: 0.1 opens the same
  4 spots with worse-clipped audio that transcribes to
  empty/"Yeah" instead of the phrase.

## Reconciliation: windows vs the 29 live segments

- 4 primary windows cover 1 of them; 29 segments exist, 18 normalize to 'page down', 3 are engine-empty
  (empty transcripts print no daemon line either — a second, already-detected miss class).
- Margin sweep (same detector, looser floor margin; covered = windows
  containing an onset, onsets_in_windows = onsets any window contains):

| margin dB | windows | covered | onsets covered | missed |
|---|---|---|---|---|
| 2 | 194 | 21 | 29 | 173 |
| 2.5 | 181 | 27 | 29 | 154 |
| 3 | 144 | 30 | 28 | 114 |
| 3.5 | 110 | 24 | 24 | 86 |
| 4 | 61 | 18 | 18 | 43 |
| 4.5 | 34 | 12 | 12 | 22 |
| 5 | 15 | 5 | 5 | 10 |
| 6 | 4 | 1 | 1 | 3 |

The margin-6 row is the spec pass. An utterance/noise SNR of ~5-8 dB here
means F+6 catches only each utterance's loudest 0.02-0.10 s core, so most
of the 29 onsets need a 2.5-3.5 dB margin before any window contains them;
loosening further trades in noise-blob windows (missed column explodes).
Coverage of the 29 is therefore verified directly via event bounds
(segment replay below), never via the envelope windows.

## Coverage-loss check (recommended combo, replay per live segment)

- Recommended combo: **t0.3/m0.25/e1.5** (threshold/min_speech/end_silence).
- Replayed [onset-1.5 s, offset+1.5 s] per segment through the real
  StreamVad under t0.3/m0.25/e1.5: 29/29 segments still pop.
- **Zero coverage loss**: every live segment still pops.
- Full-session offline pass corroboration (all combos): defaults t0.5/m0.25/e1.5 -> 29/29 segments, t0.3/m0.25/e1.5 -> 29/29

## False-trigger risk (noisy floor)

Unaligned full-session pops split two ways: ones that are actually the
missed utterances above (utterance pops), and ones on floor noise with
no utterance anywhere near (noise-only pops) — the latter is the real
cost of loosening the VAD.

| combo | fires on primary windows that are NOT commands | unaligned pops on the missed utterances | unaligned NOISE-only pops |
|---|---|---|---|
| t0.3/m0.1/e1 | 1 | 4 | 0 |
| t0.3/m0.1/e1.5 | 1 | 4 | 0 |
| t0.3/m0.25/e1 | 1 | 4 | 0 |
| t0.3/m0.25/e1.5 | 1 | 4 | 0 |
| t0.5/m0.1/e1 | 1 | 3 | 0 |
| t0.5/m0.1/e1.5 | 1 | 3 | 0 |
| t0.5/m0.25/e1 | 1 | 0 | 0 |
| t0.5/m0.25/e1.5 | 1 | 0 | 0 |

Latency: end_silence 1.0 closes a segment 0.5 s earlier than the live 1.5
(so paste lands sooner) but recovers fewer phrases; threshold 0.3 costs
no latency and, on this capture's floor noise, nothing either — its
noise-only column is zero. The failure mode to watch is the opposite:
a noise-only pop that transcribes as the phrase would page-down on
silence; none exists at any combo on this capture.

## Whisper full-transcribe cross-check

- Source: `bench/results/page-down-full-transcribe-2026-11-24.jsonl` — status **pending**.
- The full-transcribe jsonl did not exist when this audit ran; the
  energy-window audit stands on its own. Re-run the command above
  once it lands to fold the whisper set in (it then drives the
  MISSED replay table above this line).
