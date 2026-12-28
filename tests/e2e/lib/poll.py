"""The e2e suite's single poll primitive: every "wait until the desktop
answers X" awaits wait_for, host-side hooks and guest-side focus moves
alike. Checks are synchronous predicates because the suite's condition
doors (AT-SPI state probes, kdotool/xdotool queries, the identity cache)
are synchronous; the waiting itself is async — the loop sleeps on the
event loop, never a bare time.sleep, so an awaiting caller composes.
Intervals are poll cadence, not settle guesses: the loop leaves the
instant the predicate answers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable


class PollTimeoutError(RuntimeError):
    """Condition never answered within the bound; the message names it."""


async def wait_for[T](
    what: str,
    check: Callable[[], T | None],
    *,
    timeout: float,
    interval: float = 0.2,
) -> T:
    """Await check() every interval until it returns something truthy;
    return that value. Raise PollTimeoutError naming what waited at the
    bound."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        found = check()
        if found:
            return found
        if loop.time() >= deadline:
            raise PollTimeoutError(f"{what}: no answer within {timeout:g} s")
        await asyncio.sleep(interval)

