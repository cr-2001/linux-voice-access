#!/usr/bin/env python3
"""Gate probe: run the daemon's exact command-gate call on one wav.

usage: scripts/probe_gate.py <segment.wav>   (run from the repo root)
Prints the phrase the vosk gate would route this audio to, or '' (miss).
"""

import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, "src")
from linux_voice_access.commandgate import CommandGate
from linux_voice_access.grammar import load_map
from linux_voice_access.stt.engines import Profile, get_engine

with wave.open(sys.argv[1]) as w:
    samples = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
cmap = load_map(Path("grammar/commands.toml"))
gate = CommandGate(get_engine("vosk", Profile()), cmap.phrases())
print(repr(gate.routing_text(samples.tolist())))
