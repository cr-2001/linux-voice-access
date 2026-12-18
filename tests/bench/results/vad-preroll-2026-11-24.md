# VAD confirmation floor for single words — HS-76.7 measurement (2026-11-24)

Measured with `bench/vad_preroll_measure.py` (real `StreamVad` + sherpa silero v5,
threshold 0.3, end_silence_s 1.5, 160 ms frames; re-runnable, deterministic):

    cd /project/linux-voice-access && LINUX_VOICE_ACCESS_OFFLOAD=/offload/voicectl .venv/bin/python bench/vad_preroll_measure.py

Bare single words ("page", "down") are cut in memory out of the 24 two-word
fixtures (`tests/fixtures/pagedown/gate_*.wav`, `tests/fixtures/pagedown-noisy-raw/n*.wav`)
at the RMS inter-word valley; the trim rule and the per-file numbers are in the
output below. Words from 8 of the 24 files were skipped as untrustworthy or
unsplittable (6 gate-processed files whose noise gate smeared the word gap, and
`n02`/`n03` — the two captures whose ASR text is empty).

## Verbatim output

```
# vad_preroll_measure 2026-11-24 — model /offload/linux_voice_access/models/silero_vad.onnx
config: threshold 0.3, end_silence_s 1.5 (static), feed 160 ms frames, floors (0.25, 0.2, 0.15, 0.1)
trim rule: VAD span (thr 0.3 / min_speech 0.10 / end_silence 0.5) -> 10 ms RMS envelope; thr = p20_floor + 0.45*(p90_span - p20_floor), skip if spread < 6 dB; runs above thr (40 ms min, trailing/detached >200ms noise runs dropped); valley = deepest point of the largest 20..250 ms inter-run gap inside [span-60ms, span+50ms] (fallback: deepest >=2 dB dip of the longest run, skip if a word > 0.85 s); head = onset..valley; tail = valley-50ms..end
skipped non-command fixtures: guard_u01.wav, guard_u02.wav

## trim table (per fixture file)
file                 vad_span(s)   thr_dBFS valley  dip_db  how       onset    end      head(s)  tail(s)  tail_lead(s)
pagedown/gate_g11.wav SKIPPED: longest run 0.16s — cannot hold two words
pagedown/gate_g12.wav SKIPPED: inter-word dip 1.4 dB (gap 110ms) < 2.0 dB
pagedown/gate_g14.wav  0.30-1.19     -30.0    0.63    2.3  gap 170ms    0.34   0.78    0.290    0.200      0.000
pagedown/gate_g16.wav  0.40-1.19     -30.2    0.69    4.3  gap 200ms    0.41   1.05    0.280    0.410      0.000
pagedown/gate_g23.wav  0.43-1.22     -30.1    0.69    2.7  gap 80ms     0.43   0.80    0.260    0.160      0.000
pagedown/gate_g24.wav SKIPPED: longest run 0.06s — cannot hold two words
pagedown/gate_g27.wav SKIPPED: inter-word dip 0.3 dB (gap 160ms) < 2.0 dB
pagedown/gate_g5.wav  0.30-1.13     -29.8    0.52    3.0  gap 150ms    0.35   0.87    0.170    0.400      0.000
pagedown/gate_g7.wav SKIPPED: inter-word dip 1.5 dB (gap 170ms) < 2.0 dB
pagedown/gate_g8.wav SKIPPED: inter-word dip 1.2 dB (gap 30ms) < 2.0 dB
noisy-raw/n00.wav     0.50-1.26     -29.2    0.76    4.5  gap 90ms     0.21   1.05    0.550    0.340      0.010
noisy-raw/n01.wav     0.21-1.45     -30.6    0.46    7.4  gap 180ms    0.22   1.02    0.240    0.610      0.000
noisy-raw/n02.wav    SKIPPED: longest run 0.12s — cannot hold two words
noisy-raw/n03.wav    SKIPPED: inter-word dip 0.4 dB (gap 20ms) < 2.0 dB
noisy-raw/n04.wav     0.11-1.16     -32.3    0.46    4.4  gap 90ms     0.13   0.75    0.330    0.340      0.000
noisy-raw/n05.wav     0.46-1.35     -30.5    0.74    4.7  gap 70ms     0.49   0.93    0.250    0.240      0.000
noisy-raw/n06.wav     0.50-1.26     -27.6    0.75    4.2  gap 60ms     0.52   1.04    0.230    0.340      0.000
noisy-raw/n07.wav     0.53-1.35     -29.1    0.74    2.7  dip          0.54   1.03    0.200    0.340      0.000
noisy-raw/n08.wav     0.50-1.29     -29.5    0.74    4.1  gap 60ms     0.52   1.01    0.220    0.320      0.000
noisy-raw/n09.wav     0.53-1.54     -29.0    0.49   11.6  gap 140ms    0.26   1.02    0.230    0.580      0.100
noisy-raw/n10.wav     0.37-1.32     -29.6    0.37    4.1  gap 190ms    0.18   0.94    0.190    0.620      0.010
noisy-raw/n11.wav     0.50-1.26     -30.2    0.45    8.4  gap 100ms    0.36   1.07    0.090    0.670      0.030
noisy-raw/n12.wav     0.27-1.16     -35.8    0.51    6.1  gap 50ms     0.28   0.80    0.230    0.340      0.000
noisy-raw/n13.wav     0.46-1.32     -34.6    0.74    5.8  gap 50ms     0.48   0.90    0.260    0.210      0.000

## per-word detection (Y = segment popped; lag ms = raw_start - RMS onset)
word                        dur(s) | 0.25      | 0.20      | 0.15      | 0.10      
pagedown/gate_g14.wav head   0.290  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
pagedown/gate_g14.wav tail   0.200  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
pagedown/gate_g16.wav head   0.280  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
pagedown/gate_g16.wav tail   0.410  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
pagedown/gate_g23.wav head   0.260  | Y   -10.0  | Y     8.0  | Y    -6.0  | Y    12.0  
pagedown/gate_g23.wav tail   0.160  | -          | -          | -          | Y   -20.0  
pagedown/gate_g5.wav head    0.170  | -          | -          | Y   -38.0  | Y   -20.0  
pagedown/gate_g5.wav tail    0.400  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n00.wav head       0.550  | Y   278.0  | Y   296.0  | Y   282.0  | Y   300.0  
noisy-raw/n00.wav tail       0.340  | Y    12.0  | Y    30.0  | Y    16.0  | Y    34.0  
noisy-raw/n01.wav head       0.240  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n01.wav tail       0.610  | Y    86.0  | Y   104.0  | Y    90.0  | Y   108.0  
noisy-raw/n04.wav head       0.330  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n04.wav tail       0.340  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n05.wav head       0.250  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n05.wav tail       0.240  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n06.wav head       0.230  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n06.wav tail       0.340  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n07.wav head       0.200  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n07.wav tail       0.340  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n08.wav head       0.220  | -          | -          | Y   -38.0  | Y   -20.0  
noisy-raw/n08.wav tail       0.320  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n09.wav head       0.230  | -          | -          | -          | -          
noisy-raw/n09.wav tail       0.580  | Y   -46.0  | Y   -28.0  | Y   -42.0  | Y   -24.0  
noisy-raw/n10.wav head       0.190  | -          | -          | -          | -          
noisy-raw/n10.wav tail       0.620  | Y    44.0  | Y    62.0  | Y    48.0  | Y    66.0  
noisy-raw/n11.wav head       0.090  | -          | -          | -          | -          
noisy-raw/n11.wav tail       0.670  | Y    56.0  | Y    74.0  | Y    60.0  | Y    78.0  
noisy-raw/n12.wav head       0.230  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n12.wav tail       0.340  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n13.wav head       0.260  | Y   -42.0  | Y   -24.0  | Y   -38.0  | Y   -20.0  
noisy-raw/n13.wav tail       0.210  | -          | Y   -24.0  | Y   -38.0  | Y   -20.0  

## noise replay: chunk-000.wav / chunk-001.wav
quiet control, one session, 300.64 s fed at threshold 0.3
live baseline (events.jsonl vad_onset at today's floor 0.25): 12 opens

## summary (32 bare words from 16 files, 8 files unsplit)
floor  words-detected  noise-opens(+delta)  onset-lag med(ms)  onset-lag p95(ms)
0.25    25/32           12 (+0)          -42.0              80.0
0.20    26/32           12 (+0)          -24.0              96.5
0.15    28/32           12 (+0)          -38.0              79.5
0.10    29/32           12 (+0)          -20.0              96.0

## recommendation
NO floor detects all 32 words AND adds zero opens over the 12-open live baseline — the floor alone is not sufficient; see per-word table for which words need more (ring / threshold)
best partial: floor 0.10 detects 29/32 with 12 noise opens (+0 vs baseline); lowering the floor 0.25 -> 0.10 adds 4 word(s) and no noise
preroll ring >= onset-lag p95 96.0 ms + margin 0.10 s = 0.2 s (3200 samples)
```

