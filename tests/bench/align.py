#!/usr/bin/env python3
"""Fill start_s/end_s (and sha256) in a paired expectation file from the
recording's actual audio.

    align.py tests/audio/recordings/expected/say-down-eight-times.toml

The expectations decide WHAT must be said and in what order; this script
only measures WHEN each utterance happened. Timings here are descriptions
of the recording, never requirements on the speaker.

One path for every file, no positional shortcut: the daemon's OWN
live pipeline - DenoiseStage cleanup stream into StreamVad built
through the daemon's config accessors - produces the segments, and
production's OWN dictation decode (transcribe() on the same vosk
adapter the daemon dictates with) attributes every expected entry to
the segment span its text matches. A mishear here is a finding the
suite must show - the dictation path failing on quiet speech is
exactly what the corpus exists to catch - never something to route
around by trusting segment counts.
Grading (does each segment fire the expected command? is the dictation
text right?) stays the runner's job.
"""
from __future__ import annotations

import argparse
import hashlib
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
from voicectl.stt.engines import SAMPLE_RATE    # noqa: E402


def production_stream(wav: Path) -> tuple[bytearray, list]:
    """(clean stream, SegmentBounds in it) from the daemon's live
    pipeline: cleanup stage -> StreamVad built through the SAME config
    accessors the daemon main uses (voicectl.ptt), so threshold,
    min-speech floor, preroll and the dynamic end-silence policy all
    carry the owner's live tuning. Bounds are SegmentBounds lo/hi - the
    padded slice positions actually handed to the gate and dictation
    decoders, in samples of the cleaned stream."""
    import numpy as np
    from voicectl.denoise import FRAME, DenoiseStage
    from voicectl.ptt import (ptt_dynamic_config, ptt_end_silence_s,
                              ptt_min_speech_duration, ptt_preroll_s,
                              ptt_vad_threshold)
    from voicectl.vad import StreamVad
    with wave.open(str(wav), "rb") as fh:
        assert (fh.getframerate(), fh.getnchannels(), fh.getsampwidth()) \
            == (SAMPLE_RATE, 1, 2), f"{wav.name} must be 16 kHz mono s16le"
        pcm = fh.readframes(fh.getnframes())
    dyn, short, long_s, after = ptt_dynamic_config()
    vad = StreamVad(ptt_end_silence_s(),
                    threshold=ptt_vad_threshold(),
                    min_speech_duration=ptt_min_speech_duration(),
                    dynamic_end_silence=dyn,
                    end_silence_short_s=short,
                    end_silence_long_s=long_s,
                    long_after_s=after,
                    preroll_s=ptt_preroll_s())
    st = DenoiseStage()
    clean = bytearray()
    bounds: list = []
    for i in range(0, len(pcm), FRAME * 2):
        cleaned = st.feed(np.frombuffer(pcm[i:i + FRAME * 2], dtype=np.int16))
        chunk = np.asarray(cleaned, dtype=np.int16).astype("<i2").tobytes()
        clean.extend(chunk)
        vad.feed(chunk)
        bounds.extend(vad.bounds_out)  # parallels THIS feed's emissions
    vad.flush()
    bounds.extend(vad.bounds_out)
    return clean, bounds


def production_segments(wav: Path) -> list[tuple[float, float, bytes]]:
    """(start_s, end_s, int16 bytes) per emission of the daemon's live
    pipeline (production_stream), in seconds of the cleaned stream."""
    clean, bounds = production_stream(wav)
    return [(b.lo / SAMPLE_RATE, b.hi / SAMPLE_RATE,
             bytes(clean[b.lo * 2:b.hi * 2]))
            for b in bounds]


def dictation_spans(entries: list[dict], texts: list[str]) -> list[tuple[int, int] | None]:
    """Match each text expectation to the span of segments whose production
    dictation decode covers it, in two passes: each entry's START is the
    first segment (from the previous entry's start on) sharing an opening
    CONTENT word; the span then runs at most to the segment before the
    next entry's start, and ends at the LAST segment in that window
    sharing a closing content word. Content words only - "the" as an
    anchor matches every segment. The window is what makes paragraph
    spans work where repeated single commands stay tight: a tail word
    that also occurs mid-paragraph ("low over the field" ... "over the
    trees") cannot cut the span short, because the span may grow to the
    next entry's start."""
    STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "at",
            "for", "with", "my", "it", "is", "was", "so", "by"}

    def words(text: str) -> list[str]:
        return normalize(text).split()

    def anchors(want: list[str], part: slice) -> set[str]:
        picked = {w for w in want[part] if w not in STOP}
        return picked or set(want[part][:2])

    starts: list[int | None] = []
    cur = 0
    for ent in entries:
        want = words(ent["text"] or "")
        head = anchors(want, slice(0, 4))
        start = next((wi for wi in range(cur, len(texts))
                      if want and head & set(words(texts[wi]))), None)
        starts.append(start)
        if start is not None:
            cur = start + 1

    spans: list[tuple[int, int] | None] = []
    for i, (ent, start) in enumerate(zip(entries, starts)):
        if start is None:
            spans.append(None)
            continue
        nxt = next((s for s in starts[i + 1:] if s is not None), None)
        window_end = (nxt - 1) if nxt is not None else len(texts) - 1
        tail = anchors(words(ent["text"] or ""), slice(-4, None))
        end = start
        for wi in range(start, window_end + 1):
            if tail & set(words(texts[wi])):
                end = wi
        spans.append((start, end))
    return spans


def find_wav(sidecar: Path, audio_name: str) -> Path:
    for cand in (sidecar.parent.parent / "wavs" / audio_name,
                 sidecar.parent / audio_name):
        if cand.is_file():
            return cand
    raise SystemExit(f"no wav found for {audio_name} (checked wavs/ beside {sidecar})")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Fill start_s/end_s and sha256 in a paired expectation file.")
    ap.add_argument("sidecar", type=Path, help="paired expectation .toml to fill")
    args = ap.parse_args()

    doc = read_sidecar(args.sidecar)
    wav = find_wav(args.sidecar, doc["audio"])
    doc["sha256"] = hashlib.sha256(wav.read_bytes()).hexdigest()
    expected = doc["expected"]
    for ent in expected:
        ent["start_s"] = ent["end_s"] = None

    segs = production_segments(wav)
    from voicectl.stt.engines import get_engine, pcm_float
    eng = get_engine("vosk")
    texts = [eng.transcribe((SAMPLE_RATE, pcm_float(buf))) for _, _, buf in segs]
    spans = dictation_spans(expected, texts)
    for ent, span in zip(expected, spans):
        if span:
            ent["start_s"] = round(segs[span[0]][0], 3)
            ent["end_s"] = round(segs[span[1]][1], 3)
    untimed = [i + 1 for i, ent in enumerate(expected)
               if ent["start_s"] is None]
    print(f"{wav.name}: {len(segs)} segments, {len(expected)} entries")
    for k, t in enumerate(texts, 1):
        print(f"  segment {k}: {t}")
    for i, (ent, span) in enumerate(zip(expected, spans), 1):
        where = f"segments {span[0] + 1}-{span[1] + 1}" if span else "NOT ATTRIBUTED"
        print(f"  entry {i}: {where:>16}  {ent['text']!r}")
    if untimed:
        print(f"  UNTIMED entries: {untimed}")
    write_sidecar(args.sidecar, doc)
    return 0 if not untimed else 1


if __name__ == "__main__":
    sys.exit(main())
