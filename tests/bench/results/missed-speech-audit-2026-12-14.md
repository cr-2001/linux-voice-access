# Missed-speech audit on the owner's page-down capture — 2026-12-14

VS-11 acceptance artifact: the audit tool (`linux_voice_access.missed_speech_audit`)
replays the debug-capture WAV through the production
`linux_voice_access.rescue.EnergyRescuer` (p20 floor + SNR margin) instead of the
retired fixed `-45 dBFS` peak detector. Claim under test: on a mic whose
noise floor sits near `-40 dBFS`, the fixed threshold read the whole
capture as one covered peak; the floor-relative detector separates the
missed words.

Command:

    .venv/bin/python -m linux_voice_access.missed_speech_audit debug-captures/session-20261124T203048

Output (2026-12-14, `--snr-db` default 8.0, `--min-dur` default 0.15):

    session: debug-captures/session-20261124T203048
    frames=568320 chunks=1 bursts=11 covered=1 candidates=10 late_onsets=0 malformed_event_lines=0
    note: detector: production EnergyRescuer (p20 floor + 8.0 dB margin, speech-mode latch OFF)
    note: final tracked noise floor: -40.3 dBFS
         class late   start_s     end_s  dur_s floor_db  onset_ms  start_sample  end_sample
     CANDIDATE    -     23.36     24.32   0.96    -40.3    -21484        373760      389120
     CANDIDATE    -     20.64     21.28   0.64    -40.4    -18764        330240      340480
     CANDIDATE    -     28.32     28.80   0.48    -40.1    -26444        453120      460800
     CANDIDATE    -      6.72      6.88   0.16    -40.6     -4844        107520      110080
     CANDIDATE    -      8.96      9.12   0.16    -39.9     -7084        143360      145920
     CANDIDATE    -     12.00     12.16   0.16    -40.2    -10124        192000      194560
     CANDIDATE    -     15.36     15.52   0.16    -40.4    -13484        245760      248320
     CANDIDATE    -     18.24     18.40   0.16    -40.4    -16364        291840      294400
     CANDIDATE    -     26.08     26.24   0.16    -40.2    -24204        417280      419840
     CANDIDATE    -     33.12     33.28   0.16    -40.0    -31244        529920      532480
       COVERED    -      1.76      2.08   0.32    -40.6      +116         28160       33280

Reading:

- The tracked floor (-40.3 dBFS) is 4.7 dB above the retired fixed
  threshold, so every sustained level in this capture exceeded -45 dBFS;
  the old detector could only merge them into one blanket peak.
- The word windows at ~8.96 s and ~15.36 s (and the burst at 28.32 s)
  match the missed-utterance times recorded in the page-down
  investigation; they rank as CANDIDATE because no VAD event covers them.
- The 1.76-2.08 s burst is COVERED with onset +116 ms: the first word of
  the session was heard. It is visible at all only because the replay
  primes the detector's 2 s warmup with the capture's own first seconds.
- Candidates are clues, not verdicts: thumps and notification blips rank
  too. The 0.16 s rows are one detector frame wide; confirm by ear using
  the start_sample/end_sample slice coordinates before concluding.
