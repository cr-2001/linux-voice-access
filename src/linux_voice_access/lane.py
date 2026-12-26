from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from reactivex.abc import SchedulerBase
from reactivex.scheduler import EventLoopScheduler


def named_lane(name: str) -> EventLoopScheduler:
    return EventLoopScheduler(
        thread_factory=lambda target: threading.Thread(target=target, name=name, daemon=True)
    )


def call_lane[T](lane: SchedulerBase, action: Callable[[], T], timeout_s: float) -> T:
    done = threading.Event()
    box: list[tuple[bool, Any]] = []

    def _run(*_args: object) -> None:  # the scheduler calls action(scheduler, state)
        try:
            box.append((True, action()))
        except BaseException as e:  # re-raised to the caller, below
            box.append((False, e))
        done.set()

    lane.schedule(_run)
    if not done.wait(timeout_s):
        raise TimeoutError(f"lane {timeout_s:g} s reply window elapsed")
    answered, value = box[0]
    if not answered:
        raise value
    return value
