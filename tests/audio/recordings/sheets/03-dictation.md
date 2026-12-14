# voicectl eval recording system

Record ONE wav per numbered line: 16 kHz mono s16le, start ~1 s
before speaking, end ~1 s after. Save as the printed id under
tests/audio/recordings/wavs/. Do not edit generated sheets - change the
inputs and re-run tests/bench/make_scripts.py.

# Dictation paragraphs (transcript mode)

One recording per paragraph per take; pause only at
commas and periods.

 1. dict_d-nature_t1:

    The morning fog sat low over the field behind the garage, and three herons walked the ditch edge like they owned it. I watched from the kitchen window with the coffee going cold in my hand, thinking about nothing in particular, when the dog stood up all at once and barked twice, sharp and sudden, and the birds lifted off in a slow grey line over the trees.

 2. dict_d-nature_t2:

    The morning fog sat low over the field behind the garage, and three herons walked the ditch edge like they owned it. I watched from the kitchen window with the coffee going cold in my hand, thinking about nothing in particular, when the dog stood up all at once and barked twice, sharp and sudden, and the birds lifted off in a slow grey line over the trees.

 3. dict_d-system_t1:

    Rebuilt the file server last night. Moved the backups onto their own btrfs subvolume so the snapshots are separate from the working tree, pinned the sync job to four cores with taskset so the gpu box keeps its headroom, and swapped the schedule to four in the morning. First restore test this morning came back clean: the archive mounted, the checksums matched, and the drill finished before the kettle boiled.

 4. dict_d-system_t2:

    Rebuilt the file server last night. Moved the backups onto their own btrfs subvolume so the snapshots are separate from the working tree, pinned the sync job to four cores with taskset so the gpu box keeps its headroom, and swapped the schedule to four in the morning. First restore test this morning came back clean: the archive mounted, the checksums matched, and the drill finished before the kettle boiled.

 5. dict_d-week_t1:

    Tuesday went sideways. The dentist appointment moved to Thursday because the insurance paperwork never arrived, the plumber wants two hundred for a job the website quotes at ninety, and I still owe the library three books. On the other hand the tomatoes finally came in, the neighbor borrowed the ladder and returned it with a new foot, and the repaired chair holds my weight fine, so by five the ledger looked about even.

 6. dict_d-week_t2:

    Tuesday went sideways. The dentist appointment moved to Thursday because the insurance paperwork never arrived, the plumber wants two hundred for a job the website quotes at ninety, and I still owe the library three books. On the other hand the tomatoes finally came in, the neighbor borrowed the ladder and returned it with a new foot, and the repaired chair holds my weight fine, so by five the ledger looked about even.

