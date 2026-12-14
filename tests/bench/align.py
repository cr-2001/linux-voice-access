#!/usr/bin/env python3
"""Fill start_s/end_s (and sha256) in a paired expectation file from the
recording's actual audio, using vosk word timestamps.

    align.py tests/audio/recordings/expected/say-down-eight-times.toml

The expectations decide WHICH words must appear and in what order; this
script only measures WHEN each happened. An entry gets times only when all
its words matched in sequence; unmatched entries keep null times and are
reported, along with any heard word no entry claimed (that is what a false
activation or a merge looks like from the audio side). Timings here are
descriptions of the recording, never requirements on the speaker.

One-off word timestamps come from vosk's open-vocabulary decode (the
aligner must see what was said, including words that are not commands);
grading through the command grammar stays the runner's job.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import wave
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "4")  # AGENTS.md host rule: stay off the LLM server

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sidecar import read_sidecar, write_sidecar  # noqa: E402
from voicectl.grammar import normalize          # noqa: E402
from voicectl.stt.engines import resolve_offload  # noqa: E402

CHUNK = 16000  # 1 s of s16le @ 16 kHz


def heard_words(wav: Path) -> list[tuple[str, float, float]]:
    """(word, start_s, end_s) for every word vosk hears in the file.
    Word timestamps arrive on each streaming result (and the final tail),
    so every result json is harvested, not just the last one."""
    from vosk import KaldiRecognizer, Model, SetLogLevel
    SetLogLevel(-1)
    mdir = resolve_offload() / "models/vosk-model-small-en-us-0.15"
    rec = KaldiRecognizer(Model(str(mdir)), 16000)
    rec.SetWords(True)
    found: list[tuple[str, float, float]] = []

    def harvest(js: str) -> None:
        for w in json.loads(js).get("result", []):
            found.append((normalize(w["word"]), w["start"], w["end"]))

    with wave.open(str(wav), "rb") as fh:
        assert (fh.getframerate(), fh.getnchannels(), fh.getsampwidth()) \
            == (16000, 1, 2), f"{wav.name} must be 16 kHz mono s16le"
        while data := fh.readframes(CHUNK):
            rv = rec.AcceptWaveform(data)
            if isinstance(rv, str):
                harvest(rv)
        harvest(rec.FinalResult())
    return found


def align_entries(expected: list[dict], words: list[tuple[str, float, float]]):
    """Greedily walk the heard word sequence once per expectation file.
    Returns (matched entry indices in order, leftover words)."""
    pos = 0
    matched: list[tuple[int, float, float]] = []
    consumed: set[int] = set()
    for i, ent in enumerate(expected):
        want = normalize(ent["text"]).split()
        start = None
        j = pos
        for w_i, word in enumerate(want):
            while j < len(words) and words[j][0] != word:
                j += 1
            if j >= len(words):
                pos = j
                break
            consumed.add(j)
            if w_i == 0:
                start = words[j][1]
            j += 1
        else:
            if start is not None:
                matched.append((i, start, words[j - 1][2]))
            pos = j
    leftover = [w for k, w in enumerate(words) if k not in consumed]
    return matched, leftover


def find_wav(sidecar: Path, audio_name: str) -> Path:
    for cand in (sidecar.parent.parent / "wavs" / audio_name,
                 sidecar.parent / audio_name):
        if cand.is_file():
            return cand
    raise SystemExit(f"no wav found for {audio_name} (checked wavs/ beside {sidecar})")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Fill start_s/end_s and sha256 in a paired expectation file.")
    ap.add_argument("sidecar", type=Path, help="paired expectation .json to fill")
    args = ap.parse_args()

    doc = read_sidecar(args.sidecar)
    wav = find_wav(args.sidecar, doc["audio"])
    doc["sha256"] = hashlib.sha256(wav.read_bytes()).hexdigest()

    words = heard_words(wav)
    matched, leftover = align_entries(doc["expected"], words)
    for ent in doc["expected"]:
        ent["start_s"] = ent["end_s"] = None
    for i, start, end in matched:
        doc["expected"][i]["start_s"] = round(start, 3)
        doc["expected"][i]["end_s"] = round(end, 3)
    write_sidecar(args.sidecar, doc)

    print(f"{wav.name}: {len(words)} words heard, "
          f"{len(matched)}/{len(doc['expected'])} entries timed")
    for i, start, end in matched:
        print(f"  entry {i + 1}: {start:6.2f}s - {end:6.2f}s  {doc['expected'][i]['text']}")
    untimed = [i + 1 for i in range(len(doc["expected"]))
               if doc["expected"][i]["start_s"] is None]
    if untimed:
        print(f"  UNMATCHED entries (word not heard in order): {untimed}")
    if leftover:
        print("  extra words heard: " + ", ".join(f"{w}@{s:.2f}" for w, s, _ in leftover))
    return 0 if not untimed and not leftover else 1


if __name__ == "__main__":
    sys.exit(main())
