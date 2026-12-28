"""The mode-state toast on a real desktop — pytest e2e (both stacks).

The toast names every microphone-mode change on screen: the Activation
toggle arms the mic and the card says Listening, tells it to be quiet
and the card says Microphone off, and the toast lane owns every hold —
the card comes down by itself. The oracle is the compositor:
full-desktop grabs measured inside the card's centered band by
changed_band, with arm and expiry awaited as named conditions and the
D-Bus Toggle replies as the state read.

The process under test is the suite's own injector with the toast seam
wired (LVA_E2E_TOAST=1 in inject_main.py): the real activation.Service
door, the real make_toggle, the real ModeToast and overlay helper, with
the activation_changed stream carrying the armed state in place of a
capture session. That is the same assembly the daemon ships for this
chain; no e2e module boots the systemd daemon, so this file measures no
engine, no microphone and no models — cards only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from e2e.lib import kit
from e2e.lib.poll import wait_for

pytestmark = pytest.mark.e2e

ACTIVATION = "org.linuxvoiceaccess.Activation"
# ModeToast.qml: the card is 430 px wide and screen-centered; on the
# guests' single 1280x800 mode the measured card is 428x98 at y ~351-449.
# This band holds that whole card and nothing else the desktop paints.
TOAST_BAND: tuple[int, int] = (300, 500)


@pytest.fixture(scope="module")
async def toast_seam(ctx, desktop):
    """The injector process, kept open for the module: with the toast
    seam it owns org.linuxvoiceaccess.Activation and answers Toggle on
    the production card chain. No phrases are sent — the pipe keeps the
    process (and the bus name) alive while the tests drive the door with
    qdbus and watch the desktop.

    One NON-measured card cycle (arm, disarm, both holds awaited on the
    injector's own shown/hidden lines) runs before the tests: a mapped
    full-desktop overlay surface makes kwin composite every pixel under
    it through its blend path, so a band baseline is only returnable
    after the helper has started — before the first paint, "quiet" and
    "baseline" differ everywhere, byte for byte, invisible to the eye
    (probed standalone: band byte-identical with the helper

    stopped, band-wide changed while it stays mapped idle). The cycle
    ends disarmed, so the first measured Toggle arms exactly as before.
    """
    stream = await kit.stream_start(ctx, env="LVA_E2E_TOAST=1")
    try:
        await stream.expect("toast: ON", timeout=60.0)
        # expect_after (cursor), not expect: expect re-scans from line 0,
        # so the second hold would match the FIRST card's hidden line and
        # the module would start with the disarm card still on screen
        # (every expired-frame diff then carries the
        # warm card's 430x70 footprint).
        await toggled(ctx)
        await stream.expect_after("overlay toast shown: Listening", timeout=30.0)
        await stream.expect_after("overlay toast hidden", timeout=30.0)
        await toggled(ctx)
        await stream.expect_after("overlay toast shown: Microphone off", timeout=30.0)
        await stream.expect_after("overlay toast hidden", timeout=30.0)
        yield stream
    finally:
        await stream.finish()


async def toggled(ctx) -> str:
    """One Activation.Toggle — the reply IS the mic mode the toast names;
    a locked-seat refusal gets one unlock dance and one more Toggle."""

    def toggle() -> str:
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {ctx.fixture.qdbus()} {ACTIVATION} /Activation "
            f"{ACTIVATION}.Toggle",
            timeout=60,
        )
        return out.strip().splitlines()[-1].strip() if out.strip() else ""

    reply = toggle()
    if reply.startswith("refused"):
        kit.unlock_seat(ctx.g, ctx.fixture.qdbus())
        reply = toggle()
    return reply


def band_change(ctx, shots, before: str, name: str) -> tuple[str, bool]:
    """One fresh grab against `before` measured inside TOAST_BAND: the
    shape names the band rows and the changed box, the flag is card-sized."""
    return kit.changed_band(Path(before), Path(shots.take(name)), *TOAST_BAND)


async def test_switching_modes_paints_the_mode_toast_naming_the_new_mode(
    ctx, desktop, shots, toast_seam
):
    """Arming the microphone is a mode switch the toast must name on
    screen: the Toggle answers armed, a card-sized paint lands inside the
    centered toast band, then the lane's own hold takes it back down."""
    kit.pyside_ready(ctx)  # the shipped overlay helper paints with PySide6
    before = shots.take("toast-before-arm")
    reply = await toggled(ctx)
    assert reply == "armed", f"the mode switch answered {reply!r} — expected armed"

    def painted() -> str | None:
        shape, card_sized = band_change(ctx, shots, before, "toast-armed")
        return shape if card_sized else None

    await wait_for(
        f"the armed card painting inside TOAST_BAND y={TOAST_BAND[0]}-{TOAST_BAND[1]}",
        painted, timeout=8.0, interval=0.3,
    )

    def quiet() -> str | None:
        shape, card_sized = band_change(ctx, shots, before, "toast-expired")
        return shape if not card_sized else None

    await wait_for(
        "the toast lane's hold taking the armed card down", quiet, timeout=15.0, interval=0.5
    )


async def test_the_toast_never_reappears_once_told_to_be_quiet(
    ctx, desktop, shots, toast_seam
):
    """The second Toggle tells the microphone to be quiet: the band
    settles once the last hold has run, and no card-sized change appears
    in any of the three consecutive grabs after it — quiet stays quiet."""
    kit.pyside_ready(ctx)
    before = shots.take("toast-before-quiet")
    reply = await toggled(ctx)
    assert reply == "disarmed", f"the quiet switch answered {reply!r} — expected disarmed"

    # The disarm card is the product's answer to this Toggle: wait for it
    # to PAINT before waiting for its hold to end — a settle that passes
    # before the first paint is the band being quiet early, not the hold
    # having run.
    def painted() -> str | None:
        shape, card_sized = band_change(ctx, shots, before, "toast-quiet-card")
        return shape if card_sized else None

    await wait_for(
        "the disarmed card painting inside TOAST_BAND", painted, timeout=8.0, interval=0.3
    )

    def quiet() -> str | None:
        shape, card_sized = band_change(ctx, shots, before, "toast-quiet-settled")
        return shape if not card_sized else None

    await wait_for(
        "the toast lane's hold taking the disarmed card down", quiet, timeout=15.0, interval=0.5
    )
    for attempt in (1, 2, 3):
        shape, card_sized = band_change(ctx, shots, before, f"toast-quiet-{attempt}")
        assert not card_sized, (
            "the toast reappeared after being told to be quiet: band "
            f"y={TOAST_BAND[0]}-{TOAST_BAND[1]} on 1280x800: {shape}"
        )
