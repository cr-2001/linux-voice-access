#!/usr/bin/env python3
"""states_probe.py — why does voicectl's PyAtspiBackend.states() read EMPTY
for every node while Orca reads states fine on the same host?

Host one-liner (desktop session, plain system python3, no repo imports):

    python3 bench/states_probe.py

Writes the same text to tests/bench/results/states-probe.txt and to stdout.
Always exits 0; every bus/app/node read is guarded so a dead app or a
missing attribute prints as a counted error instead of killing the run
(this replaces the old probe's bare next(), which raised StopIteration
when 'konsole' was not among the listed apps).

What it does:
  1. prints env + a11y-bus diagnostics (XDG_RUNTIME_DIR, /run/user/<uid>/at-spi*,
     org.a11y.Bus GetAddress) to settle the dead-socket sighting
  2. prints the real attribute set on Accessible: getStates / getState /
     get_state_set / queryState, and the STATE_* constant types
  3. samples nodes across up to 3 apps (any names, first 3 with children)
  4. per node, tries 5 read idioms and prints a results table:
       1 pyatspi getStates() + contains(pyatspi.STATE_X)      <- the old,
          broken client call (no such accessor; kept so the failure is visible)
       2 pyatspi getStates() + contains(Atspi.StateType.X)
       3 gi  Atspi.Accessible.get_state_set() + contains(Atspi.StateType.X)  <- now the client
       4 raw list of states (StateSet.getStates()/get_states())
       5 pyatspi getState() + contains(pyatspi.STATE_X)       <- pyatspi alias
  5. prints one conclusion line per idiom and a VERDICT
"""

import glob
import os
import sys
import time
from collections import Counter

OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "results", "states-probe.txt")

#: the four states voicectl ranks on -> (pyatspi attr, Atspi.StateType attr)
WANT = ("ACTIVE", "FOCUSED", "SHOWING", "VISIBLE")

LINES = []


def say(msg=""):
    LINES.append(msg)
    print(msg)


def flush_file():
    try:
        os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
        with open(OUT_PATH, "w", encoding="utf-8") as fh:
            fh.write("\n".join(LINES) + "\n")
    except OSError as exc:
        print(f"[probe] could not write {OUT_PATH}: {exc}", file=sys.stderr)


# ---------------------------------------------------------------------------
# section 1: environment + bus diagnostics (the dead-socket sighting)

def section_env():
    say(f"# at-spi states probe — {time.strftime('%Y-%m-%d %H:%M:%S')} "
        f"python {sys.version.split()[0]} uid {os.getuid()}")
    for var in ("XDG_RUNTIME_DIR", "DISPLAY", "WAYLAND_DISPLAY",
                "DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS",
                "ATSPI_DBUS_IMPLEMENTATION"):
        say(f"  env {var}={os.environ.get(var, '<unset>')}")
    rundir = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    hits = sorted(glob.glob(os.path.join(rundir, "at-spi*")))
    if not hits:
        say(f"  no {rundir}/at-spi* paths found")
    for path in hits:
        inner = []
        try:
            inner = sorted(os.listdir(path))
        except OSError as exc:
            inner = [f"<unreadable: {exc}>"]
        say(f"  {path}: {inner}")
    say("  note: libatspi 2.58 prefers the X root-window AT_SPI_BUS property "
        "over org.a11y.Bus.GetAddress whenever DISPLAY is set and "
        "WAYLAND_DISPLAY is not; a stale property points clients at an old "
        "launcher socket (atspi/atspi-misc.c atspi_get_a11y_bus).")
    try:
        import gi  # noqa: N813
        gi.require_version("Atspi", "2.0")
        from gi.repository import Gio  # noqa: N813
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        addr = bus.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus",
                             "GetAddress", None, None, 0, 3000, None)
        address = addr.unpack()[0]
        say(f"  org.a11y.Bus GetAddress -> {address}")
        if "path=" in address:
            sock = address.split("path=", 1)[1].rstrip("'\"")
            say(f"  that socket exists: {os.path.exists(sock)} ({sock})")
    except Exception as exc:  # noqa: BLE001 - diagnostics must never kill us
        say(f"  org.a11y.Bus GetAddress failed: {type(exc).__name__}: {exc}")
    say()


# ---------------------------------------------------------------------------
# section 2: what does the Accessible class actually expose?

