"""Voice media control on a real desktop — pytest e2e (both stacks).

Two routes reach a player: `play` delivers the XF86AudioPlay keysym (the
map's single Play/Pause entry), and `space` delivers a focused-window
keypress that only the focused app's own binding can consume. The only
readback is MPRIS PlaybackStatus — the probe for the default player, the
in-guest inventory for all of them at once — and every flip is awaited
with wait_for on those reads, so there is no watcher file and no fixed
pause between the presses.
"""

from __future__ import annotations

import json
import re
import shlex

import pytest

from e2e.lib import kit
from e2e.lib.poll import wait_for

pytestmark = pytest.mark.e2e

PLAY = "play"
SPACE = "space"
WAV = "/tmp/e2e-media-tone.wav"
MPV_TITLE = "E2EMEDIA"  # a title no other window carries, so focus is exact
MPV = "org.mpris.MediaPlayer2.mpv"
CLEM = "org.mpris.MediaPlayer2.clementine"


@pytest.fixture(scope="module")
def tone(ctx) -> str:
    """A real stream is required: a bare --idle mpv sits Stopped forever
    and no key can flip it, so the module writes a 60 s sine WAV once."""
    ctx.g.sh(
        'python3 -c "import wave,struct,math; '
        f"w=wave.open('{WAV}','wb'); w.setnchannels(1); "
        "w.setsampwidth(2); w.setframerate(8000); "
        "w.writeframes(b''.join(struct.pack('<h',int(12000*math.sin("
        'i*0.05))) for i in range(8000*60))); w.close()"'
    )
    return WAV


@pytest.fixture(scope="module")
def player(ctx, desktop, tone) -> None:
    """One mpv on the tone, loaded paused so the first press reads a
    flip. The module owns the players: they die at module end."""
    ctx.fixture.launch(
        "mpv", "--force-window", f"--title={MPV_TITLE}", "--loop-file=inf", "--pause", tone
    )
    yield
    ctx.g.sh_try("pkill -x mpv; pkill -x clementine; true")


def mpris_status(ctx) -> str:
    """The default player's PlaybackStatus through the lib's own probe."""
    try:
        return ctx.probes.mpris_status(ctx.g)
    except ctx.probes.ProbeError:
        return ""


def player_statuses(ctx) -> dict[str, str]:
    """PlaybackStatus per bus name from the in-guest MPRIS inventory — one
    read covers every player registered on the session bus."""
    raw = kit.run_guest_py(ctx, "mpris_inventory.py", (), timeout=90)
    data = json.loads(raw.strip().splitlines()[-1])
    return {p["bus_name"]: str(p.get("playback_status") or "") for p in data["players"]}


def bus_player(ctx, service: str, member: str, argument: str = "") -> None:
    """One Player member call (Play / OpenUri) on an MPRIS service."""
    ctx.g.sh_try(
        f"{ctx.g.env_pre} {ctx.fixture.qdbus()} {service} /org/mpris/MediaPlayer2 "
        f"org.mpris.MediaPlayer2.Player.{member}"
        + (f" {shlex.quote(argument)}" if argument else "")
    )


def assert_key_deliver(inj, press: int, keysym: str) -> None:
    """The run delivered one clean key press of the named keysym."""
    row = inj.deliver(inj.g_of(press)) or {}
    assert row.get("route") == "command" and row.get("action") == "keys", (
        f"{inj.tag}: the press was not a keys command: {kit.truncate(row)}"
    )
    assert row.get("target") == keysym and not row.get("error"), (
        f"{inj.tag}: expected one clean {keysym} delivery, got {kit.truncate(row)}"
    )


async def focus_mpv_window(ctx) -> None:
    """The module's mpv owns the seat (both delivery routes need a
    focused recipient to mean anything)."""
    ctx.fixture.focus_window(rf"^{re.escape(MPV_TITLE)}$")
    landed, active = await kit.active_wait(ctx, rf"(?i){re.escape(MPV_TITLE)}", timeout=12.0)
    assert landed, f"the mpv window never became the active window: {active!r}"


async def test_the_media_key_play_pause_flips_the_focused_player(ctx, desktop, player):
    """One delivered `play` press flips the loaded paused track to
    Playing, and the second press of the same row flips it back — each
    flip awaited directly on the MPRIS read the desktop answers."""
    await wait_for(
        f"{MPV} registered on the session bus",
        lambda: kit.bus_names_matching(ctx, re.escape(MPV)) or None,
        timeout=40.0,
        interval=1.0,
    )
    await focus_mpv_window(ctx)
    await wait_for(
        "the loaded track sits Paused",
        lambda: mpris_status(ctx) == "Paused" or None,
        timeout=20.0,
        interval=1.0,
    )
    first = await kit.inject(ctx, [PLAY])
    assert_key_deliver(first, 1, "XF86AudioPlay")
    await wait_for(
        "the first press flips PlaybackStatus to Playing",
        lambda: mpris_status(ctx) == "Playing" or None,
        timeout=15.0,
        interval=1.0,
    )
    second = await kit.inject(ctx, [PLAY])
    assert_key_deliver(second, 1, "XF86AudioPlay")
    await wait_for(
        "the second press returns PlaybackStatus to Paused",
        lambda: mpris_status(ctx) == "Paused" or None,
        timeout=15.0,
        interval=1.0,
    )


async def test_space_toggles_the_focused_player_and_leaves_the_others_playing(
    ctx, desktop, player
):
    """Two players play; `space` at the focused mpv pauses that one and
    only that one — the focus-bound keypress, which the media key cannot
    guarantee. The unfocused player answers the final inventory read
    still Playing."""
    ctx.fixture.clementine_ready()
    bus_player(ctx, CLEM, "OpenUri", f"file://{WAV}")
    bus_player(ctx, CLEM, "Play")
    bus_player(ctx, MPV, "Play")

    def both_playing() -> bool | None:
        read = player_statuses(ctx)
        return (read.get(MPV), read.get(CLEM)) == ("Playing", "Playing") or None

    await wait_for("both players read Playing", both_playing, timeout=30.0, interval=2.0)
    await focus_mpv_window(ctx)
    pressed = await kit.inject(ctx, [SPACE])
    assert_key_deliver(pressed, 1, "Space")
    await wait_for(
        "the focused mpv reads Paused",
        lambda: player_statuses(ctx).get(MPV) == "Paused" or None,
        timeout=15.0,
        interval=1.5,
    )
    stayed = player_statuses(ctx)
    assert stayed.get(CLEM) == "Playing", (
        f"`space` at the focused mpv moved the unfocused player too: {stayed}"
    )
