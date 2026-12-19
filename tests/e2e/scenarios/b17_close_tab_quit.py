#!/usr/bin/env python3
"""Voice 'close tab' and 'quit', both behind the confirmation lane.
Both stacks.

What is being proved (never close unguarded): the shipped map's
the shipped map's pair — `close tab` (also: "close the tab"; keys Ctrl+w, konsole
overridden to Ctrl+Shift+W) and `quit` (also: "quit app", "exit app"; kde
kwin/Window Close) — arm the lane instead of firing, and the stored row runs
only on the spoken confirmation. The bindings and the close path were
measured on both guests before the rows shipped: firefox 161.0
closes the active tab on Ctrl+W and ignores Ctrl+Shift+W; konsole 26.04.3
closes the active tab on Ctrl+Shift+W, IGNORES Ctrl+W (bash erase-word eats
it) and binds no Ctrl+q at all — measured a silent no-op, so quit rides the
same 'Window Close' path b16 proved, which on a dedicated single-window
konsole took window AND process on each stack.

Why the oracles are honest:
  * window/process presence: the KWin window list (probes.windows = kdotool,
    both stacks) AND `ps -p <pid>` of the fixture's own `konsole --nofork`
    process — gone means both say gone (b16's rule);
  * TAB presence: the AT-SPI page-tab rows of the fixture's window, read with
    tests/bench/probe_atspi.py --app konsole (system python3 + pyatspi — the same
    contract as probes.atspi_dump; the tree is session-bus D-Bus, so the
    oracle is identical on both stacks). Measured 2026-12-11 on both guests:
    konsole's tab list carries two EXTRA constant `page tab` rows named
    "Command" and "Warnings" next to the real tabs (1 tab -> 3 rows,
    2 tabs -> 4, 3 tabs -> 5), so the oracle counts only the fixture-titled
    tabs (every session titled VS321TAB<n> through org.kde.konsole.Session.
    setTitle) — that is also what keeps the window title carrying the marker
    however the active tab moves.
  * the lane's transitions (ARMED / FIRED / CANCELLED / EXPIRED) come from
    events.jsonl (`ev:"confirm"`), and the gate's own ARMED/FIRED lines —
    naming the RESOLVED chord (`keys Ctrl+Shift+w`, konsole's override —
    lowercase w is the uinput KEYCODES spelling, the keypress is the
    measured Ctrl+Shift+W) and the exact close target
    (`kde kwin/Window Close`) — are read from the injector's streams, so
    the daemon's words are evidence too.

Tabs are created by injected Ctrl+Shift+T (the map's `new tab` is the
browser's Ctrl+t, which konsole does not bind), with the fixture window's
focus gated before every chord — a key that lands on another window is a
harness bug, not a tab.

The map is the SYNCED SHIPPED ONE (no guest-side copy): [exec].command_map
defaults to grammar/commands.toml in the guest repo, so the rows under test
are the audited production bytes, SHA256SUMS included. The only config
writes are [exec] confirm/confirm_timeout_s for the leg.

Fixture (per leg, each call a readiness gate):
  1. fixture.close_all() once at the start, then ONE atspi dump — the probe
     enables the a11y bus (org.a11y.Status IsEnabled) before any fixture
     konsole spawns, so their trees are walkable
  2. python3-pyside6 present (idempotent guard; the panel needs it, and an
     arm whose surface cannot come up fails closed with nothing ever firing)
  3. per leg: kill leftover fixture konsoles BY NAME (never -f —
     docs/VM-PLAYBOOK.md), gate the list empty, spawn `konsole --nofork`,
     title every session, gate the tab count and the active window

Legs (one injector run each, fresh fixture window per leg):
  A close tab arm+fire  30 s window: "close tab" + pauses + "yes", baseline
                        screenshot before, a second mid-window from a host
                        thread -> ARMED line names the RESOLVED konsole
                        chord, panel band changed pixels, events [ARMED,
                        FIRED], then: tab count 2 -> 1 AND the window AND
                        its process still PRESENT (closing a tab is not
                        closing a window)
  B close tab 'no'      "close tab", "no" -> ARMED, CANCELLED; tab count
                        still 2, window AND process present
  C quit 'yes'          dedicated 1-tab window: "quit", "yes" -> ARMED
                        (kde kwin/Window Close), FIRED; window GONE from the
                        KWin list AND the konsole pid dead, both oracles
  D quit silence        "quit" + five pauses (> 8 s) -> ARMED, EXPIRED;
                        window AND process still present
  E confirm = off       fresh 2-tab window, confirm = "off": no confirm
                        event at all, the injector names the off mode, and
                        the FIRST utterance closes a tab (count 2 -> 1)
                        while the window AND its process stay present

Exit 0 = every leg asserted. Any failed step exits 1.
"""

