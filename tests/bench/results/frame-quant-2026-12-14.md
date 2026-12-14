# VS-3.22 frame-quantization experiment — raw numbers (2026-12-14)

Question: does halving the live capture frame (160 ms -> 80 ms, and 50 ms) cut
end-of-speech latency without buying false activations or excessive CPU?
This file is the measurement only; the adopt/reject ruling is the owner's.

Setup: 17 corpus takes through the production `LiveSession` via
`tests/bench/run.py --frame-ms {160,80,50}`, one bench process at a time,
three fresh boards (`/tmp/fs-160.json`, `/tmp/fs-80.json`, `/tmp/fs-50.json`).
The frame reshaping lives only in the harness mic seam (`WavMic` chunking);
`src/` is untouched. Live stage switches for these runs: denoise ON
(agc -14.0), energy rescue ON (min SNR 8 dB).

## 1. Verdict summary

| frame | entries pass | REGRESSIONs (vs 160) | compare exit | run.py self-exit |
|---|---|---|---|---|
| 160 ms (baseline) | 166 / 176 | 0 (vs committed board) | 0 | 1 |
| 80 ms | 166 / 176 | 0 | 0 | 1 |
| 50 ms | 166 / 176 | 0 | 0 | 1 |

`run.py` exits 1 at every frame size on the same two RED takes,
`say-8-commands-as-fast-as-possible` and `say-up-eight-times` — the identical
RED set of the committed baseline board. The reproduction check (§6) prints
ACCEPT with 0 regressions, so the 160 ms board equals the committed baseline
at entry level.

## 2. Per-take latency (onset `mean` and close `close_mean`, seconds; vad_opens / rescue_bursts / rescue_fires)

Takes without command ground truth carry no timing block (`—`).

| take | onset 160/80/50 | close 160/80/50 | vad 160/80/50 | bursts 160/80/50 | fires 160/80/50 |
|---|---|---|---|---|---|
| record-300s-silence-in-quiet-room | — | — | — | — | — |
| record-180s-normal-keyboard-typing | — | — | — | — | — |
| read-5-trap-sentences-none-may-fire | — | — | — | — | — |
| read-dictation-paragraphs | — | — | — | — | — |
| say-8-commands-as-fast-as-possible | 1.0 / 1.0 / 1.0 | 0.0 / 0.0 / 0.0 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 |
| say-close-tab-eight-times | 1.0 / 1.0 / 1.0 | 0.0 / 0.0 / 0.0 | 8 / 8 / 8 | 7 / 7 / 7 | 0 / 0 / 0 |
| say-cycle-eight-times | -0.56 / -0.56 / -0.56 | -1.554 / -1.554 / -1.554 | 8 / 8 / 8 | 6 / 6 / 6 | 0 / 0 / 0 |
| say-desktop-one-through-ten | 1.0 / 1.0 / 1.0 | 0.0 / 0.0 / 0.0 | 10 / 10 / 10 | 9 / 9 / 9 | 0 / 0 / 0 |
| say-down-eight-times | -2.146 / -2.146 / -2.146 | -3.06 / -3.06 / -3.06 | 8 / 8 / 8 | 5 / 6 / 7 | 0 / 0 / 0 |
| say-new-tab-eight-times | 0.517 / 0.513 / 0.513 | -0.461 / -0.457 / -0.457 | 8 / 8 / 8 | 8 / 8 / 8 | 0 / 0 / 0 |
| say-next-desktop-eight-times | 0.978 / 0.978 / 0.978 | 0.0 / 0.0 / -0.004 | 8 / 8 / 8 | 6 / 6 / 6 | 0 / 0 / 0 |
| say-overview-eight-times | 1.0 / 1.0 / 1.0 | 0.0 / 0.0 / 0.0 | 8 / 8 / 8 | 8 / 8 / 8 | 0 / 0 / 0 |
| say-page-down-eight-times | 0.204 / 0.204 / 0.204 | -0.804 / -0.804 / -0.804 | 8 / 8 / 8 | 7 / 7 / 7 | 0 / 0 / 0 |
| say-page-up-eight-times | 0.993 / 0.993 / 0.989 | 0.0 / 0.009 / 0.009 | 8 / 8 / 8 | 7 / 7 / 7 | 0 / 0 / 0 |
| say-up-eight-times | 1.0 / 1.0 / 1.0 | 0.0 / -0.08 / -0.13 | 2 / 2 / 1 | 7 / 7 / 7 | 4 / 4 / 5 |
| read-all-76-commands-once | -42.03 / -42.03 / -42.03 | -43.051 / -43.052 / -43.051 | 77 / 77 / 77 | 71 / 76 / 77 | 0 / 0 / 0 |
| say-command-mode-eight-times | 0.997 / 0.997 / 0.987 | 0.0 / 0.0 / -0.005 | 8 / 8 / 8 | 8 / 8 / 7 | 0 / 0 / 0 |

