#!/usr/bin/env python3
"""Voice 'close window' closes the ACTIVE window, behind the
confirmation lane. Both stacks.

What is being proved (never close unguarded): the shipped map's
first `confirm = true` row — `close window` (also: "close the window", "close
this window") — arms the lane instead of firing, and KWin's own close action
`kwin/Window Close` runs only on the spoken confirmation. The close target and
its path were measured on both guests before the row shipped (2026-12-11:
kglobalshortcutsrc [kwin] Window Close=Alt+F4,Alt+F4,Close Window, the only
close-shaped kwin action there, and a live invokeShortcut on the exact
executor path closed a uniquely-titled konsole on each stack).

Why the oracles are honest: the fixture is a DEDICATED window — one
`konsole --nofork` per leg (the process IS the window), renamed through
org.kde.konsole.Session.setTitle so the title carries the unique marker
VS15CLOSE. Every presence claim is the same fact read two independent ways:
the KWin window list (probes.windows = kdotool, both stacks) and the process
table (ps -p <pid>). Gone means both say gone; present means both say present.
The lane's transitions (ARMED / FIRED / CANCELLED / EXPIRED) come from
events.jsonl (`ev:"confirm"`), and the gate's own log line — `ARMED command
'close window' -> kde kwin/Window Close` — is read from the injector's stream,
so the daemon's words are evidence too, not only its events.

The map is the SYNCED SHIPPED ONE (no guest-side copy): [exec].command_map
defaults to grammar/commands.toml in the guest repo, so the row under test is
the audited production bytes, SHA256SUMS included. The only config writes are
[exec] confirm/confirm_timeout_s for the leg.

Fixture (per leg, each call a readiness gate):
  1. fixture.close_all() once at the start; per leg, kill leftover fixture
     konsoles BY NAME (pkill -f would match the ssh shell's own command line
     — docs/VM-PLAYBOOK.md) and gate on the window list going empty
  2. python3-pyside6 present (idempotent guard; the panel needs it, and an
     arm whose surface cannot come up fails closed with nothing ever firing)
  3. spawn konsole --nofork, set the unique title, gate: the window appears
     with the marker title whose pid IS the new konsole pid, then focus it
     (kdotool says its name — 'close' acts on the ACTIVE window)

Legs (one injector run each, fresh fixture window per leg):
  A panel-visible   30 s window: "close window" + pauses + "no"; baseline
                    screenshot before the arm, a second one mid-window from
                    a host thread -> ARMED log line + events [ARMED,
                    CANCELLED], the panel band changed pixels, window AND
                    process still present
  B confirm 'yes'   "close window", "yes" -> ARMED, FIRED; the window is
                    GONE: absent from the KWin list AND konsole's pid dead;
                    after-screenshot
  C cancel 'no'     "close window", "no" -> ARMED, CANCELLED; window still
                    present (list AND pid)
  D silence         "close window" + five pauses (> 8 s) -> ARMED, EXPIRED;
                    window still present
  E confirm = off   same shipped row, confirm = "off": no confirm event at
                    all, the injector names the off mode, and the FIRST
                    utterance closes the window (list AND pid gone)

Exit 0 = every leg asserted. Any failed step exits 1.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s3_helpers import kit
    from b15_confirm_lane import changed_band, inject_and_grab, pyside_installed
else:
    from .s3_helpers import kit
    from .b15_confirm_lane import changed_band, inject_and_grab, pyside_installed

PHRASE = "close window"
YES = "yes"
NO = "no"
# The marker half of the window title: konsole titles the window
# "VS15CLOSE — Konsole" after setTitle, so the regex matches only this run's
# dedicated window.
TITLE = "VS15CLOSE"
GUEST_CONFIG = "/home/tester/linux_voice_access/linux-voice-access.toml"
# Behavioural legs: 8 s — five injector pauses (2.5 s each) overshoot it, so
# the expiry leg needs no sleep of its own (same arithmetic as b15).
CONFIRM_S = 8
# The panel leg needs the arm to stay live across the mid-run screenshot.
PANEL_CONFIRM_S = 30
PANEL_SHOT_DELAY_S = 6.0


# -- the two presence oracles -------------------------------------------------


def fixture_windows(ctx) -> list[dict]:
    """The fixture windows from the KWin window list (kdotool via
    probes.windows — both stacks; wmctrl is X11-only). Each dict carries the
    window's own pid (kdotool getwindowpid), so list-presence and
    process-presence stay independent checks of the same window."""
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return []
    return [w for w in wins.values() if re.search(TITLE, w["title"], re.I)]


def proc_alive(ctx, pid: str) -> bool:
    """One honest ps read of the dedicated konsole process."""
    out = ctx.g.sh_try(f"ps -p {int(pid)} -o pid= --no-headers")
    return not out.startswith("ERR") and str(pid) in out


def kill_fixture_windows(ctx) -> bool:
    """Per-leg teardown: kill the fixture konsoles BY NAME (never -f — the
    ssh shell's own command line carries the word, self-kill proven live,
    docs/VM-PLAYBOOK.md), gate on the window list being empty again."""
    ctx.g.sh_try("pkill konsole; sleep 1.5; pkill -9 konsole; true")
    ok, _ = kit.poll(
        lambda: not fixture_windows(ctx) and not kit.proc_pids(ctx, "konsole"), 15.0, 1.0
    )
    return ok


def spawn_window(ctx, qbus: str) -> tuple[str, str] | str:
    """A fresh dedicated window: konsole --nofork (one process = one window),
    renamed through the Session DBus API so the title is unambiguous. Returns
    (konsole_pid, window_pid) — the leg asserts they agree. Raises KitError
    naming the gate that timed out."""
    before = kit.proc_pids(ctx, "konsole")
    ctx.fixture.launch("konsole", "--nofork")
    ok, _ = kit.poll(lambda: kit.proc_pids(ctx, "konsole") - before, 30.0, 2.0)
    if not ok:
        raise kit.KitError("konsole --nofork never started")
    pid = sorted(kit.proc_pids(ctx, "konsole") - before)[-1]
    svc = f"org.kde.konsole-{pid}"

    def titled() -> bool:
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {qbus} {svc} /Sessions/1 org.kde.konsole.Session.setTitle 1 " + TITLE
        )
        return not out.startswith("ERR")

    # The bus object appears a moment after the process does; setTitle is
    # idempotent, so this poll doubles as the readiness gate.
    ok, _ = kit.poll(titled, 30.0, 2.0)
    if not ok:
        raise kit.KitError(f"{svc} /Sessions/1 never answered setTitle")
    ok, _ = kit.poll(lambda: fixture_windows(ctx), 30.0, 1.0)
    if not ok:
        raise kit.KitError(f"no window titled {TITLE} in the KWin list")
    wins = fixture_windows(ctx)
    ctx.fixture.focus_window(rf"(?i){re.escape(TITLE)}")
    fok, fname = kit.active_wait(ctx, rf"(?i){re.escape(TITLE)}", 8.0)
    if not fok:
        raise kit.KitError(
            f"the {TITLE} window never became the active window (kdotool says {fname!r})"
        )
    return pid, str(wins[0]["pid"])


def set_confirm(ctx, mode: str, timeout_s: int) -> None:
    """Idempotent [exec] rewrite for the leg. The map is NOT rewritten: the
    default [exec].command_map is the synced shipped grammar/commands.toml,
    so the row under test stays the audited production bytes. Stale keys a
    b15 run may have left are dropped first."""
    py = (
        "import pathlib\n"
        f"p = pathlib.Path({GUEST_CONFIG!r})\n"
        "t = p.read_text()\n"
        "t = '\\n'.join(ln for ln in t.splitlines()\n"
        "               if not ln.strip().startswith(('confirm', "
        "'command_map')))\n"
        f'block = f"[exec]\\nconfirm = {mode!r}\\n"\n'
        f'block += f"confirm_timeout_s = {timeout_s}\\n"\n'
        "if '[exec]' in t:\n"
        "    t = t.replace('[exec]', block, 1)\n"
        "else:\n"
        "    t += '\\n' + block\n"
        "p.write_text(t)\n"
        "print('CONFIRM-CONFIG ok')\n"
    )
    out = ctx.g.sh("python3 - <<'B16CFG'\n" + py + "B16CFG\n")
    ctx.log(
        f"guest config: {out.strip()} (confirm = {mode!r}, "
        f"confirm_timeout_s = {timeout_s}, map = shipped default)"
    )
    if "CONFIRM-CONFIG ok" not in out:
        raise RuntimeError(f"guest config rewrite failed: {out[:200]}")


def outcomes(inj) -> list[str]:
    """The lane's transitions for this run, in order (b15's rule: the ARMED
    row carries the arming phrase's tag, the answer another tag, so filter
    on the event, never per-phrase)."""
    return [str(e.get("outcome")) for e in inj.events if e.get("ev") == "confirm"]


def report(inj, pattern: str) -> list[str]:
    """The injector's self-report and gate log lines — printed to stdout, so
    search both streams (b15 fact)."""
    rx = re.compile(pattern)
    return [
        ln.strip()
        for stream in (inj.stdout, inj.stderr)
        for ln in stream.splitlines()
        if rx.search(ln)
    ]


def run(ctx) -> int:
    steps: list[dict] = []
    notes: list[str] = []
    stack = getattr(ctx, "stack", "wayland")
    result = {
        "scenario": "b16_close_window",
        "card": "VS-15",
        "stack": stack,
        "phrases": [],
        "steps": steps,
        "notes": notes,
        "screenshots": [],
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(ctx.art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, phrase: str, expect: str, observed: str, ok: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, ok):
            ctx.fail(f"b16/{name}: expected {expect}, got {observed}")
            return False
        return True

    def present(pid: str) -> str:
        """The two-oracle presence string for the fixture window."""
        wins = fixture_windows(ctx)
        return (
            f"kwin-list={len(wins)}x{wins[0]['title'] if wins else '-'} "
            f"proc={'alive' if proc_alive(ctx, pid) else 'gone'}(pid "
            f"{pid})"
        )

    shots = kit.Shots(ctx)
    qbus = ctx.fixture.qdbus()

    # -- fixture ----------------------------------------------------------------
    ctx.fixture.close_all()
    kwin_key = ctx.g.sh_try(
        "kreadconfig6 --file kglobalshortcutsrc --group kwin --key 'Window Close'"
    )
    result["kwin_close_action"] = kwin_key.strip()
    if not step(
        "kwin-close-action-registered",
        "(fixture)",
        "kglobalshortcutsrc [kwin] 'Window Close' registered on this "
        "stack (the guest-measured target of the map row)",
        f"key = {kwin_key.strip()!r}",
        "Alt+F4" in kwin_key,
    ):
        return finish(1)
    if not step(
        "pyside6-present",
        "(fixture)",
        "python3-pyside6 installed in the guest (idempotent guard)",
        "see the 'guest PySide6' log line",
        pyside_installed(ctx),
    ):
        return finish(1)

    def inject_checked(tag: str, phrases: list[str], pause: float | None = None):
        result["phrases"].append(phrases)
        try:
            return kit.inject(ctx, phrases, pause=pause), None
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b16/inject-{tag}: {e}")
            return None, finish(1)

    def fresh_window(tag: str):
        """Kill leftovers, spawn the dedicated window, assert the two pids
        agree (the window's own process IS the dedicated one)."""
        if not kill_fixture_windows(ctx):
            ctx.fail(f"b16/{tag}: leftover fixture windows never left the KWin list")
            return None
        try:
            pid, wpid = spawn_window(ctx, qbus)
        except kit.KitError as e:
            ctx.fail(f"b16/{tag}: {e}")
            return None
        if not step(
            f"{tag}-fixture-window",
            "(fixture)",
            "a dedicated uniquely-titled window is present (KWin list "
            "+ pid) and active, and its window pid IS the konsole pid",
            f"{present(pid)} wid-pid={wpid}",
            pid == wpid and proc_alive(ctx, pid),
        ):
            return None
        return pid

    # -- leg A: 'close window' arms; the panel is on screen ---------------------
    set_confirm(ctx, "on", PANEL_CONFIRM_S)
    pid = fresh_window("a")
    if pid is None:
        return finish(1)
    phrases_a = [PHRASE, "", "", "", NO]
    result["phrases"].append(phrases_a)
    baseline = shots.take(f"{stack}-panel-baseline")
    inj, err, shot = inject_and_grab(
        ctx,
        phrases_a,
        PANEL_SHOT_DELAY_S,
        shots,
        f"{stack}-panel-armed",
        pause=2.5,  # the mid-run shot lands AT 6 s: the run must still be armed then
    )
    if err or inj is None or shot is None:
        ctx.fail(f"b16/panel-leg: run={err} shot={shot}")
        return finish(1)
    armed_lines = report(
        inj,
        r"ARMED command 'close window' -> kde "
        r"kwin/Window Close",
    )
    step(
        "arm-log-names-the-close-action",
        PHRASE,
        "the daemon's own log line: ARMED command 'close window' -> kde kwin/Window Close",
        f"{armed_lines[:1]}",
        bool(armed_lines),
    )
    shape, band_ok = changed_band(Path(baseline), Path(shot))
    step(
        "panel-on-screen",
        PHRASE,
        "the pixels that changed inside the panel band form a box "
        ">= 20 % of the screen width and >= 40 px tall (the panel's own "
        "geometry: 430 px, screen-centered)",
        f"baseline={Path(baseline).name} armed={Path(shot).name} {shape}",
        band_ok,
    )
    step(
        "panel-armed-then-cancelled",
        PHRASE,
        "the arm was live across the whole grab (events [ARMED, CANCELLED]: "
        "the 'no' closed it only at the end of the phrase file)",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "CANCELLED"],
    )
    step(
        "panel-nothing-closed",
        PHRASE,
        "the window is still present while armed (KWin list AND process)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )
    notes.append(
        f"panel evidence: {Path(baseline).name} (no arm) vs "
        f"{Path(shot).name} (armed, {PANEL_SHOT_DELAY_S:.0f} s in); "
        f"changed-pixel shape: {shape}"
    )

    # -- legs B..E run on the short window ---------------------------------------
    set_confirm(ctx, "on", CONFIRM_S)

    # leg B: "yes" fires the stored close
    pid = fresh_window("b")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("yes", [PHRASE, YES], pause=1.5)
    if inj is None:
        return rc
    step(
        "yes-armed-fired",
        YES,
        "ARMED then FIRED",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "FIRED"],
    )
    gone, _ = kit.poll(lambda: not fixture_windows(ctx) and not proc_alive(ctx, pid), 10.0, 1.0)
    step(
        "yes-window-gone",
        YES,
        "the window is GONE from the KWin list AND the dedicated process is "
        "dead within 10 s of the confirmation",
        present(pid),
        gone,
    )
    after = Path(shots.take(f"{stack}-after-fire"))
    step(
        "after-screenshot",
        YES,
        "the after-close screenshot is a real "
        "full-screen grab (> 2 KB, the desktop itself fills it)",
        f"{after.name} {after.stat().st_size if after.is_file() else 0} bytes",
        after.is_file() and after.stat().st_size > 2000,
    )
    fired_lines = report(
        inj,
        r"FIRED command 'close window' -> kde "
        r"kwin/Window Close",
    )
    step(
        "fire-log-names-the-close-action",
        YES,
        "the daemon's FIRED line repeats the same action identity",
        f"{fired_lines[:1]}",
        bool(fired_lines),
    )

    # leg C: "no" cancels — nothing closes
    pid = fresh_window("c")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("no", [PHRASE, NO], pause=1.5)
    if inj is None:
        return rc
    step(
        "no-cancels",
        NO,
        "ARMED then CANCELLED",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "CANCELLED"],
    )
    step(
        "no-window-still-present",
        NO,
        "the window survives the cancel (KWin list AND process)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )

    # leg D: silence expires the arm — nothing closes
    pid = fresh_window("d")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("expire", [PHRASE, "", "", "", "", ""], pause=2.5)
    if inj is None:
        return rc
    step(
        "expire-armed-then-expired",
        PHRASE,
        "an unanswered arm ends in EXPIRED (five 2.5 s pauses overshoot the 8 s window)",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "EXPIRED"],
    )
    step(
        "expire-window-still-present",
        PHRASE,
        "the window survived the whole armed window (KWin list AND process)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )

    # leg E: confirm = off — the shipped row fires on first contact
    set_confirm(ctx, "off", CONFIRM_S)
    pid = fresh_window("e")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("off", [PHRASE])
    if inj is None:
        return rc
    step(
        "off-arms-nothing",
        PHRASE,
        "no confirm event at all with confirm = off",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == [],
    )
    step(
        "off-says-so-at-startup",
        PHRASE,
        "the injector's self-report names the off mode",
        f"{report(inj, 'confirm: OFF')[:1]}",
        bool(report(inj, "confirm: OFF")),
    )
    gone, _ = kit.poll(lambda: not fixture_windows(ctx) and not proc_alive(ctx, pid), 10.0, 1.0)
    step(
        "off-closes-on-first-contact",
        PHRASE,
        "the FIRST utterance closes the window: absent from the KWin list "
        "AND the dedicated process dead",
        present(pid),
        gone,
    )

    notes.append(
        f"kwin close action (kglobalshortcutsrc [kwin] 'Window Close'): {kwin_key.strip()!r}"
    )
    notes.append(
        f"fixture seam: konsole --nofork + org.kde.konsole.Session."
        f"setTitle(1, {TITLE!r}) -> title '{TITLE} — Konsole'; "
        f"presence = probes.windows (kdotool) AND ps -p <pid>"
    )
    notes.append(f"PySide6: {ctx.g.sh_try('rpm -q python3-pyside6').strip()}")
    notes.append(
        f"confirm_timeout_s: panel leg {PANEL_CONFIRM_S}, legs B-E "
        f"{CONFIRM_S}; map = shipped grammar/commands.toml"
    )
    if not kill_fixture_windows(ctx):
        ctx.log("note: fixture window teardown did not clear the window list")
    result["screenshots"] = list(shots.paths)
    return finish(0 if not ctx.failed_steps else 1)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b16_close_window")
