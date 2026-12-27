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
import subprocess
import sys
import wave
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "4")  # AGENTS.md host rule: stay off the LLM server

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sidecar import read_sidecar, write_sidecar  # noqa: E402
from linux_voice_access.grammar import normalize  # noqa: E402
from linux_voice_access.stt.engines import SAMPLE_RATE  # noqa: E402

# Function words that cannot anchor a span: "the" as an anchor matches every
# segment, so only content words may open or close one.
STOP_WORDS = {
    "the",
    "a",
    "an",
    "and",
    "or",
    "of",
    "to",
    "in",
    "on",
    "at",
    "for",
    "with",
    "my",
    "it",
    "is",
    "was",
    "so",
    "by",
}


def production_stream(wav: Path) -> tuple[bytearray, list]:
    """(clean stream, SegmentBounds in it) from the daemon's live
    pipeline: cleanup stage -> StreamVad built through the SAME config
    accessors the daemon main uses (linux_voice_access.segmentation), so threshold,
    min-speech floor, preroll and the dynamic end-silence policy all
    carry the owner's live tuning. Bounds are SegmentBounds
    padded_start/padded_end - the
    padded slice positions actually handed to the gate and dictation
    decoders, in samples of the cleaned stream."""
    import numpy as np
    from linux_voice_access.denoise import FRAME, DenoiseStage
    from linux_voice_access.segmentation import (
        segmentation_windows_config,
        segmentation_min_speech_duration,
        segmentation_preroll_s,
        segmentation_vad_threshold,
    )
    from linux_voice_access.vad import StreamVad

    with wave.open(str(wav), "rb") as fh:
        assert (fh.getframerate(), fh.getnchannels(), fh.getsampwidth()) == (SAMPLE_RATE, 1, 2), (
            f"{wav.name} must be 16 kHz mono s16le"
        )
        pcm = fh.readframes(fh.getnframes())
    short, long_s, after = segmentation_windows_config()
    vad = StreamVad(
        threshold=segmentation_vad_threshold(),
        min_speech_duration=segmentation_min_speech_duration(),
        end_silence_short_s=short,
        end_silence_long_s=long_s,
        long_after_s=after,
        preroll_s=segmentation_preroll_s(),
    )
    st = None
    from linux_voice_access.daemon import denoise_config

    if denoise_config(None)[0]:  # mirror the daemon: stage only if [denoise].enabled
        st = DenoiseStage()
    clean = bytearray()
    bounds = []
    for i in range(0, len(pcm), FRAME * 2):
        frame = np.frombuffer(pcm[i : i + FRAME * 2], dtype=np.int16)
        cleaned = st.feed(frame) if st is not None else frame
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
    return [
        (
            b.padded_start / SAMPLE_RATE,
            b.padded_end / SAMPLE_RATE,
            bytes(clean[b.padded_start * 2 : b.padded_end * 2]),
        )
        for b in bounds
    ]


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

    def words(text: str) -> list[str]:
        return normalize(text).split()

    def anchors(want: list[str], part: slice) -> set[str]:
        picked = {w for w in want[part] if w not in STOP_WORDS}
        return picked or set(want[part][:2])

    starts: list[int | None] = []
    cur = 0
    for ent in entries:
        want = words(ent["text"] or "")
        head = anchors(want, slice(0, 4))
        start = next(
            (wi for wi in range(cur, len(texts)) if want and head & set(words(texts[wi]))), None
        )
        starts.append(start)
        if start is not None:
            cur = start + 1

    spans: list[tuple[int, int] | None] = []
    for i, (ent, start) in enumerate(zip(entries, starts, strict=True)):
        if start is None:
            spans.append(None)
            continue
        nxt = next((s for s in starts[i + 1 :] if s is not None), None)
        window_end = (nxt - 1) if nxt is not None else len(texts) - 1
        tail = anchors(words(ent["text"] or ""), slice(-4, None))
        end = start
        for wi in range(start, window_end + 1):
            if tail & set(words(texts[wi])):
                end = wi
        spans.append((start, end))
    return spans


def find_wav(sidecar: Path, audio_name: str) -> Path:
    for cand in (sidecar.parent.parent / "wavs" / audio_name, sidecar.parent / audio_name):
        if cand.is_file():
            return cand
    raise SystemExit(f"no wav found for {audio_name} (checked wavs/ beside {sidecar})")


def rescue_fired(gate, wav: Path):
    """The RESCUE lane seam, identical to tests/test_rescue.py: the clip
    framed in silence frames through EnergyRescuer, each candidate decoded
    and matched by the same production gate - the path quiet short words
    survive on."""
    import wave
    from linux_voice_access.rescue import FRAME_SAMPLES, EnergyRescuer

    with wave.open(str(wav), "rb") as fh:
        data = fh.readframes(fh.getnframes())
    n = FRAME_SAMPLES * 2
    r = EnergyRescuer()
    fired = None
    frames = [bytes(n)] * 16 + [data[i : i + n] for i in range(0, len(data), n)] + [bytes(n)] * 4
    for f in frames:
        c = r.feed(f)
        if c is not None:
            m = gate.matched_map_phrase(gate.routing_text(c.samples))  # candidates carry floats
            if m and fired is None:
                fired = m
    return fired


