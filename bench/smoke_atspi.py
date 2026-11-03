#!/usr/bin/env python3
"""smoke_atspi.py — B1 probe: is the AT-SPI tree rich enough for the v1.5 menu lane?

RUN WITH SYSTEM python3 (not the venv): dnf install python3-pyatspi, then
    python3 bench/smoke_atspi.py [app-name-regex]
GNOME auto-enables the Qt/GTK bridges; on KDE set QT_ACCESSIBILITY=1 (and
QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1) BEFORE launching target apps, then start
this script — an AT-SPI client appearing is what switches apps to expose trees
(Chromium/Electron additionally need --force-renderer-accessibility).

Prints, per matched app: toplevel windows, menu bar items (name + role), and the
Action interface names on a sample of menu items — i.e. exactly what the voice
lane needs ('file menu' -> doAction). Record findings in results/atspi.md.
"""
import re
import sys

try:
    import pyatspi
except ImportError:
    sys.exit("pyatspi missing — dnf install python3-pyatspi (system python3)")

pat = re.compile(sys.argv[1] if len(sys.argv) > 1 else "dolphin|konsole|kwrite|firefox|Firefox", re.I)


def walk(node, depth=0, out=None, cap=250):
    out = out if out is not None else []
    if len(out) >= cap:
        return out
    try:
        name, role = node.name, node.getRoleName()
    except Exception:
        return out
    out.append("  " * depth + f"[{role}] {name!r}")
    for i in range(min(node.childCount, 40)):
        try:
            walk(node.childAtIndex(i), depth + 1, out, cap)
        except Exception:
            pass
    return out


def actions_of(node, found):
    try:
        ifs = node.getLayerInterfaces(pyatspi.INTERFACE_ACTION)
        if ifs:
            acts = pyatspi.Action(node)
            found.append((node.name, [acts.getName(i) for i in range(acts.nActions)]))
    except Exception:
        pass
    for i in range(min(node.childCount, 40)):
        try:
            actions_of(node.childAtIndex(i), found)
        except Exception:
            pass


desktop = pyatspi.Registry.getDesktop(0)
apps = [a for a in desktop if pat.search(a.name or "")]
if not apps:
    sys.exit("no matching apps in the AT-SPI desktop — launch one (e.g. Dolphin) and rerun")
for app in apps:
    print(f"=== app: {app.name!r} ===")
    menus = []
    actions_of(app, menus)
    interesting = [(n, a) for n, a in menus if a and a[0] in ("click", "press", "jump", "activate")]
    print(f"actionable nodes: {len(interesting)}")
    for n, a in interesting[:25]:
        print(f"  {n!r} -> {a}")
    tree = walk(app, cap=80)
    print("--- tree sample ---")
    print("\n".join(tree))