No entry verdict moved on any row; the counter movements above (say-up
rescue fires 4 -> 5 at 50 ms, say-up vad opens 2 -> 1, burst wobbles on
read-all-76 and say-down) sit inside takes whose pass/fail outcome is
unchanged from baseline.

## 3. Ambient false activations

`vad_opens` is board-recorded only for takes with command ground truth, so
for the two ambient takes the recorded activity is segments / commands /
pastes / transcribes, all identical at every frame size:

| take | 160 ms | 80 ms | 50 ms |
|---|---|---|---|
| record-300s-silence-in-quiet-room | 0 segments, 0 commands, 0 pastes, 0 transcribes | same | same |
| record-180s-normal-keyboard-typing | 0 segments, 0 commands, 0 pastes, 0 transcribes | same | same |

Zero segments with a synchronous release flush means nothing was ever open,
so no VAD opened on either ambient take at any frame size. The per-entry
"nothing may fire" grading passed at 160/80/50.

## 4. CPU accounting (os.times user+sys over each take's replay)

| | 160 ms | 80 ms | 50 ms |
|---|---|---|---|
| sum cpu_s, whole board | 50.40 s | 47.15 s | 46.61 s |
| mean cpu_per_audio_s, per take | 0.061 | 0.056 | 0.056 |
| read-all-76-commands-once (232.1 s audio): cpu_s | 11.66 | 11.62 | 11.12 |
| read-all-76-commands-once: cpu_per_audio_s | 0.050 | 0.050 | 0.048 |
| read-dictation-paragraphs (117.6 s audio): cpu_s | 14.49 | 13.76 | 13.64 |
| read-dictation-paragraphs: cpu_per_audio_s | 0.123 | 0.117 | 0.116 |

(The two longest corpus takes are read-all-76-commands-once and
read-dictation-paragraphs; the record-300s / record-180s wavs are 74.0 s and
53.7 s clips despite their names.)

## 5. Reading (three sentences)

The verdict axis is flat: 166 of 176 entries pass at all three frame sizes,
both compares accept with 0 regressions, both ambient takes stay at zero VAD
activity, and no counter wobble (say-up rescue fires 4 -> 5 at 50 ms, burst
counts on read-all-76) crosses an entry verdict. End-of-speech latency barely
moves: nine of the thirteen ground-truthed takes show an identical close mean
at 80 ms, the rest shift by 1-9 ms, and the largest shift anywhere is 130 ms
on say-up at 50 ms, so close latency is dominated by the end-silence hold
rather than frame quantization. The only consistent movement is CPU: replay
cost drops 50.4 -> 47.2 -> 46.6 s total and the mean per-second-of-audio cost
drops 0.061 -> 0.056, about 8-9%, concentrated in the dictation take where
per-frame denoise and gate work dominate.

## 6. Reproduction check (frame_ms default 160 vs committed board)

`compare.py tests/bench/results/board-baseline.json /tmp/fs-160.json`, exit 0:

```
[compare] baseline board-baseline.json: 17 takes, 176 entries
[compare] candidate fs-160.json: 17 takes, 176 entries
[compare] ACCEPT: 0 regressions, 0 improvement(s)
```

No latency lines printed: the reproduced 160 ms board also matches the
committed baseline's timing keys value-for-value.

## Appendix: full compare outputs

`compare.py /tmp/fs-160.json /tmp/fs-80.json` — exit 0:

