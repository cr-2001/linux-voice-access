#!/usr/bin/env python3
"""probe_atspi.py — VS-6 probe: measure the AT-SPI surface app by app on this host.

RUN WITH SYSTEM python3 (not the venv):
    dnf install python3-pyatspi          # backend 1 (preferred)
    dnf install python3-gobject         # backend 2 fallback (gi Atspi, no pyatspi)
    python3 tests/bench/probe_atspi.py [options]

WHAT IT MEASURES, per AT-SPI app matching --app (default: the toolkit
representatives from tests/bench/ATSPI-PROBE.md):
  walked       node count and wall time of the tree walk (D-Bus cost)
  interactive  nodes that are actionable or role-interactive
  named        share of interactive nodes with a usable name
               (own name, or a LABELLED_BY relation)
  action       share exposing an Action interface with >=1 action
  rect-ok      share whose Component rect is plausible (w>0, h>0)
  text         nodes exposing Text with >0 characters
  menu bar     child names of the first menu bar found (the File/Edit/View proof)
  vocab        action names seen (the verb-matching vocabulary)

SAFETY: the walk is READ-ONLY. Actions are never fired except via the explicit
--fire mode, which only fires menu-role elements, refuses dangerous names
(delete/close/quit/...), and prints what it did. The open menu/dialog is
dismissed BY HAND (Escape).

KDE NOTE (source-settled, see tests/bench/ATSPI-PROBE.md): the gate is org.a11y.Status
IsEnabled, and this probe writes it true at startup exactly as the daemon does —
on at-spi2 >= 2.61 a client that REGISTERS EVENTS would flip it instead, and this
walk registers none. Absent/thin Qt rows after the write mean the app predates
the enable: relaunch it. The walk does double as the Chromium tree wake
(GetRelationSet/GetAttributes). Browsers also need the gate true at LAUNCH.

Outputs: human matrix on stdout, a paste-ready markdown table, with
--json an artifact for tests/bench/results/ (evidence — commit it), and with
--dump-nodes PATH the interactive nodes as JSONL — the input of
tests/bench/bench_atspi_resolve.py, which replays VS-24's name resolver offline.
Findings writeup + the enablement experiments (IsEnabled A/B, lazy Qt bridge,
Chromium wake sequence) live in tests/bench/ATSPI-PROBE.md.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter

INTERACTIVE_ROLES = {
    "push button",
    "toggle button",
    "check box",
    "radio button",
    "menu",
    "menu item",
    "check menu item",
    "radio menu item",
    "entry",
    "password text",
    "combo box",
    "list item",
    "table cell",
    "link",
    "slider",
    "spin button",
    "page tab",
    "column header",
    "row header",
}
# --fire refuses these verbs outright (repo invariant: no destructive actions).
DANGEROUS = re.compile(
    r"(?i)\b(delete|remove|empty trash|trash|quit|close|force|kill|format|"
    r"shutdown|restart|log ?out|erase|clear|discard|revert|cancel)\b"
)
# Processes whose AT-SPI tree is flag-gated (Chromium family / Electron).
FLAGGED_PROC = re.compile(
    r"(?i)^(chrome|chromium|chromium-browser|google-chrome|code|codium|"
    r"electron|slack|spotify|vivaldi|opera|brave-browser|teams|discord)$"
)
FIRE_ACTIONS = ("click", "press", "open", "select")
#: the state names the dump records, in the spelling STATE_<UPPER> uses
_STATE_LABELS = ("active", "focused", "showing", "visible")
#: --inspect-node reads these: the dump's four plus the selection/focus
#: states that decide whether a focus-then-read name path is viable (VS-41)
_WIDE_STATE_LABELS = (
    "active",
    "focused",
    "selected",
    "showing",
    "visible",
    "expandable",
    "expanded",
)


def _try_accessors(obj, names):
    """`--inspect-node` single-name reads: try each accessor spelling the
    binding may use (camelCase pyatspi vs snake_case gi), return the first
    string it yields. A failure is reported as an ``ERR:<Exc>`` sentinel
    and a missing accessor as ``NO-ACCESSOR`` — both are evidence: WHICH
    spelling fails is part of the name-path answer."""
    for nm in names:
        fn = getattr(obj, nm, None)
        if fn is None:
            continue
        try:
            v = fn()
        except Exception as e:
            return f"ERR:{e.__class__.__name__}"
        return v if isinstance(v, str) else ("" if v is None else str(v))
    return "NO-ACCESSOR"


class PyAtspiBackend:
    """Preferred path: the pyatspi wrapper. query* raises NotImplementedError
    when a node lacks the interface; every accessor stays defensive because
    the tree may die mid-walk (app exits, D-Bus timeout)."""

    id = "pyatspi"

    def __init__(self):
        import pyatspi

        self._p = pyatspi
        self._consts: dict | None = None
        self._wconsts: dict | None = None
        self.states_api = ""

    def desktop(self):
        return self._p.Registry.getDesktop(0)

    def name(self, n):
        return n.name or ""

    def role(self, n):
        return n.getRoleName()

    def child_count(self, n):
        return n.childCount

    def child(self, n, i):
        # Fedora pyatspi builds expose camelCase wrappers (getChildAtIndex);
        # accept either spelling — the wrong one raises AttributeError deep in
        # every walk and looked exactly like a dead Qt bridge.
        fn = getattr(n, "getChildAtIndex", None) or n.childAtIndex
        return fn(i)

    @staticmethod
    def _act_count(ia):
        n = getattr(ia, "nActions", None)
        if n is None:
            n = ia.get_n_actions()
        return n

    @staticmethod
    def _act_name(ia, i):
        fn = getattr(ia, "getName", None) or ia.get_action_name
        return fn(i)

    def actions(self, n):
        try:
            ia = n.queryAction()
        except (NotImplementedError, Exception) as e:
            if isinstance(e, NotImplementedError):
                return None
            raise
        names = []
        for i in range(self._act_count(ia)):
            try:
                names.append(self._act_name(ia, i) or "")
            except Exception:
                names.append("")
        return names

    def do_action(self, n, idx):
        return self._act_do(n, idx)

    def _act_do(self, n, idx):
        ia = n.queryAction()
        fn = getattr(ia, "doAction", None) or ia.do_action
        return fn(idx)

    def _extents(self, n):
        """The component extents (x, y, w, h) in desktop coordinates, raising
        whatever the toolkit raises — the two readers decide differently."""
        ic = n.queryComponent()
        x, y, w, h = ic.getExtents(self._p.DESKTOP_COORDS)
        return int(x), int(y), int(w), int(h)

    def rect_ok(self, n):
        try:
            x, y, w, h = self._extents(n)
        except NotImplementedError:
            return None
        except Exception:
            return False
        return w > 0 and h > 0 and abs(x) < 32768 and abs(y) < 32768

    def rect(self, n):
        """(x, y, w, h) for `--dump-nodes`, or None when the node is not a
        Component or the read fails — the same contract as rect() on both
        backends of src/linux_voice_access/atspi.py, mirrored deliberately."""
        try:
            return self._extents(n)
        except Exception:
            return None

    def text_chars(self, n):
        try:
            it = n.queryText()
        except NotImplementedError:
            return None
        except Exception:
            return False
        try:
            return int(getattr(it, "characterCount", 0) or 0)
        except Exception:
            return -1

    def labelled_by(self, n):
        try:
            for i in range(n.getRelationCount()):
                if n.getRelation(i).getRelationType() == self._p.RELATION_LABELLED_BY:
                    return True
        except Exception:
            pass
        return False

    # -- name-path readers for --inspect-node (VS-41) --------------------------

    def visible_name(self, n):
        return _try_accessors(n, ("getVisibleName", "get_visible_name"))

    def localized_name(self, n):
        return _try_accessors(n, ("getLocalizedName", "get_localized_name"))

    def description(self, n):
        try:
            return n.description or ""
        except Exception:
            return _try_accessors(n, ("getDescription", "get_description"))

    def labelled_by_names(self, n):
        """LABELLED_BY relation targets as "role:name" strings — GTK3
        popups hang the item text on label children or relations, so this
        is one of the candidate name paths."""
        out = []
        try:
            for i in range(n.getRelationCount()):
                rel = n.getRelation(i)
                if rel.getRelationType() != self._p.RELATION_LABELLED_BY:
                    continue
                for j in range(rel.getTargetCount()):
                    try:
                        t = rel.getTarget(j)
                        out.append(f"{t.getRoleName()}:{(t.name or '').strip()}")
                    except Exception as e:
                        out.append(f"ERR:{e.__class__.__name__}")
        except Exception as e:
            out.append(f"ERR:{e.__class__.__name__}")
        return out

    def text(self, n):
        """The Text interface's whole string: None = no Text interface,
        "" = empty text, else the text or an ERR sentinel."""
        try:
            it = n.queryText()
        except NotImplementedError:
            return None
        except Exception:
            return "ERR:no-Text"
        try:
            count = int(getattr(it, "characterCount", 0) or it.getCharacterCount())
        except Exception:
            count = -1
        if count == 0:
            return ""
        if count < 0:
            count = 256
        last = None
        for nm, end in (("getText", count), ("queryText", max(count - 1, 0))):
            fn = getattr(it, nm, None)
            if fn is None:
                continue
            try:
                return fn(0, end) or ""
            except Exception as e:
                last = e.__class__.__name__
        return f"ERR:{last or 'no-text-method'}"

    def _wide_consts(self):
        """The --inspect-node state set: _state_consts' four plus
        _WIDE_STATE_LABELS' extras, resolved once (same drift discipline —
        a missing STATE_SELECTED must not silently read as "not
        selected")."""
        if self._wconsts is None:
            consts = dict(self._state_consts())
            for ns in (self._p, getattr(self._p, "state", None)):
                if ns is None:
                    continue
                for lab in _WIDE_STATE_LABELS:
                    if lab not in consts:
                        v = getattr(ns, f"STATE_{lab.upper()}", None)
                        if v is not None:
                            consts[lab] = v
            self._wconsts = consts
        return self._wconsts

    def wide_states(self, n):
        consts = self._wide_consts()
        try:
            ss = n.get_state_set()
        except Exception:
            return []
        if ss is None:
            return []
        return sorted(lab for lab, const in consts.items() if ss.contains(const))

    def _state_consts(self):
        """The four STATE_* constants, resolved ONCE per client across the
        namespaces pyatspi has kept them in (module, `pyatspi.state`, then the
        Atspi typelib through gi). Looking them up per constant inside `states`
        made a missing `pyatspi.STATE_ACTIVE` read EVERY node as stateless in
        silence — which is what made this probe report Qt frames as exposing no
        states. A dump that lies about states is worse than no dump."""
        if self._consts is None:
            consts, api = {}, ""
            for ns in (self._p, getattr(self._p, "state", None)):
                if ns is None:
                    continue
                got = {lab: getattr(ns, f"STATE_{lab.upper()}", None) for lab in _STATE_LABELS}
                if all(v is not None for v in got.values()):
                    consts, api = got, getattr(ns, "__name__", "pyatspi")
                    break
            if not consts:
                try:
                    import gi

                    gi.require_version("Atspi", "2.0")
                    from gi.repository import Atspi

                    consts = {lab: getattr(Atspi.StateType, lab.upper()) for lab in _STATE_LABELS}
                    api = "Atspi.StateType"
                except Exception:
                    pass
            self._consts, self.states_api = consts, api or "unknown"
            if not consts:
                print(
                    "probe: state constants not found (pyatspi API drift) — "
                    "the dumped states for EVERY node are meaningless",
                    file=sys.stderr,
                )
        return self._consts

    def states(self, n):
        """Ranked state names (VS-24 picks the ACTIVE/FOCUSED window). Dumped
        per frame so a host run shows which toolkits expose them at all.
        `get_state_set` is the only state accessor that exists on a
        gi-based pyatspi Accessible; `getStates`/`queryState` never did
        (bench/ATSPI-STATES.md), and the probe must not report the phantom
        either — nothing is caught here either, so a drift fails loudly."""
        consts = self._state_consts()
        if not consts:
            return []
        ss = n.get_state_set()
        if ss is None:
            return []
        return [label for label, const in consts.items() if ss.contains(const)]


