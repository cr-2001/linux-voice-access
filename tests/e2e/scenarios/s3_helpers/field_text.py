#!/usr/bin/env python3
"""field_text.py — in-guest reader: the TEXT contents of a named widget.

RUN IN THE GUEST WITH SYSTEM python3 (same interpreter rule as
`lib/probes.py`'s atspi_dump: pyatspi is a system package):

    python3 ~/linux_voice_access/tests/e2e/scenarios/s3_helpers/field_text.py \
        --app firefox --name "Notes field"

WHAT IT DOES: enables the accessibility gate (linux-voice-access's own
`enable_accessibility()`), walks the AT-SPI tree of every app whose name
matches --app, and prints one JSONL row per node whose effective name matches
--name (normalized with linux_voice_access.grammar.normalize, i.e. EXACTLY the space the
daemon's resolver compares in — pass --contains for a substring match). Each
row carries the node in tests/bench/probe_atspi.py's dump schema plus what the Text
interface answered:

    {"app": "firefox", "frame": "E2E Article Alpha", "name": "Notes field",
     "role": "entry", "path": "0.0.3.1", "states": ["focused", "showing",
     "visible"], "chars": 28, "text": "alpha bravo charlie one nine",
     "text_api": "getText", "labeled_by": "Notes field"}

WHY A SEPARATE SCRIPT: reading a widget's contents needs the AT-SPI client
library, and linux-voice-access keeps that library isolated in the `linux_voice_access.atspi_host`
child with no read-text operation in its protocol (ops: ping, ensure_enabled,
interactive, activate, focus). B8 needs the paste RESULT — the characters
inside the field — so this is that reader, read-only.

The Text-interface accessor name is not spelled the same across the two
bindings (pyatspi wraps org.a11y.atspi.Text, gi exposes Atspi.Text), so the
read tries the known spellings in order and reports the one that answered in
`text_api`; when all of them fail the row keeps `text: null` plus
`text_error`/`text_tried`, which is what makes the scenario's failure line
actionable instead of mysterious.

Exit codes: 0 = at least one match, 2 = walked but no name matched,
3 = no AT-SPI client / no app matched, 4 = the walk hit its node or time cap
(and may therefore be incomplete).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]  # .../linux-voice-access
sys.path.insert(0, str(REPO / "src"))

try:  # the harness's own normalizer
    from linux_voice_access.atspi import enable_accessibility, make_backend
    from linux_voice_access.grammar import normalize
except Exception as e:  # pragma: no cover - guest-only
    print(
        json.dumps(
            {"error": f"cannot import linux_voice_access from {REPO / 'src'}: {e.__class__.__name__}: {e}"}
        )
    )
    sys.exit(3)

#: accessor spellings that can answer "give me the characters", tried in order
TEXT_METHODS = (
    "getContents",
    "getText",
    "get_text",
    "getTextInRange",
    "get_text_range",
    "get_text_at_offset",
)
TEXT_COUNTS = ("characterCount", "getCharacterCount", "get_character_count")
#: roles that hold user text — when any match has one of these, the caller
#: should prefer it over a label/section node that shares the name
ENTRY_ROLES = ("entry", "password text", "text", "paragraph", "section")


def _effective_name(node, backend) -> tuple[str, str]:
    """(own name, label-relation name). A labelled input often carries the
    label as its own name already; where it does not, the relation is the only
    place the spoken name exists."""
    own = ""
    try:
        own = backend.name(node) or ""
    except Exception:
        own = ""
    label = ""
    try:
        for i in range(node.getRelationCount()):
            rel = node.getRelation(i)
            if rel.getRelationType() not in ("labelled by", "LABELLED_BY"):
                continue
            for j in range(rel.getTargetCount()):
                label = (backend.name(rel.getTarget(j)) or "").strip()
                if label:
                    return own, label
    except Exception:
        pass
    if not label:
        try:  # gi spelling (Atspi.Relation), used by linux-voice-access's GiBackend
            for rel in node.get_relation_set() or []:
                if str(rel.get_relation_type()) not in ("RelationType.LABELLED_BY", "labelled by"):
                    continue
                acc = rel.get_index(0)
                if acc is not None:
                    label = (backend.name(acc) or "").strip()
                    if label:
                        break
        except Exception:
            pass
    return own, label


def _text_iface(node):
    for name in ("queryText", "get_text_iface"):
        fn = getattr(node, name, None)
        if fn is None:
            continue
        try:
            iface = fn()
        except NotImplementedError:
            return None
        except Exception:
            continue
        if iface is not None:
            return iface
    return None


def read_text(node) -> dict:
    """{"chars","text","text_api"} on success, plus text_error/text_tried on
    failure. Never raises: a node that answers nothing is a data point."""
    iface = _text_iface(node)
    if iface is None:
        return {
            "chars": None,
            "text": None,
            "text_api": None,
            "text_error": "node exposes no Text interface",
        }
    chars = None
    for name in TEXT_COUNTS:
        attr = getattr(iface, name, None)
        if attr is None:
            continue
        try:
            chars = int(attr() if callable(attr) else attr)
            break
        except Exception:
            continue
    tried: list[str] = []
    for name in TEXT_METHODS:
        fn = getattr(iface, name, None)
        if not callable(fn):
            continue
        for args in ((0, chars if chars is not None else -1), (0, -1), ()):
            tried.append(f"{name}{args}")
            try:
                got = fn(*args)
            except Exception:
                continue
            if isinstance(got, tuple):  # gi out-arg style
                got = got[-1]
            if isinstance(got, str):
                return {"chars": chars, "text": got, "text_api": name}
    for name in ("text",):  # pyatspi exposes .text directly
        try:
            got = getattr(iface, name)
        except Exception:
            continue
        if isinstance(got, str):
            return {"chars": chars, "text": got, "text_api": name}
    return {
        "chars": chars,
        "text": None,
        "text_api": None,
        "text_error": "no Text accessor answered",
        "text_tried": tried,
    }


def states_of(node, backend) -> list[str]:
    try:
        return sorted(backend.states(node))
    except Exception:
        return []


def walk(
    root, backend, app_name, frame_name, base_path, want_name, contains, cap, deadline, out, counter
) -> None:
    """Depth-first over one app/frame subtree, appending a row per match.
    `counter[0]` counts nodes walked; the cap and the deadline stop the walk
    so a dead app cannot hold the guest ssh session open."""
    if counter[0] >= cap or time.monotonic() > deadline:
        return
    counter[0] += 1
    try:
        name, label = _effective_name(root, backend)
        role = backend.role(root) or ""
    except Exception:
        return
    probe = name or label
    if probe:
        key = normalize(probe)
        hit = (want_name in key) if contains else (key == want_name)
        if hit:
            row = {
                "app": app_name,
                "frame": frame_name,
                "name": name,
                "role": role,
                "path": base_path,
                "states": states_of(root, backend),
                "labeled_by": label,
            }
            row.update(read_text(root))
            out.append(row)
    try:
        n = backend.child_count(root)
    except Exception:
        n = 0
    for i in range(n):
        try:
            child = backend.child(root, i)
        except Exception:
            continue
        if child is None:
            continue
        child_frame = frame_name
        if not frame_name:  # the app's direct children are frames:
            try:  # their names are the window captions
                child_frame = backend.name(child) or ""
            except Exception:
                child_frame = ""
        walk(
            child,
            backend,
            app_name,
            child_frame,
            f"{base_path}.{i}",
            want_name,
            contains,
            cap,
            deadline,
            out,
            counter,
        )


def main() -> int:
    ap = argparse.ArgumentParser(description="Read the Text contents of a named AT-SPI widget")
    ap.add_argument("--app", default=".", help="regex for the AT-SPI app name")
    ap.add_argument(
        "--name",
        required=True,
        help="widget name to match (normalized exact; --contains for substring)",
    )
    ap.add_argument("--role", default=None, help="keep only rows with this role name")
    ap.add_argument("--contains", action="store_true")
    ap.add_argument("--cap", type=int, default=6000, help="max nodes walked (default 6000)")
    ap.add_argument(
        "--budget", type=float, default=75.0, help="wall-clock seconds for the walk (default 75)"
    )
    args = ap.parse_args()

    backend = make_backend()
    if backend is None:
        print(json.dumps({"error": "no AT-SPI client importable — dnf install python3-pyatspi"}))
        return 3
    enable_accessibility()
    try:
        desktop = backend.desktop()
    except Exception as e:
        print(json.dumps({"error": f"no accessibility desktop: {e.__class__.__name__}: {e}"}))
        return 3

    want_app = re.compile(args.app, re.I)
    want_name = normalize(args.name)
    contains = args.contains
    role_wanted = normalize(args.role) if args.role else None
    deadline = time.monotonic() + args.budget

    rows: list[dict] = []
    apps_seen: list[str] = []
    apps_matched = 0
    truncated = False
    walked = [0]  # nodes touched, across all apps
    try:
        n_apps = backend.child_count(desktop)
    except Exception:
        n_apps = 0
    for ai in range(n_apps):
        try:
            app = backend.child(desktop, ai)
            app_name = backend.name(app) or ""
        except Exception:
            continue
        apps_seen.append(app_name)
        if not want_app.search(app_name):
            continue
        apps_matched += 1
        out: list[dict] = []
        walk(
            app,
            backend,
            app_name,
            "",
            str(ai),
            want_name,
            contains,
            args.cap,
            deadline,
            out,
            walked,
        )
        truncated = truncated or walked[0] >= args.cap
        rows += out

    for row in rows:
        row["entry_role"] = row.get("role") in ENTRY_ROLES
    if role_wanted:
        rows = [r for r in rows if normalize(r.get("role", "")) == role_wanted]
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    # The summary line is always last and always on stdout, so the artifact
    # holds what the walk saw (which apps were on the bus at all) even when
    # nothing matched — a caller filters rows on the absence of "kind".
    print(
        json.dumps(
            {
                "kind": "summary",
                "apps_seen": apps_seen,
                "apps_matched": apps_matched,
                "walked": walked[0],
                "truncated": truncated,
                "name": args.name,
                "normalized": want_name,
            }
        )
    )
    return 0 if rows else (2 if apps_matched else 3)


if __name__ == "__main__":
    sys.exit(main())