from __future__ import annotations

import json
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

TAB_PHRASE = "close tab"
QUIT_PHRASE = "quit"
YES = "yes"
NO = "no"
# The marker half of every fixture tab title: konsole titles the window
# "<tab title> — Konsole", so with sessions titled VS321TAB1/VS321TAB2 the
# frame and every real tab row carry this marker — while konsole's two
# constant extra page-tab rows ("Command"/"Warnings", measured both
# stacks) never do.
TITLE = "VS321TAB"
GUEST_CONFIG = "/home/tester/linux_voice_access/linux-voice-access.toml"
ORACLE_DUMP = "/home/tester/e2e-b17-tabs.jsonl"
# Behavioural legs: 8 s — five injector pauses (2.5 s each) overshoot it, so
# the expiry leg needs no sleep of its own (same arithmetic as b15/b16).
CONFIRM_S = 8
# The panel leg needs the arm to stay live across the mid-run screenshot.
PANEL_CONFIRM_S = 30
PANEL_SHOT_DELAY_S = 6.0


# -- the oracles --------------------------------------------------------------


def fixture_windows(ctx) -> list[dict]:
    """The fixture windows from the KWin window list (kdotool via
    probes.windows — both stacks). Each dict carries the window's own pid."""
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return []
    return [w for w in wins.values() if re.search(TITLE, w["title"], re.I)]


def proc_alive(ctx, pid: str) -> bool:
    """One honest ps read of the dedicated konsole process."""
    out = ctx.g.sh_try(f"ps -p {int(pid)} -o pid= --no-headers")
    return not out.startswith("ERR") and str(pid) in out


def tab_rows(ctx) -> list[tuple[str, str]]:
    """The konsole AT-SPI tree's page-tab rows as (name, window-title) —
    the tab-count oracle, identical on both stacks because the tree is
    session-bus D-Bus. System python3 runs the probe (pyatspi is a system
    package — same contract as probes.atspi_dump, which also ENABLES the
    a11y bus at startup); --app konsole keeps the walk to the fixture."""
    out = ctx.g.sh_try(
        f"{ctx.g.env_pre} cd ~/linux_voice_access && python3 "
        f"tests/bench/probe_atspi.py --dump-nodes {ORACLE_DUMP} "
        "--app konsole",
        timeout=240,
    )
    if out.startswith("ERR"):
        raise kit.KitError(f"tab oracle dump failed: {out[:200]}")
    text = ctx.g.sh(f"cat {ORACLE_DUMP}", timeout=60)
    rows = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            row = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if row.get("role") == "page tab":
            rows.append((str(row.get("name", "")), str(row.get("frame", "")).split("|", 1)[0]))
    return rows


def tab_count(ctx) -> int:
    """Fixture tabs only: the marker-titled rows of the marker-titled
    window. konsole's constant corner rows ("Command"/"Warnings") and any
    untitled foreign tab can never inflate this count."""
    return sum(
        1 for name, frame in tab_rows(ctx) if TITLE in name.upper() and TITLE in frame.upper()
    )


def kill_fixture_windows(ctx) -> bool:
    """Per-leg teardown: kill the fixture konsoles BY NAME (never -f — the
    ssh shell's own command line carries the word, self-kill proven live,
    docs/VM-PLAYBOOK.md), gate on the window list being empty again."""
    ctx.g.sh_try("pkill konsole; sleep 1.5; pkill -9 konsole; true")
    ok, _ = kit.poll(
        lambda: not fixture_windows(ctx) and not kit.proc_pids(ctx, "konsole"), 15.0, 1.0
    )
    return ok


def key_send(ctx, spec: str) -> None:
    """Inject ONE raw chord inside the guest through the daemon's own
    uinput VirtualKeyboard (system python3 + the repo's src; ensure_runtime
    owns the /dev/uinput ACL) — the scenario's only raw-key injection, for
    konsole's new-tab chord Ctrl+Shift+T. Raises naming the helper on any
    failure: a key that never reached the keyboard must not read as a tab
    that never opened."""
    py = (
        "import sys\n"
        "sys.path.insert(0, '/home/tester/linux_voice_access/src')\n"
        "from linux_voice_access import uinput\n"
        "kb = uinput.VirtualKeyboard()\n"
        f"kb.send_paste_chord({spec!r})\nprint('KEYSENT ' + {spec!r})\n"
    )
    out = ctx.g.sh("python3 - <<'B17KEY'\n" + py + "B17KEY\n")
    ctx.log(f"raw chord: {out.strip().splitlines()[-1]}")
    if "KEYSENT" not in out:
        raise kit.KitError(f"raw chord {spec!r} never reached uinput: {out[:200]}")


