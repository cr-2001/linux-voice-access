# voicectl eval recording system

Record ONE wav per numbered line: 16 kHz mono s16le, start ~1 s
before speaking, end ~1 s after. Save as the printed id under
tests/audio/recordings/wavs/. Do not edit generated sheets - change the
inputs and re-run tests/bench/make_scripts.py.

# Deep sheet: `previous desktop`

 1. [rep] Repeat 5 times, ~1.5 s silence between
    -> previous_desktop_rep_t1.wav

 2. [rep] Repeat 5 times, ~1.5 s silence between
    -> previous_desktop_rep_t2.wav

 3. [rep] Repeat 5 times, ~1.5 s silence between
    -> previous_desktop_rep_t3.wav

 4. [quiet] Quiet level (half volume), repeat 3 times
    -> previous_desktop_quiet_t1.wav

 5. [quiet] Quiet level (half volume), repeat 3 times
    -> previous_desktop_quiet_t2.wav

 6. [whisper] Whisper 3 times as if not to wake the house
    -> previous_desktop_whisper_t1.wav

 7. [whisper] Whisper 3 times as if not to wake the house
    -> previous_desktop_whisper_t2.wav

 8. [attack] Press a key, speak the word IMMEDIATELY after the click, 3 times
    -> previous_desktop_attack_t1.wav

 9. [attack] Press a key, speak the word IMMEDIATELY after the click, 3 times
    -> previous_desktop_attack_t2.wav

10. [offmic] Arm's length off-mic, repeat 3 times
    -> previous_desktop_offmic_t1.wav

11. [offmic] Arm's length off-mic, repeat 3 times
    -> previous_desktop_offmic_t2.wav

