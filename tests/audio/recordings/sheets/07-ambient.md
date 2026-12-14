# voicectl eval recording system

Record ONE wav per numbered line: 16 kHz mono s16le, start ~1 s
before speaking, end ~1 s after. Save as the printed id under
tests/audio/recordings/wavs/. Do not edit generated sheets - change the
inputs and re-run tests/bench/make_scripts.py.

# Ambient captures (false-activation probes)

No speech at all. Zero command activations expected.

 1. sit normally silent; leave the room if you must - record 300 s
    -> amb_quiet-room.wav

 2. type at your desk as you normally work - record 180 s
    -> amb_typing.wav

 3. tv or fan noise at comfortable room volume - record 180 s
    -> amb_tv-fan.wav

