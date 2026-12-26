#!/usr/bin/env python
"""tests/test_events.py — the bus's own guarantees.

Run: <venv>/bin/python tests/test_events.py (no framework needed, pytest works too)

What is proven here is the delivery contract every surface leans on:

  1. per-subscriber isolation: one observer raising (callback or operator)
     answers for itself only — the error is reported, the rest of the
     fan-out still receives the event, and the kind stays open for later
     deliveries;
  2. the state streams keep their value under the same failure, and the
     synchronous seed() replays the daemon's startup truth to a subscriber
     that joins before any pump dispatch.

Global streams are module state, so every test restores the value it moved
and disposes the subscriptions it opened.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import events
from reactivex import operators as rx_op


class _Raiser:
    def __init__(self, why: str) -> None:
        self.why = why
        self.calls = 0

    def __call__(self, _event: object) -> None:
        self.calls += 1
        raise RuntimeError(self.why)


def test_one_raising_subscriber_never_starves_the_others_of_a_kind():
    boom = _Raiser("first subscriber is broken")
    got_b: list[events.MicFailure] = []
    got_c: list[events.MicFailure] = []
    # The raiser subscribes FIRST: without per-subscriber isolation the
    # fan-out stops at it and every later observer starves on every event.
    first = events.mic_failure.subscribe(on_next=boom)
    second = events.mic_failure.subscribe(on_next=got_b.append)
    third = events.mic_failure.subscribe(on_next=got_c.append)
    try:
        events.publish(events.MicFailure())
        assert events.drain(5.0), "the pump finished the dispatch"
        assert boom.calls == 1, "the broken subscriber ran (and its error is the pump's to report)"
        assert len(got_b) == 1 and len(got_c) == 1, (
            "the healthy subscribers received the event anyway"
        )
        events.publish(events.MicFailure())
        assert events.drain(5.0)
        assert len(got_b) == 2 and len(got_c) == 2, "and the kind is still open next time"
    finally:
        for subscription in (first, second, third):
            subscription.dispose()


def test_a_raising_operator_in_a_subscription_chain_is_isolated_the_same_way():
    boom = _Raiser("operator bug")
    got: list[events.MicFailure] = []
    raiser_sub = events.mic_failure.pipe(rx_op.map(boom)).subscribe(on_next=lambda _event: None)
    healthy_sub = events.mic_failure.subscribe(on_next=got.append)
    try:
        events.publish(events.MicFailure())
        assert events.drain(5.0)
        assert boom.calls == 1 and len(got) == 1, (
            "the operator's exception answers only for its own subscription"
        )
    finally:
        raiser_sub.dispose()
        healthy_sub.dispose()


def test_a_raising_state_subscriber_still_leaves_the_value_seeded_for_late_joiners():
    keep = events.mic_arm_state_changed.value
    boom = _Raiser("state subscriber is broken")
    got: list[events.MicArmStateChanged] = []
    # skip(1) eats the subscribe-time replay so the raiser runs on the
    # guarded dispatch path, not on the join.
    raiser_sub = events.mic_arm_state_changed.pipe(rx_op.skip(1)).subscribe(on_next=boom)
    healthy_sub = events.mic_arm_state_changed.subscribe(on_next=got.append)
    got.clear()  # the join replays the resting value; this test watches deliveries only
    try:
        events.publish(events.MicArmStateChanged(state="rec"))
        assert events.drain(5.0)
        assert boom.calls == 1, "the broken state subscriber ran and its error was reported"
        assert len(got) == 1 and got[0].state == "rec", "the stream's other subscribers saw it"
        joined: list[events.MicArmStateChanged] = []
        late_sub = events.mic_arm_state_changed.subscribe(on_next=joined.append)
        assert joined and joined[-1].state == "rec", "and a late joiner replays the new state"
        late_sub.dispose()
    finally:
        for subscription in (raiser_sub, healthy_sub):
            subscription.dispose()
        events.seed(keep)  # leave no trace for other tests


def test_seed_lands_synchronously_before_a_late_subscriber():
    keep = events.screen_locked.value
    events.seed(events.ScreenLocked(value=True))
    joined: list[events.ScreenLocked] = []
    join_sub = events.screen_locked.subscribe(on_next=joined.append)
    try:
        assert joined and joined[-1].value is True, (
            "the seeded value replays at subscribe — no pump wait needed"
        )
    finally:
        join_sub.dispose()
        events.seed(keep)
