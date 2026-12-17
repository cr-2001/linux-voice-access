"""atspi_host.py — the AT-SPI child process (crash isolation).

libatspi 2.58.9 double-frees on the owner's box: the core dump is SIGABRT in
`_atspi_dbus_handle_event` while a walk was inside `atspi_accessible_get_role_name`.
That is a native abort — no `try` in the daemon can catch it, so one walk killed
the daemon, the ASR pipeline and every key command with it. The client library
therefore lives HERE: this child is the only process that imports pyatspi or gi
(at request time, never at import time), and losing it costs one utterance
instead of the session. The daemon side is `AtspiHub` in `voicectl/atspi.py`,
which starts this module as `[sys.executable, "-m", "voicectl.atspi_host"]` and
restarts it when it disappears.

Protocol: one JSON object per line, in each direction. Every request carries an
`id`; every response repeats it, so the client can tell a late answer from an
answer. stderr is inherited, so this module's own lines and any native crash
land in the daemon's journal rather than in the protocol.

    {"id":1,"op":"ping"}
      -> {"id":1,"ok":true,"backend":"pyatspi","reason":""}
    {"id":2,"op":"ensure_enabled"}
      -> {"id":2,"ok":true}
    {"id":3,"op":"interactive","app":"firefox","cap":1500,"budget":1.5,
     "trace":true,"with_rect":true}
      -> {"id":3,"ok":true,"nodes":[{...probe-schema...,"id":7,
         "rect":[x,y,w,h]}],"trace":{...}}   (rect only when with_rect)
    {"id":4,"op":"activate","node":7,"verb":"click"}
      -> {"id":4,"ok":true,"action":"Press","index":0}
      -> {"id":4,"ok":true,"action":"Selection","index":3}
      -> {"id":4,"ok":false,"error":"DestructiveActionError:Delete dialog","detail":"..."}
    {"id":5,"op":"focus","node":7}
      -> {"id":5,"ok":true,"focused":true}
    {"id":6,"op":"selection-count","node":7}
      -> {"id":6,"ok":true,"count":1}
      -> {"id":6,"ok":true,"count":null}
    {"id":7,"op":"node-state","node":7}
      -> {"id":7,"ok":true,"name":"Close","role":"push button"}
      -> {"id":7,"ok":true,"name":null,"role":null}

`activate` also takes `bypass_name_guard`: the caller has already
classified the destructive NAME and shown it to the speaker, so only the NAME
guard is skipped — the ACTION-name guard still answers
`DestructiveActionError`. `node-state` is the confirmation's revalidation read:
the LIVE name and role of the stored handle, both null when the element is gone
or unreadable (the client then expires the confirmation instead of firing).

An activation answers either with the Action it fired — `action` its name,
`index` the index `doAction` received — or, for a named row with no Action
interface of a selectable role, with the pseudo-action
"Selection" and `index` the child index the parent list's
`Selection.selectChild` received. Refusals and failures keep the same
`{"ok":false,"error":...,"detail":...}` shape in both lanes.

`selection-count` answers with `count`: how many children the stored node's
direct parent reports selected (nSelectedChildren readback) — an
int, or null when the read is impossible (no parent, no Selection interface,
a raising read). null is never a guessed 1: it is what blocks the client's
Return-to-open.

Node handles cannot cross a process boundary, so `interactive` hands back the
same dicts `atspi.node_to_dump_row()` writes for the debug dump plus a small integer
id, and keeps the walked nodes itself for the `activate` / `focus` that follow
in the same utterance. That map is replaced by the next walk: it holds
references to accessibility objects, so it must not accumulate.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from .atspi import (AtspiHub, DestructiveActionError, NO_CLIENT_REASON,
                    SELECTION_ACTION, node_to_dump_row, enable_accessibility,
                    make_backend)

#: one request's own walk budget, clamped so it cannot outlive the client's
#: read timeout; the timeout is what ends a request stuck in native code
REQUEST_BUDGET_S = 5.0


class Server:
    """The request loop, over an in-process hub on the real client library."""

    def __init__(self, config_path: Path | None = None, backend=None) -> None:
        self.config_path = config_path
        self._backend = backend
        self.refs: dict[int, object] = {}
        self._next = 0

    # -- the hub (in-process: the backend is already resolved here) ---------
    def backend(self):
        if self._backend is None:
            self._backend = make_backend()
        return self._backend

    def hub(self, cap=None, budget=None) -> AtspiHub | None:
        backend = self.backend()
        if backend is None:
            return None
        kwargs = {"config_path": self.config_path}
        if cap:
            kwargs["cap"] = int(cap)
        if budget:
            kwargs["budget_s"] = float(budget)
        return AtspiHub(backend, **kwargs)

    def _no_client_answer(self) -> dict:
        return {"ok": False, "error": f"no-client:{NO_CLIENT_REASON}"}

    # -- one request --------------------------------------------------------
    def handle_request(self, req: dict) -> dict:
        operation = req.get("op")
        if operation == "ping":
            backend = self.backend()
            if backend is None:
                return {"ok": True, "backend": None, "reason": NO_CLIENT_REASON}
            return {"ok": True,
                    "backend": getattr(backend, "client_name", "unknown"),
                    "reason": self.hub().reason}
        if operation == "ensure_enabled":
            enable_accessibility()
            return {"ok": True}
        if operation == "interactive":
            return self._answer_interactive(req)
        if operation in ("activate", "focus", "selection-count", "node-state"):
            node = self.refs.get(_as_int(req.get("node")))
            if node is None:
                return {"ok": False, "error": "unknown node id",
                        "detail": "the helper was restarted or re-walked since"}
            if operation == "focus":
                return {"ok": True, "focused": bool(self.hub().focus(node))}
            if operation == "selection-count":
                # The stored node's parent list is read here, where the live
                # handles are; an unreadable count crosses as null.
                return {"ok": True, "count": self.hub().selection_state(node)}
            if operation == "node-state":
                # The confirmation's revalidation read: the live
                # name/role of the STORED handle, so the daemon can tell
                # "same element" from "gone or renamed" before it fires. A
                # dead handle answers null, never a stale guess.
                state = self.hub().node_state(node)
                return {"ok": True,
                        "name": state[0] if state else None,
                        "role": state[1] if state else None}
            return self._answer_activate(node, req.get("verb"),
                                  bool(req.get("tab_qualified")),
                                  bool(req.get("bypass_name_guard")))
        return {"ok": False, "error": f"unknown op {operation!r}"}

    def _answer_interactive(self, req: dict) -> dict:
        budget = min(_as_float(req.get("budget"), REQUEST_BUDGET_S),
                     REQUEST_BUDGET_S)
        hub = self.hub(req.get("cap"), budget)
        if hub is None:
            return self._no_client_answer()
        trace = {} if req.get("trace") else None
        started = time.monotonic()
        # The window rows go back whether or not we are tracing: the daemon
        # reads `title: no-match` out of them to decide whether to re-read the
        # active window's title and ask for the walk again.
        frames: list[dict] = []
        nodes = hub.interactive(req.get("app"), trace=trace,
                                active_title=req.get("active_title"),
                                frames=frames)
        self.refs = {}
        rows = []
        want_rect = bool(req.get("with_rect"))
        for node in nodes:
            self._next += 1
            self.refs[self._next] = node
            row = node_to_dump_row(node)
            row["id"] = self._next
            if want_rect:
                # one getExtents round-trip per row, only on request
                # (the hint overlay places tags from these)
                row["rect"] = self.backend().rect(node.node)
            rows.append(row)
        if trace is not None:
            # The client's capture shows how long the child really spent, next
            # to the walk's own "ms" (which is measured inside the hub).
            trace["helper_ms"] = int((time.monotonic() - started) * 1000)
        return {"ok": True, "nodes": rows, "frames": frames, "trace": trace or {}}

    def _answer_activate(self, node, verb, tab_qualified: bool = False,
                  bypass_name_guard: bool = False) -> dict:
        try:
            fired = self.hub().activate(node, verb=verb,
                                        tab_qualified=tab_qualified,
                                        bypass_name_guard=bypass_name_guard)
        except DestructiveActionError as e:
            return {"ok": False, "error": f"DestructiveActionError:{e.name}",
                    "detail": str(e)}
        except (RuntimeError, ValueError) as e:
            return {"ok": False, "error": "RuntimeError", "detail": str(e)}
        actions = tuple(node.actions or ())
        if fired in actions:
            index = actions.index(fired)
        elif fired == SELECTION_ACTION:
            # The hub already selected; this only reads back which child
            # index it selected, so the wire names it.
            index = self.backend().parent_child_index(node.node)
        else:
            index = None
        return {"ok": True, "action": fired, "index": index}


def _as_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _as_float(value, default: float) -> float:
    try:
        got = float(value)
    except (TypeError, ValueError):
        return default
    return got if got > 0 else default


def serve(server: Server | None = None, stdin=None, stdout=None) -> int:
    """Answer requests until stdin closes. Never let one request end the loop:
    a handler that raises answers with an error line and stays available."""
    server = server or Server()
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        sid = None
        try:
            req = json.loads(line)
            sid = req.get("id") if isinstance(req, dict) else None
            if not isinstance(req, dict):
                raise ValueError("request is not an object")
            answer = server.handle_request(req)
        except Exception as e:                      # the loop outlives anything
            answer = {"ok": False,
                      "error": f"{e.__class__.__name__}: {e}"}
        answer["id"] = sid
        try:
            stdout.write(json.dumps(answer) + "\n")
            stdout.flush()
        except (BrokenPipeError, ValueError):
            return 0                                # the daemon went away first
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="voicectl.atspi_host",
                                     description="voicectl's AT-SPI child process")
    parser.add_argument("--config", type=Path, default=None,
                        help="[atspi] table to honour (same file as the daemon)")
    args = parser.parse_args(argv)
    print(f"voicectl.atspi_host: started (pid {os.getpid()})",
          file=sys.stderr)
    return serve(Server(config_path=args.config))


if __name__ == "__main__":
    raise SystemExit(main())
