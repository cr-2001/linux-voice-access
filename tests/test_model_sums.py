#!/usr/bin/env python
"""tests/test_model_sums.py — the model-download sha256 audit (VS-52),
headless proof.

Run:  <venv>/bin/python tests/test_model_sums.py   (plain script, no framework,
matching tests/test_grammar.py; deterministic — fake files, fake sums, no
network, no model is ever downloaded)

scripts/fetch_models.sh downloads to a `.part` file and publishes with a rename,
so the only thing between a truncated or substituted artifact and the daemon is
scripts/model_sums.py. Everything below runs against that real module: the library
functions the fetcher's checks are built from, and the exit codes the fetcher
branches on.

Proven:
  1. parse_pin: sha256sum lines parse to {basename: digest}, comments and blank
     lines are skipped and binary-mode `*` names accepted, while a malformed
     line raises ValueError naming the line number (a truncated edit pins
     nothing silently),
  2. verify: a matching file returns its digest; tampered bytes raise
     "checksum mismatch" naming the file and both digest prefixes; a file with
     no pin line raises with an "unpinned" line naming itself; the fetcher's
     `.part` staging name resolves to the pin line of the published name,
  3. streaming: a file larger than the 1 MiB chunk digests exactly as hashlib
     over the whole bytes, so a chunk boundary never drops or repeats data,
  4. the CLI exit codes scripts/fetch_models.sh branches on: 0 verified, 1
     mismatch (fatal), 3 unpinned (named gap), 2 broken check (unreadable or
     malformed pin file, unreadable target) — one line per outcome,
  5. the shipped models/SHA256SUMS parses clean, pins only staged download
     basenames with 64-hex digests, and stays out of the loader-managed models.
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

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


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


def t_parse():
    check("sha256sum line parses",
          model_sums.parse_pin(f"{A}  silero_vad.onnx\n")
          == {"silero_vad.onnx": A})
    check("comments and blank lines skipped",
          model_sums.parse_pin(f"# header\n\n   \n{A}  a.bin\n"
                               f"# {B}  not-a-pin.bin\n{B} *b.bin\n")
          == {"a.bin": A, "b.bin": B})
    check("binary-mode star is not part of the name",
          "not-a-pin.bin" not in model_sums.parse_pin(
              f"# {B}  not-a-pin.bin\n{B} *b.bin\n"))
    check("uppercase digest normalised",
          model_sums.parse_pin(f"{A.upper()}  a.bin\n")["a.bin"] == A)

    for bad in ("not a hash line", f"{A[:63]}  a.bin\n", f"{A}  \n",
                f"{'z' * 64}  a.bin\n", f"{A}  a.bin  extra\n", f"{A}\n",
                "***  a.bin\n"):
        msg = errmsg(model_sums.parse_pin, bad)
        check(f"malformed line refused: {bad.strip()[:28]!r}",
              "malformed pin line" in msg and "1" in msg)


# --- 2. verify ------------------------------------------------------------------

def t_verify():
    d = tmp_dir()
    payload = b"onnx bytes, reviewed\n"
    model = write_model(d, "silero_vad.onnx", payload)
    pin = {model.name: digest_of(payload)}

    check("pinned bytes verify to their digest",
          model_sums.verify(model, pin) == digest_of(payload))

    tampered = write_model(d, "silero_vad.onnx", payload + b"# sneaky edit\n")
    msg = errmsg(model_sums.verify, tampered, pin)
    check("tampered model refused", "checksum mismatch" in msg)
    check("the refusal names the file and both digest prefixes",
          "silero_vad.onnx" in msg
          and digest_of(payload + b"# sneaky edit\n")[:12] in msg
          and digest_of(payload)[:12] in msg)
    check("the refusal carries the blessing remedy", "VOICECTL_BLESS_SUMS" in msg)

    unpinned = write_model(d, "vosk-model-small-en-us-0.15.zip", payload)
    msg = errmsg(model_sums.verify, unpinned, pin)
    check("an unpinned model names itself as unpinned",
          "unpinned" in msg and "vosk-model-small-en-us-0.15.zip" in msg)

    check("the pin dict is keyed by basename, not by path",
          model_sums.verify(write_model(tmp_dir(), "silero_vad.onnx", payload),
                            pin) == digest_of(payload))

    staged = write_model(d, "silero_vad.onnx.part", payload)
    check("a .part target resolves to its published pin line",
          model_sums.verify(staged, pin) == digest_of(payload))
    check("pin_name strips only the staging suffix",
          model_sums.pin_name(Path("/x/models/silero_vad.onnx.part"))
          == "silero_vad.onnx"
          and model_sums.pin_name(Path("model.part.bz2")) == "model.part.bz2")


# --- 3. streaming over chunk boundaries ----------------------------------------

def t_streaming():
    d = tmp_dir()
    payload = bytes(range(256)) * (model_sums.CHUNK // 256 * 3 + 7) + b"tail"
    check("fixture is larger than one chunk", len(payload) > model_sums.CHUNK)
    model = write_model(d, "big.tar.bz2", payload)
    pin = model_sums.parse_pin(f"{digest_of(payload)}  big.tar.bz2\n")
    check("chunked digest == hashlib over the whole file",
          model_sums.verify(model, pin) == digest_of(payload))
    wrong = write_model(d, "big.tar.bz2", payload + b"extra")
    check("mismatch still caught past the first chunk",
          "checksum mismatch" in errmsg(model_sums.verify, wrong, pin))


# --- 4. CLI exit codes ----------------------------------------------------------

def t_cli():
    d = tmp_dir()
    sums = d / "SHA256SUMS"
    good = write_model(d, "silero_vad.onnx", b"reviewed\n")
    sums.write_text(f"# pin file\n{digest_of(b'reviewed\n')}  silero_vad.onnx\n",
                    encoding="utf-8")

    code, out = run_checker(sums, good)
    check("verified exits 0", code == 0)
    check("verified line names the file + short digest",
          "silero_vad.onnx" in out and digest_of(b"reviewed\n")[:12] in out
          and len(out.strip().splitlines()) == 1)

    code, out = run_checker(sums, write_model(d, "silero_vad.onnx.part",
                                              b"reviewed\n"))
    check("the fetcher's .part call exits 0 on the published pin",
          code == 0 and "silero_vad.onnx.part" in out)
    code, out = run_checker(sums, write_model(d, "silero_vad.onnx.part",
                                              b"substituted\n"))
    check("the fetcher's .part call exits 1 on tampered bytes",
          code == 1 and "checksum mismatch" in out)

    code, out = run_checker(sums, write_model(d, "unlisted.bin", b"x\n"))
    check("unpinned exits 3", code == 3)
    check("unpinned line says `unpinned: <basename>`",
          out.strip() == "unpinned: unlisted.bin")

    bad = write_model(d, "silero_vad.onnx", b"substituted\n")
    code, out = run_checker(sums, bad)
    check("mismatch exits 1", code == 1)
    check("mismatch line names the file and both digest prefixes",
          "silero_vad.onnx" in out
          and digest_of(b"substituted\n")[:12] in out
          and digest_of(b"reviewed\n")[:12] in out)

    code, out = run_checker(sums, bad, write_model(d, "unlisted.bin", b"x\n"))
    check("a mismatch outranks an unpinned target", code == 1)

    code, out = run_checker(d / "no-such-SHA256SUMS", good)
    check("unreadable pin file exits 2", code == 2)
    check("the broken-check message says which file is unreadable",
          "no-such-SHA256SUMS" in out)

    broken = d / "BROKEN-SHA256SUMS"
    broken.write_text("0123  truncated.bin\n", encoding="utf-8")
    check("malformed pin file exits 2", run_checker(broken, good)[0] == 2)

    unreadable = d / "unreadable"
    unreadable.mkdir()
    (unreadable / "silero_vad.onnx").mkdir()  # a pinned name that cannot be opened
    code, out = run_checker(sums, unreadable / "silero_vad.onnx")
    check("unreadable target exits 2", code == 2)
    check("the unreadable-target message names the file",
          "silero_vad.onnx" in out)

    usage = subprocess.run([sys.executable, str(CHECKER)],
                           capture_output=True, text=True)
    check("no arguments exit 2 with the usage line",
          usage.returncode == 2 and "PINFILE" in usage.stdout + usage.stderr)


# --- 5. the shipped pin file ----------------------------------------------------

def t_shipped_sums():
    text = SHIPPED_SUMS.read_text(encoding="utf-8")
    pins = model_sums.parse_pin(text)
    check("shipped SHA256SUMS parses clean", len(pins) >= 1)
    check("every entry is a 64-hex digest",
          all(len(v) == 64 and set(v) <= set("0123456789abcdef")
              for v in pins.values()))
    check("only staged download basenames are pinned", set(pins) <= STAGED)
    check("loader-managed models stay unpinned",
          not any(word in name for name in pins
                  for word in ("whisper", "turbo", "moonshine")))
    check("the pin file names the blessing command",
          "VOICECTL_BLESS_SUMS=1 ./scripts/fetch_models.sh" in text)
    check("silero_vad.onnx is pinned", "silero_vad.onnx" in pins)


for test in (t_parse, t_verify, t_streaming, t_cli, t_shipped_sums):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
