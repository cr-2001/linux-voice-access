#!/usr/bin/env python3
"""Harness runtime behind the pytest e2e session: Ctx (guest handle,
fixture, probes, artifact dir, logging, timed phases) plus the standalone
timed_phase. The e2e suite itself is pytest (tests/e2e/test_*.py, marker
e2e — see docs/VM-PLAYBOOK.md); this module only builds the world its
fixtures measure against."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent  # tests/e2e
sys.path.insert(0, str(HERE))  # so `from lib import ...` resolves here

from lib import probes  # noqa: E402
from lib.fixture import Fixture  # noqa: E402


def log_line(msg: str) -> str:
    """Print one harness line and return it as stamped, so the same
    text can go to probe.log without re-timestamping."""
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    return line


@contextmanager
def timed_phase(timings: dict[str, float], name: str) -> Iterator[None]:
    """Accumulate the block's seconds under `name` and log `phase <name>:
    X.XX s`. The recording sits in a finally, so a raising block is still
    timed. Phases are flat: nesting would double-count the inner block into
    its own key only, so callers keep them siblings."""
    started = time.monotonic()
    try:
        yield
    finally:
        elapsed = time.monotonic() - started
        timings[name] = timings.get(name, 0.0) + elapsed
        log_line(f"phase {name}: {elapsed:.2f} s")


class Ctx:
    """The e2e session's whole world: guest handle, fixture, probes module,
    artifact dir, and logging."""

    def __init__(self, g, art: Path, timings: dict[str, float]) -> None:
        self.g = g
        self.fixture = Fixture(g)
        self.probes = probes
        self.art = art
        self.logfile = (art / "probe.log").open("a", encoding="utf-8")
        self.timings = timings
        self.failed_steps: list[str] = []
        self._inject_seq = 0

    def log(self, msg: str) -> None:
        line = log_line(msg)
        self.logfile.write(line + "\n")
        self.logfile.flush()

    @contextmanager
    def phase(self, name: str) -> Iterator[None]:
        """Time one flat named step into self.timings; see timed_phase()."""
        with timed_phase(self.timings, name):
            yield

    def fail(self, msg: str) -> None:
        """Record a named divergent step (kept for harness compatibility;
        pytest items assert instead)."""
        self.failed_steps.append(msg)
        self.log(f"FAIL-STEP {msg}")
