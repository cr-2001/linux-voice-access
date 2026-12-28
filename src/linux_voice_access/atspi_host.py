"""atspi_host.py — the AT-SPI child process (crash isolation).

libatspi 2.58.9 double-frees on the owner's box: the core dump is SIGABRT in
`_atspi_dbus_handle_event` while a walk was inside `atspi_accessible_get_role_name`.
That is a native abort — no `try` in the daemon can catch it, so one walk killed
the daemon, the ASR pipeline and every key command with it. The client library
therefore lives HERE: this child is the only process that imports pyatspi or gi
(at request time, never at import time), and losing it costs one utterance
instead of the session. The daemon side is `AtspiHub` in `linux_voice_access/atspi.py`,
which starts this module as `[sys.executable, "-m", "linux_voice_access.atspi_host"]` and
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
     "trace":true}
      -> {"id":3,"ok":true,"nodes":[{...probe-schema...,"id":"9f4c1a7e.7",
         "rect":[x,y,w,h]}],"trace":{...}}   (every row carries its rect,
         null when the toolkit cannot answer)
    {"id":4,"op":"activate","node":"9f4c1a7e.7","verb":"click"}
      -> {"id":4,"ok":true,"action":"Press","index":0}
      -> {"id":4,"ok":true,"action":"Selection","index":3}
      -> {"id":4,"ok":false,"error":"DestructiveActionError:Delete dialog","detail":"..."}
    {"id":5,"op":"focus","node":"9f4c1a7e.7"}
      -> {"id":5,"ok":true,"focused":true}
    {"id":6,"op":"selection-count","node":"9f4c1a7e.7"}
      -> {"id":6,"ok":true,"count":1}
      -> {"id":6,"ok":true,"count":null}
    {"id":7,"op":"node-state","node":"9f4c1a7e.7"}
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
same dicts `atspi.node_to_dump_row()` writes for the debug dump plus a node
token (`<nonce>.<ordinal>`, the nonce naming this child process), and keeps the
walked nodes itself for the `activate` / `focus` that follow. The daemon reads
elements out of the state producer's versioned snapshot, so an activation can
land after a later walk: tokens stay addressable for the last `WALK_HISTORY`
walks and older ones answer `unknown node id`. A token is never reused, so a
snapshot taken before a child restart can only ever be refused — the one
failure mode that must not end in firing some other element. A walk's handles
are dropped when it leaves that window: they hold references to accessibility
objects, so the map must not accumulate.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import TypedDict, cast

from .atspi import (
    AtspiClient,
    AtspiHub,
    DestructiveActionError,
    FrameRow,
    HelperRequest,
    HelperResponse,
    NO_CLIENT_REASON,
    SELECTION_ACTION,
    UINode,
    WireNode,
    node_to_dump_row,
    enable_accessibility,
    make_backend,
)

#: one request's own walk budget, clamped so it cannot outlive the client's
#: read timeout; the timeout is what ends a request stuck in native code
REQUEST_BUDGET_S = 5.0


class _HubKwargs(TypedDict, total=False):
    """The optional `AtspiHub` constructor arguments this request loop
    forwards: the config table to honour, and the caller's walk cap/budget
    when the request carried them."""

    config_path: Path | None
    cap: int
    budget_s: float


#: how many completed walks keep their handles addressable: the daemon
#: resolves a spoken name against the state producer's current snapshot, and a
#: coalesced trailing walk can land before the activation fires, so tokens
#: from the last few walks have to answer and older ones refuse.
WALK_HISTORY = 4


class Server:
    """The request loop, over an in-process hub on the real client library."""

    def __init__(self, config_path: Path | None = None, backend: AtspiClient | None = None) -> None:
        self.config_path = config_path
        self._backend = backend
        #: one map per completed walk, newest last: node token -> element
        self.walks: list[dict[str, UINode]] = []
        #: this child's half of every token: a restarted child mints a new one,
        #: so an old token is refused instead of naming something else
        self._nonce = uuid.uuid4().hex[:8]
        self._next = 0

    def ref(self, token: object) -> UINode | None:
        """The element a node token names, across the walks still held; None
        when it is unknown (a restarted child, or a walk that left the
        window) — which is a refusal, never a guess."""
        if not isinstance(token, str):
            return None
        for generation in reversed(self.walks):
            found = generation.get(token)
            if found is not None:
                return found
        return None

    # -- the hub (in-process: the backend is already resolved here) ---------
    def backend(self) -> AtspiClient | None:
        if self._backend is None:
            self._backend = make_backend()
        return self._backend

    def hub(self, cap: float | None = None, budget: float | None = None) -> AtspiHub | None:
        backend = self.backend()
        if backend is None:
            return None
        hub_kwargs: _HubKwargs = {"config_path": self.config_path}
        if cap:
            hub_kwargs["cap"] = int(cap)
        if budget:
            hub_kwargs["budget_s"] = float(budget)
        return AtspiHub(backend, **hub_kwargs)

    def _no_client_answer(self) -> HelperResponse:
        return {"ok": False, "error": f"no-client:{NO_CLIENT_REASON}"}

    # -- one request --------------------------------------------------------
    def handle_request(self, req: HelperRequest) -> HelperResponse:
        operation = req.get("op")
        if operation == "ping":
            backend = self.backend()
            if backend is None:
                return {"ok": True, "backend": None, "reason": NO_CLIENT_REASON}
            hub = self.hub()
            if hub is None:  # unreachable: hub() is None only without a backend
                return self._no_client_answer()
            return {
                "ok": True,
                "backend": getattr(backend, "client_name", "unknown"),
                "reason": hub.reason,
            }
        if operation == "ensure_enabled":
            enable_accessibility()
            return {"ok": True}
        if operation == "interactive":
            return self._answer_interactive(req)
        if operation in ("activate", "focus", "selection-count", "node-state"):
            node = self.ref(req.get("node"))
            if node is None:
                return {
                    "ok": False,
                    "error": "unknown node id",
                    "detail": "the helper was restarted or re-walked since",
                }
            hub = self.hub()
            if hub is None:  # unreachable: a stored node means a backend walked it
                return self._no_client_answer()
            if operation == "focus":
                return {"ok": True, "focused": bool(hub.focus(node))}
            if operation == "selection-count":
                # The stored node's parent list is read here, where the live
                # handles are; an unreadable count crosses as null.
                return {"ok": True, "count": hub.selection_state(node)}
            if operation == "node-state":
                # The confirmation's revalidation read: the live
                # name/role of the STORED handle, so the daemon can tell
                # "same element" from "gone or renamed" before it fires. A
                # dead handle answers null, never a stale guess.
                state = hub.node_state(node)
                return {
                    "ok": True,
                    "name": state[0] if state else None,
                    "role": state[1] if state else None,
                }
            return self._answer_activate(
                hub,
                node,
                req.get("verb"),
                bool(req.get("tab_qualified")),
                bool(req.get("bypass_name_guard")),
            )
        return {"ok": False, "error": f"unknown op {operation!r}"}

    def _answer_interactive(self, req: HelperRequest) -> HelperResponse:
        budget = min(_as_float(req.get("budget"), REQUEST_BUDGET_S), REQUEST_BUDGET_S)
        hub = self.hub(req.get("cap"), budget)
        if hub is None:
            return self._no_client_answer()
        trace: dict[str, object] | None = {} if req.get("trace") else None
        started = time.monotonic()
        # The window rows go back whether or not we are tracing: the daemon
        # reads `title: no-match` out of them to decide whether to re-read the
        # active window's title and ask for the walk again.
        frames: list[FrameRow] = []
        nodes = hub.interactive(
            req.get("app"), trace=trace, active_title=req.get("active_title"), frames=frames
        )
        # One generation per walk: a snapshot the daemon read earlier keeps
        # working until its walk leaves the window, and never after.
        generation: dict[str, UINode] = {}
        self.walks.append(generation)
        if len(self.walks) > WALK_HISTORY:
            del self.walks[: len(self.walks) - WALK_HISTORY]
        rows: list[WireNode] = []
        for node in nodes:
            self._next += 1
            token = f"{self._nonce}.{self._next}"
            generation[token] = node
            row: WireNode = {**node_to_dump_row(node)}
            row["id"] = token
            # The hub's walk filled `rect` (one getExtents round-trip per
            # element, the hint overlay places tags from these); the wire
            # carries it as a list, None when the toolkit cannot answer.
            row["rect"] = list(node.rect) if node.rect is not None else None
            rows.append(row)
        if trace is not None:
            # The client's capture shows how long the child really spent, next
            # to the walk's own "ms" (which is measured inside the hub).
            trace["helper_ms"] = int((time.monotonic() - started) * 1000)
        return {"ok": True, "nodes": rows, "frames": frames, "trace": trace or {}}

    def _answer_activate(
        self,
        hub: AtspiHub,
        node: UINode,
        verb: str | None = None,
        tab_qualified: bool = False,
        bypass_name_guard: bool = False,
    ) -> HelperResponse:
        try:
            fired = hub.activate(
                node, verb=verb, tab_qualified=tab_qualified, bypass_name_guard=bypass_name_guard
            )
        except DestructiveActionError as e:
            return {"ok": False, "error": f"DestructiveActionError:{e.name}", "detail": str(e)}
        except (RuntimeError, ValueError) as e:
            return {"ok": False, "error": "RuntimeError", "detail": str(e)}
        actions = tuple(node.actions or ())
        if fired in actions:
            index: int | None = actions.index(fired)
        elif fired == SELECTION_ACTION:
            # The hub already selected; this only reads back which child
            # index it selected, so the wire names it.
            client = self.backend()
            if client is None:  # unreachable: the activate above needed the backend
                return self._no_client_answer()
            index = client.parent_child_index(node.node)
        else:
            index = None
        return {"ok": True, "action": fired, "index": index}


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
        sid: int | None = None
        answer: HelperResponse
        try:
            # The request line is the JSON object the protocol documents on
            # this module; fields the handlers read are still validated
            # defensively there, so a malformed payload answers, never traps.
            req = cast("HelperRequest", json.loads(line))
            # json.loads hands back a plain dict for a JSON object, and
            # anything else must not reach the handlers.
            if type(req) is not dict:
                raise ValueError("request is not an object")
            sid = req.get("id")
            answer = server.handle_request(req)
        except Exception as e:  # the loop outlives anything
            answer = {"ok": False, "error": f"{e.__class__.__name__}: {e}"}
        answer["id"] = sid
        try:
            stdout.write(json.dumps(answer) + "\n")
            stdout.flush()
        except (BrokenPipeError, ValueError):
            return 0  # the daemon went away first
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="linux_voice_access.atspi_host",
        description="linux-voice-access's AT-SPI child process",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="[atspi] table to honour (same file as the daemon)",
    )
    args = parser.parse_args(argv)
    sys.stderr.write(f"linux_voice_access.atspi_host: started (pid {os.getpid()})\n")
    return serve(Server(config_path=args.config))


if __name__ == "__main__":
    raise SystemExit(main())