def set_confirm(ctx, mode: str, timeout_s: int) -> None:
    """Idempotent [exec] rewrite for the leg. The map is NOT rewritten: the
    default [exec].command_map is the synced shipped grammar/commands.toml,
    so the rows under test stay the audited production bytes. Stale keys a
    b15/b16 run may have left are dropped first."""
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
    out = ctx.g.sh("python3 - <<'B17CFG'\n" + py + "B17CFG\n")
    ctx.log(
        f"guest config: {out.strip()} (confirm = {mode!r}, "
        f"confirm_timeout_s = {timeout_s}, map = shipped default)"
    )
    if "CONFIRM-CONFIG ok" not in out:
        raise RuntimeError(f"guest config rewrite failed: {out[:200]}")


def outcomes(inj) -> list[str]:
    """The lane's transitions for this run, in order (b15's rule: filter on
    the event, never per-phrase)."""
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
        "scenario": "b17_close_tab_quit",
        "card": "VS-3.21",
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
            ctx.fail(f"b17/{name}: expected {expect}, got {observed}")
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

    def tabs_state() -> str:
        return f"tabs={tab_count(ctx)} rows={tab_rows(ctx)}"

    shots = kit.Shots(ctx)
    qbus = ctx.fixture.qdbus()

    # -- fixture ----------------------------------------------------------------
    ctx.fixture.close_all()
    # The a11y bus is enabled by the probe itself (org.a11y.Status IsEnabled)
    # — this first dump flips it BEFORE any fixture konsole exists, so every
    # fixture window gets a walkable tree (probe_atspi header: absent/thin Qt
    # rows mean the app predates the enable).
    try:
        first = tab_rows(ctx)
    except kit.KitError as e:
        step(
            "tab-oracle-available",
            "(fixture)",
            "the AT-SPI page-tab oracle runs on this stack (probe_atspi "
            "--app konsole answers; the dump also enables the a11y bus)",
            f"error: {e}",
            False,
        )
        return finish(1)
    ctx.log(f"tab oracle up: {len(first)} page-tab row(s) before any fixture")
    if not step(
        "pyside6-present",
        "(fixture)",
        "python3-pyside6 installed in the guest (idempotent guard)",
        "see the 'guest PySide6' log line",
        pyside_installed(ctx),
    ):
        return finish(1)
    kwin_key = ctx.g.sh_try(
        "kreadconfig6 --file kglobalshortcutsrc --group kwin --key 'Window Close'"
    )
    result["kwin_close_action"] = kwin_key.strip()
    result["app_versions"] = (
        ctx.g.sh_try("rpm -q konsole firefox 2>&1").strip().replace("\n", " | ")
    )

    def inject_checked(tag: str, phrases: list[str], pause: float | None = None):
        result["phrases"].append(phrases)
        try:
            return kit.inject(ctx, phrases, pause=pause), None
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b17/inject-{tag}: {e}")
            return None, finish(1)

    def fresh_window(tag: str, ntabs: int):
        """Kill leftovers, spawn the dedicated window, title every session,
        create the extra tab(s) by injected Ctrl+Shift+T, and gate it all:
        the tab count, the marker title, and the two pids agreeing."""
        if not kill_fixture_windows(ctx):
            ctx.fail(f"b17/{tag}: leftover fixture windows never left the KWin list")
            return None
        before = kit.proc_pids(ctx, "konsole")
        ctx.fixture.launch("konsole", "--nofork")
        ok, _ = kit.poll(lambda: kit.proc_pids(ctx, "konsole") - before, 30.0, 2.0)
        if not ok:
            ctx.fail(f"b17/{tag}: konsole --nofork never started")
            return None
        pid = sorted(kit.proc_pids(ctx, "konsole") - before)[-1]
        svc = f"org.kde.konsole-{pid}"

        def titled(n: int) -> bool:
            out = ctx.g.sh_try(
                f"{ctx.g.env_pre} {qbus} {svc} /Sessions/{n} "
                "org.kde.konsole.Session.setTitle 1 "
                f"{TITLE}{n}"
            )
            return not out.startswith("ERR")

        ok, _ = kit.poll(lambda: titled(1), 30.0, 2.0)
        if not ok:
            ctx.fail(f"b17/{tag}: {svc} /Sessions/1 never answered setTitle")
            return None
        ok, _ = kit.poll(lambda: fixture_windows(ctx), 30.0, 1.0)
        if not ok:
            ctx.fail(f"b17/{tag}: no window titled {TITLE} in the KWin list")
            return None
        wins = fixture_windows(ctx)
        ctx.fixture.focus_window(rf"(?i){re.escape(TITLE)}")
        fok, fname = kit.active_wait(ctx, rf"(?i){re.escape(TITLE)}", 8.0)
        if not fok:
            ctx.fail(
                f"b17/{tag}: the {TITLE} window never became the active "
                f"window (kdotool says {fname!r})"
            )
            return None
        for n in range(2, ntabs + 1):
            # Focus gated IMMEDIATELY before the chord: a keystroke goes to
            # the focused window, so an unfocused fixture is a harness stop,
            # never a phantom tab.
            fok, fname = kit.active_wait(ctx, rf"(?i){re.escape(TITLE)}", 8.0)
            if not fok:
                ctx.fail(f"b17/{tag}: focus lost before the new-tab chord (kdotool says {fname!r})")
                return None
            key_send(ctx, "ctrl+shift+t")
            ok, _ = kit.poll(lambda n=n: titled(n), 20.0, 1.5)
            if not ok:
                ctx.fail(
                    f"b17/{tag}: /Sessions/{n} never answered setTitle — the new tab did not open"
                )
                return None
        want = ntabs
        ok, _ = kit.poll(lambda: tab_count(ctx) == want, 20.0, 1.5)
        if not ok:
            ctx.fail(
                f"b17/{tag}: the tab oracle never reached {want} fixture tab(s): {tabs_state()}"
            )
            return None
        if not step(
            f"{tag}-fixture-window",
            "(fixture)",
            f"a dedicated uniquely-titled window carries {want} "
            f"fixture tab(s) (AT-SPI page-tab oracle), is present "
            f"(KWin list + pid) and active, and its window pid IS "
            "the konsole pid",
            f"{present(pid)} {tabs_state()} wid-pid={wins[0]['pid']}",
            pid == str(wins[0]["pid"]) and proc_alive(ctx, pid) and tab_count(ctx) == want,
        ):
            return None
        return pid

    # -- leg A: 'close tab' arms (panel pair) and 'yes' closes ONE tab -------
    set_confirm(ctx, "on", PANEL_CONFIRM_S)
    pid = fresh_window("a", ntabs=2)
    if pid is None:
        return finish(1)
    phrases_a = [TAB_PHRASE, "", "", YES]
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
        ctx.fail(f"b17/panel-leg: run={err} shot={shot}")
        return finish(1)
    armed_lines = report(
        inj,
        r"ARMED command 'close tab' -> keys "
        r"Ctrl\+Shift\+w",
    )
    step(
        "arm-log-names-the-resolved-chord",
        TAB_PHRASE,
        "the daemon's own log line: ARMED command 'close tab' -> keys "
        "Ctrl+Shift+w (the konsole override resolved for the focused app)",
        f"{armed_lines[:1]}",
        bool(armed_lines),
    )
    shape, band_ok = changed_band(Path(baseline), Path(shot))
    step(
        "panel-on-screen",
        TAB_PHRASE,
        "the pixels that changed inside the panel band form a box "
        ">= 20 % of the screen width and >= 40 px tall (the panel's own "
        "geometry: 430 px, screen-centered)",
        f"baseline={Path(baseline).name} armed={Path(shot).name} {shape}",
        band_ok,
    )
    step(
        "panel-armed-then-confirmed",
        TAB_PHRASE,
        "the arm was live across the whole grab and 'yes' confirmed it (events [ARMED, FIRED])",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "FIRED"],
    )
    fired_lines = report(
        inj,
        r"FIRED command 'close tab' -> keys "
        r"Ctrl\+Shift\+w",
    )
    step(
        "fire-log-names-the-resolved-chord",
        YES,
        "the daemon's FIRED line repeats the same action identity",
        f"{fired_lines[:1]}",
        bool(fired_lines),
    )
    gone_ok, _ = kit.poll(lambda: tab_count(ctx) == 1, 10.0, 1.0)
    step(
        "yes-closed-one-tab",
        YES,
        "the tab count went 2 -> 1 within 10 s of the confirmation (AT-SPI page-tab oracle)",
        tabs_state(),
        gone_ok,
    )
    step(
        "window-survived-the-tab-close",
        YES,
        "closing a tab is not closing a window: the window AND its "
        "process are still present (KWin list AND ps)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )
    notes.append(
        f"panel evidence: {Path(baseline).name} (no arm) vs "
        f"{Path(shot).name} (armed, {PANEL_SHOT_DELAY_S:.0f} s in); "
        f"changed-pixel shape: {shape}"
    )

    # -- legs B..E run on the short window ------------------------------------
    set_confirm(ctx, "on", CONFIRM_S)

    # leg B: "no" cancels — nothing closes
    pid = fresh_window("b", ntabs=2)
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("no", [TAB_PHRASE, NO])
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
        "no-tabs-still-present",
        NO,
        "both tabs survived the cancel (oracle count 2) and the window AND its process are present",
        f"{present(pid)} tabs={tab_count(ctx)}",
        tab_count(ctx) == 2 and bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )

    # leg C: "yes" quits — the dedicated window AND its process go
    pid = fresh_window("c", ntabs=1)
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("quit-yes", [QUIT_PHRASE, YES])
    if inj is None:
        return rc
    step(
        "quit-armed-fired",
        YES,
        "ARMED then FIRED",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "FIRED"],
    )
    quit_armed = report(inj, r"ARMED command 'quit' -> kde kwin/Window Close")
    step(
        "quit-arm-log-names-the-close-target",
        QUIT_PHRASE,
        "the daemon's own log line: ARMED command 'quit' -> kde kwin/Window "
        "Close (the guest-measured close-everything path)",
        f"{quit_armed[:1]}",
        bool(quit_armed),
    )
    gone, _ = kit.poll(lambda: not fixture_windows(ctx) and not proc_alive(ctx, pid), 10.0, 1.0)
    step(
        "quit-window-and-pid-gone",
        YES,
        "the window is GONE from the KWin list AND the dedicated konsole "
        "process is dead within 10 s of the confirmation (both oracles)",
        present(pid),
        gone,
    )
    after = Path(shots.take(f"{stack}-after-quit"))
    step(
        "after-quit-screenshot",
        YES,
        "the after-quit screenshot is a real "
        "full-screen grab (> 2 KB, the desktop itself fills it)",
        f"{after.name} {after.stat().st_size if after.is_file() else 0} bytes",
        after.is_file() and after.stat().st_size > 2000,
    )

    # leg D: silence expires the arm — nothing quits
    pid = fresh_window("d", ntabs=1)
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("quit-expire", [QUIT_PHRASE, "", "", "", "", ""], pause=2.5)
    if inj is None:
        return rc
    step(
        "quit-expire-armed-then-expired",
        QUIT_PHRASE,
        "an unanswered arm ends in EXPIRED (five 2.5 s pauses overshoot the 8 s window)",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "EXPIRED"],
    )
    step(
        "quit-expire-window-still-present",
        QUIT_PHRASE,
        "the window survived the whole armed window (KWin list AND process)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )

    # leg E: confirm = off — the shipped row fires on first contact
    set_confirm(ctx, "off", CONFIRM_S)
    pid = fresh_window("e", ntabs=2)
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("off", [TAB_PHRASE])
    if inj is None:
        return rc
    step(
        "off-arms-nothing",
        TAB_PHRASE,
        "no confirm event at all with confirm = off",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == [],
    )
    step(
        "off-says-so-at-startup",
        TAB_PHRASE,
        "the injector's self-report names the off mode",
        f"{report(inj, 'confirm: OFF')[:1]}",
        bool(report(inj, "confirm: OFF")),
    )
    fired_ok, _ = kit.poll(lambda: tab_count(ctx) == 1, 10.0, 1.0)
    step(
        "off-closes-a-tab-on-first-contact",
        TAB_PHRASE,
        "the FIRST utterance closes the active tab (oracle count 2 -> 1) "
        "while the window AND its process stay present",
        f"{present(pid)} tabs={tab_count(ctx)}",
        fired_ok and bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )

    notes.append(
        "tab oracle: AT-SPI page-tab rows via tests/bench/probe_atspi.py "
        "--app konsole; konsole 26 carries constant extra rows "
        "'Command'/'Warnings' (measured both stacks 2026-12-11: "
        "1 tab -> 3 rows, 2 tabs -> 4) — only VS321TAB<n>-titled "
        "rows count"
    )
    notes.append(
        f"kwin close action (kglobalshortcutsrc [kwin] 'Window Close'): {kwin_key.strip()!r}"
    )
    notes.append(f"app versions: {result['app_versions']}")
    notes.append(
        f"fixture seam: konsole --nofork + org.kde.konsole.Session."
        f"setTitle(n, {TITLE!r}+n) + injected Ctrl+Shift+T for the "
        f"second tab; presence = probes.windows (kdotool) AND "
        f"ps -p <pid>"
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
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b17_close_tab_quit")
