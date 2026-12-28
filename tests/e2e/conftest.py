"""Shared pytest fixtures for live-guest end-to-end tests (e2e marker).

One guest session per pytest run: connect -> ensure_runtime -> repo sync
happen once (the VM playbook's "deploy once, run everything" rule), the
desktop comes up once, and every e2e test item runs its own assertions
against that desktop. The stack is chosen with --e2e-stack or
VOICCTL_E2E_STACK (default wayland — decision-13).

The harness classes are REUSED from the existing suite: Ctx/Fixture/probes
from run_scenario.py and the lib kit helpers the scenarios use.
"""

from __future__ import annotations

import asyncio
import json
import os
import time

import pytest

from e2e import run_scenario
from e2e.lib import guest as guest_mod
from e2e.lib import kit
from e2e.lib.focus_ops import send_chord
from e2e.lib.poll import wait_for

E2E_KATE_FILE = "/home/tester/e2e-paste-gate-kate.txt"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--e2e-stack",
        default=os.environ.get("VOICCTL_E2E_STACK", "wayland"),
        choices=["wayland", "x11"],
        help="guest stack (which SSH port) for -m e2e runs; default wayland",
    )


@pytest.fixture(scope="session")
def stack(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--e2e-stack")


@pytest.fixture(scope="session")
def ctx(stack: str):
    """The scenario world (guest handle, fixture, probes, artifact dir), with
    the runtime installed and the repo synced ONCE for the whole session."""
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    art = guest_mod.VM_DIR / "e2e-runs" / f"pytest-{stack}-{stamp}"
    art.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}
    with run_scenario.timed_phase(timings, "guest_connect"):
        handle = guest_mod.connect(stack)
        probe = handle.sh_try("echo LIVE", timeout=15)
    if probe.strip() != "LIVE":
        pytest.skip(
            f"no {stack} guest reachable over ssh ({probe[:120]}) — "
            "boot it with scripts/vm.sh up " + stack
        )
    context = run_scenario.Ctx(handle, art, timings)
    context.stack = stack
    context.log(f"pytest stack={stack} art={art}")
    with context.phase("ensure_runtime"):
        guest_mod.ensure_runtime(handle)
    with context.phase("sync_repo"):
        guest_mod.sync_repo(handle)
    # Before test one: the guest must already have everything the suite
    # needs (baked by the golden recipe); never let a missing package
    # surface as a wall of confusing test failures.
    with context.phase("prereqs"):
        guest_mod.ensure_prereqs(handle)
    # Fresh login session per suite run: one session may serve one full
    # suite, never two. sddm autologin respawns Plasma within seconds of
    # this bounce, and the bounce takes the session bus, the accessibility
    # bus, plasmashell's state and every stale registration with it —
    # reusing a session across runs is how stale registrations leak into
    # the next run as slow chip waits and capture-pending refusals.
    # Per-command ssh survives the bounce
    # (sshd spawns it outside the display session), so only the wait below
    # observes the gap.
    with context.phase("bounce_session"):
        pid_before = set(handle.sh_try("pgrep startplasma || true", timeout=20).split())
        handle.sh_try("sudo systemctl restart sddm; true", timeout=30)
        # systemd returns from the sddm restart before the autologin session
        # exists: the old Plasma can still answer bus queries for a few
        # seconds, and logind only drops/re-grants the uaccess ACL across
        # that window. Gate on the real markers, in order: a startplasma
        # process that is not the dying one, the session bus answering,
        # then the ACL.
        def new_session() -> str | None:
            # plain pgrep matches the process name (startplasma-way/-x1), so
            # the ssh wrapper running it can never match itself the way
            # `pgrep -f` did — a self-match would pass this gate while the
            # old session still owned the uaccess ACL.
            pids = set(handle.sh_try("pgrep startplasma || true", timeout=20).split())
            return "up" if pids - pid_before else None

        asyncio.run(wait_for("the re-autologined startplasma", new_session, timeout=120, interval=2))

        # A fresh clone autologs into golden's default (X11) and sddm
        # drop-ins can lose their name-order merge, so the session type can
        # silently be the OTHER stack — every probe would then measure the
        # wrong compositor while the run claims the requested one.
        # Loud failure here instead of lying probes later.
        session_ps = handle.sh_try("pgrep -a startplasma | head -1", timeout=20)
        expected_bin = "startplasma-wayland" if stack == "wayland" else "startplasma-x11"
        if expected_bin not in session_ps:
            raise RuntimeError(
                f"guest {stack} is not running {expected_bin} "
                f"(got: {session_ps.strip()[:80]!r}) — fix with: "
                f"scripts/vm.sh stack {stack} {stack}"
            )

        def session_up() -> str | None:
            # KWin's window list is the first probe the fixture runs
            # (close_all); locked() answers earlier than the window
            # interface is up, so gate on what the tests actually need.
            # A fresh desktop's list is legitimately empty, so the success
            # sentinel is the absence of ProbeError, not a non-empty dict.
            try:
                context.probes.windows(handle)
            except context.probes.ProbeError:
                return None
            return "up"

        asyncio.run(wait_for("the new session's KWin window list", session_up, timeout=120, interval=3))
        # The bounce drops the logind ACL that TAG+="uaccess" put on
        # /dev/uinput (it follows the active seat session) and logind only
        # re-grants it on a udev event — a trigger fired too early (before
        # session activation) is lost forever. So poll trigger+writability
        # together until the node is writable: that is what every inject
        # needs.
        def acl_back() -> str | None:
            handle.sh_try("sudo udevadm trigger -c change /sys/devices/virtual/misc/uinput || true", timeout=30)
            return "ok" if "ok" in handle.sh_try("[ -w /dev/uinput ] && echo ok || true", timeout=20) else None

        asyncio.run(wait_for("writable /dev/uinput for tester", acl_back, timeout=90, interval=3))
        # Desktop floor, asserted before test one:
        # vm/provision/apply-policy.sh writes [Desktops] Number=2 and kwin
        # reads it at session start, so every session this suite runs in
        # must carry at least two virtual desktops — window-move items
        # speak desktop numbers. Checked here, loudly, so a missing floor
        # fails the run at its cause instead of mid-scenario; the check
        # never creates desktops (the environment owns the floor).
        desktop_floor = 2
        raw_count = handle.sh_try(
            "qdbus-qt6 org.kde.KWin /VirtualDesktopManager "
            "org.kde.KWin.VirtualDesktopManager.count",
            timeout=20,
        ).strip()
        words = raw_count.split()
        if not words or not words[-1].isdigit():
            raise RuntimeError(f"virtual desktop count unreadable after session start: {raw_count[:80]!r}")
        if int(words[-1]) < desktop_floor:
            raise RuntimeError(
                f"guest has {words[-1]} virtual desktop(s), suite floor is "
                f"{desktop_floor} — re-run vm/provision/apply-policy.sh and rebake the golden"
            )
    # Quiet policy AFTER the bounce: it talks to the desktop bus, so a
    # crashed session must be re-logged-in before it is re-asserted, or
    # the call wedges on the dead bus. The [Desktops] floor it writes is
    # already live: kwin read it at this session's start, written by
    # `vm.sh up` at clone boot.
    with context.phase("quiet_policy"):
        guest_mod.apply_quiet_policy(handle)
    yield context
    timings_path = art / "timings.json"
    timings_path.write_text(json.dumps(timings, indent=1), encoding="utf-8")
    context.log(f"artifacts: {art}")


