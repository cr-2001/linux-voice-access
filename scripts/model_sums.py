#!/usr/bin/env python3
"""The sha256 audit for staged model downloads.

scripts/fetch_models.sh downloads multi-GB model archives to a `.part` file and
publishes them with an atomic rename. Atomicity alone does not prove the bytes
are the bytes the engines will load: a truncated, redirected or substituted
artifact renames just as happily and only shows up later as an engine load
failure. This module is the missing check, run BEFORE the rename, so nothing
that does not match the pin file ever becomes visible to the daemon.

Same role for the downloads as grammar/SHA256SUMS has for the command map
(src/linux_voice_access/grammar.py::_reject_map_hash_mismatch): the bytes the daemon loads must be the
bytes that were reviewed, and a mismatch is a loud stop, never a warning that
keeps going. An artifact with no line in the pin file is a named, self-declared
gap (silence must name itself), not a silent pass.

Pin keys are the published basenames. A trailing `.part` — the fetcher's staging
suffix — is stripped before the lookup, so scripts/fetch_models.sh hashes the bytes
it is about to rename under the name they will have on disk.

Library + CLI. CLI:

    python3 scripts/model_sums.py PINFILE TARGET [TARGET...]

  0  every target verified (one line per file: path + short digest)
  1  a digest mismatched (line names the file and both digest prefixes)
  2  the pin file could not be read/parsed, or a target could not be read
  3  a target has no entry in the pin file (`unpinned: <basename>`)

Stdlib only: the fetcher runs this before any venv exists.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

CHUNK = 1024 * 1024  # targets are multi-GB: hash in chunks, never read whole
PREFIX = 12  # digest length shown in messages — enough to spot the difference
HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_PIN_FIELDS = 2  # pin line: "<64hex>  <name>"
_SHA256_HEX_LEN = 64
_MIN_ARGS = 2  # pinfile + at least one target

BLESS = "LINUX_VOICE_ACCESS_BLESS_SUMS=1 ./scripts/fetch_models.sh"


def parse_pin(text: str) -> dict[str, str]:
    """Pin-file text -> {basename: 64-hex digest}.

    The format is `sha256sum` output: `<64hex>  <name>`, binary-mode `*` prefix
    allowed. Blank lines and `#` comments are skipped; anything else that is not
    exactly one hex digest and one name raises ValueError naming the line, so a
    truncated edit of the pin file fails loud instead of pinning nothing.
    """
    pins: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        well_formed = (
            len(parts) == _PIN_FIELDS
            and len(parts[0]) == _SHA256_HEX_LEN
            and set(parts[0]) <= HEX_DIGITS
            and bool(parts[1].strip("*"))
        )
        if not well_formed:
            raise ValueError(f"malformed pin line {number}: {stripped!r} (want '<64hex>  <name>')")
        pins[parts[1].lstrip("*")] = parts[0].lower()
    return pins


def sha256_file(path: Path) -> str:
    """Hex sha256 of `path`, streamed in ~1 MiB chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def short(digest: str) -> str:
    """The digest prefix shown in messages and logs."""
    return f"{digest[:PREFIX]}..."


def pin_name(path: Path) -> str:
    """The pin key for a path: its basename, minus the fetcher's staging
    suffix. scripts/fetch_models.sh hashes `$dest.part` and publishes it as
    `$dest`, and the pin file lists the published name."""
    name = path.name
    return name[: -len(".part")] if name.endswith(".part") else name


def verify(path: Path, pin: dict[str, str]) -> str:
    """The file at `path` must be pinned in `pin` (see parse_pin) and its bytes
    must match; the verified digest is returned.

    The lookup key is pin_name(path). Mismatch and missing entry raise ValueError
    with the remedy in the message — the caller never compares digests by hand
    and never sees a partial file.
    """
    name = pin_name(path)
    expected = pin.get(name)
    if expected is None:
        raise ValueError(
            f"unpinned: model {name} has no line in the pin "
            f"file; bless it with {BLESS} after a trusted fetch"
        )
    actual = sha256_file(path)
    if actual != expected:
        raise ValueError(
            f"checksum mismatch: model {name} is sha256 "
            f"{short(actual)} but the pin file says "
            f"{short(expected)}; refetch it, or re-bless with "
            f"{BLESS} only if the new bytes are reviewed"
        )
    return actual


def main(argv: list[str]) -> int:
    """One line per target; exit 0 verified, 1 mismatch, 2 broken check,
    3 unpinned (1 wins over 3)."""
    prog = Path(sys.argv[0]).name
    if len(argv) < _MIN_ARGS:
        print(f"usage: {prog} PINFILE TARGET [TARGET...]", file=sys.stderr)
        return 2
    pin_path, targets = Path(argv[0]), argv[1:]
    try:
        pin = parse_pin(pin_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read pin file {pin_path}: {exc}", file=sys.stderr)
        return 2
    unpinned = False
    for target_arg in targets:
        target = Path(target_arg)
        try:
            actual = verify(target, pin)
        except ValueError as exc:
            if pin_name(target) not in pin:  # a named gap, not a failure
                print(f"unpinned: {target.name}")
                unpinned = True
                continue
            print(str(exc))  # a mismatch is fatal: stop before the rename
            return 1
        except OSError as exc:
            print(f"cannot read model {target}: {exc}", file=sys.stderr)
            return 2
        print(f"verified: {target} sha256 {short(actual)}")
    return 3 if unpinned else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