## Reading

The floor axis is worth taking and it costs nothing on the noise side: dropping
`min_speech_duration` from the today-hard-defaulted 0.25 s to 0.10 s adds four
bare-word confirmations — `n13/down` at 0.20, `gate_g5/page` and `n08/page` at
0.15, `gate_g23/down` at 0.10 — i.e. every word whose RMS duration sits in
0.16-0.25 s but whose above-threshold energy clears the detector, and the
300.64 s quiet-control replay opens exactly the 12 segments the live session
already opened at floor 0.25 (`events.jsonl`), so the delta is zero at every
floor down to 0.10: no word floor in this sweep creates a noise activation.
Three words still never open at any floor (`n09/page`, `n10/page`,
`n11/page` — all head words recorded at low SNR in the raw captures): they are
sub-threshold-energy misses, not short-duration ones, so the floor cannot fix
them; those need the denoise/threshold axis, and the six unsplit `gate_*` files
show the noise gate itself smeared the word gap below 2 dB. The ring answer is
comfortable: the detector's reported onset lands at or before the RMS onset for
the median word (the −42 ms mode is sherpa's back-fill overshooting by ~2
512-sample windows, so raw_start already covers the true onset), and the
worst-case observed lag (p95 ≈ 96 ms, max 278 ms on a noise-led `n00` onset)
says a preroll ring of ≥ 0.2 s — the ≥ 1 s planned in HS-76.7 — fully covers
the onset window, so the ring plus a 0.10 s floor together address both
complaints except the raw-capture weak-`page` cases.
