# voicectl eval recording system

Record ONE wav per numbered line: 16 kHz mono s16le, start ~1 s
before speaking, end ~1 s after. Save as the printed id under
tests/audio/recordings/wavs/. Do not edit generated sheets - change the
inputs and re-run tests/bench/make_scripts.py.

# Pause sweep (tail-time and pause-failure probes)

PAUSE_MS means: stop speaking for that long at every
'||' marker. Count it in your head; approximate is fine.

 1. pause 200 ms
    the toolbox is on the workbench || under the window || next to the paint cans
    -> pau_p200_t1.wav

 2. pause 200 ms
    the toolbox is on the workbench || under the window || next to the paint cans
    -> pau_p200_t2.wav

 3. pause 400 ms
    first preheat the oven to two hundred || then weigh the flour || sift it twice
    -> pau_p400_t1.wav

 4. pause 400 ms
    first preheat the oven to two hundred || then weigh the flour || sift it twice
    -> pau_p400_t2.wav

 5. pause 800 ms
    the repair costs four hundred in parts || the shop wants nine hundred || we will do it ourselves
    -> pau_p800_t1.wav

 6. pause 800 ms
    the repair costs four hundred in parts || the shop wants nine hundred || we will do it ourselves
    -> pau_p800_t2.wav

 7. pause 1500 ms  (this one SHOULD end the utterance)
    meet me at the station || i will bring the spare key || do not forget the tent
    -> pau_p1500_t1.wav

 8. pause 1500 ms  (this one SHOULD end the utterance)
    meet me at the station || i will bring the spare key || do not forget the tent
    -> pau_p1500_t2.wav