def section_attrs():
    try:
        import pyatspi  # noqa: N813
    except Exception as exc:  # noqa: BLE001
        say(f"FATAL: import pyatspi failed: {type(exc).__name__}: {exc}")
        return None, None
    try:
        import gi  # noqa: N813
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # noqa: N813
    except Exception as exc:  # noqa: BLE001
        say(f"FATAL: gi Atspi unavailable: {type(exc).__name__}: {exc}")
        return pyatspi, None
    say(f"pyatspi {getattr(pyatspi, '__version__', '?')} from "
        f"{getattr(pyatspi, '__file__', '?')}")
    acc = getattr(pyatspi, "Accessible", None)
    if acc is None:
        say("  (pyatspi has no Accessible attribute — odd namespace; "
            "idiom probes below still run per-node)")
    for name in ("getStates", "getState", "get_state_set", "queryState",
                 "getRoleName"):
        say(f"  Accessible.{name}: {hasattr(acc, name) if acc else 'n/a'}")
    consts = []
    for want in WANT:
        pconst = getattr(pyatspi, f"STATE_{want}", None)
        gconst = getattr(Atspi.StateType, want, None) if Atspi else None
        consts.append((want, pconst, gconst))
        say(f"  pyatspi.STATE_{want}={pconst!r} type={type(pconst).__name__}"
            f" int={int(pconst) if isinstance(pconst, int) else 'n/a'} | "
            f"Atspi.StateType.{want}={gconst!r}")
    say()
    return pyatspi, Atspi


# ---------------------------------------------------------------------------
# section 3: sample nodes across >=2 apps, robustly (no bare next())

def collect_nodes(app, cap=12):
    """BFS from the app node, capped; never raises past app level."""
    nodes = []

    def walk(node, depth):
        if len(nodes) >= cap or depth > 3:
            return
        nodes.append(node)
        try:
            count = node.get_child_count()
        except Exception:  # noqa: BLE001
            return
        for i in range(min(count, 12)):
            try:
                child = node.get_child_at_index(i)
            except Exception:  # noqa: BLE001
                continue
            if child is not None:
                walk(child, depth + 1)

    walk(app, 0)
    return nodes


def node_label(node):
    try:
        role = node.get_role_name()
    except Exception:  # noqa: BLE001
        role = "?"
    try:
        name = (node.get_name() or "")[:24]
    except Exception:  # noqa: BLE001
        name = "?"
    return f"{role}:{name}"


def read_idioms(node, pyatspi, Atspi):
    """Run all 5 idioms on one node.

    Returns {idiom_key: (states_found: set, error: str|None)}.
    """
    out = {}
    pconsts = [getattr(pyatspi, f"STATE_{w}", None) for w in WANT]
    gconsts = ([getattr(Atspi.StateType, w, None) for w in WANT]
               if Atspi else [None] * 4)

    def probe(key, getter, consts):
        found, err = set(), None
        try:
            ss = getter()
            if ss is None:
                err = "getter returned None"
            else:
                for want, const in zip(WANT, consts):
                    try:
                        if ss.contains(const):
                            found.add(want)
                    except Exception as exc:  # noqa: BLE001
                        err = f"contains {type(exc).__name__}: {exc}"
                        break
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
        out[key] = (found, err)

    # idiom 1 + 2: pyatspi getStates(), constants from each namespace
    probe(1, lambda: node.getStates(), pconsts)
    probe(2, lambda: node.getStates(), gconsts)

    def gi_set():
        return Atspi.Accessible.get_state_set(node)
    # idiom 3: direct gi call — the canonical libatspi name
    if Atspi is not None:
        probe(3, gi_set, gconsts)
        # idiom 4: raw enumeration of the state set
        try:
            ss = gi_set()
            raw = (ss.getStates() if hasattr(ss, "getStates")
                   else ss.get_states())
            n = len(list(raw or []))
            out[4] = ({"RAW"} if n else set(), None if raw is not None
                      else "getStates/get_states returned None")
        except Exception as exc:  # noqa: BLE001
            out[4] = (set(), f"{type(exc).__name__}: {exc}")
    else:
        out[3] = (set(), "no gi")
        out[4] = (set(), "no gi")

    # idiom 5: pyatspi's patched getState alias (the alias that DOES exist)
    probe(5, lambda: node.getState(), pconsts)
    return out


