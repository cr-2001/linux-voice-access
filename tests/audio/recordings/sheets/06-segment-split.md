# voicectl eval recording system

Record ONE wav per numbered line: 16 kHz mono s16le, start ~1 s
before speaking, end ~1 s after. Save as the printed id under
tests/audio/recordings/wavs/. Do not edit generated sheets - change the
inputs and re-run tests/bench/make_scripts.py.

# Segment split (back-to-back commands)

Speak the two commands as a pair with the named gap between
them; five pairs per recording, ~3 s between pairs. These
rows FAIL if the two words merge into one segment.

 1. pair `up` ... `down` gap ~200 ms, x5 pairs
    -> split_up_down_200_t1.wav

 2. pair `up` ... `down` gap ~200 ms, x5 pairs
    -> split_up_down_200_t2.wav

 3. pair `up` ... `down` gap ~400 ms, x5 pairs
    -> split_up_down_400_t1.wav

 4. pair `up` ... `down` gap ~400 ms, x5 pairs
    -> split_up_down_400_t2.wav

 5. pair `up` ... `down` gap ~800 ms, x5 pairs
    -> split_up_down_800_t1.wav

 6. pair `up` ... `down` gap ~800 ms, x5 pairs
    -> split_up_down_800_t2.wav

 7. pair `left` ... `right` gap ~200 ms, x5 pairs
    -> split_left_right_200_t1.wav

 8. pair `left` ... `right` gap ~200 ms, x5 pairs
    -> split_left_right_200_t2.wav

 9. pair `left` ... `right` gap ~400 ms, x5 pairs
    -> split_left_right_400_t1.wav

10. pair `left` ... `right` gap ~400 ms, x5 pairs
    -> split_left_right_400_t2.wav

11. pair `left` ... `right` gap ~800 ms, x5 pairs
    -> split_left_right_800_t1.wav

12. pair `left` ... `right` gap ~800 ms, x5 pairs
    -> split_left_right_800_t2.wav

13. pair `page up` ... `page down` gap ~200 ms, x5 pairs
    -> split_page_up_page_down_200_t1.wav

14. pair `page up` ... `page down` gap ~200 ms, x5 pairs
    -> split_page_up_page_down_200_t2.wav

15. pair `page up` ... `page down` gap ~400 ms, x5 pairs
    -> split_page_up_page_down_400_t1.wav

16. pair `page up` ... `page down` gap ~400 ms, x5 pairs
    -> split_page_up_page_down_400_t2.wav

17. pair `page up` ... `page down` gap ~800 ms, x5 pairs
    -> split_page_up_page_down_800_t1.wav

18. pair `page up` ... `page down` gap ~800 ms, x5 pairs
    -> split_page_up_page_down_800_t2.wav

19. pair `volume up` ... `volume down` gap ~200 ms, x5 pairs
    -> split_volume_up_volume_down_200_t1.wav

20. pair `volume up` ... `volume down` gap ~200 ms, x5 pairs
    -> split_volume_up_volume_down_200_t2.wav

21. pair `volume up` ... `volume down` gap ~400 ms, x5 pairs
    -> split_volume_up_volume_down_400_t1.wav

22. pair `volume up` ... `volume down` gap ~400 ms, x5 pairs
    -> split_volume_up_volume_down_400_t2.wav

23. pair `volume up` ... `volume down` gap ~800 ms, x5 pairs
    -> split_volume_up_volume_down_800_t1.wav

24. pair `volume up` ... `volume down` gap ~800 ms, x5 pairs
    -> split_volume_up_volume_down_800_t2.wav

