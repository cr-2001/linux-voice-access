#!/usr/bin/env python3
"""The `space` command play/pauses the FOCUSED app, not Plasma's
sticky last-played player.

Why it is assertable: XF86AudioPlay is consumed by KWin's
shortcut registry and answered by kded's sticky Multiplexer — focus-blind,
so no focus-based assertion may be built on it. Space is bound to no global
shortcut: KWin delivers it to the focused window and the app's own binding
runs. That makes BOTH legs deterministic with two players playing.

Fixture order (each call is a readiness gate):
  1. fixture.close_all()
  2. generate a 120 s sine WAV on the guest (b12's recipe: a real stream is
     required, bare --idle never leaves Stopped)
  3. fixture.launch mpv with a UNIQUE title (VS71MPV) on that WAV — mpv
     autoplays; gate: org.mpris.MediaPlayer2.mpv on the bus
  4. fixture.clementine_ready(); OpenUri + Play that WAV over the bus;
     gate: clementine PlaybackStatus == Playing. Its window title is the
     track name ("e2e-tone") — no collision with mpv's custom title.

Phrases, verbatim from grammar/commands.toml: `space` (aliases `space bar`,
`pause this`, `play this`) is ONE keys entry, target Space.

  1. both players Playing, MPV focused, "space" -> mpv goes Paused (deliver
     row action=keys target=Space); clementine stays Playing for 4 s
  2. both players back to Playing, CLEMENTINE focused, "pause this" ->
     clementine goes Paused; mpv stays Playing for 4 s

The unfocused player's constancy is the whole point of the card: it is what
the media key cannot guarantee (sticky last-played). Cleanup: close_all
(each app's disappearance is its own gate).

Exit 0 = both legs asserted. Any failed step exits 1.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s3_helpers import kit
else:
    from .s3_helpers import kit

SPACE_PHRASE = "space"
TOGGLE_ALIAS = "pause this"
WAV = "/tmp/e2e-tone.wav"
MPV_TITLE = "VS71MPV"
MPV_DEFAULT = "org.mpris.MediaPlayer2.mpv"
CLEM = "org.mpris.MediaPlayer2.clementine"


def run(ctx) -> int:
    steps: list[dict] = []
    notes: list[str] = []
    result = {
        "scenario": "b14_space_toggle",
        "card": "VS-71",
        "phrases": [],
        "steps": steps,
        "notes": notes,
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(ctx.art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, phrase: str, expect: str, observed: str, ok: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, ok):
            ctx.fail(f"b14/{name}: expected {expect}, got {observed}")
            return False
        return True

    qbus = ctx.fixture.qdbus()

    def bus(service: str, member: str) -> None:
        ctx.g.sh_try(
            f"{ctx.g.env_pre} {qbus} {service} "
            f"/org/mpris/MediaPlayer2 org.mpris.MediaPlayer2."
            f"Player.{member}"
        )

    def status(service: str) -> str:
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {qbus} {service} /org/mpris/MediaPlayer2 "
            "org.freedesktop.DBus.Properties.Get "
            "org.mpris.MediaPlayer2.Player PlaybackStatus"
        )
        return "<unreadable>" if out.startswith("ERR") else out.strip()

    def both_playing() -> tuple[bool, str]:
        bus(MPV_DEFAULT, "Play")
        bus(CLEM, "Play")
        ok, _ = kit.poll(
            lambda: status(MPV_DEFAULT) == "Playing" and status(CLEM) == "Playing", 15.0, 2.0
        )
        return ok, f"mpv={status(MPV_DEFAULT)} clementine={status(CLEM)}"

    # -- setup ---------------------------------------------------------------
    ctx.fixture.close_all()
    ctx.g.sh_try(
        'python3 -c "'
        "import wave, math, struct; "
        f"w=wave.open('{WAV}','wb'); w.setnchannels(1); "
        "w.setsampwidth(2); w.setframerate(44100); "
        "w.writeframes(b''.join(struct.pack('<h', "
        "int(12000*math.sin(i/10))) for i in range(44100*120))); "
        'w.close()"'
    )
    ctx.fixture.launch("mpv", "--force-window", f"--title={MPV_TITLE}", "--loop-file=inf", WAV)
    kit.poll(
        lambda: MPV_DEFAULT.rsplit(".", maxsplit=1)[-1] in ctx.g.sh_try(f"{ctx.g.env_pre} {qbus}"),
        30.0,
        2.0,
    )
    ctx.fixture.clementine_ready()
    ctx.g.sh_try(
        f"{ctx.g.env_pre} {qbus} {CLEM} /org/mpris/MediaPlayer2 "
        f"org.mpris.MediaPlayer2.Player.OpenUri file://{WAV}"
    )
    time.sleep(2)
    ok, obs = both_playing()
    if not step(
        "two-players-playing",
        "(fixture)",
        "mpv and clementine both reach PlaybackStatus Playing",
        obs,
        ok,
    ):
        return finish(1)

    # -- leg 1: `space` at focused mpv ---------------------------------------
    ctx.fixture.focus_window(rf"^{re.escape(MPV_TITLE)}$")
    fok, fname = kit.active_wait(ctx, rf"(?i){re.escape(MPV_TITLE)}", 8.0)
    if not step("focus-mpv-window", "(fixture)", "the mpv window is the active window", fname, fok):
        return finish(1)
    result["phrases"].append([SPACE_PHRASE])
    try:
        inj = kit.inject(ctx, [SPACE_PHRASE])
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b14/inject-space: {e}")
        return finish(1)
    row = inj.deliver(inj.g_of(1)) or {}
    step(
        "space-delivers-keys-space",
        SPACE_PHRASE,
        "route=command action=keys target=Space",
        f"route={row.get('route')} action={row.get('action')} "
        f"target={row.get('target')} error={row.get('error')}",
        row.get("action") == "keys" and row.get("target") == "Space",
    )
    moved, _ = kit.poll(lambda: status(MPV_DEFAULT) == "Paused", 10.0, 2.0)
    step(
        "space-pauses-focused-mpv",
        SPACE_PHRASE,
        "the focused mpv reaches PlaybackStatus Paused within 10 s",
        f"mpv={status(MPV_DEFAULT)} clementine={status(CLEM)}",
        moved,
    )
    drifted, _ = kit.poll(lambda: status(CLEM) != "Playing", 4.0, 2.0)
    step(
        "space-leaves-unfocused-clementine",
        SPACE_PHRASE,
        "the unfocused clementine stays Playing for 4 s",
        f"clementine={status(CLEM)}",
        not drifted,
    )

    # -- leg 2: `pause this` at focused clementine ---------------------------
    ok, obs = both_playing()
    if not step(
        "both-players-playing-again",
        "(fixture)",
        "both players back to Playing before the second press",
        obs,
        ok,
    ):
        return finish(1)
    ctx.fixture.focus_window(r"(?i)e2e-tone")
    fok, fname = kit.active_wait(ctx, r"(?i)e2e-tone", 8.0)
    if not step(
        "focus-clementine-window",
        "(fixture)",
        "clementine's window is the active window",
        fname,
        fok,
    ):
        return finish(1)
    result["phrases"].append([TOGGLE_ALIAS])
    try:
        inj2 = kit.inject(ctx, [TOGGLE_ALIAS])
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b14/inject-pause-this: {e}")
        return finish(1)
    row2 = inj2.deliver(inj2.g_of(1)) or {}
    step(
        "alias-delivers-keys-space",
        TOGGLE_ALIAS,
        "route=command action=keys target=Space (same entry as 'space')",
        f"route={row2.get('route')} action={row2.get('action')} "
        f"target={row2.get('target')} error={row2.get('error')}",
        row2.get("action") == "keys" and row2.get("target") == "Space",
    )
    moved2, _ = kit.poll(lambda: status(CLEM) == "Paused", 10.0, 2.0)
    step(
        "pause-this-pauses-focused-clementine",
        TOGGLE_ALIAS,
        "the focused clementine reaches PlaybackStatus Paused within 10 s",
        f"clementine={status(CLEM)} mpv={status(MPV_DEFAULT)}",
        moved2,
    )
    drifted2, _ = kit.poll(lambda: status(MPV_DEFAULT) != "Playing", 4.0, 2.0)
    step(
        "pause-this-keeps-mpv-playing",
        TOGGLE_ALIAS,
        "the unfocused mpv stays Playing for 4 s",
        f"mpv={status(MPV_DEFAULT)}",
        not drifted2,
    )

    # -- cleanup gate ----------------------------------------------------------
    ctx.fixture.close_all()
    gone, _ = kit.poll(
        lambda: (
            MPV_DEFAULT.rsplit(".", maxsplit=1)[-1] not in ctx.g.sh_try(f"{ctx.g.env_pre} {qbus}")
            and CLEM.rsplit(".", maxsplit=1)[-1] not in ctx.g.sh_try(f"{ctx.g.env_pre} {qbus}")
        ),
        30.0,
        2.0,
    )
    step(
        "cleanup-players-gone",
        "(fixture)",
        "both players' bus names disappear after close_all",
        f"both_gone={gone}",
        gone,
    )
    notes.append(
        "Space delivery is the daemon's existing keys path "
        "(uinput KEYCODES Space=57 / xdotool keysym); no executor "
        "code changed — the map entry and this scenario are the "
        "whole feature."
    )
    return finish(0 if not ctx.failed_steps else 1)