def score_manifest(manifest: Path) -> int:
    """Score every clip the manifest names, from tracked audio only.
    gate rows must fire their phrase on ONE production command-gate decode
    (the live map, live match rule), none rows must stay off, timing rows
    must carry complete onset/offset fields, take rows report the
    untracked recording's presence and sha drift. Exit 1 on any failure;
    a missing command gate is NEVER a skip (owner ruling 2026-12-27): the
    models are staged via scripts/fetch_models.sh (idempotent - every file
    already present is skipped, nothing is re-downloaded), the gate is
    rebuilt, and only a still-missing gate fails the run."""
    import json
    from linux_voice_access import daemon
    from linux_voice_access.grammar import load_map
    from linux_voice_access.stt.engines import (
        load_profile,
        decode_pcm_int16_to_float,
        models_dir,
    )

    rows = [json.loads(line) for line in manifest.read_text().splitlines() if line]
    gate_rows = [r for r in rows if r["lane"] in ("gate", "none", "rescue")]
    gate = (
        daemon.make_command_gate(load_profile(), load_map(daemon.exec_command_map_path(None)))
        if gate_rows
        else None
    )
    if gate is None and gate_rows:
        print(
            "[manifest] command gate unavailable at the resolved root "
            f"({models_dir()}) - staging models via scripts/fetch_models.sh"
        )
        subprocess.run(["bash", str(REPO / "scripts" / "fetch_models.sh")], check=False)
        gate = daemon.make_command_gate(
            load_profile(), load_map(daemon.exec_command_map_path(None))
        )
        if gate is None:
            print(
                f"[manifest] FAIL: command gate still unavailable at "
                f"{models_dir()} - fix the resolved models root "
                f"(LINUX_VOICE_ACCESS_MODELS / [stt].models_dir), never skip"
            )
            return 1
    fails = skipped = 0
    for r in rows:
        side = read_sidecar(REPO / r["expected"])
        wav = REPO / r["path"]
        if r["lane"] in ("gate", "none", "rescue"):
            want = None if r["lane"] == "none" else str(r["expect"]).removeprefix("command ")
            if r["lane"] == "rescue":
                fired = rescue_fired(gate, wav)
            else:
                clean, _ = production_stream(wav)
                text = gate.routing_text(decode_pcm_int16_to_float(bytes(clean)))
                fired = text if text in gate.phrases else None
            ok = fired == want
            gap = r.get("known_gap")
            if gap and not ok:
                ok = True
                label = f"{r['path']}: KNOWN GAP - {gap} (stays off)"
            elif gap and ok:
                label = f"{r['path']}: fired {fired!r} - known gap now PASSES, drop the marker"
            elif fired:
                label = f"{r['path']}: fired {fired!r}"
            else:
                label = f"{r['path']}: stays off"
        elif r["lane"] == "timing":
            missing = [
                i + 1
                for i, e in enumerate(side["expected"])
                if e.get("start_s") is None or e.get("end_s") is None
            ]
            ok = not missing
            label = (
                f"{r['path']}: timings complete"
                if ok
                else f"{r['path']}: entries without timings {missing}"
            )
        else:  # take: wav lives outside git (size rule); report presence
            want_sha = side.get("sha256")
            if not wav.is_file():
                ok = True
                label = f"{r['path']}: wav absent (untracked take)"
            elif want_sha and (got := hashlib.sha256(wav.read_bytes()).hexdigest()) != want_sha:
                ok, label = False, f"{r['path']}: sha drift {got[:12]} != {str(want_sha)[:12]}"
            else:
                ok, label = True, f"{r['path']}: wav present, sha ok"
        print(f"{'PASS' if ok else 'FAIL'}: {label}")
        if not ok:
            fails += 1
    print(
        f"[manifest] {len(rows)} rows, {len(rows) - fails - skipped} pass, "
        f"{fails} fail, {skipped} skip"
    )
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Fill start_s/end_s and sha256 in a paired expectation "
        "file, or score the whole tracked-clip manifest."
    )
    ap.add_argument("sidecar", type=Path, nargs="?", help="paired expectation .toml to fill")
    ap.add_argument(
        "--manifest",
        type=Path,
        help="score every row of tests/audio/recordings/manifest.jsonl instead of filling one file",
    )
    args = ap.parse_args()
    if args.manifest is not None:
        return score_manifest(args.manifest)
    if args.sidecar is None:
        ap.error("give a sidecar to fill or --manifest to score")

    doc = read_sidecar(args.sidecar)
    wav = find_wav(args.sidecar, doc["audio"])
    doc["sha256"] = hashlib.sha256(wav.read_bytes()).hexdigest()
    expected = doc["expected"]
    for ent in expected:
        ent["start_s"] = ent["end_s"] = None

    segs = production_segments(wav)
    from linux_voice_access.stt.engines import get_engine, decode_pcm_int16_to_float

    eng = get_engine("vosk")
    texts = [eng.transcribe((SAMPLE_RATE, decode_pcm_int16_to_float(buf))) for _, _, buf in segs]
    spans = dictation_spans(expected, texts)
    for ent, span in zip(expected, spans, strict=True):
        if span:
            ent["start_s"] = round(segs[span[0]][0], 3)
            ent["end_s"] = round(segs[span[1]][1], 3)
    untimed = [i + 1 for i, ent in enumerate(expected) if ent["start_s"] is None]
    print(f"{wav.name}: {len(segs)} segments, {len(expected)} entries")
    for k, t in enumerate(texts, 1):
        print(f"  segment {k}: {t}")
    for i, (ent, span) in enumerate(zip(expected, spans, strict=True), 1):
        where = f"segments {span[0] + 1}-{span[1] + 1}" if span else "NOT ATTRIBUTED"
        print(f"  entry {i}: {where:>16}  {ent['text']!r}")
    if untimed:
        print(f"  UNTIMED entries: {untimed}")
    write_sidecar(args.sidecar, doc)
    return 0 if not untimed else 1


if __name__ == "__main__":
    sys.exit(main())
