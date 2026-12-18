# linux-voice-access eval recording sheet

Each sheet = ONE continuous recording: 16 kHz mono s16le, start
~1 s before speaking, end ~1 s after. Save it in
tests/audio/recordings/wavs/ under the name printed at the bottom.
Do not edit generated sheets - change the inputs and re-run
tests/bench/make_scripts.py.

# Dictation paragraphs

RECORD ONE CONTINUOUS WAV (read-dictation-paragraphs.wav). Read each
paragraph straight through; leave ~3 s between them;
pause only at commas and periods.

 1. d-nature:

    The morning fog sat low over the field behind the garage, and three herons walked the ditch edge like they owned it. I watched from the kitchen window with the coffee going cold in my hand, thinking about nothing in particular, when the dog stood up all at once and barked twice, sharp and sudden, and the birds lifted off in a slow grey line over the trees.

 2. d-system:

    Rebuilt the file server last night. Moved the backups onto their own btrfs subvolume so the snapshots are separate from the working tree, pinned the sync job to four cores with taskset so the gpu box keeps its headroom, and swapped the schedule to four in the morning. First restore test this morning came back clean: the archive mounted, the checksums matched, and the drill finished before the kettle boiled.

 3. d-week:

    Tuesday went sideways. The dentist appointment moved to Thursday because the insurance paperwork never arrived, the plumber wants two hundred for a job the website quotes at ninety, and I still owe the library three books. On the other hand the tomatoes finally came in, the neighbor borrowed the ladder and returned it with a new foot, and the repaired chair holds my weight fine, so by five the ledger looked about even.

    -> save as read-dictation-paragraphs.wav
