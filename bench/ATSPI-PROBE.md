# AT-SPI probe runbook (VS-6)

Goal: measure, app by app, whether the AT-SPI tree on THIS host is good enough for
`click <name>` (VS-24) and a numbers overlay (VS-8.2), and record the enablement
contract. One host sitting, ~45 min. Everything runs with **system python3**, not
the voicectl venv (pyatspi is a system package). Evidence lands in
`bench/results/atspi.md` + the JSON artifact; the ruling is a backlog decision.

`bench/probe_atspi.py` is READ-ONLY except for the explicit `--fire` menu test.

## §0 — install + baseline

```bash
dnf install python3-pyatspi python3-gobject          # probe backends
dnf install accerciser                                # eyes on the tree (optional)
```

## §1 — is the a11y bus even up?

```bash
busctl --user status org.a11y.atspi.Registry | head -4
ps -e | grep -E 'at-spi'                              # at-spi-bus-launcher/-registryd
python3 bench/probe_atspi.py --list-apps              # everything on the bus
```

Record: the Registry status line, and the FULL `--list-apps` output
(this is also the answer to "does plasmashell appear at all" for VS-25).

## §2 — launch the probe targets, then run the matrix

Open all of these before probing: Dolphin, Konsole, Kate (long-ish text), Firefox
(one heavy page, e.g. news.ycombinator.com), Chromium/Chrome if installed, one
Electron app, and a GTK app as the control (gedit or gnome-calculator).

```bash
python3 bench/probe_atspi.py --json bench/results/atspi-$(date +%F).json \
  | tee bench/results/atspi-$(date +%F).txt
```

Record per app: the matrix table + every WARNING line.

## §3 — the lazy-bridge experiment (THE design-shaping one)

Question: does merely running an AT-SPI client make Qt apps populate the tree,
or must `QT_ACCESSIBILITY=1` be set BEFORE the app launches?

```bash
env -u QT_ACCESSIBILITY -u QT_LINUX_ACCESSIBILITY_ALWAYS_ON konsole --new-window  # window A
# with window A open, WITHOUT restarting anything:
python3 bench/probe_atspi.py --app konsole
QT_ACCESSIBILITY=1 QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 konsole --new-window        # window B
python3 bench/probe_atspi.py --app konsole
```

Record: interactive-node count for konsole after A, and after B. If A=0 and B>0,
the lane needs a launch contract (env wrapper / VS-22 `open <app>` synergy) —
that is the finding most likely to resize VS-24.

## §4 — the Chromium/Electron flag

The probe already scans `/proc` and annotates each Chromium-family process with
`+force-renderer-accessibility` or `NO-FLAG`. Compare the same page in:

1. the NO-FLAG instance (its matrix row), and
2. `chromium --force-renderer-accessibility` (relaunch and re-probe `--app chromium`).

Record: the two rows side by side (nodes, interactive, named%). Flatpak variant:
if any target is a Flatpak and shows ZERO nodes, note it — the sandbox may be
swallowing the a11y socket (`flatpak info APP | grep -i a11y` to confirm).

## §5 — fire test (VS-6 AC#1: doAction without keystrokes)

Pick a SAFE menu — the Help menu is ideal — and let the probe fire it:

```bash
python3 bench/probe_atspi.py --fire dolphin "Help"     # opens the menu, prints the action
python3 bench/probe_atspi.py --fire dolphin "Delete"   # must REFUSE with blocklist message
```

Then dismiss with Escape. Record: the printed `doAction` line (action name + role),
whether the menu actually opened with zero keystrokes, and that the second command
refused. That is AC#1 evidence.

## §6 — optional: Accerciser eyeball

Run Accerciser while the apps are open: does the Dolphin menu tree show in it,
and do Konsole's menus have labels? Screenshots not needed — one line each.

## What feeds the decision

| Observation in | Decides |
|---|---|
| §1 empty desktop / §2 ZERO-node rows | lane enablement cost (system env vs per-app flags) |
| §3 A vs B konsole counts | VS-24 UX contract: works on open apps, or launch-wrapper only |
| §2 named% per app | build order: `click <name>` first (high %) vs numbers overlay first (low %) |
| §2 rect-ok% | VS-8.2 go/no-go (overlay labels need rects) |
| §4 flagged vs unflagged Chromium | whether Electron/Chromium rows stay in VS-24 acceptance |
| §5 doAction fired | VS-6 AC#1 closes; menu lane green-lights VS-24 scope 1 |
| §1 plasmashell present/absent | VS-25 route: AT-SPI taskbar enumeration vs plasmashell D-Bus, or death |

Write `bench/results/atspi.md` (paste tables + findings), then
`backlog decision create "AT-SPI coverage ruling (VS-6)" -s proposed` and fill the
Context/Decision/Consequences body. Close VS-6 with the evidence in notes.
