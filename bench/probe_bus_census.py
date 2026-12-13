#!/usr/bin/env python3
"""Read-only AT-SPI bus census through voicectl's own backend classes.

Prints, for every application node on the accessibility bus (or just those
matching an optional name filter): bus name, child (window) count, app-node
states; and per window child: frame name, role, states, and the screen box
exactly as the daemon's VS-66 gate reads it. No actions fired, no tree
walked, no config written - pure reads through voicectl.atspi's
make_backend(), _states() and _window_box(), the same accessors the
daemon's AT-SPI walk uses in-process.

Run inside the live graphical session:
    PYTHONPATH=~/src/voicectl/src \
        python3 vs85_busdump.py 2>&1 | tee /tmp/vs85-bus-$(date +%H%M%S).txt
    PYTHONPATH=~/src/voicectl/src \
        python3 vs85_busdump.py dolphin 2>&1 | tee /tmp/vs85-dolphin-$(date +%H%M%S).txt
"""
import sys

from voicectl import atspi

be = atspi.make_backend()
if be is None:
    sys.exit(atspi.NO_CLIENT_REASON)

want = sys.argv[1].lower() if len(sys.argv) > 1 else None
desktop = be.desktop()
count = be.child_count(desktop)
print(f"backend={be.id} bus_apps={count}")
for i in range(count):
    try:
        app = be.child(desktop, i)
        name = be.name(app) or ""
    except Exception as e:
        print(f"app[{i}] <unreadable {e.__class__.__name__}: {e}>")
        continue
    if want and want not in name.lower():
        continue
    try:
        windows = be.child_count(app)
    except Exception as e:
        windows = -1
    print(f"== app[{i}] {name!r} windows={windows} "
          f"app_states={sorted(atspi._states(be, app))}")
    for w in range(max(windows, 0)):
        try:
            win = be.child(app, w)
            print(f"   frame[{w}] name={be.name(win)!r} "
                  f"role={be.role(win)} "
                  f"states={sorted(atspi._states(be, win))} "
                  f"box={atspi._window_box(be, win)}")
        except Exception as e:
            print(f"   frame[{w}] <unreadable {e.__class__.__name__}: {e}>")