class GiBackend:
    """Fallback: GObject-introspection Atspi directly (what pyatspi wraps).
    Interfaces come back as None when unsupported."""

    id = "gi-Atspi"

    def __init__(self):
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        Atspi.init()
        self._a = Atspi

    def desktop(self):
        return self._a.get_desktop(0)

    def name(self, n):
        return n.get_name() or ""

    def role(self, n):
        return n.get_role_name()

    def child_count(self, n):
        return n.get_child_count()

    def child(self, n, i):
        return n.get_child_at_index(i)

    def actions(self, n):
        ia = n.get_action_iface()
        if ia is None:
            return None
        return [ia.get_action_name(i) or "" for i in range(ia.get_n_actions())]

    def do_action(self, n, idx):
        return n.get_action_iface().do_action(idx)

    def _extents(self, n):
        """See PyAtspiBackend._extents: screen coordinates here."""
        ic = n.get_component_iface()
        if ic is None:
            raise NotImplementedError("no Component interface")
        r = ic.get_extents(self._a.CoordType.SCREEN)
        if isinstance(r, tuple):  # GI out-arg style: (bool, Rect)
            r = r[-1]
        return int(r.x), int(r.y), int(r.width), int(r.height)

    def rect_ok(self, n):
        """See PyAtspiBackend.rect_ok: None = no Component interface."""
        try:
            x, y, w, h = self._extents(n)
        except NotImplementedError:
            return None
        except Exception:
            return False
        return w > 0 and h > 0 and abs(x) < 32768 and abs(y) < 32768

    def rect(self, n):
        """See PyAtspiBackend.rect: the rect the dump persists per node."""
        try:
            return self._extents(n)
        except Exception:
            return None

    def text_chars(self, n):
        it = n.get_text_iface()
        if it is None:
            return None
        try:
            return int(it.get_character_count())
        except Exception:
            return -1

    def labelled_by(self, n):
        try:
            for rel in n.get_relation_set() or []:
                if rel.get_relation_type() == self._a.RelationType.LABELLED_BY:
                    return True
        except Exception:
            pass
        return False

    # -- name-path readers for --inspect-node (VS-41; mirror of pyatspi's) ----

    def visible_name(self, n):
        return _try_accessors(n, ("get_visible_name", "getVisibleName"))

    def localized_name(self, n):
        return _try_accessors(n, ("get_localized_name", "getLocalizedName"))

    def description(self, n):
        return _try_accessors(n, ("get_description", "getDescription"))

    def labelled_by_names(self, n):
        out = []
        try:
            for rel in n.get_relation_set() or []:
                if rel.get_relation_type() != self._a.RelationType.LABELLED_BY:
                    continue
                for j in range(rel.get_n_targets()):
                    try:
                        t = rel.get_target(j)
                        out.append(f"{t.get_role_name()}:{(t.get_name() or '').strip()}")
                    except Exception as e:
                        out.append(f"ERR:{e.__class__.__name__}")
        except Exception as e:
            out.append(f"ERR:{e.__class__.__name__}")
        return out

    def text(self, n):
        try:
            it = n.get_text_iface()
        except Exception:
            return "ERR:no-Text"
        if it is None:
            return None
        try:
            count = int(it.get_character_count())
        except Exception:
            count = -1
        if count == 0:
            return ""
        if count < 0:
            count = 256
        last = None
        for args in ((0, count), (0, count, count)):
            try:
                return it.get_text(*args) or ""
            except Exception as e:
                last = e.__class__.__name__
        return f"ERR:{last or 'no-text-method'}"

    def wide_states(self, n):
        """See PyAtspiBackend.wide_states — _WIDE_STATE_LABELS' names."""
        try:
            ss = n.get_state_set()
            if ss is None:
                return []
            t = self._a.StateType
            return sorted(
                lab
                for lab, const in (
                    (lab, getattr(t, lab.upper(), None)) for lab in _WIDE_STATE_LABELS
                )
                if const is not None and ss.contains(const)
            )
        except Exception:
            return []

    def states(self, n):
        """See PyAtspiBackend.states — the ranked state names of a node."""
        try:
            ss = n.get_state_set()
            if ss is None:
                return []
            t = self._a.StateType
            return [
                label
                for label, const in (
                    ("active", t.ACTIVE),
                    ("focused", t.FOCUSED),
                    ("showing", t.SHOWING),
                    ("visible", t.VISIBLE),
                )
                if ss.contains(const)
            ]
        except Exception:
            return []


def make_backend(choice):
    errs = []
    if choice == "auto":
        order = (PyAtspiBackend, GiBackend)
    elif choice == "pyatspi":
        order = (PyAtspiBackend,)
    else:
        order = (GiBackend,)
    for cls in order:
        try:
            return cls()
        except Exception as e:
            errs.append(f"{cls.__name__}: {e}")
    sys.exit(
        "no AT-SPI client importable — install one:\n  dnf install python3-pyatspi\n"
        "or\n  dnf install python3-gobject\n" + "\n".join(errs)
    )


def walk_app(be, app, cap, budget):
    """Iterative walk; returns per-app measurement dict. Read-only."""
    t0 = time.monotonic()
    stats = {
        "walked": 0,
        "interactive": 0,
        "named": 0,
        "with_action": 0,
        "rect_ok": 0,
        "rect_seen": 0,
        "text_nodes": 0,
        "errors": 0,
    }
    menu_names = []
    window_roles = []
    vocab = Counter()
    stack = [app]
    truncated = False
    while stack:
        if time.monotonic() - t0 > budget:
            truncated = True
            break
        n = stack.pop()
        try:
            role = be.role(n)
        except Exception:
            stats["errors"] += 1
            continue
        stats["walked"] += 1
        if role == "menu bar" and not menu_names:
            for i in range(min(be.child_count(n), 24)):
                try:
                    menu_names.append(be.name(be.child(n, i)))
                except Exception:
                    stats["errors"] += 1
        names = None
        if role in INTERACTIVE_ROLES:
            stats["interactive"] += 1
            try:
                names = be.actions(n)
            except Exception:
                stats["errors"] += 1
            if names:
                stats["with_action"] += 1
                vocab.update(a for a in names if a)
            node_name = (be.name(n) or "").strip()
            if node_name or be.labelled_by(n):
                stats["named"] += 1
            try:
                r = be.rect_ok(n)
            except Exception:
                stats["errors"] += 1
                r = None
            if r is not None:
                stats["rect_seen"] += 1
                stats["rect_ok"] += r
            try:
                t = be.text_chars(n)
            except Exception:
                stats["errors"] += 1
                t = None
            if t:
                stats["text_nodes"] += 1
        elif role == "text" or role.startswith("document"):
            try:
                t = be.text_chars(n)
            except Exception:
                t = None
            if t:
                stats["text_nodes"] += 1
        if stats["walked"] >= cap:
            truncated = True
            break
        try:
            cc = be.child_count(n)
        except Exception:
            stats["errors"] += 1
            cc = 0
        # Reverse push: the stack is LIFO, so this visits children in their
        # own index order — the order a sighted user scans a window, and the
        # only way a capped walk reaches a browser's tab strip and toolbars
        # before the web document behind them (matches src/linux_voice_access/atspi.py).
        for i in reversed(range(cc)):
            try:
                stack.append(be.child(n, i))
            except Exception:
                stats["errors"] += 1
    try:
        nwin = min(be.child_count(app), 40)  # windows = app's children
    except Exception:  # app vanished mid-run (GError:
        stats["errors"] += 1  # "application no longer exists")
        nwin = 0
    for i in range(nwin):
        try:
            window_roles.append(be.role(be.child(app, i)))
        except Exception:
            stats["errors"] += 1
    stats["ms"] = round((time.monotonic() - t0) * 1000)
    stats["truncated"] = truncated
    return stats, menu_names, window_roles, vocab


_DUMP_STATE_WARNED = []


def _dump_states(be, n) -> list:
    """`--dump-nodes`' state read: guarded, because the dump runs against a
    live desktop where a node can vanish mid-walk — but a raise is exactly the
    API-drift signal this repo spent a month missing, so the first one is
    named on stderr and counted nowhere else (bench/ATSPI-STATES.md)."""
    try:
        return sorted(be.states(n))
    except Exception as e:
        if not _DUMP_STATE_WARNED:
            _DUMP_STATE_WARNED.append("x")
            print(
                f"WARNING: state read raised ({e.__class__.__name__}: {e}) "
                "- states dumped from here on are empty; the accessor name "
                "may have drifted (bench/ATSPI-STATES.md)",
                file=sys.stderr,
            )
        return []


def dump_nodes(be, app, cap, budget, out, all_roles=False):
    """VS-24: write one JSONL line per interactive node of `app`
    ({"app","frame","name","role","actions","states","path","rect"}) so
    bench/bench_atspi_resolve.py can replay the name resolver offline.
    `frame` is "window title|its states" — the record that answers whether
    this host's toolkits expose ACTIVE/FOCUSED at all, which is what decides
    if `click <name>` can prefer the focused window over a background one.
    `rect` is the node's absolute [x, y, w, h] (VS-66 measures against it);
    null when the rect cannot be read or is (0,0,0,0) — the key is on every
    line, unreadable is a value, never an absence. Iterative, read-only, same
    cap/budget discipline as walk_app; `path` is the last three breadcrumb
    segments, as the daemon prints them. `all_roles` (VS-41, --dump-all)
    writes every node, not just INTERACTIVE_ROLES — the role vocabulary a
    menu popup carries (label children and their absence included).
    Returns (written, walked, no_rect)."""
    t0 = time.monotonic()
    written = walked = no_rect = 0
    stack = [(app, "", "")]
    while stack:
        if walked >= cap or time.monotonic() - t0 > budget:
            break
        n, path, frame = stack.pop()
        try:
            role = be.role(n)
        except Exception:
            continue
        walked += 1
        label = role
        if role == "frame":
            title = (be.name(n) or "").strip()[:48]
            states = ",".join(_dump_states(be, n))
            frame = f"{title}|{states}" if title or states else role
            label = f"frame:{title}" if title else role
        here = f"{path}/{label}" if path else label
        if all_roles or role in INTERACTIVE_ROLES:
            try:
                acts = [a for a in (be.actions(n) or ()) if a]
            except Exception:
                acts = []
            rect = be.rect(n)
            if rect == (0, 0, 0, 0):  # all-zero is some toolkits' way of
                rect = None  # answering "no rect" (VS-66)
            if rect is None:
                no_rect += 1
            out.write(
                json.dumps(
                    {
                        "app": be.name(app) or "",
                        "frame": frame,
                        "name": (be.name(n) or "").strip(),
                        "role": role,
                        "actions": acts,
                        "states": _dump_states(be, n),
                        "path": "/".join(here.split("/")[-3:]),
                        "rect": list(rect) if rect is not None else None,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            written += 1
        try:
            cc = be.child_count(n)
        except Exception:
            cc = 0
        # Reverse push for child-index visit order — see walk_app: a dump that
        # visits a browser backwards is a dump about web content only.
        for i in reversed(range(cc)):
            try:
                stack.append((be.child(n, i), here, frame))
            except Exception:
                continue
    return written, walked, no_rect


#: --inspect-node safety valves: each match costs a dozen extra D-Bus
#: reads (children included), and a live desktop's menu tree can be wide.
_INSPECT_MAX = 60
_INSPECT_CHILD_CAP = 8


def inspect_nodes(be, app, pat, cap, budget):
    """VS-41 (--inspect-node): one `INSPECT {json}` stdout line per node
    whose full role breadcrumb OR role matches `pat`, carrying every
    candidate name path at once — plain name, visible name, localized
    name, description, Text interface string, LABELLED_BY targets, and a
    summary of each direct child (GTK3 may hide the item text on a label
    child). `states` is the _WIDE_STATE_LABELS set, so focused/selected
    moves are visible. Read-only; same cap/budget discipline as the
    dump. Returns the number of records emitted."""
    t0 = time.monotonic()
    walked = emitted = 0
    stack = [(app, [(be.name(app) or "<app>")])]
    while stack:
        if walked >= cap or time.monotonic() - t0 > budget:
            print(f"inspect: cap/budget hit after {emitted} records", file=sys.stderr)
            break
        n, segs = stack.pop()
        try:
            role = be.role(n)
        except Exception:
            continue
        walked += 1
        label = role
        if role == "frame":
            title = (be.name(n) or "").strip()[:48]
            label = f"frame:{title}" if title else role
        path = "/".join([*segs, label])
        try:
            cc = be.child_count(n)
        except Exception:
            cc = 0
        # children first, then the match: every visited node must be
        # pushed whether or not it is itself a match (iterative walk,
        # see dump_nodes)
        for i in reversed(range(cc)):
            try:
                stack.append((be.child(n, i), [*segs, label]))
            except Exception:
                continue
        if role == "application" or not (pat.search(role) or pat.search(path)):
            continue
        if emitted >= _INSPECT_MAX:
            print(f"inspect: {_INSPECT_MAX}-record cap reached — narrow the regex", file=sys.stderr)
            break
        try:
            kids = []
            for i in range(min(cc, _INSPECT_CHILD_CAP)):
                try:
                    c = be.child(n, i)
                    kids.append(
                        {
                            "role": be.role(c),
                            "name": (be.name(c) or "").strip(),
                            "visible": be.visible_name(c),
                            "localized": be.localized_name(c),
                            "text": be.text(c),
                        }
                    )
                except Exception as e:
                    kids.append({"ERR": e.__class__.__name__})
            rec = {
                "app": be.name(app) or "",
                "path": path,
                "role": role,
                "states": be.wide_states(n),
                "name": (be.name(n) or "").strip(),
                "visible": be.visible_name(n),
                "localized": be.localized_name(n),
                "text": be.text(n),
                "text_chars": be.text_chars(n),
                "description": be.description(n),
                "labelled_by": be.labelled_by_names(n),
                "children": kids,
            }
        except Exception as e:  # node died between the two passes
            rec = {
                "app": be.name(app) or "",
                "path": path,
                "role": role,
                "ERR": f"{e.__class__.__name__}: {e}",
            }
        print("INSPECT " + json.dumps(rec, ensure_ascii=False))
        emitted += 1
    return emitted


def pct(part, whole):
    return round(100.0 * part / whole) if whole else None


def read_app_names(app_count: int, secs: float = 3.0):
    """AT-SPI app names, index-aligned with the registry children.
    A pyatspi name read on a half-dead or busy client blocks until D-Bus
    times out (measured 19 s per app on the e2e desktop), no signal guard
    is safe around pyatspi's C calls, and SEQUENTIAL reads cut the list at
    the first stall — which hides the apps registered after it, including
    the one being censused. So: one disposable subprocess per app, all
    running at once, each abandoned at the shared deadline. Wall cost is
    one init plus the worst single read (bounded by secs); None marks a
    read that never came back, and the walker treats that as no-match —
    the census caller's poll retries the whole dump."""
    code = (
        "import sys, pyatspi\n"
        "d = pyatspi.Registry.getDesktop(0)\n"
        "a = list(d)[int(sys.argv[1])]\n"
        "try:\n"
        "    n = a.getApplication().get_name()\n"
        "except Exception:\n"
        "    n = ''\n"
        "print(n)\n"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(index)], stdout=subprocess.PIPE, text=True
        )
        for index in range(app_count)
    ]
    deadline = time.monotonic() + secs
    names: list[str | None] = []
    for proc in procs:
        try:
            out, _ = proc.communicate(timeout=max(0.01, deadline - time.monotonic()))
            names.append(out.strip())
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            names.append(None)
    if any(name is None for name in names):
        missed = sum(1 for name in names if name is None)
        print(f"probe: {missed} of {app_count} app names never answered within {secs:g}s", file=sys.stderr)
    return names


def proc_flags():
    """Chromium/Electron processes visible to this user and whether the
    renderer-accessibility flag is on their cmdline."""
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                parts = f.read().split(b"\0")
            argv = [p.decode("utf-8", "replace") for p in parts if p]
            if not argv:
                continue
            exe = os.path.basename(argv[0])
            if FLAGGED_PROC.match(exe):
                out.append(
                    {
                        "pid": int(pid),
                        "exe": exe,
                        "flag": any("force-renderer-accessibility" in a for a in argv),
                        "exe_path": argv[0],
                    }
                )
        except OSError:
            continue
    return out


def fire(be, app_root, app_pat, name_pat):
    """Explicit opt-in action test (VS-6 AC#1). Menu-role nodes only, unique
    match, non-dangerous name, or refuse."""
    matches = []

    def rec(n, depth=0):
        if depth > 60:
            return
        try:
            role = be.role(n)
            name = be.name(n)
            if role in ("menu", "menu item") and name_pat.lower() in (name or "").lower():
                matches.append(n)
            for i in range(be.child_count(n)):
                rec(be.child(n, i), depth + 1)
        except Exception:
            pass

    rec(app_root)
    if not matches:
        sys.exit(f"fire: no menu/menu-item under {app_pat!r} matching {name_pat!r}")
    if len(matches) > 1:
        sys.exit(f"fire: ambiguous — narrow the name ({len(matches)} matches)")
    n = matches[0]
    name = be.name(n)
    role = be.role(n)
    if DANGEROUS.search(name or ""):
        sys.exit(f"fire: REFUSED — {name!r} looks destructive (blocklist)")
    names = be.actions(n) or []
    if not names:
        sys.exit(f"fire: {name!r} exposes no Action interface")
    idx = 0
    for want in FIRE_ACTIONS:
        if want in names:
            idx = names.index(want)
            break
    print(f"fire: {role} {name!r} -> doAction({idx}) [{names[idx]!r} of {names}]")
    try:
        be.do_action(n, idx)
    except Exception as e:
        sys.exit(f"fire: doAction raised: {e}")
    print("fired OK — dismiss any opened menu/dialog manually (Escape)")


# The gate the daemon writes at startup, mirrored here (src/linux_voice_access/atspi.py
# ::enable_accessibility, ATSPI-PROBE.md ruling 1): on at-spi2 <= 2.58 nothing
# else flips IsEnabled on KDE, so a fresh guest session measures an empty bus
# while the desktop is healthy. Same argv, same one-line-on-failure rule.
_BUSCTL_TIMEOUT_S = 5.0
_ENABLE_ARGV = (
    "busctl",
    "--user",
    "set-property",
    "org.a11y.Bus",
    "/org/a11y/bus",
    "org.a11y.Status",
    "IsEnabled",
    "b",
    "true",
)


def enable_accessibility():
    """Write org.a11y.Status IsEnabled=true once, before touching the desktop.
    Silent on success; any failure — no busctl in this container, no --user
    bus, a timeout — is ONE stderr line, never a crash, because the probe is
    still worth running against whatever bus there is."""
    try:
        proc = subprocess.run(_ENABLE_ARGV, timeout=_BUSCTL_TIMEOUT_S, capture_output=True)
    except Exception as e:
        print(f"probe: IsEnabled write failed ({e.__class__.__name__}: {e})", file=sys.stderr)
        return
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        print(
            f"probe: IsEnabled write failed (busctl exited "
            f"{proc.returncode}" + (f": {detail[:160]}" if detail else "") + ")",
            file=sys.stderr,
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1][:600])
    ap.add_argument(
        "--app",
        default=r"dolphin|konsole|kate|firefox|chromium|code|electron|plasmashell",
        help="regex matching AT-SPI app node names (case-insensitive)",
    )
    ap.add_argument("--list-apps", action="store_true", help="print every app on the bus and exit")
    ap.add_argument("--cap", type=int, default=3000, help="max nodes per app (default 3000)")
    ap.add_argument(
        "--budget", type=float, default=20.0, help="max wall seconds per app (default 20)"
    )
    ap.add_argument("--json", metavar="PATH", help="write the full matrix as JSON here")
    ap.add_argument(
        "--dump-nodes",
        metavar="PATH",
        help="ALSO write one JSONL line per interactive node "
        "({app,frame,name,role,actions,states,path,rect}) "
        "for the apps walked below — the input of "
        "bench/bench_atspi_resolve.py; rect is [x,y,w,h] "
        "or null when unreadable",
    )
    ap.add_argument(
        "--dump-all",
        action="store_true",
        help="with --dump-nodes: write EVERY node, not just "
        "INTERACTIVE_ROLES — the full role vocabulary "
        "including label children (VS-41)",
    )
    ap.add_argument(
        "--inspect-node",
        metavar="RE",
        help="extra read-only pass: one `INSPECT {json}` "
        "stdout line per node whose full role-path or "
        "role matches RE, with every name path measured "
        "at once (name/visible/localized/description/"
        "Text/labelled_by/children) plus the wide state "
        "set (focused, selected included)",
    )
    ap.add_argument("--backend", choices=["auto", "pyatspi", "gi"], default="auto")
    ap.add_argument(
        "--fire",
        nargs=2,
        metavar=("APP_RE", "NAME"),
        help="EXPLICIT ACTION TEST: fire doAction on the single unique "
        "menu/menu-item named NAME under APP_RE (safety rules in header)",
    )
    args = ap.parse_args()

    # Once, before any walk or --list-apps read: the walk itself registers no
    # events, so on 2.58 the bus stays shut unless we write the gate here.
    enable_accessibility()

    be = make_backend(args.backend)

    desktop = be.desktop()
    apps = []
    i = 0
    while True:
        try:
            a = desktop[i]
        except Exception:
            break
        if a is not None:
            apps.append(a)
        i += 1
    if not apps:
        sys.exit(
            "AT-SPI desktop is EMPTY — is the a11y bus up? "
            "(check: busctl --user list | grep a11y ; see ATSPI-PROBE.md §1)"
        )

    pat = re.compile(args.app, re.I)
    names = read_app_names(len(apps))
    if args.list_apps:
        for idx, a in enumerate(apps):
            if idx >= len(names):
                print("<name unreadable: read budget cut at 3s>")
                continue
            try:
                print(f"{names[idx]!r}  children={be.child_count(a)}")
            except Exception as e:
                print(f"<unreadable app node: {e}>")
        return

    if args.fire:
        app_re = re.compile(args.fire[0], re.I)
        root = next(
            (a for idx, a in enumerate(apps) if idx < len(names) and app_re.search(names[idx] or "")),
            None,
        )
        if root is None:
            sys.exit(f"fire: no AT-SPI app matches {args.fire[0]!r} (try --list-apps)")
        fire(be, root, args.fire[0], args.fire[1])
        return

    rows = []
    print(
        f"# probe_atspi — backend={be.id}  python={sys.version.split()[0]}  "
        f"apps on bus={len(apps)}  time={time.strftime('%F %T')}"
    )
    env_flags = {
        k: os.environ.get(k)
        for k in (
            "QT_ACCESSIBILITY",
            "QT_LINUX_ACCESSIBILITY_ALWAYS_ON",
            "NO_AT_BRIDGE",
            "GTK_MODULES",
            "ACCESSIBILITY_ENABLED",
        )
    }
    print("env:", {k: v for k, v in env_flags.items() if v})
    flagged = proc_flags()
    if flagged:
        print(
            "flag-gated processes:",
            ", ".join(
                f"{p['exe']}({p['pid']}){' +force-renderer-accessibility' if p['flag'] else ' NO-FLAG'}"
                for p in flagged
            ),
        )

    dump = None
    if args.dump_nodes:
        # The handle is written by every dump_nodes() call below and closed at
        # the end of main, so a `with` here would close it mid-walk.
        dump = open(args.dump_nodes, "w", encoding="utf-8")  # noqa: SIM115 - closed at main's end
    dump_written = dump_no_rect = 0
    for idx, a in enumerate(apps):
        aname = names[idx] or "<unreadable>"
        if not pat.search(aname):
            continue
        try:
            stats, menu_names, window_roles, vocab = walk_app(be, a, args.cap, args.budget)
            if dump is not None:
                written, _, no_rect = dump_nodes(
                    be, a, args.cap, args.budget, dump, all_roles=args.dump_all
                )
                dump_written += written
                dump_no_rect += no_rect
                print(
                    f" dumped: {written} "
                    f"{'all' if args.dump_all else 'interactive'} nodes "
                    f"({no_rect} rect=null) -> {args.dump_nodes}"
                )
        except Exception as e:  # app died mid-sweep (windowless reused
            print(f"\n=== {aname} === app vanished mid-run: {e} — continuing")
            continue  # processes like kate's can exit under us)
        warn = []
        if stats["interactive"] == 0:
            warn.append(
                "ZERO actionable nodes — IsEnabled gate? (ATSPI-PROBE.md §1/§2) "
                "or Chromium registration at launch (§4)"
            )
        if stats["truncated"]:
            warn.append("tree truncated")
        rp = pct(stats["rect_ok"], stats["rect_seen"])
        np_ = pct(stats["named"], stats["interactive"])
        if stats["interactive"] and rp is not None and rp < 50:
            warn.append("rects unreliable — overlay risk")
        if stats["interactive"] and np_ is not None and np_ < 50:
            warn.append("name coverage low — prefer numbers over names")
        row = {
            "app": aname,
            "windows": window_roles,
            "menuBar": menu_names,
            "stats": stats,
            "namedPct": np_,
            "actionPct": pct(stats["with_action"], stats["interactive"]),
            "rectPct": rp,
            "vocab": dict(vocab.most_common(8)),
            "warn": warn,
        }
        rows.append(row)
        print(f"\n=== {aname} ===")
        print(
            f" windows: {len(window_roles)} ({', '.join(sorted(set(window_roles))) or '-'})"
            f"   menu bar: {', '.join(m for m in menu_names if m) or 'NOT FOUND'}"
        )
        print(
            f" nodes: {stats['walked']} in {stats['ms']} ms   interactive: {stats['interactive']}"
        )
        print(
            f" named: {stats['named']} ({np_}%)   action: {stats['with_action']}"
            f" ({pct(stats['with_action'], stats['interactive'])}%)"
            f"   rect-ok: {stats['rect_ok']}/{stats['rect_seen']} ({rp}%)"
        )
        print(f" text nodes: {stats['text_nodes']}   vocab: {dict(vocab.most_common(6))}")
        if stats["errors"]:
            print(f" node errors: {stats['errors']}")
        for w in warn:
            print(f" WARNING: {w}")

    if args.inspect_node:
        # Second read-only pass, after the stdout matrix so the INSPECT
        # lines land contiguously at the end of the run (grep "INSPECT ").
        if dump is not None:
            dump.flush()  # the dump file is complete from here on
        ipat = re.compile(args.inspect_node, re.I)
        for a in apps:
            aname = be.name(a) or "<no name>"
            if not pat.search(aname):
                continue
            try:
                n_insp = inspect_nodes(be, a, ipat, args.cap, args.budget)
                print(f"inspect {aname}: {n_insp} record(s)")
            except Exception as e:
                print(f"inspect {aname}: app vanished mid-walk: {e}", file=sys.stderr)

    if dump is not None:
        dump.close()
        print(
            f"\nwrote {dump_written} dumped nodes to {args.dump_nodes} — "
            f"{dump_no_rect} with rect=null (unreadable or (0,0,0,0))"
        )

    if not rows:
        print(f"\nno bus apps matched /{args.app}/ — try --list-apps")
        print(" WARNING: IsEnabled write may have failed (or apps predate the bus - relaunch)")
        return
    print(
        "\n| app | windows | menu bar | nodes | ms | interactive | named% | action% | rect% | text |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        s = r["stats"]
        print(
            f"| {r['app']} | {len(r['windows'])} | "
            f"{'yes' if r['menuBar'] else 'NO'} | {s['walked']} | {s['ms']} | "
            f"{s['interactive']} | {r['namedPct']} | {r['actionPct']} | {r['rectPct']} | "
            f"{s['text_nodes']} |"
        )
    if args.json:
        with open(args.json, "w") as f:
            json.dump(
                {
                    "time": time.strftime("%F %T"),
                    "backend": be.id,
                    "python": sys.version.split()[0],
                    "env": env_flags,
                    "procs": flagged,
                    "apps": rows,
                },
                f,
                indent=1,
            )
        print(f"\nwrote {args.json}")


if __name__ == "__main__":
    main()
