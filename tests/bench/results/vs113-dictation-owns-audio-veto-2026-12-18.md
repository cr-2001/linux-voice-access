# VS-113 results — dictation owns its audio; in-utterance rescue offers: 0

Date 2026-12-18. Owner ruling: the rescue offer gate is an unconditional
veto while a VAD utterance is open; the say-8 merged-train regression
(6/8 fires -> 0/8) is accepted. Decision-36.

All numbers below were measured in the dev container (no ASR models: the
replay answers every gate decode with the map phrase "up" instead of
decoding, which is exactly the adversarial setting — any candidate that
reaches the gate fires). The offer/suppression lane, which is the code
the fix touches, runs production `EnergyRescuer` + `LiveSession` over the
captured raw audio.

## Method

- Source: the three 2026-12-18 debug sessions that caught the 8 host
  misfires (`debug-captures/session-20261218T{011018,011153,011320}`,
  owner-local copies under `tests/audio/vs113-dictation-misfires/`).
- Layer 1 (fidelity): `chunk-000.wav` raw stream through production
  `EnergyRescuer(min_snr_db=8.0, speech_mode_s=2.0)`; every burst window
  recorded in `events.jsonl` reproduces sample-exact (pinned by
  `tests/test_vs113_misfires.py`).
- Layer 2 (behavior): the same frames through `LiveSession` with a
  scripted VAD that owns exactly the recorded utterance spans and emits
  the recorded segments at their pop frames, `rescue_offer_delay_s=0.0`
  so every timing window the removed `speech_class` release used is
  exercised, and the always-firing gate.

## Results

| session | fired on host | bursts offered | suppressed (all vad_overlap) | fired (all outside utterances) | control (no veto): offered = fired |
|---|---|---|---|---|---|
| T011018 | 4 | 11 | 8 | 3 | 11 |
| T011153 | 1 | 2 | 1 | 1 | 2 |
| T011320 | 3 | 21 | 14 | 5 | 21 |

- None of the 8 recorded misfire windows fires: each is either dropped
  un-offered by the pending-slot replacement while held, or suppressed by
  the covering emission on the overlap ring (`rescue_suppress` follows its
  `rescue_burst` in the same offer call — asserted on the reader-thread
  event stream alone, since worker events interleave).
- Replay fires occur only on burst windows outside every utterance span;
  the always-fire gate answers even for silence-gap bursts, so the
  meaningful invariant is "zero in-utterance fires", which holds.
- Control (same captures, veto disabled): every offered burst fires —
  suppression is the veto working, not a dead lane.

## Latency (isolated commands): unchanged by construction

The diff is strictly subtractive at the offer gate: every offer the old
code made with no utterance open (offer floor + ring + gate, unchanged
code) and every post-pop offer (old slow path) happens at the same frame
after the fix; only mid-utterance speech-class offers are removed. A
command the VAD claimed dispatches at its normal emission time
(end-of-utterance hold, untouched); a command the VAD missed dispatches
at burst close (~250 ms) + `rescue_offer_delay_s` (default 0.5 s) + ring
+ gate decode, unchanged. Pinned by `tests/test_rescue.py` floor/hold
tests (e.g. `held_s >= 1.44` release evidence, floor-only control fires
once) and by the control row above. End-to-end wall-clock for the
normal-tempo board takes was not re-measured (no models in the container);
their dispatch path — normal-lane emission — carries no diff.

## Follow-up (owner host)

- `./scripts/run_tests.sh --bench`: the say-8 timing counts in
  `tests/bench/results/board-baseline.json` are placeholders (entries [],
  rescue_bursts/fires 0, defects 8) pending the host re-baseline.
- Board scoring of the new say-8 expectations: all eight entries are
  defect entries; every accepted command still fires on normal-tempo
  takes.
