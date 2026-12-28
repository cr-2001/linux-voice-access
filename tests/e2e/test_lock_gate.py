"""The screen-lock gate on a real desktop — pytest e2e.

The drill locks the screen through the product's own lane — the spoken
"lock" phrase, delivered as ksmserver/Lock Session — and then dictates a
sentence into the focused konsole while the seat is locked. The
deliver seam must refuse it: the guard's own blocked event row and no
deliver row at all for the phrase, because the refusal happens before
any routing. The desktop then proves nothing landed: the konsole
screen buffer reads identical across the refusal and the clipboard
still holds its sentinel. The unlock runs in a finally and is awaited
— no later item ever inherits a locked seat.
"""

from __future__ import annotations

import pytest

from e2e.lib import guest as guest_mod
from e2e.lib import kit
from e2e.lib.focus_ops import focus_cmd
from e2e.lib.poll import wait_for

pytestmark = pytest.mark.e2e

LOCK_PHRASE = "lock"
DICT = "bravo niner lockguard probe"  # unmapped sentence -> the dictation (paste) route
SENTINEL = "E2E-LOCKGATE-DO-NOT-PASTE"  # clipboard content no refusal may replace


def set_posture(ctx) -> None:
    """The posture this item measures, stated PER ITEM so no item can
    inherit another's config: the lock row fires on first contact
    (confirm off) and the paste gate is off — the refusal must be the
    lock gate's doing alone, with no second objector in the seam."""
    kit.set_confirm(ctx, "off", 8)
    guest_mod.set_config_keys(ctx.g, ctx.log, "exec", 'paste_gate = "off"\n', ("paste_gate",))


def assert_locked_row(lock) -> None:
    """The product phrase is what locked the seat: one clean deliver
    row, route=command, ksmserver/Lock Session, no error."""
    row = lock.deliver(lock.g_of(1)) or {}
    observed = (row.get("route"), row.get("action"), row.get("cmd"), row.get("target"))
    want = ("command", "kde", "lock", "ksmserver/Lock Session")
    assert observed == want and not row.get("error"), (
        f"{lock.tag}: {LOCK_PHRASE!r} delivered as {kit.truncate(row)} — expected "
        f"route=command action=kde cmd=lock target={want[3]!r} without an error"
    )


def assert_refused(inj) -> None:
    """The guard refused at the deliver seam, BEFORE routing: the
    phrase carries no deliver row, and the guard's own blocked row
    names the refusal (one refusal evidence line — the reason
    vocabulary is the guard's unit-test surface, not this item's)."""
    rows = inj.delivers(inj.g_of(1))
    assert not rows, (
        f"{inj.tag}: a locked dictation reached routing — deliver rows: "
        f"{[kit.truncate(r) for r in rows]!r}"
    )
    blocked = [r for r in inj.events if r.get("ev") == "locked" and r.get("action") == "blocked"]
    assert blocked, (
        f"{inj.tag}: no locked(action=blocked) row — the guard never refused; "
        f"events: {[kit.truncate(r) for r in inj.events]!r}"
    )


async def test_a_locked_screen_refuses_dictation_and_nothing_reaches_the_desktop(
    ctx, desktop, shots
):
    """Konsole focused, the seat locked by the spoken phrase (state
    awaited through LockedHint), the dictation run wired with the
    production lock guard (inject_main step 7b): the utterance must be
    refused at the seam, the terminal screen must show no word of it,
    and the clipboard must keep its sentinel. Unlock is owed ALWAYS."""
    set_posture(ctx)
    # The deliver seam runs inside the injector process; the seat's own
    # daemon must not be wired to the desktop in parallel.
    ctx.g.sh_try("pkill -f linux_voice_access.daemon; true")
    kit.seed_selections(ctx, SENTINEL)
    screen_before = ctx.fixture.konsole_screen_text() or ""
    try:
        lock = await kit.inject(
            ctx,
            [LOCK_PHRASE],
            hooks=[
                "after:0:run:"
                + focus_cmd(ctx, r"(?i)konsole", click_at=(640, 400), app_name="konsole"),
                "after:0:wait_active:konsole",
            ],
        )
        assert_locked_row(lock)
        await wait_for(
            "LockedHint to read yes",
            lambda: (ctx.probes.locked(ctx.g) == "yes") or None,
            timeout=20.0,
            interval=1.0,
        )
        inj = await kit.inject(ctx, [DICT], env="LVA_E2E_LOCKGATE=1")
        assert_refused(inj)
        screen_after = ctx.fixture.konsole_screen_text() or ""
        assert screen_after == screen_before, (
            f"{inj.tag}: the konsole screen buffer changed across the refusal — a refused "
            f"utterance put keystrokes on the terminal: {kit.truncate(screen_after, 200)!r}"
        )
    finally:
        kit.unlock_seat(ctx.g, ctx.fixture.qdbus())
        await wait_for(
            "LockedHint back to no",
            lambda: (ctx.probes.locked(ctx.g) == "no") or None,
            timeout=20.0,
            interval=1.0,
        )
    # The compositor withholds clipboard offers behind the locker — a
    # wl-paste there waits for an offer that never comes — so the sentinel
    # read and the desktop shot belong after the unlock: nothing between
    # the refusal and here writes the clipboard or the terminal.
    clipboard_after = kit.clipboard_read(ctx)
    assert clipboard_after == SENTINEL, (
        f"{inj.tag}: the clipboard no longer holds the sentinel — a refused "
        f"utterance pasted: {kit.truncate(clipboard_after)!r}"
    )
    try:
        shots.take("lockgate-refused")
    except ctx.probes.ProbeError as e:
        ctx.log(f"shot lockgate-refused failed: {e}")
