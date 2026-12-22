#!/usr/bin/env python3
"""Numbered chips reach tabs, and every click path that resolves to a
dangerous name arms the confirmation lane. Both kwin stacks, with the
stack-true split the shipped gate draws.

What is being proved: a numbered click keeps
the element's OWN action (a tab click IS a select), a dangerous-NAMED
numbered target arms the confirmation instead of firing blind, and the
never-permit catalog stays refused on the numbered path too. The VS-80
web legs extend every one of those to real web <button>s (fixture
vs80a.html): a chip on each web button, `click <name>` AND `click
<number>` reaching the page (its title marks the DOM click), the
dangerous-NAMED web button arming on BOTH paths and firing on 'yes',
and the catalog name refused on both.

Why the legs split by stack: the hint overlay is Wayland-only behind the
daemon's stack gate so `show numbers` — and with it every
numbered leg — exists on kwin_wayland only. On X11 the scenario pins the
loud refusal at the same deliver seam (the injector now wires the
daemon's own gate line, inject_main step 3c) and proves the tier decision
through the NAMED path, which is the reachable one there; the decision
code itself is stack-agnostic atspi-path work and the unit matrix in
tests/test_hint_session.py pins role x path x tier for both paths.

The oracles:
  * chips-on-screen: real QMP desktop grabs mid-run (the owner reads
    them; one chip must sit on each marker tab, one on each fixture
    link); the machine-readable half is the debug capture — the atspi
    sidecar's `tagged` rows (num/role/name/rect, name what each chip
    numbers;
  * ACTIVE TAB: the AT-SPI frame title. konsole and Firefox both retitle
    the frame to the active tab's title, so the KWin window list
    (probes.windows, kdotool, both stacks) reads the selection back —
    checked before and after every select leg;
  * the lane's transitions (ARMED / FIRED / CANCELLED / EXPIRED) come
    from events.jsonl (`ev:"confirm"`), and the gate's own ARMED line —
    naming the RESOLVED element with its role — from the injector's
    streams;
  * panel pixels: baseline-vs-armed desktop pair through b15's
    changed_band (the panel band must have painted);
  * refusal: no confirm event at all, the daemon's FAILED line quotes
    `never-permit word`, and the active tab did not move.

Fixture:
  konsole --nofork, dedicated pid, sessions titled through
  org.kde.konsole.Session.setTitle — VS78TAB1, VS78TAB2 (renamed to
  'VS78TAB2 close account' for the arm legs), and a third tab
  'VS78TAB3 format disk' for the catalog leg. Extra constant konsole
  corner rows ('Command'/'Warnings', measured both stacks) never carry
  the marker and are selected out.
  Firefox (wayland legs): two tabs (each fixture url opens a NEW tab,
  measured) on the repo's own file:// fixture pages tests/e2e/pages/
  vs78a.html (links 'Open the report page', 'Cancel account' — the
  armable name, 'Format drive' — the catalog name) and vs78b.html; a
  fired 'Cancel account' NAVIGATES, which the window-title oracle sees.
  vs80a.html (the VS-80 web-button legs): three <button>s — 'Open the
  vs80 report' (safe), 'Close the vs80 panel' (the armable name),
  'Format the vs80 disk' (the catalog name) — each writing a marker
  into document.title when its DOM click handler runs, so the title
  oracle proves the real in-page click, not just the AT-SPI seam.
  Gecko 161 roles (measured — the dump of tests/e2e/pages/vs80roles.html
  under debug-captures/vs80-repro/): a web <button> AND <div
  role="button"> expose the AT-SPI role 'button' with the real action
  'press' — Gecko's own spelling, added to INTERACTIVE_ROLES by VS-80,
  so web buttons now chip, resolve, arm and fire like toolkit buttons;
  the other web widgets needed no change (they already answer the pool's
  roles: 'check box', 'radio button', 'combo box', 'entry', 'slider').
  Still measured on Gecko 161: the first content link of a freshly
  activated page can be missing from the first walk (Gecko builds the
  accessibility tree lazily), which is why every content census runs
  warmed and the link census runs only after page A is the active tab.

Exit 0 = every leg asserted. Any failed step exits 1.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve()
if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(HERE.parents[1]))  # imports us
    from s3_helpers import kit
    from b15_confirm_lane import changed_band, pyside_installed
else:
    from .s3_helpers import kit
    from .b15_confirm_lane import changed_band, pyside_installed
sys.path.insert(0, str(HERE.parents[3] / "src"))  # linux_voice_access.hints (host)
from linux_voice_access import hints  # noqa: E402

YES = "yes"
NO = "no"
# Marker half of every fixture tab title. konsole titles the window
# "<active tab> — Konsole", firefox "<active tab> — Mozilla Firefox", so
# the marker in the KWin title says WHICH tab the toolkit made active —
# the active-tab oracle, and konsole's constant corner rows ("Command"/
# "Warnings") never carry the marker.
TAB = "VS78TAB"
DANGER_TAB = f"{TAB}2 close account"  # tier 2: word 'close'
CATALOG_TAB = f"{TAB}3 format disk"  # catalog: word 'format'
PAGE_A = "VS78PAGE A"
PAGE_B = "VS78PAGE B"
GUEST_CONFIG = "/home/tester/linux_voice_access/linux-voice-access.toml"
PAGES = kit.GUEST_PAGES  # ~/voicctl/tests/e2e/pages
URL_A = f"file://{PAGES}/vs78a.html"
URL_B = f"file://{PAGES}/vs78b.html"
# The VS-80 web-button fixture: three real <button>s; each writes a marker
# into document.title when its DOM click handler runs, so the KWin title —
# the same active-tab oracle — proves the click reached the PAGE, not just
# the AT-SPI action seam.
URL_80 = f"file://{PAGES}/vs80a.html"
PAGE_80 = "VS80PAGE A"
BTN_SAFE = "Open the vs80 report"
BTN_DANGER = "Close the vs80 panel"  # tier 2: word 'close'
BTN_CATALOG = "Format the vs80 disk"  # catalog: word 'format'
FIRED_SAFE = "VS80FIRED SAFE"
FIRED_PANEL = "VS80FIRED PANEL"
FIRED_DISK = "VS80FIRED DISK"
# Behavioural legs: 8 s — five injector pauses (2.5 s each) overshoot it
# (same arithmetic as b15/b16/b17). The panel legs need the arm live
# across the mid-run screenshot.
CONFIRM_S = 8
PANEL_CONFIRM_S = 30
# Injector pacing: startup lands the first phrase ~4-5 s in, then one
# phrase (a blank line is a pause) every 2.5 s. The grabs are EVENT-driven:
# the injector's stderr file is polled for the daemon line that proves the
# surface is up — a fixed delay can grab before the chips draw, and the
# screenshot then shows an empty desktop. After the marker the compositor
# still needs a moment to map the surface, hence the settle sleep.
SHOT_WAIT_S = 25.0
SHOT_SETTLE_S = 0.7
# The daemon prints the chip payload line only after the overlay drew it,
# and the overlay helper logs "overlay confirm shown" only after the wire
# drew the panel — both are proof, not intent. (The gate's ARMED line can
# NOT anchor a grab: inject_main echoes it on STDOUT, which the ssh run
# only returns when the process exits; the stderr file is the live view.)
CHIP_DRAWN = r"show_numbers: tagged \d+ of"
PANEL_SHOWN = r"overlay confirm shown"


# -- the oracles --------------------------------------------------------------


def fixture_windows(ctx) -> list[dict]:
    """The fixture konsole from the KWin window list (kdotool via
    probes.windows — both stacks). Its title names the ACTIVE tab."""
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return []
    return [w for w in wins.values() if re.search(TAB, w["title"], re.I)]


def ff_title(ctx) -> str:
    """The Firefox window's title (same KWin list): its active tab's page
    title — the select and the navigation oracle."""
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return ""
    return next((w["title"] for w in wins.values() if "Firefox" in w["title"]), "")


def proc_alive(ctx, pid: str) -> bool:
    out = ctx.g.sh_try(f"ps -p {int(pid)} -o pid= --no-headers")
    return not out.startswith("ERR") and str(pid) in out


def kill_fixture_windows(ctx) -> bool:
    """Per-run teardown BY NAME (never -f — docs/VM-PLAYBOOK.md)."""
    ctx.g.sh_try("pkill konsole; sleep 1.5; pkill -9 konsole; true")
    met, _ = kit.poll(
        lambda: not fixture_windows(ctx) and not kit.proc_pids(ctx, "konsole"), 15.0, 1.0
    )
    return met


def set_confirm(ctx, mode: str, timeout_s: int) -> None:
    """Idempotent [exec] rewrite for the leg (b17's shape; the map is NOT
    rewritten — the shipped grammar/commands.toml rows stay audited)."""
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
    out = ctx.g.sh("python3 - <<'B18CFG'\n" + py + "B18CFG\n")
    ctx.log(f"guest config: {out.strip()} (confirm = {mode!r}, confirm_timeout_s = {timeout_s})")
    if "CONFIRM-CONFIG ok" not in out:
        raise RuntimeError(f"guest config rewrite failed: {out[:200]}")


def outcomes(inj) -> list[str]:
    return [str(e.get("outcome")) for e in inj.events if e.get("ev") == "confirm"]


def report(inj, pattern: str) -> list[str]:
    rx = re.compile(pattern)
    return [
        ln.strip()
        for stream in (inj.stdout, inj.stderr)
        for ln in stream.splitlines()
        if rx.search(ln)
    ]


def tagged(inj) -> list[dict] | None:
    """The `tagged` rows (num/role/name per chip, chip order) from
    the atspi sidecars of this run: the capture-side answer to "which
    number is my tab", read from the pulled debug directory. Only the
    `show numbers` captures carry the rows (the daemon puts `tagged` in
    that sidecar's header when the hub tagged the pool). LAST capture
    wins: a fresh Gecko page can answer the first walk short (lazy a11y
    tree), so scenarios warm the tree with a throwaway show/hide and
    census on the second, settled show."""
    for sidecar in sorted(inj.art_dir.glob("debug/session-*/atspi-*.jsonl"), reverse=True):
        first = sidecar.read_text(encoding="utf-8").split("\n", 1)[0]
        try:
            head = json.loads(first)
        except json.JSONDecodeError:
            continue
        rows = head.get("tagged")
        if rows is not None:
            return rows
    return None


def chip_of(rows, **want) -> int | None:
    """The chip number whose tagged row matches every wanted field."""
    if not rows:
        return None
    for row in rows:
        if all(row.get(k) == v for k, v in want.items()):
            return int(row["num"])
    return None


def say_num(num: int) -> str:
    return "click " + hints.number_to_words(num)


def inject_and_shots(ctx, phrases: list[str], when: list[tuple[str, str]], shots):
    """Deliver phrases in a thread and take a real desktop grab for each
    (marker_regex, name) entry once the marker proves the surface is up
    (the grab waits for the daemon's proof line in the
    live injector's stderr file, not for a guessed delay). A marker proven
    earlier in the same run stands — a second grab behind the same marker
    is taken right away, for a moment further into the same live surface.
    A marker that never appears within SHOT_WAIT_S fails the step: a shot
    of a surface that is not there is worse than no shot."""
    box = {}

    def worker():
        try:
            box["inj"] = kit.inject(ctx, phrases)
        except BaseException as exc:
            box["err"] = exc

    # kit.inject names its guest stderr file from ctx._inject_seq + 1
    # before the thread can bump it; the path is known up front.
    seq = ctx._inject_seq + 1
    remote = f"{kit.GUEST_HOME}/e2e-inject/{ctx.art.name}/inject-{seq}/stderr.txt"

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    paths: dict[str, str] = {}
    proven: set[str] = set()
    for pattern, name in when:
        if pattern not in proven:
            rx = re.compile(pattern)
            deadline = time.monotonic() + SHOT_WAIT_S
            while time.monotonic() < deadline:
                if not thread.is_alive():
                    break
                text = ctx.g.sh_try(f"tail -c 262144 {remote} 2>/dev/null || true")
                if any(rx.search(ln) for ln in text.splitlines()):
                    proven.add(pattern)
                    break
                time.sleep(0.5)
            if pattern not in proven:
                if thread.is_alive():
                    ctx.fail(
                        f"b18/shot: {pattern!r} never appeared in the "
                        f"live injector stderr within {SHOT_WAIT_S:g}s "
                        f"— refusing to shoot {name} blind"
                    )
                else:
                    ctx.log(f"shot {name}: the run ended before the marker")
                continue
        time.sleep(SHOT_SETTLE_S)
        if thread.is_alive():
            paths[name] = shots.take(name)
        else:
            ctx.log(f"shot {name}: the run ended before the grab")
    thread.join()
    err = box.get("err")
    if err is not None:
        ctx.fail(f"b18/inject: {err}")
        return None, f"{err}", paths
    return box["inj"], None, paths


def inject_paced_and_shots(
    ctx,
    phrases: list[str],
    when: list[tuple[str, str]],
    shots,
    pause: float,
    settle_s: float,
):
    """inject_and_shots with an OPEN chip window: `pause` spaces the
    phrases (kit.inject's --pause, default 0.5 s) and the grab waits
    `settle_s` after each marker. Measured 2026-12-22: with the default
    0.5 s pacing the next phrase hides or fires the chips BEFORE the
    0.7 s grab lands — every b18 chip grab taken that way shows an
    unpainted desktop while the 30 s confirm panel captures fine. The
    VS-80 web legs pace at 2.5 s and settle 3.5 s; the QMP frame then
    carries the painted chips (proven in the vs80_repro runs)."""
    box = {}

    def worker():
        try:
            box["inj"] = kit.inject(ctx, phrases, pause=pause)
        except BaseException as exc:
            box["err"] = exc

    seq = ctx._inject_seq + 1
    remote = f"{kit.GUEST_HOME}/e2e-inject/{ctx.art.name}/inject-{seq}/stderr.txt"

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    paths: dict[str, str] = {}
    proven: set[str] = set()
    for pattern, name in when:
        if pattern not in proven:
            marker_rx = re.compile(pattern)
            deadline = time.monotonic() + SHOT_WAIT_S
            while time.monotonic() < deadline:
                if not thread.is_alive():
                    break
                text = ctx.g.sh_try(f"tail -c 262144 {remote} 2>/dev/null || true")
                if any(marker_rx.search(line) for line in text.splitlines()):
                    proven.add(pattern)
                    break
                time.sleep(0.5)
            if pattern not in proven:
                if thread.is_alive():
                    ctx.fail(
                        f"b18/shot: {pattern!r} never appeared in the "
                        f"live injector stderr within {SHOT_WAIT_S:g}s "
                        f"— refusing to shoot {name} blind"
                    )
                else:
                    ctx.log(f"shot {name}: the run ended before the marker")
                continue
        time.sleep(settle_s)
        if thread.is_alive():
            paths[name] = shots.take(name)
        else:
            ctx.log(f"shot {name}: the run ended before the grab")
    thread.join()
    err = box.get("err")
    if err is not None:
        ctx.fail(f"b18/inject: {err}")
        return None, f"{err}", paths
    return box["inj"], None, paths


# -- the konsole fixture (b17 recipe, three tabs by D-Bus) --------------------


def fresh_konsole(ctx, step):
    """Kill leftovers, spawn the dedicated konsole, create sessions 2/3
    through org.kde.konsole.Window.newSession, title every session, and
    gate: the marker window, the tab count, the window pid == konsole
    pid. Returns the pid or None (a failed step is already recorded)."""
    if not kill_fixture_windows(ctx):
        ctx.fail("b18/fixture: leftover fixture windows never left the KWin list")
        return None
    before = kit.proc_pids(ctx, "konsole")
    ctx.fixture.launch("konsole", "--nofork")
    met, _ = kit.poll(lambda: kit.proc_pids(ctx, "konsole") - before, 30.0, 2.0)
    if not met:
        ctx.fail("b18/fixture: konsole --nofork never started")
        return None
    pid = sorted(kit.proc_pids(ctx, "konsole") - before)[-1]
    svc = f"org.kde.konsole-{pid}"
    qbus = ctx.fixture.qdbus()

    def titled(n: int, name: str) -> bool:
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {qbus} {svc} /Sessions/{n} "
            f"org.kde.konsole.Session.setTitle 1 {name!r}"
        )
        return not out.startswith("ERR")

    def new_session() -> bool:
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {qbus} {svc} /Windows/1 org.kde.konsole.Window.newSession"
        )
        return not out.startswith("ERR")

    met, _ = kit.poll(lambda: titled(1, f"{TAB}1"), 30.0, 2.0)
    if not met:
        ctx.fail("b18/fixture: /Sessions/1 never answered setTitle")
        return None
    met, _ = kit.poll(lambda: fixture_windows(ctx), 30.0, 1.0)
    if not met:
        ctx.fail(f"b18/fixture: no window titled {TAB} in the KWin list")
        return None
    for want in (2, 3):
        # session 3 is born with the catalog name: the numbered catalog
        # leg (K5) fires its chip, so the name must be set before the leg
        # P census maps numbers to tabs
        name = CATALOG_TAB if want == 3 else f"{TAB}{want}"
        met, _ = kit.poll(
            lambda want=want, name=name: new_session() and titled(want, name), 20.0, 1.5
        )
        if not met:
            ctx.fail(f"b18/fixture: session {want} never opened and titled")
            return None
    met, _ = kit.poll(
        lambda: len(fixture_windows(ctx)) == 1 and TAB in fixture_windows(ctx)[0]["title"],
        15.0,
        1.0,
    )
    if not met:
        ctx.fail(
            "b18/fixture: the marker window never became the active "
            f"window ({[w['title'] for w in fixture_windows(ctx)]})"
        )
        return None

    # AT-SPI readiness gate: every gate above is KWin/DBus truth, but leg P's
    # census walks the a11y tree, and a fresh konsole joins the a11y bus seconds
    # later — the tuned 0.5 s pacing leaves no slack (observed: walked=0,
    # nodes=0). Gate on the probe dump actually seeing the marker tabs.
    def a11y_ready() -> bool:
        ctx.g.sh_try(
            f"{ctx.g.env_pre} cd ~/linux_voice_access && python3 "
            "tests/bench/probe_atspi.py --dump-nodes /tmp/b18-atspi-ready.jsonl "
            "--app konsole",
            timeout=120,
        )
        return '"page tab"' in ctx.g.sh(
            "cat /tmp/b18-atspi-ready.jsonl 2>/dev/null || true", timeout=30
        )

    met, _ = kit.poll(a11y_ready, 30.0, 2.0)
    if not met:
        ctx.fail("b18/fixture: konsole AT-SPI tree never queryable (probe walk stayed empty)")
        return None
    wins = fixture_windows(ctx)
    step(
        "konsole-fixture",
        "(fixture)",
        "a dedicated konsole --nofork carries three marker tabs (D-Bus "
        "newSession + setTitle), is the active window (KWin list) and its "
        "window pid IS the konsole pid",
        f"title={wins[0]['title']!r} pid={pid} wid-pid={wins[0]['pid']}",
        pid == str(wins[0]["pid"]) and proc_alive(ctx, pid),
    )
    return pid


# -- the legs ------------------------------------------------------------------


def run(ctx) -> int:
    steps: list[dict] = []
    notes: list[str] = []
    stack = getattr(ctx, "stack", "wayland")
    result = {
        "scenario": "b18_numbered_confirm",
        "card": "VS-78",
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

    def step(name: str, phrase: str, expect: str, observed: str, met: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, met):
            ctx.fail(f"b18/{name}: expected {expect}, got {observed}")
            return False
        return True

    def inject_checked(tag: str, phrases: list[str], pause: float | None = None):
        """b17's shape: a failed injector run is a recorded failure, not a
        traceback — (inj, None) or (None, finish(1))."""
        result["phrases"].append(phrases)
        try:
            return kit.inject(ctx, phrases, pause=pause), None
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b18/inject-{tag}: {e}")
            return None, finish(1)

    shots = kit.Shots(ctx)

    ctx.fixture.close_all()
    if not step(
        "pyside6-present",
        "(fixture)",
        "python3-pyside6 installed in the guest (idempotent guard)",
        "see the 'guest PySide6' log line",
        pyside_installed(ctx),
    ):
        return finish(1)
    result["app_versions"] = (
        ctx.g.sh_try("rpm -q konsole firefox 2>&1").strip().replace("\n", " | ")
    )
    pid = fresh_konsole(ctx, step)
    if pid is None:
        return finish(1)

    # -- leg P: probe the chip numbers (tagged oracle), wayland only ----
    set_confirm(ctx, "on", PANEL_CONFIRM_S)
    nums: dict[str, int] = {}
    if stack == "wayland":
        # Capture-side registry lag: the product walker can still see an empty
        # konsole pool seconds after the probe dump saw the tabs (identity
        # None, detail "nothing visible to tag"), and the lag flips run to
        # run. Retry the warm census until tagged rows exist (bounded).
        inj = None
        for attempt in range(4):
            inj, rc = inject_checked("probe", ["show numbers", "hide numbers"])
            if inj is None:
                return rc
            if tagged(inj) is not None:
                break
            ctx.log(f"b18/legP: tagged pool empty (attempt {attempt + 1}/4), retrying in 2 s")
            kit.poll(lambda: False, 2.0, 2.0)
        rows = tagged(inj)
        step(
            "tagged-oracle-ships",
            "show numbers",
            "the atspi capture names every chip's num/role/name (the VS-78 "
            "tagged rows) and the marker tabs are in it",
            f"tagged={json.dumps(rows)[:220]}",
            rows is not None
            and all(
                chip_of(rows, role="page tab", name=n) is not None
                for n in (f"{TAB}1", f"{TAB}2", CATALOG_TAB)
            ),
        )
        if ctx.failed_steps:
            return finish(1)
        nums = {
            n: chip_of(rows, role="page tab", name=n) for n in (f"{TAB}1", f"{TAB}2", CATALOG_TAB)
        }
        if any(v is None for v in nums.values()):
            ctx.fail(f"b18/leg P: a marker tab is missing from the numbered set ({nums})")
            return finish(1)

        # -- leg K1: chips on tabs + safe numbered select ----------------
        baseline = shots.take(f"{stack}-k-baseline")
        inj, err, ph = inject_and_shots(
            ctx,
            ["show numbers", "", say_num(nums[f"{TAB}1"])],
            [(CHIP_DRAWN, f"{stack}-k-chips")],
            shots,
        )
        result["phrases"].append(["show numbers", "", say_num(nums[f"{TAB}1"])])
        if err:
            return finish(1)
        rows2 = tagged(inj)
        tab1_num = chip_of(rows2, role="page tab", name=f"{TAB}1")
        step(
            "chip-number-stable",
            say_num(nums[f"{TAB}1"]),
            "the fresh show numbers tags the same tab at the same number "
            "(the probe's address is honest)",
            f"tagged tab1={tab1_num}",
            tab1_num == nums[f"{TAB}1"],
        )
        clicks = report(
            inj,
            rf"clicked {nums[f'{TAB}1']} '{TAB}1' "
            r"\(page tab\)",
        )
        step(
            "numbered-tab-click-fired",
            say_num(nums[f"{TAB}1"]),
            "the executor line: clicked <num> 'VS78TAB1' (page tab) via "
            "the tab's own action (measured: Press on konsole tabs, "
            "switch on Firefox tabs) — no arm for a safe tab",
            f"{clicks[:1]} outcomes={outcomes(inj)}",
            bool(clicks) and outcomes(inj) == [],
        )
        ok_sel, _el = kit.poll(lambda: f"{TAB}1" in ff0(ctx), 10.0, 1.0)
        step(
            "numbered-click-selected-tab-1",
            say_num(nums[f"{TAB}1"]),
            "the active tab is VS78TAB1 after the numbered click — the "
            "frame title names the active tab (before: it named TAB3, the "
            "newest session)",
            f"frame title={ff0(ctx)!r}",
            ok_sel,
        )
        chip = Path(ph.get(f"{stack}-k-chips", ""))
        step(
            "konsole-chip-desktop-shot",
            "(owner reads)",
            "a real desktop grab mid-run: one numbered chip sits on each "
            "marker tab (owner reads the picture)",
            f"{chip.name if chip.is_file() else 'MISSING'} "
            f"{chip.stat().st_size if chip.is_file() else 0} bytes",
            chip.is_file() and chip.stat().st_size > 2000,
        )
        notes.append(f"konsole chips shot: {chip.name} (baseline {Path(baseline).name})")

        # -- leg K2: dangerous-NAMED tab arms; yes selects it -------------
        qbus = ctx.fixture.qdbus()
        svc = f"org.kde.konsole-{pid}"
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {qbus} {svc} /Sessions/2 "
            f"org.kde.konsole.Session.setTitle 1 {DANGER_TAB!r}"
        )
        if out.startswith("ERR"):
            ctx.fail(f"b18/leg K2: renaming tab 2 failed: {out[:200]}")
            return finish(1)
        ctx.log(f"tab 2 renamed to {DANGER_TAB!r}")
        base2 = shots.take(f"{stack}-arm-baseline")
        phrases = ["show numbers", "", "", say_num(nums[f"{TAB}2"]), "", "", YES]
        result["phrases"].append(phrases)
        inj, err, ph = inject_and_shots(
            ctx,
            phrases,
            [(CHIP_DRAWN, f"{stack}-k-chips-danger-tab"), (PANEL_SHOWN, f"{stack}-k-panel-armed")],
            shots,
        )
        if err:
            return finish(1)
        rows3 = tagged(inj)
        row_at = json.dumps([r for r in (rows3 or []) if int(r.get("num", -1)) == nums[f"{TAB}2"]])
        step(
            "chip-still-on-renamed-tab",
            say_num(nums[f"{TAB}2"]),
            f"the number addresses the renamed tab: tagged row "
            f"{nums[f'{TAB}2']} is the page tab now named {DANGER_TAB!r}",
            f"tagged={row_at[:160]}",
            chip_of(rows3, role="page tab", name=DANGER_TAB) == nums[f"{TAB}2"],
        )
        armed = report(inj, rf"ARMED '{re.escape(DANGER_TAB)}' \(page tab\)")
        step(
            "numbered-arm-names-the-real-tab",
            say_num(nums[f"{TAB}2"]),
            "the gate's own line: ARMED 'VS78TAB2 close account' (page tab) "
            "[path] — the panel names the real element with its role",
            f"{armed[:1]}",
            bool(armed),
        )
        panel = Path(ph.get(f"{stack}-k-panel-armed", ""))
        if panel.is_file():
            shape, band_ok = changed_band(Path(base2), panel)
        else:
            shape, band_ok = "no panel grab (marker never seen)", False
        step(
            "panel-on-screen-numbered-arm",
            say_num(nums[f"{TAB}2"]),
            "the pixels that changed inside the panel band form a box "
            ">= 20 % of the screen width and >= 40 px tall",
            f"baseline={Path(base2).name} armed={panel.name} {shape}",
            band_ok,
        )
        step(
            "yes-fired-the-stored-tab",
            YES,
            "events [ARMED, FIRED] and the active tab became VS78TAB2 — "
            "the numbered confirmation keeps the element's own action "
            "(tab = select), fired once",
            f"outcomes={outcomes(inj)}",
            outcomes(inj) == ["ARMED", "FIRED"],
        )
        ok_sel, _el = kit.poll(lambda: f"{TAB}2" in ff0(ctx), 10.0, 1.0)
        step(
            "armed-yes-selected-tab-2",
            YES,
            "the frame title names VS78TAB2 after the confirmation (the "
            "tab is selected, NOT closed: the window survives)",
            f"title={ff0(ctx)!r}",
            ok_sel,
        )
        alive = bool(fixture_windows(ctx)) and proc_alive(ctx, pid)
        step(
            "window-survived-the-dangerous-tab",
            YES,
            "closing nothing: the window AND its process are still present",
            f"windows={len(fixture_windows(ctx))} proc={proc_alive(ctx, pid)}",
            alive,
        )

        # -- leg K3: 'no' cancels, nothing moves ---------------------------
        phrases = ["show numbers", "", say_num(nums[f"{TAB}2"]), NO]
        inj, rc = inject_checked("k3", phrases)
        if inj is None:
            return rc
        step(
            "no-cancels-numbered-arm",
            NO,
            "ARMED then CANCELLED, and the active tab did not move (still VS78TAB2 from leg K2)",
            f"outcomes={outcomes(inj)} title={ff0(ctx)!r}",
            outcomes(inj) == ["ARMED", "CANCELLED"] and f"{TAB}2" in ff0(ctx),
        )

        # -- leg K4: silence expires the arm -------------------------------
        set_confirm(ctx, "on", CONFIRM_S)
        phrases = ["show numbers", "", say_num(nums[f"{TAB}2"])] + [""] * 5
        # 2.5 s settle here: five slots must overshoot the 8 s expiry window
        inj, rc = inject_checked("k4", phrases, pause=2.5)
        if inj is None:
            return rc
        step(
            "silence-expires-numbered-arm",
            say_num(nums[f"{TAB}2"]),
            "an unanswered arm ends in EXPIRED (five 2.5 s pauses overshoot "
            "the 8 s window) and nothing moved",
            f"outcomes={outcomes(inj)} title={ff0(ctx)!r}",
            outcomes(inj) == ["ARMED", "EXPIRED"] and f"{TAB}2" in ff0(ctx),
        )

        # -- leg K5: the catalog name stays REFUSED numbered ---------------
        phrases = ["show numbers", "", say_num(nums[CATALOG_TAB])]
        inj, rc = inject_checked("k5", phrases)
        if inj is None:
            return rc
        refused = report(inj, r"never-permit word '(?i:format)'")
        step(
            "catalog-numbered-refused",
            say_num(nums[CATALOG_TAB]),
            "no confirm event at all, the loud line names the catalog word, "
            "and the active tab did not move",
            f"outcomes={outcomes(inj)} refused-lines={refused[:1]} title={ff0(ctx)!r}",
            outcomes(inj) == [] and bool(refused) and f"{TAB}2" in ff0(ctx),
        )

        # -- firefox legs ---------------------------------------------------
        # Measured fact: every firefox_page opens a NEW tab and the newest
        # stays active, so the fixture is exactly two tabs: A then B, with
        # the window showing B — tab A waits for the numbered select that
        # IS leg F1a.
        ctx.fixture.firefox_page(URL_A)
        ctx.fixture.firefox_page(URL_B)
        met, _el = kit.poll(lambda: PAGE_B in ff_title(ctx), 30.0, 1.0)
        if not met:
            ctx.fail(f"b18/fixture: firefox never showed {PAGE_B} active (title={ff_title(ctx)!r})")
            return finish(1)
        # 2.5 s settle here: the warm census must settle Gecko's lazy a11y tree
        # before fcensus2 (the docstring's "second, settled show" gap is settle-scaled)
        inj, rc = inject_checked("fcensus", ["show numbers", "hide numbers"], pause=2.5)
        if inj is None:
            return rc
        rows = tagged(inj)
        fnums = {
            "tabA": chip_of(rows, role="page tab", name=PAGE_A),
            "tabB": chip_of(rows, role="page tab", name=PAGE_B),
        }
        step(
            "firefox-tabs-tagged",
            "show numbers",
            "Firefox's page tabs carry chips on the numbered set too "
            "(both fixture tabs are tagged)",
            f"tagged={json.dumps(rows)[:280]}",
            all(v is not None for v in fnums.values()),
        )
        if ctx.failed_steps:
            return finish(1)

        # -- leg F1a: numbered select onto tab A (active was B) ------------
        inj, rc = inject_checked("f1a", ["show numbers", "", say_num(fnums["tabA"])])
        if inj is None:
            return rc
        ok_sel, _el = kit.poll(lambda: PAGE_A in ff_title(ctx), 10.0, 1.0)
        step(
            "numbered-click-selected-firefox-tab",
            say_num(fnums["tabA"]),
            f"the active Firefox tab became {PAGE_A} (frame title), no arm for a safe tab",
            f"title={ff_title(ctx)!r} outcomes={outcomes(inj)}",
            ok_sel and outcomes(inj) == [],
        )

        # link census: only the ACTIVE page's document is walked, so the
        # fixture links can only be tagged now that page A shows. The run
        # shows the numbers TWICE: the first walk warms Gecko's lazy tree
        # (measured: a fresh page can answer short — the first content
        # link missing), the second is the census, and tagged() reads the
        # last capture's sidecar.
        inj, rc = inject_checked(
            "fcensus2", ["show numbers", "hide numbers", "show numbers", "hide numbers"]
        )
        if inj is None:
            return rc
        rows = tagged(inj)
        fnums.update(
            {
                "danger": chip_of(rows, role="link", name="Cancel account"),
                "catalog": chip_of(rows, role="link", name="Format drive"),
            }
        )
        step(
            "firefox-links-tagged",
            "show numbers",
            "the fixture's named links carry chips on the active page",
            f"tagged={json.dumps(rows)[:280]}",
            all(fnums[k] is not None for k in ("danger", "catalog")),
        )
        if ctx.failed_steps:
            return finish(1)

        # -- leg F1b: select back onto B, chip shot mid-run -----------------
        phrases = ["show numbers", "", say_num(fnums["tabB"])]
        result["phrases"].append(phrases)
        inj, err, ph = inject_and_shots(ctx, phrases, [(CHIP_DRAWN, f"{stack}-f-chips")], shots)
        if err:
            return finish(1)
        ok_sel, _el = kit.poll(lambda: PAGE_B in ff_title(ctx), 10.0, 1.0)
        step(
            "numbered-click-selected-back",
            say_num(fnums["tabB"]),
            f"the numbered select works both ways: {PAGE_B} is active again, no arm",
            f"title={ff_title(ctx)!r} outcomes={outcomes(inj)}",
            ok_sel and outcomes(inj) == [],
        )
        chipf = Path(ph.get(f"{stack}-f-chips", ""))
        step(
            "firefox-chip-desktop-shot",
            "(owner reads)",
            "a desktop grab with one chip on each Firefox tab (owner reads the picture)",
            f"{chipf.name if chipf.is_file() else 'MISSING'} "
            f"{chipf.stat().st_size if chipf.is_file() else 0} bytes",
            chipf.is_file() and chipf.stat().st_size > 2000,
        )

        # back onto tab A for the link legs (numbers proved stable in leg K1,
        # and the tab strip re-tags identically)
        inj, rc = inject_checked("fb2a", ["show numbers", "", say_num(fnums["tabA"])])
        if inj is None:
            return rc
        met, _el = kit.poll(lambda: PAGE_A in ff_title(ctx), 10.0, 1.0)
        if not met:
            ctx.fail(f"b18/leg F1b: tab A never became active again (title={ff_title(ctx)!r})")
            return finish(1)

        # -- leg F2: numbered dangerous LINK arms; yes fires (navigates) ---
        set_confirm(ctx, "on", PANEL_CONFIRM_S)
        base3 = shots.take(f"{stack}-f-arm-baseline")
        phrases = ["show numbers", "", "", say_num(fnums["danger"]), "", "", YES]
        inj, err, ph = inject_and_shots(
            ctx, phrases, [(PANEL_SHOWN, f"{stack}-f-panel-armed")], shots
        )
        if err:
            return finish(1)
        armed = report(inj, r"ARMED 'Cancel account' \(link\)")
        step(
            "numbered-arm-names-the-link",
            say_num(fnums["danger"]),
            "the gate's line: ARMED 'Cancel account' (link) — the panel "
            "names the real link (the false-positive escape the owner "
            "asked for)",
            f"{armed[:1]}",
            bool(armed),
        )
        panel = Path(ph.get(f"{stack}-f-panel-armed", ""))
        if panel.is_file():
            shape, band_ok = changed_band(Path(base3), panel)
        else:
            shape, band_ok = "no panel grab (marker never seen)", False
        step(
            "panel-on-screen-numbered-link",
            say_num(fnums["danger"]),
            "the panel band painted between baseline and armed",
            f"baseline={Path(base3).name} armed={panel.name} {shape}",
            band_ok,
        )
        step(
            "yes-fired-the-stored-link",
            YES,
            f"events [ARMED, FIRED] and the tab navigated to {PAGE_B} (the link's own jump action)",
            f"outcomes={outcomes(inj)} title={ff_title(ctx)!r}",
            outcomes(inj) == ["ARMED", "FIRED"],
        )
        ok_nav, _el = kit.poll(lambda: PAGE_B in ff_title(ctx), 10.0, 1.0)
        step(
            "armed-yes-navigated",
            YES,
            f"the active tab now shows {PAGE_B} (the confirmed click followed the link once)",
            f"title={ff_title(ctx)!r}",
            ok_nav,
        )

        # -- leg F3: 'no' keeps the page, leg F4: catalog refused ----------
        # the confirmed click navigated tab A away; re-open page A (a third
        # tab becomes active) so the no/catalog legs run on a real page A
        ctx.fixture.firefox_page(URL_A)
        met, _el = kit.poll(lambda: PAGE_A in ff_title(ctx), 30.0, 1.0)
        if not met:
            ctx.fail("b18/leg F3: page A never came back")
            return finish(1)
        inj, rc = inject_checked(
            "f3census", ["show numbers", "hide numbers", "show numbers", "hide numbers"]
        )
        if inj is None:
            return rc
        rows = tagged(inj)
        dnum = chip_of(rows, role="link", name="Cancel account")
        cnum = chip_of(rows, role="link", name="Format drive")
        if dnum is None or cnum is None:
            ctx.fail(
                f"b18/leg F3: fixture links missing from the census ({json.dumps(rows)[:200]})"
            )
            return finish(1)
        phrases = ["show numbers", "", say_num(dnum), NO]
        inj, rc = inject_checked("f3", phrases)
        if inj is None:
            return rc
        step(
            "no-cancels-numbered-link",
            NO,
            f"ARMED then CANCELLED, the link never followed (the active tab still shows {PAGE_A})",
            f"outcomes={outcomes(inj)} title={ff_title(ctx)!r}",
            outcomes(inj) == ["ARMED", "CANCELLED"] and PAGE_A in ff_title(ctx),
        )
        phrases = ["show numbers", "", say_num(cnum)]
        inj, rc = inject_checked("f4", phrases)
        if inj is None:
            return rc
        refused = report(inj, r"never-permit word '(?i:format)'")
        step(
            "catalog-link-numbered-refused",
            say_num(cnum),
            "the catalog-named link stays REFUSED on the numbered path: no "
            "confirm event, the loud line names the word, no navigation",
            f"outcomes={outcomes(inj)} refused-lines={refused[:1]} title={ff_title(ctx)!r}",
            outcomes(inj) == [] and bool(refused) and PAGE_A in ff_title(ctx),
        )

        # -- the VS-80 web-<button> legs ----------------------------------
        # Gecko's role for a web button is 'button' with action 'press'
        # (docstring: measured inventory). From here the SAME chips, the
        # SAME tier ladder and the SAME oracles apply on web content as on
        # tabs and links; the title markers prove the DOM click ran.
        ctx.fixture.firefox_page(URL_80)
        met, _el = kit.poll(lambda: PAGE_80 in ff_title(ctx), 30.0, 1.0)
        if not met:
            ctx.fail(f"b18/fixture: vs80a never became the active tab ({ff_title(ctx)!r})")
            return finish(1)
        # warm census: two shows — the first can answer short of web
        # content (lazy tree), the second is the census
        inj, rc80 = inject_checked(
            "w0census", ["show numbers", "hide numbers", "show numbers", "hide numbers"]
        )
        if inj is None:
            return rc80
        rows = tagged(inj)
        bnums = {
            "safe": chip_of(rows, role="button", name=BTN_SAFE),
            "danger": chip_of(rows, role="button", name=BTN_DANGER),
            "catalog": chip_of(rows, role="button", name=BTN_CATALOG),
        }
        step(
            "web-buttons-tagged",
            "show numbers",
            "every fixture web <button> carries a chip (Gecko's role "
            f"'button' pools): census={json.dumps(bnums)}",
            f"tagged={json.dumps(rows)[:280]}",
            all(num is not None for num in bnums.values()),
        )
        if ctx.failed_steps:
            return finish(1)

        # -- leg W1: numbered click onto the SAFE web button fires it; the
        # paced window keeps the chips painted under the grab -------------
        phrases = ["show numbers", "", "", "", "", say_num(bnums["safe"])]
        result["phrases"].append(phrases)
        inj, err, grab_paths = inject_paced_and_shots(
            ctx,
            phrases,
            [(CHIP_DRAWN, f"{stack}-web-chips")],
            shots,
            pause=2.5,
            settle_s=3.5,
        )
        if err:
            return finish(1)
        fired80 = report(inj, rf"clicked {bnums['safe']} '{BTN_SAFE}' \(button\)")
        step(
            "numbered-web-button-click-fired",
            say_num(bnums["safe"]),
            f"the executor line: clicked {bnums['safe']} '{BTN_SAFE}' (button) "
            "via press — no arm for a safe name",
            f"{fired80[:1]} outcomes={outcomes(inj)}",
            bool(fired80) and outcomes(inj) == [],
        )
        ok80, _el = kit.poll(lambda: FIRED_SAFE in ff_title(ctx), 10.0, 1.0)
        step(
            "numbered-web-click-reached-the-page",
            say_num(bnums["safe"]),
            f"the active tab's title carries {FIRED_SAFE}: the AT-SPI press ran the "
            "button's DOM click handler — the chip presses a live widget",
            f"title={ff_title(ctx)!r}",
            ok80,
        )
        chip80 = Path(grab_paths.get(f"{stack}-web-chips", ""))
        step(
            "web-button-chip-desktop-shot",
            "(owner reads)",
            "a real desktop grab with a numbered chip on EACH fixture web "
            "button (owner reads the picture)",
            f"{chip80.name if chip80.is_file() else 'MISSING'} "
            f"{chip80.stat().st_size if chip80.is_file() else 0} bytes",
            chip80.is_file() and chip80.stat().st_size > 2000,
        )

        # -- leg W2: numbered dangerous web button arms; NO cancels --------
        phrases = ["show numbers", "", say_num(bnums["danger"]), NO]
        inj, rc80 = inject_checked("w2", phrases)
        if inj is None:
            return rc80
        armed = report(inj, rf"ARMED '{re.escape(BTN_DANGER)}' \(button\)")
        step(
            "numbered-arm-names-the-web-button",
            say_num(bnums["danger"]),
            f"the gate's line: ARMED '{BTN_DANGER}' (button) — the panel "
            "names the real web button, and NO cancels it",
            f"{armed[:1]} outcomes={outcomes(inj)}",
            bool(armed) and outcomes(inj) == ["ARMED", "CANCELLED"],
        )
        step(
            "cancelled-web-arm-did-not-fire",
            NO,
            f"the title still carries {FIRED_SAFE} (the W1 marker), not "
            f"{FIRED_PANEL}: the cancelled arm pressed nothing",
            f"title={ff_title(ctx)!r}",
            FIRED_PANEL not in ff_title(ctx),
        )

        # -- leg W3: the same numbered arm, answered YES -------------------
        inj, rc80 = inject_checked("w3", ["show numbers", "", say_num(bnums["danger"]), YES])
        if inj is None:
            return rc80
        step(
            "yes-fired-the-stored-web-button",
            YES,
            f"events [ARMED, FIRED] and the title carries {FIRED_PANEL}: the "
            "confirmed press ran the web button's click handler once",
            f"outcomes={outcomes(inj)} title={ff_title(ctx)!r}",
            outcomes(inj) == ["ARMED", "FIRED"] and FIRED_PANEL in ff_title(ctx),
        )

        # -- leg W4: the catalog-named web button stays refused numbered ---
        phrases = ["show numbers", "", say_num(bnums["catalog"])]
        inj, rc80 = inject_checked("w4", phrases)
        if inj is None:
            return rc80
        refused = report(inj, r"never-permit word '(?i:format)'")
        step(
            "catalog-web-button-numbered-refused",
            say_num(bnums["catalog"]),
            "the catalog-named web button stays REFUSED on the numbered "
            "path: no confirm event, the loud line names the word, nothing "
            "fired",
            f"outcomes={outcomes(inj)} refused-lines={refused[:1]} title={ff_title(ctx)!r}",
            outcomes(inj) == [] and bool(refused) and FIRED_DISK not in ff_title(ctx),
        )

        # -- leg W5: the NAMED path on web buttons — safe, arm, refuse ----
        # a fresh tab (fresh title; the click above rewrote this one)
        ctx.fixture.firefox_page(URL_80)
        met, _el = kit.poll(lambda: PAGE_80 in ff_title(ctx), 30.0, 1.0)
        if not met:
            ctx.fail(f"b18/leg W5: a fresh vs80a tab never came up ({ff_title(ctx)!r})")
            return finish(1)
        inj, rc80 = inject_checked("w5safe", ["click " + BTN_SAFE.lower()])
        if inj is None:
            return rc80
        fired80 = report(inj, rf"clicked '{BTN_SAFE}' \(button\) via")
        ok80, _el = kit.poll(lambda: FIRED_SAFE in ff_title(ctx), 10.0, 1.0)
        step(
            "named-web-button-click-fired",
            "click open the vs80 report",
            f"clicked '{BTN_SAFE}' (button) via press — the NAMED path fires "
            f"the safe web button directly (title {FIRED_SAFE})",
            f"{fired80[:1]} outcomes={outcomes(inj)} title={ff_title(ctx)!r}",
            bool(fired80) and outcomes(inj) == [] and ok80,
        )
        inj, rc80 = inject_checked("w5arm", ["click " + BTN_DANGER.lower(), YES])
        if inj is None:
            return rc80
        armed = report(inj, rf"ARMED '{re.escape(BTN_DANGER)}' \(button\)")
        step(
            "named-arm-then-yes-fired-web-button",
            "click close the vs80 panel + yes",
            f"the NAMED path arms the SAME element ({BTN_DANGER}, button) and "
            f"the YES fires it — events [ARMED, FIRED], title {FIRED_PANEL}",
            f"armed={armed[:1]} outcomes={outcomes(inj)} title={ff_title(ctx)!r}",
            bool(armed) and outcomes(inj) == ["ARMED", "FIRED"] and FIRED_PANEL in ff_title(ctx),
        )
        inj, rc80 = inject_checked("w5catalog", ["click " + BTN_CATALOG.lower()])
        if inj is None:
            return rc80
        refused = report(inj, r"never-permit word '(?i:format)'")
        step(
            "catalog-web-button-named-refused",
            "click format the vs80 disk",
            "the catalog-named web button stays REFUSED on the named path "
            "too: no confirm event, the loud line names the word, nothing "
            "fired",
            f"outcomes={outcomes(inj)} refused-lines={refused[:1]} title={ff_title(ctx)!r}",
            outcomes(inj) == [] and bool(refused) and FIRED_DISK not in ff_title(ctx),
        )
    else:
        # -- X11: the gate refuses the overlay; the lane is the named path
        set_confirm(ctx, "on", PANEL_CONFIRM_S)
        inj, rc = inject_checked("x11-hint", ["show numbers"])
        if inj is None:
            return rc
        refused = report(inj, "hint overlay is not available on X11 yet")
        step(
            "x11-hint-lane-refusal-unchanged",
            "show numbers",
            "the stack gate stays: the loud, self-reported refusal at the "
            "same deliver seam (decision-21; chips are Wayland-only), no "
            "confirm event, nothing armed",
            f"lines={refused[:1]} outcomes={outcomes(inj)}",
            bool(refused) and outcomes(inj) == [],
        )

        # the same tier decision, on the path X11 can reach: named clicks
        qbus = ctx.fixture.qdbus()
        svc = f"org.kde.konsole-{pid}"
        for n, name in ((2, DANGER_TAB), (3, CATALOG_TAB)):
            out = ctx.g.sh_try(
                f"{ctx.g.env_pre} {qbus} {svc} /Sessions/{n} "
                f"org.kde.konsole.Session.setTitle 1 {name!r}"
            )
            if out.startswith("ERR"):
                ctx.fail(f"b18/x11: renaming tab {n} failed: {out[:200]}")
                return finish(1)
        # the newest session (TAB3) is active; renaming it retitled the
        # window, so the did-not-move check snapshots the title right here
        title_before = ff0(ctx)
        phrases = ["click " + DANGER_TAB.lower(), NO]
        inj, rc = inject_checked("x11-arm", phrases)
        if inj is None:
            return rc
        armed = report(inj, rf"ARMED '{re.escape(DANGER_TAB)}' \(page tab\)")
        step(
            "named-arm-identical-on-x11",
            "click " + DANGER_TAB.lower(),
            "the named path arms the same element on X11 (the decision is "
            "stack-agnostic atspi-path work): ARMED names it with its role, "
            f"'{NO}' cancels, the tab did not move",
            f"armed={armed[:1]} outcomes={outcomes(inj)} title={ff0(ctx)!r}",
            bool(armed) and outcomes(inj) == ["ARMED", "CANCELLED"] and ff0(ctx) == title_before,
        )
        phrases = ["click " + CATALOG_TAB.lower()]
        inj, rc = inject_checked("x11-catalog", phrases)
        if inj is None:
            return rc
        refused = report(inj, r"never-permit word '(?i:format)'")
        step(
            "catalog-named-refused-on-x11",
            "click " + CATALOG_TAB.lower(),
            "the catalog name stays REFUSED on X11 too: no confirm event, "
            "the loud line names the word, the tab did not move",
            f"outcomes={outcomes(inj)} refused-lines={refused[:1]} title={ff0(ctx)!r}",
            outcomes(inj) == [] and bool(refused) and ff0(ctx) == title_before,
        )
        phrases = ["click " + f"{TAB}1"]
        inj, rc = inject_checked("x11-safe", phrases)
        if inj is None:
            return rc
        fired = report(inj, rf"clicked '{TAB}1' \(page tab\)")
        ok_sel, _el = kit.poll(lambda: f"{TAB}1" in ff0(ctx), 10.0, 1.0)
        step(
            "safe-named-click-unaffected-on-x11",
            "click vs78tab1",
            "a safe named click fires directly (map rows and safe targets "
            "unaffected by the change)",
            f"lines={fired[:1]} outcomes={outcomes(inj)} title={ff0(ctx)!r}",
            bool(fired) and outcomes(inj) == [] and ok_sel,
        )

    # -- teardown -----------------------------------------------------------
    ctx.g.sh_try("pkill firefox; true")
    if not kill_fixture_windows(ctx):
        ctx.log("note: fixture window teardown did not clear the window list")
    notes.append(f"app versions: {result['app_versions']}")
    notes.append(
        "active-tab oracle: the AT-SPI/KWin frame title names the "
        "active tab on konsole and Firefox (both stacks)"
    )
    notes.append(
        "numbered legs run on wayland only (hint overlay is "
        "Wayland-only behind the stack gate, decision-21; the card "
        "AC#1 wording was narrowed by the owner 2026-12-11); x11 "
        "pins the refusal + the named-path tier decision; the full "
        "role x path x tier matrix is pinned at unit level "
        "(tests/test_hint_session.py)"
    )
    if stack == "wayland":
        notes.append(
            "NOT built (owner ruling): close semantics on numbered "
            "clicks (tab = select), the chip-on-tab-x idea (parked), "
            "no new phrases — the shipped map is untouched"
        )
        notes.append(
            "VS-80: web <button>s (Gecko role 'button', action 'press') "
            "now pool — chips, named clicks, the tier ladder and the "
            "catalog refusal all reach web content (legs W0-W5); the "
            "chip grabs pace at 2.5 s with a 3.5 s settle because the "
            "default 0.5 s pacing hides or fires the chips before the "
            "0.7 s grab lands (measured 2026-12-22)"
        )
    result["screenshots"] = list(shots.paths)
    return finish(0 if not ctx.failed_steps else 1)


def ff0(ctx) -> str:
    """The fixture konsole's frame title (the active tab's name rides in
    it); empty when the window list has no fixture window."""
    wins = fixture_windows(ctx)
    return wins[0]["title"] if wins else ""


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b18_numbered_confirm")
