# Chunk equivalence — static (1.5 s) vs dynamic (0.5/1.5/2.0) end-silence — HS-76.16

Owner ruling 2026-11-24: dynamic end-silence must emit the SAME chunks as
the static window — same count, same [raw_start, raw_end) within 20 ms —
only the emit moment may move. Acceptance number: zero mismatches. Reported
as measured; thresholds were not tuned.

Replay of the two long continuous owner captures through two production
StreamVad instances, frame by frame at the real 160 ms frame size, flush
included. Sources under debug-captures/ are read-only.

Repro:

```
LINUX_VOICE_ACCESS_OFFLOAD=/offload/voicectl .venv/bin/python bench/chunk_equivalence.py
```

Config: static `StreamVad(end_silence_s=1.5)`; dynamic `StreamVad(1.5,
dynamic_end_silence=True, end_silence_short_s=0.5, end_silence_long_s=1.5,
long_after_s=2.0)`. Pairing window 0.25 s (alignment only); equality
tolerance 320 samples = 20 ms.

## Output (verbatim, exit code 1 — see the single mismatch)

```
session-20261124T051724: replaying 301s of capture (1879 frames x2 modes)

=== session-20261124T051724 ===
static chunks:  12
dynamic chunks: 13
identical (both bounds within 320 samples): 11
boundary mismatches (paired, outside 20 ms): 1
  start=3469792 end=3497024  vs  start=3469792 end=3482304  d_start=+0 d_end=-14720 samples
extra in dynamic: 1
  clock=3507200 start=3491296 end=3497152 (0.37s speech)
missing from dynamic (static-only): 0
emit-time delta short chunks (n= 12): min -1.92s  median -0.96s  max -0.96s
emit-time delta  long chunks (n=  0): —
session verdict: MISMATCHES
session-20261124T035131: replaying 239s of capture (1495 frames x2 modes)

=== session-20261124T035131 ===
static chunks:  9
dynamic chunks: 9
identical (both bounds within 320 samples): 9
boundary mismatches (paired, outside 20 ms): 0
extra in dynamic: 0
missing from dynamic (static-only): 0
emit-time delta short chunks (n=  9): min -1.12s  median -0.96s  max -0.96s
emit-time delta  long chunks (n=  0): —
session verdict: EQUIVALENT

OVERALL: MISMATCHES
```

## Reading the one mismatch (session-20261124T051724)

The static 1.5 s window emitted one 1.70 s chunk at session sample 3469792
(~216.9 s into the capture). The energy envelope of that span shows the
true shape: a 0.78 s vocalization, 0.55 s of silence (rms ~0.007 against
speech 0.05–0.11), then a 0.37 s second burst. Under the static window the
breath is inside 1.5 s, so sherpa keeps one segment; under dynamic the
first burst pops 0.5 s after its end, is classified short (0.78 s <
long_after_s 2.0 s) and closes per the shipped policy — an utterance
shorter than 2 s must paste ~0.5 s after end-of-speech. The two rules
(fast close vs chunk equivalence) collide exactly on this shape:
short speech + a sub-long-window breath + more speech. The state machine
behaved as designed; this is the policy boundary made audible, and the
owner's call if the fast close should instead wait for speech-shaped
bursts.

## What the rest of the numbers say

- Noisy command session (session-20261124T035131): 9/9 chunks byte-identical
  bounds, verdict EQUIVALENT — dynamic adds nothing, drops nothing.
- Quiet control: 11 of 12 pairs identical, the one exception characterised
  above. No missing chunks anywhere; every static chunk has a dynamic
  counterpart.
- Emit-time delta for short chunks: median **−0.96 s** — the dynamic path
  pastes a spoken command almost a full second earlier (0.5 s window vs
  1.5 s, minus quantization). min −1.92 s is the split pair above (its
  static emission waits out the merged segment).
- No long chunks (≥ 2 s speech) occurred in either capture; the long class
  carries the +0.42 s DETECT_LAG release wait measured in
  tests/test_dynamic_end_silence.py (never earlier than static).
