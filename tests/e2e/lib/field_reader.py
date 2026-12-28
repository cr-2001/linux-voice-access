"""Host-side wrapper for the generic in-guest AT-SPI field reader
(field_text.py in this directory): read what a named widget actually
contains, on either stack, without any scenario-kit dependency."""

from __future__ import annotations

import contextlib
import json
import shlex

from lib.guest import GUEST_REPO  # importable as `lib.*` in both pytest and scenario runs
from lib.poll import PollTimeoutError, wait_for

GUEST_READER = f"{GUEST_REPO}/tests/e2e/lib/field_text.py"


class FieldReaderError(RuntimeError):
    """The in-guest reader failed; the message quotes its output."""


def run_reader(ctx, args: tuple, timeout: int = 150) -> str:
    """Run field_text.py in the guest with SYSTEM python3 (pyatspi is a
    system package — same interpreter rule as probes.py's atspi_dump).
    Raises FieldReaderError when the helper reports ERR."""
    argv = " ".join(shlex.quote(str(arg)) for arg in args)
    out = ctx.g.sh_try(f"{ctx.g.env_pre} python3 {GUEST_READER} {argv}", timeout=timeout)
    if out.startswith("ERR"):
        raise FieldReaderError(f"field_text.py failed: {out[:400]}")
    return "" if out.startswith("ERR") else out


async def read_field(ctx, app: str, name: str, cap: int = 5000, budget: int = 45) -> dict:
    """What a named field contains, awaited while empty — a paste can land
    a beat after the chord. Returns the entry-role row once it holds text,
    else the last row seen or `{"text": None}` when nothing answered."""
    argv = ("--app", app, "--name", name, "--cap", str(cap), "--budget", str(budget))
    last = [{"text": None}]

    def once() -> dict | None:
        try:
            raw = run_reader(ctx, argv)
        except FieldReaderError as e:
            ctx.log(f"field_text read: {e}")
            return None
        rows = [row for row in _jsonl(raw) if row.get("kind") != "summary"]
        entries = [row for row in rows if row.get("entry_role")] or rows
        if not entries:
            return None
        last[0] = entries[0]
        return entries[0] if entries[0].get("text") else None

    with contextlib.suppress(PollTimeoutError):
        await wait_for(f"field {name!r} text", once, timeout=120.0, interval=2.0)
    return last[0]


def _jsonl(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows
