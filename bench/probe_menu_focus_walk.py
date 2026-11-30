#!/usr/bin/env python3
"""probe_menu_focus_walk.py — VS-41: do GTK3 menu-item NAMES appear only
while the item is FOCUSED/SELECTED?

Runs WITH SYSTEM python3 (pyatspi) on the desktop host; keys go through
the daemon's own uinput VirtualKeyboard in a SECOND process (venv python +
repo src, exactly the a9 scenario's channel), because this measurement
touches live input while the AT-SPI walk stays read-only.

Sequence: optional --open chords, then for each of --steps steps: walk the
app tree, print one JSONL line per node whose role matches --role (wide
state set + every name path), then send --step-key (default Down). A step
of states gaining "focused"/"selected" next to a newly non-empty name is
the focus-then-read signature this probes.

SAFETY: reads only (Action.doAction is never called); the only injected
input is the key chords passed in, ending with --escape (default Escape)
so no menu is left open.
"""
import argparse
import json
import re
import subprocess
import sys
import time

#: state names read per node — the probe's four plus the ones a focus
#: move flips (a stale name may ride a "selected" item without "focused")
STATE_LABELS = ("focused", "selected", "showing", "visible", "active",
                "expandable", "expanded")

MAX_NODES_PER_STEP = 200


def read_names(n):
    """Every candidate name path of one node as a dict; failures become
    ERR sentinels, which are measurements too."""
    out = {}
    try:
        out["name"] = (n.name or "").strip()
    except Exception as e:
        out["name"] = f"ERR:{e.__class__.__name__}"
    for key, names in (("visible", ("getVisibleName", "get_visible_name")),
                       ("localized", ("getLocalizedName",
                                      "get_localized_name"))):
        out[key] = "NO-ACCESSOR"
        for fn in names:
            f = getattr(n, fn, None)
            if f is None:
                continue
            try:
                v = f()
                out[key] = v if isinstance(v, str) else ("" if v is None
                                                         else str(v))
            except Exception as e:
                out[key] = f"ERR:{e.__class__.__name__}"
            break
    try:
        it = n.queryText()
        cnt = int(getattr(it, "characterCount", 0) or 0)
        if cnt == 0:
            out["text"] = ""
        else:
            last = None
            out["text"] = "ERR:?"
            for nm in ("getText", "queryText"):
                f = getattr(it, nm, None)
                if f is None:
                    continue
                try:
                    out["text"] = f(0, max(cnt - 1 if nm == "queryText"
                                           else cnt, 0)) or ""
                    break
                except Exception as e:
                    last = e.__class__.__name__
            if str(out["text"]).startswith("ERR"):
                out["text"] = f"ERR:{last}"
        out["text_chars"] = cnt
    except NotImplementedError:
        out["text"] = None
    except Exception as e:
        out["text"] = f"ERR:{e.__class__.__name__}"
    return out


def states_of(n, consts):
    try:
        ss = n.getStateSet() if hasattr(n, "getStateSet") \
            else n.get_state_set()
        if ss is None:
            return []
        return sorted(lab for lab, c in consts.items() if ss.contains(c))
    except Exception:
        return []


def actions_of(n):
    try:
        ia = n.queryAction()
    except NotImplementedError:
        return []
    except Exception:
        return ["ERR"]
    try:
        cnt = getattr(ia, "nActions", None)
        if cnt is None:
            cnt = ia.get_n_actions()
        nm = getattr(ia, "getName", None) or ia.get_action_name
        return [nm(i) or "" for i in range(cnt)]
    except Exception:
        return ["ERR"]


def walk_step(app, consts, role_re, step, tstamp):
    """Fresh DFS of the app tree; yields one record per role match."""
    child = lambda n, i: (getattr(n, "getChildAtIndex", None)
                          or n.childAtIndex)(i)
    stack = [(app, [(app.name or "<app>")])]
    walked = emitted = 0
    while stack:
        n, segs = stack.pop()
        try:
            role = n.getRoleName()
        except Exception:
            continue
        walked += 1
        try:
            cc = n.childCount
        except Exception:
            cc = 0
        for i in reversed(range(cc)):
            try:
                stack.append((child(n, i), segs + [role]))
            except Exception:
                continue
        if role == "application" or not role_re.search(role):
            continue
        if emitted >= MAX_NODES_PER_STEP:
            return
        rec = {"step": step, "t": round(tstamp, 3), "walked": walked,
               "path": "/".join(segs[-4:]), "role": role,
               "states": states_of(n, consts),
               "actions": actions_of(n)}
        rec.update(read_names(n))
        yield rec
        emitted += 1


def inject(venv_py, src, chords):
    """The a9 scenario's exact keyboard channel: daemon VirtualKeyboard,
    venv python, repo src on sys.path. Returns (ok, detail)."""
    if not chords:
        return True, ""
    script = ("import sys; sys.path.insert(0, "
              f"'{src}')\n"
              "from voicectl.uinput import VirtualKeyboard\n"
              "with VirtualKeyboard() as k:\n"
              f"    for c in {chords!r}:\n"
              "        k.send(c)\n")
    r = subprocess.run([venv_py, "-c", script], capture_output=True,
                       text=True, timeout=30)
    ok = r.returncode == 0
    return ok, (r.stderr or r.stdout or "").strip()[:200]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1][:400])
    ap.add_argument("--app", required=True,
                    help="regex matching the AT-SPI app node name")
    ap.add_argument("--role", default=r"(menu item|check menu item|"
                                      r"radio menu item|menu|label|page tab)",
                    help="role regex for the nodes to record")
    ap.add_argument("--open", default="",
                    help="space-separated chords that open the menu, e.g. "
                         "'alt+f' or 'F10 Down' (uinput names)")
    ap.add_argument("--steps", type=int, default=4,
                    help="reads after each --step-key (default 4)")
    ap.add_argument("--step-key", default="Down")
    ap.add_argument("--settle", type=float, default=0.7,
                    help="seconds to wait after each key before reading")
    ap.add_argument("--escape", default="Escape",
                    help="final chord so no menu is left open ('' to skip)")
    ap.add_argument("--venv-py", default="/home/tester/voicectl/.venv/bin/"
                                         "python")
    ap.add_argument("--src", default="/home/tester/voicectl/src")
    args = ap.parse_args()

    import pyatspi
    consts = {}
    for ns in (pyatspi, getattr(pyatspi, "state", None)):
        if ns is None:
            continue
        for lab in STATE_LABELS:
            c = getattr(ns, f"STATE_{lab.upper()}", None)
            if c is not None:
                consts[lab] = c
    missing = [l for l in STATE_LABELS if l not in consts]
    if missing:
        print(json.dumps({"meta": "STATE-CONSTANTS-MISSING",
                          "missing": missing}))

    pat = re.compile(args.app, re.I)
    role_re = re.compile(args.role, re.I)
    app = None
    d = pyatspi.Registry.getDesktop(0)
    for i in range(d.childCount):
        try:
            a = d[i]
            if a is not None and pat.search(a.name or ""):
                app = a
                break
        except Exception:
            continue
    if app is None:
        sys.exit(f"focus-walk: no app node matches /{args.app}/")

    print(json.dumps({"meta": "start", "app": app.name,
                      "open": args.open, "steps": args.steps,
                      "step_key": args.step_key,
                      "time": time.strftime("%F %T")}))
    if args.open:
        ok, detail = inject(args.venv_py, args.src, args.open.split())
        print(json.dumps({"meta": "open-keys", "ok": ok, "detail": detail}))
        time.sleep(args.settle)
    for step in range(args.steps):
        t = time.time()
        for rec in walk_step(app, consts, role_re, step, t):
            print(json.dumps(rec, ensure_ascii=False))
        if step < args.steps - 1:
            ok, detail = inject(args.venv_py, args.src, [args.step_key])
            print(json.dumps({"meta": "key", "step": step,
                              "key": args.step_key, "ok": ok,
                              "detail": detail}))
            time.sleep(args.settle)
    if args.escape:
        inject(args.venv_py, args.src, args.escape.split())
    print(json.dumps({"meta": "done"}))


if __name__ == "__main__":
    main()
