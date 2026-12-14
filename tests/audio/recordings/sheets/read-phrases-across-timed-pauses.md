# voicectl eval recording sheet

Each sheet = ONE continuous recording: 16 kHz mono s16le, start
~1 s before speaking, end ~1 s after. Save it in
tests/audio/recordings/wavs/ under the name printed at the bottom.
Do not edit generated sheets - change the inputs and re-run
tests/bench/make_scripts.py.

# Pause marks

RECORD ONE CONTINUOUS WAV (read-phrases-across-timed-pauses.wav). At every '||'
marker stop speaking for the block's stated time -
approximate: the real pauses are measured from the
recording afterwards.

 1. pause 200 ms
    the toolbox is on the workbench || under the window || next to the paint cans

 2. pause 400 ms
    first preheat the oven to two hundred || then weigh the flour || sift it twice

 3. pause 800 ms
    the repair costs four hundred in parts || the shop wants nine hundred || we will do it ourselves

 4. pause 1500 ms  (predicted to end the utterance)
    meet me at the station || i will bring the spare key || do not forget the tent

    -> save as read-phrases-across-timed-pauses.wav
