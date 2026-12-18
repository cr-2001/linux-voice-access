#!/usr/bin/env python3
"""Fake pw-record for the audio-replay e2e.

Drop-in stand-in for pipewire's pw-record: Recorder.stream() spawns
`pw-record --rate=16000 --channels=1 <dest.wav>` and tails the growing file
(src/linux_voice_access/capture.py start()/frame()). This shim writes a correct s16le
16 kHz mono wav built by concatenating the E2E_AUDIO_DIR chunk wavs and
streams it at real time, so the daemon sees a byte-identical mic stream to
the recorded debug session.

Env:
  E2E_AUDIO_DIR   dir with chunk-*.wav to replay, in name order (required)
  E2E_PACE_S      seconds of audio per write burst (default 0.16 — the
                  Recorder frame length; smaller only costs syscalls)
  E2E_OFFSET      optional offset file (default $E2E_AUDIO_DIR/../offset):
                  the daemon's lock-guard can close and re-open the session
                  mid-stream; each shim instance RESUMES at the saved byte
                  offset so no audio is replayed or skipped. When the stream
                  is exhausted the shim writes "<E2E_OFFSET>.done" so the
                  harness can tell "audio over" from "daemon stuck".

SIGINT/SIGTERM exit 0 like the real tool. Unknown pw-record flags are
ignored; the single positional argument is the destination wav.
"""

import os
import signal
import struct
import sys
import time
from pathlib import Path
from wave import open as wopen

SAMPLE_RATE_HZ = 16000  # the e2e audio contract: 16 kHz mono s16le
S16LE_BYTES = 2


def pcm_frames(audio_dir: Path) -> bytes:
    out = bytearray()
    for w in sorted(audio_dir.glob("chunk-*.wav")):
        with wopen(str(w), "rb") as f:
            params = f.getparams()
            if (
                params.framerate != SAMPLE_RATE_HZ
                or params.nchannels != 1
                or params.sampwidth != S16LE_BYTES
            ):
                raise SystemExit(
                    f"e2e shim: {w} is not 16k mono s16le: "
                    f"{params.framerate}Hz {params.nchannels}ch "
                    f"{params.sampwidth}B"
                )
            out += f.readframes(params.nframes)
    if not out:
        raise SystemExit(f"e2e shim: no audio in {audio_dir}")
    return bytes(out)


def main() -> None:
    dest = None
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            dest = a
    if dest is None:
        raise SystemExit("e2e shim: no destination wav argument")
    audio_dir = os.environ.get("E2E_AUDIO_DIR")
    if not audio_dir or not Path(audio_dir).is_dir():
        raise SystemExit("e2e shim: E2E_AUDIO_DIR missing (dir of chunk-*.wav)")
    data = pcm_frames(Path(audio_dir))
    pace = float(os.environ.get("E2E_PACE_S", "0.16"))
    step = int(16000 * pace) * 2
    off_path = Path(os.environ.get("E2E_OFFSET") or Path(audio_dir).parent / "offset")
    start = 0
    if off_path.exists():
        start = int(off_path.read_text().strip() or 0)
    if start >= len(data):
        (Path(str(off_path) + ".done")).touch()
        print("e2e shim: stream already exhausted, holding open", file=sys.stderr)
        data = b""

    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    n = len(data)
    hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + n,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        16000,
        32000,
        2,
        16,
        b"data",
        n,
    )
    pos = start  # absolute offset into the full concatenated stream
    with open(dest, "wb", buffering=0) as f:
        f.write(hdr)
        deadline = time.monotonic()
        for off in range(0, n, step):
            chunk = data[off : off + step]
            f.write(chunk)
            pos = start + off + len(chunk)
            off_path.write_text(str(pos))
            deadline += pace
            delay = deadline - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                deadline = time.monotonic()  # fell behind: resync, never drop
        if data:
            (Path(str(off_path) + ".done")).touch()
        # The real pw-record runs until stopped; Recorder.stop() SIGINTs us.
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