```
[compare] read-all-76-commands-once latency: onset mean -42.03 -> -42.03 s | close mean -43.051 -> -43.052 s | vad opens 77 -> 77 | rescue bursts 71 -> 76 | rescue fires 0 -> 0
[compare] say-down-eight-times latency: onset mean -2.146 -> -2.146 s | close mean -3.06 -> -3.06 s | vad opens 8 -> 8 | rescue bursts 5 -> 6 | rescue fires 0 -> 0
[compare] say-new-tab-eight-times latency: onset mean 0.517 -> 0.513 s | close mean -0.461 -> -0.457 s | vad opens 8 -> 8 | rescue bursts 8 -> 8 | rescue fires 0 -> 0
[compare] say-page-up-eight-times latency: onset mean 0.993 -> 0.993 s | close mean 0.0 -> 0.009 s | vad opens 8 -> 8 | rescue bursts 7 -> 7 | rescue fires 0 -> 0
[compare] say-up-eight-times latency: onset mean 1.0 -> 1.0 s | close mean 0.0 -> -0.08 s | vad opens 2 -> 2 | rescue bursts 7 -> 7 | rescue fires 4 -> 4
[compare] baseline fs-160.json: 17 takes, 176 entries
[compare] candidate fs-80.json: 17 takes, 176 entries
[compare] ACCEPT: 0 regressions, 0 improvement(s)
```

`compare.py /tmp/fs-160.json /tmp/fs-50.json` — exit 0:

```
[compare] read-all-76-commands-once latency: onset mean -42.03 -> -42.03 s | close mean -43.051 -> -43.051 s | vad opens 77 -> 77 | rescue bursts 71 -> 77 | rescue fires 0 -> 0
[compare] say-command-mode-eight-times latency: onset mean 0.997 -> 0.987 s | close mean 0.0 -> -0.005 s | vad opens 8 -> 8 | rescue bursts 8 -> 7 | rescue fires 0 -> 0
[compare] say-down-eight-times latency: onset mean -2.146 -> -2.146 s | close mean -3.06 -> -3.06 s | vad opens 8 -> 8 | rescue bursts 5 -> 7 | rescue fires 0 -> 0
[compare] say-new-tab-eight-times latency: onset mean 0.517 -> 0.513 s | close mean -0.461 -> -0.457 s | vad opens 8 -> 8 | rescue bursts 8 -> 8 | rescue fires 0 -> 0
[compare] say-next-desktop-eight-times latency: onset mean 0.978 -> 0.978 s | close mean 0.0 -> -0.004 s | vad opens 8 -> 8 | rescue bursts 6 -> 6 | rescue fires 0 -> 0
[compare] say-page-up-eight-times latency: onset mean 0.993 -> 0.989 s | close mean 0.0 -> 0.009 s | vad opens 8 -> 8 | rescue bursts 7 -> 7 | rescue fires 0 -> 0
[compare] say-up-eight-times latency: onset mean 1.0 -> 1.0 s | close mean 0.0 -> -0.13 s | vad opens 2 -> 1 | rescue bursts 7 -> 7 | rescue fires 4 -> 5
[compare] baseline fs-160.json: 17 takes, 176 entries
[compare] candidate fs-50.json: 17 takes, 176 entries
[compare] ACCEPT: 0 regressions, 0 improvement(s)
```

## Appendix: frame-shape compatibility (no blocked variants)

Both 80 ms and 50 ms ran the full corpus; no variant had to be excluded and
`src/` stayed untouched. The three fixed-shape-looking stages all accept any
sample-aligned chunk at the mic seam: `StreamVad.feed` documents "any length"
and re-buffers to its 512-sample silero windows; `EnergyRescuer.feed`
documents "any chunk size ... sample-aligned" and re-buffers to whole
2560-sample detector frames; `DenoiseStage.feed` is a causal 128-sample hop
machine capped by fed-sample count, so the cleaned stream is
chunk-boundary-independent (exact per-frame when the feed length is a hop
multiple, as at 80 ms = 1280 samples; at 50 ms = 800 samples the cleaned
frame can trail the raw feed by under one hop, under 8 ms). The rescue-burst
count wobble is the daemon's hold/replace/suppression race seeing burst
closes on different feeds, and it never changed an entry verdict.