@pytest.fixture(scope="module")
def desktop(ctx):
    """The desktop every e2e test measures on: seat unlocked, accessibility
    on, konsole+kate+dolphin+firefox up, clipboard/PRIMARY holding a known
    sentinel. Yields the sentinel text (selection-invariant assertions).

    Module-scoped on purpose: every module starts from the SAME known
    desktop — leftover windows from the previous module are killed by
    close_all here before the fixture apps are relaunched. With session
    scope, module N's windows would leak into module N+1's focus state.
    The price is Gecko's lazy a11y activation per module (~25 s), paid
    for determinism.

    The gate config is NOT set here — each test states the gate posture it
    measures, so no item can silently inherit the previous item's config.
    Leftover desktop junk from any earlier run (stray apps, open KWin
    effects, the hint overlay) is normalized away: the session starts from
    a known desktop no matter what touched the guest last."""
    ctx.g.sh_try(
        "pkill -f inject_main; pkill -f 'python.*overlay'; "
        "pkill -x mousepad; pkill -x mpv; pkill -x clementine; "
        "pkill -x transmission; true"
    )
    try:
        ctx.fixture.close_all()
    except ctx.probes.ProbeError as e:
        pytest.fail(f"fixture: close_all never settled: {e}")
    kit.unlock_seat(ctx.g, ctx.fixture.qdbus())
    send_chord(ctx, "Escape")  # closes any open KWin effect or dialogue
    try:
        locked = ctx.probes.locked(ctx.g)
    except ctx.probes.ProbeError as e:
        pytest.fail(f"fixture: locked() unreadable: {e}")
    if locked != "no":
        pytest.fail(
            "fixture: the seat stays locked — a locked surface "
            "falsifies AT-SPI focus (VM playbook)"
        )
    kit.enable_a11y(ctx)
    ctx.fixture.konsole_tabs(1, "VS-7")
    ctx.fixture.kate_window(E2E_KATE_FILE)
    ctx.fixture.dolphin("/home/tester")
    # "#notes" scrolls the entry into the viewport at load: below-fold page
    # nodes carry SHOWING=false and the daemon's visibility gate prunes
    # them, so "focus on Notes field" matches nothing on an unscrolled page.
    ctx.fixture.firefox_page(kit.LONG_URL + "#notes")
    # Gecko's content-process a11y tree activates lazily on the first deep
    # walk (~20-30 s chrome-only after launch on a fresh session), so every
    # name spoken against page content needs this settle-wait — VS-133 AC4:
    # the wait sits after the fixture launches.
    asyncio.run(kit.wait_named_rows(ctx, "Notes field", min_count=1))
    sentinel = f"E2E-SENTINEL-{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}"
    try:
        kit.seed_selections(ctx, sentinel)
    except kit.KitError as e:
        pytest.fail(f"fixture: seed sentinel: {e}")
    yield sentinel
    # teardown: leave the desktop as found minus our apps; config edits
    # self-restore at the next sync_repo.
    ctx.g.sh_try("pkill -x konsole; pkill -x kate; pkill -x dolphin; true")
    ctx.g.sh_try("pkill -x firefox; true")


@pytest.fixture(scope="session")
def shots(ctx) -> kit.Shots:
    """Evidence screenshots for the session's artifact dir. Evidence only:
    no e2e assertion may rest on a screenshot unless it names the pixel
    check it performs."""
    return kit.Shots(ctx)
