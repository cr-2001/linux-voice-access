# voicectl eval recording sheet

Each sheet = ONE continuous recording: 16 kHz mono s16le, start
~1 s before speaking, end ~1 s after. Save it in
tests/audio/recordings/wavs/ under the name printed at the bottom.
Do not edit generated sheets - change the inputs and re-run
tests/bench/make_scripts.py.

# Back-to-back pairs

RECORD ONE CONTINUOUS WAV (say-command-pairs-across-tiny-gaps.wav).
Speak each pair once at the stated gap (approximate -
the real gaps are measured afterwards); ~3 s
between pairs.

 1. gap ~200 ms: `up` ... `down`
 2. gap ~200 ms: `left` ... `right`
 3. gap ~200 ms: `page up` ... `page down`
 4. gap ~200 ms: `volume up` ... `volume down`
 5. gap ~400 ms: `up` ... `down`
 6. gap ~400 ms: `left` ... `right`
 7. gap ~400 ms: `page up` ... `page down`
 8. gap ~400 ms: `volume up` ... `volume down`
 9. gap ~800 ms: `up` ... `down`
10. gap ~800 ms: `left` ... `right`
11. gap ~800 ms: `page up` ... `page down`
12. gap ~800 ms: `volume up` ... `volume down`

    -> save as say-command-pairs-across-tiny-gaps.wav
