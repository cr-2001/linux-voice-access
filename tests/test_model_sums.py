#!/usr/bin/env python
"""The model-download sha256 audit scripts/model_sums.py, headless.

Run: python tests/test_model_sums.py (fake files, no network, no downloads).
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import model_sums  # noqa: E402 - bench module, not a package

REPO = Path(__file__).resolve().parents[1]
CHECKER = REPO / "scripts" / "model_sums.py"
SHIPPED_SUMS = REPO / "models" / "SHA256SUMS"
STAGED = {  # the download basenames scripts/fetch_models.sh publishes
    "silero_vad.onnx",
    "vosk-model-small-en-us-0.15.zip",
    "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2",
    "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
    "sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming.tar.bz2",
}


def errmsg(fn, *a, **kw) -> str:
    """Message of the ValueError fn raises; '' on success or a wrong type,
    so message-content checks also pin the exception class."""
    try:
        fn(*a, **kw)
    except ValueError as exc:
        return str(exc)
    except Exception:
        return ""
    return ""

def tmp_dir() -> Path:
    return Path(tempfile.mkdtemp())

def write_model(dirpath: Path, name: str, payload: bytes) -> Path:
    path = dirpath / name
    path.write_bytes(payload)
    return path

def digest_of(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()

def run_checker(sums: Path, *targets: Path) -> tuple[int, str]:
    """The real CLI, as scripts/fetch_models.sh calls it; combined output."""
    proc = subprocess.run([sys.executable, str(CHECKER), str(sums),
                           *(str(t) for t in targets)],
                          capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr

# --- 1. parse_pin ---------------------------------------------------------------

A = "a" * 64
B = "deadbeef" * 8

def test_parse_pin_accepts_sha256sum_lines_and_refuses_malformed_ones_with_their_line_number():
    assert (model_sums.parse_pin(f"{A}  silero_vad.onnx\n")
          == {"silero_vad.onnx": A}), ("sha256sum line parses")
    assert (model_sums.parse_pin(f"# header\n\n   \n{A}  a.bin\n"
                               f"# {B}  not-a-pin.bin\n{B} *b.bin\n")
          == {"a.bin": A, "b.bin": B}), ("comments and blank lines skipped")
    assert ("not-a-pin.bin" not in model_sums.parse_pin(
              f"# {B}  not-a-pin.bin\n{B} *b.bin\n")), ("binary-mode star is not part of the name")
    assert (model_sums.parse_pin(f"{A.upper()}  a.bin\n")["a.bin"] == A), ("uppercase digest normalised")

    for bad in ("not a hash line", f"{A[:63]}  a.bin\n", f"{A}  \n",
                f"{'z' * 64}  a.bin\n", f"{A}  a.bin  extra\n", f"{A}\n",
                "***  a.bin\n"):
        msg = errmsg(model_sums.parse_pin, bad)
        assert ("malformed pin line" in msg and "1" in msg), (f"malformed line refused: {bad.strip()[:28]!r}")

# --- 2. verify ------------------------------------------------------------------

def test_verify_passes_bytes_matching_their_pin_and_names_the_file_and_remedy_when_refusing_tampered_or_unpinned_models():
    d = tmp_dir()
    payload = b"onnx bytes, reviewed\n"
    model = write_model(d, "silero_vad.onnx", payload)
    pin = {model.name: digest_of(payload)}

    assert (model_sums.verify(model, pin) == digest_of(payload)), ("pinned bytes verify to their digest")

    tampered = write_model(d, "silero_vad.onnx", payload + b"# sneaky edit\n")
    msg = errmsg(model_sums.verify, tampered, pin)
    assert ("checksum mismatch" in msg), ("tampered model refused")
    assert ("silero_vad.onnx" in msg
          and digest_of(payload + b"# sneaky edit\n")[:12] in msg
          and digest_of(payload)[:12] in msg), ("the refusal names the file and both digest prefixes")
    assert ("VOICECTL_BLESS_SUMS" in msg), ("the refusal carries the blessing remedy")

    unpinned = write_model(d, "vosk-model-small-en-us-0.15.zip", payload)
    msg = errmsg(model_sums.verify, unpinned, pin)
    assert ("unpinned" in msg and "vosk-model-small-en-us-0.15.zip" in msg), ("an unpinned model names itself as unpinned")

    assert (model_sums.verify(write_model(tmp_dir(), "silero_vad.onnx", payload),
                            pin) == digest_of(payload)), ("the pin dict is keyed by basename, not by path")

    staged = write_model(d, "silero_vad.onnx.part", payload)
    assert (model_sums.verify(staged, pin) == digest_of(payload)), ("a .part target resolves to its published pin line")
    assert (model_sums.pin_name(Path("/x/models/silero_vad.onnx.part"))
          == "silero_vad.onnx"
          and model_sums.pin_name(Path("model.part.bz2")) == "model.part.bz2"), ("pin_name strips only the staging suffix")

# --- 3. streaming over chunk boundaries ----------------------------------------

def test_digesting_in_chunks_equals_hashlib_over_the_whole_file_and_still_catches_mismatch_past_the_first_chunk():
    d = tmp_dir()
    payload = bytes(range(256)) * (model_sums.CHUNK // 256 * 3 + 7) + b"tail"
    assert (len(payload) > model_sums.CHUNK), ("fixture is larger than one chunk")
    model = write_model(d, "big.tar.bz2", payload)
    pin = model_sums.parse_pin(f"{digest_of(payload)}  big.tar.bz2\n")
    assert (model_sums.verify(model, pin) == digest_of(payload)), ("chunked digest == hashlib over the whole file")
    wrong = write_model(d, "big.tar.bz2", payload + b"extra")
    assert ("checksum mismatch" in errmsg(model_sums.verify, wrong, pin)), ("mismatch still caught past the first chunk")

# --- 4. CLI exit codes ----------------------------------------------------------

def test_cli_exit_codes_separate_verified_mismatch_unreadable_and_unpinned_targets_and_name_the_file():
    d = tmp_dir()
    sums = d / "SHA256SUMS"
    good = write_model(d, "silero_vad.onnx", b"reviewed\n")
    sums.write_text(f"# pin file\n{digest_of(b'reviewed\n')}  silero_vad.onnx\n",
                    encoding="utf-8")

    code, out = run_checker(sums, good)
    assert (code == 0), ("verified exits 0")
    assert ("silero_vad.onnx" in out and digest_of(b"reviewed\n")[:12] in out
          and len(out.strip().splitlines()) == 1), ("verified line names the file + short digest")

    code, out = run_checker(sums, write_model(d, "silero_vad.onnx.part",
                                              b"reviewed\n"))
    assert (code == 0 and "silero_vad.onnx.part" in out), ("the fetcher's .part call exits 0 on the published pin")
    code, out = run_checker(sums, write_model(d, "silero_vad.onnx.part",
                                              b"substituted\n"))
    assert (code == 1 and "checksum mismatch" in out), ("the fetcher's .part call exits 1 on tampered bytes")

    code, out = run_checker(sums, write_model(d, "unlisted.bin", b"x\n"))
    assert (code == 3), ("unpinned exits 3")
    assert (out.strip() == "unpinned: unlisted.bin"), ("unpinned line says `unpinned: <basename>`")

    bad = write_model(d, "silero_vad.onnx", b"substituted\n")
    code, out = run_checker(sums, bad)
    assert (code == 1), ("mismatch exits 1")
    assert ("silero_vad.onnx" in out
          and digest_of(b"substituted\n")[:12] in out
          and digest_of(b"reviewed\n")[:12] in out), ("mismatch line names the file and both digest prefixes")

    code, out = run_checker(sums, bad, write_model(d, "unlisted.bin", b"x\n"))
    assert (code == 1), ("a mismatch outranks an unpinned target")

    code, out = run_checker(d / "no-such-SHA256SUMS", good)
    assert (code == 2), ("unreadable pin file exits 2")
    assert ("no-such-SHA256SUMS" in out), ("the broken-check message says which file is unreadable")

    broken = d / "BROKEN-SHA256SUMS"
    broken.write_text("0123  truncated.bin\n", encoding="utf-8")
    assert (run_checker(broken, good)[0] == 2), ("malformed pin file exits 2")

    unreadable = d / "unreadable"
    unreadable.mkdir()
    (unreadable / "silero_vad.onnx").mkdir()  # a pinned name that cannot be opened
    code, out = run_checker(sums, unreadable / "silero_vad.onnx")
    assert (code == 2), ("unreadable target exits 2")
    assert ("silero_vad.onnx" in out), ("the unreadable-target message names the file")

    usage = subprocess.run([sys.executable, str(CHECKER)],
                           capture_output=True, text=True)
    assert (usage.returncode == 2 and "PINFILE" in usage.stdout + usage.stderr), ("no arguments exit 2 with the usage line")

# --- 5. the shipped pin file ----------------------------------------------------

def test_shipped_sha256sums_file_parses_and_pins_only_staged_download_basenames_as_64_hex():
    text = SHIPPED_SUMS.read_text(encoding="utf-8")
    pins = model_sums.parse_pin(text)
    assert (len(pins) >= 1), ("shipped SHA256SUMS parses clean")
    assert (all(len(v) == 64 and set(v) <= set("0123456789abcdef")
              for v in pins.values())), ("every entry is a 64-hex digest")
    assert (set(pins) <= STAGED), ("only staged download basenames are pinned")
    assert (not any(word in name for name in pins
                  for word in ("whisper", "turbo", "moonshine"))), ("loader-managed models stay unpinned")
    assert ("VOICECTL_BLESS_SUMS=1 ./scripts/fetch_models.sh" in text), ("the pin file names the blessing command")
    assert ("silero_vad.onnx" in pins), ("silero_vad.onnx is pinned")