IDIOM_LABELS = {
    1: "1 pyatspi getStates()+contains(STATE_X)  [old broken call]",
    2: "2 pyatspi getStates()+contains(Atspi.X)",
    3: "3 gi Atspi.Accessible.get_state_set()+contains(Atspi.X)  [the client]",
    4: "4 raw state list getStates()/get_states()",
    5: "5 pyatspi getState()+contains(STATE_X)   [alias fix]",
}


def main():
    section_env()
    pyatspi, Atspi = section_attrs()
    if pyatspi is None:
        say("VERDICT: cannot sample — pyatspi/gi import failed; see above")
        return

    try:
        desktop = pyatspi.Registry.getDesktop(0)
    except Exception as exc:  # noqa: BLE001
        say(f"FATAL: Registry.getDesktop(0) raised "
            f"{type(exc).__name__}: {exc}")
        return

    apps, seen = [], 0
    try:
        count = desktop.get_child_count()
    except Exception as exc:  # noqa: BLE001
        say(f"FATAL: desktop.get_child_count() raised {exc}")
        return
    for i in range(count):
        try:
            app = desktop.get_child_at_index(i)
        except Exception:  # noqa: BLE001
            continue
        if app is None:
            continue
        seen += 1
        try:
            name = app.get_name() or "?"
            nchild = app.get_child_count()
        except Exception as exc:  # noqa: BLE001
            say(f"  app #{i}: unreadable ({type(exc).__name__})")
            continue
        say(f"  app #{i}: {name!r} children={nchild}")
        if nchild > 0 and len(apps) < 3:
            apps.append((name, app))
    say(f"  apps on bus: {seen}; sampling {len(apps)} with children "
        f"(want >= 2: {'yes' if len(apps) >= 2 else 'NO — only apps above'})")
    say()

    stats = {k: Counter() for k in IDIOM_LABELS}          # idiom -> counters
    errs = {k: Counter() for k in IDIOM_LABELS}           # idiom -> errors
    samples = {}                                          # (idiom,name) -> hit
    total_nodes = 0
    for name, app in apps:
        nodes = collect_nodes(app)
        say(f"=== {name}: {len(nodes)} nodes ===")
        for node in nodes:
            total_nodes += 1
            label = node_label(node)
            for key, (found, err) in read_idioms(node, pyatspi,
                                                  Atspi).items():
                if found:
                    stats[key]["hit_nodes"] += 1
                    for state in found:
                        stats[key][state] += 1
                    samples.setdefault((key, name), f"{label} {sorted(found)}")
                if err:
                    errs[key][err[:110]] += 1
        say()

    say(f"=== idiom results over {total_nodes} nodes ===")
    for key in sorted(IDIOM_LABELS):
        hits = stats[key]["hit_nodes"]
        why = ""
        if not hits and errs[key]:
            top_err, top_n = errs[key].most_common(1)[0]
            why = f"  e.g. {top_n}x {top_err}"
        say(f"  {IDIOM_LABELS[key]:56s} states on {hits}/{total_nodes} "
            f"nodes{why}")
        for name in (a for a, _ in apps):
            sample = samples.get((key, name))
            if sample:
                say(f"      e.g. {name}: {sample}")
    say()

    working = [k for k in sorted(IDIOM_LABELS) if stats[k]["hit_nodes"]]
    broken = [k for k in sorted(IDIOM_LABELS) if not stats[k]["hit_nodes"]]
    for key in sorted(IDIOM_LABELS):
        hits = stats[key]["hit_nodes"]
        say(f"idiom {key} returns states: "
            f"{'yes' if hits else 'NO'} ({hits}/{total_nodes} nodes non-empty)")
    if 1 in broken and 3 in working:
        say("VERDICT: pyatspi Accessible has NO getStates() on this host "
            "(it is not the gi-based pyatspi alias table); every client call "
            "raised AttributeError and voicectl swallowed it. Fix: call "
            "get_state_set() (or pyatspi's getState alias), i.e. idiom 3/5.")
    elif 1 in working:
        say("VERDICT: idiom 1 works on this host — the empty states must "
            "come from elsewhere (constants, bus, or app-side gating).")
    else:
        say(f"VERDICT: working idioms = {working or 'NONE'}; "
            f"broken = {broken}; check the error lines above.")


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - always deliver a conclusion + file
        import traceback
        say("PROBE CRASHED:\n" + traceback.format_exc())
    flush_file()
    sys.exit(0)
