"""identity.py — VS-36: the focused app's identity, pushed by KWin.

One implementation, both stacks (owner ruling 2026-11-26): a KWin JavaScript
script (src/voicectl/kwin_script/, loaded from the repo into the running
KWin by kwinscript.py — nothing installed on disk) calls
`callDBus` on every `workspace.windowActivated` — plus once at load time,
for the current window — and this module's service receives it. A pull
from KWin was never possible — org.kde.KWin exposes no active-window
method or signal (docs/research/kwin-identity-api.md §Q1-Q2,
docs/research/kwin-push-mechanisms.md §1.4).

The wire contract is one method, Set(s), on BUS_NAME/OBJECT_PATH/INTERFACE
below; the JS asset hard-codes the same four literals and
tests/test_identity.py fails on drift. A second served method, Probe(s)
(VS-36 v3), answers the daemon's one-shot refresh injection with a
"uuid\\tid" round-trip receipt (probe_result()/clear_probe(), and the
Service's optional on_probe callback) — the identity-probe CLI's proof.
A push carries KWin's raw identity string (desktopFileName, else
resourceClass — KWin's own precedence,
window.cpp:1753-1755): X11 WM_CLASS class values (`konsole`) and Wayland
app_ids (`org.kde.konsole`) both arrive here as-is.

Cache policy (owner ruling 2026-11-26, keep-last): the last non-empty push
wins; an empty string or the script's silence when focus leaves the
workspace never clears the cache. Callers already treat get() -> None as
"identity unavailable" (default paste chord, lock-guard unknown).

Headless import purity: the dbus-fast imports are wrapped, so importing this
module (text.py does, for match()/get()) never needs a bus; only
Service.start() requires dbus-fast at runtime (pyproject dependency).
"""
from __future__ import annotations

import asyncio
import sys
import threading

# --- the wire contract (tests read main.js and compare against these) -----
BUS_NAME = "org.voicectl.Identity"
OBJECT_PATH = "/Identity"
INTERFACE = "org.voicectl.Identity"
METHOD = "Set"  # Set(s identity), no return; the script sends no callback
TITLE_METHOD = "SetTitle"  # SetTitle(s title), no return; the window caption
GEOM_METHOD = "SetGeometry"  # SetGeometry(s "x,y,w,h"), client-area global
# geometry (VS-8): on Wayland no client knows its window's screen position
# — Qt/GTK report AT-SPI rects anchored at (0,0) and Gecko at its CSD margin
# ((44,44), move-immune) — so the daemon shifts walked rects by the
# difference between this and the frame's own AT-SPI box. KWin's geometry
# is qreal on the output's device-pixel grid: fractional scaling (125%)
# makes fields like "508.75" NORMAL (kwin core/pixelgrid.h snapToPixels),
# so the parser reads floats — int() dropped every push on the owner's
# host and the chips lost their only position source (2026-12-09).

KWIN_SERVICE = "org.kde.KWin"  # watched for NameOwnerChanged (restart)

try:  # lazy-but-module-level: importing voicectl.identity never needs a bus
    from dbus_fast import (BusType, Message, MessageType, ReleaseNameReply,
                           RequestNameReply)
    from dbus_fast.aio import MessageBus
    from dbus_fast.service import ServiceInterface, method

    _DBUS_IMPORT_ERROR: str | None = None
except ImportError as e:  # pragma: no cover - dev box without the dep
    _DBUS_IMPORT_ERROR = str(e)

_LOCK = threading.Lock()
_cache: str | None = None  # last non-empty raw push, exactly as KWin sent it
_probe_cache: str | None = None  # last Probe payload (see probe_result)
_title_cache: str | None = None  # last non-empty raw title push
# last client geometry; floats — see GEOM_METHOD above
_geom_cache: tuple[float, float, float, float] | None = None
_title_arrivals = 0  # title pushes since the daemon started
_arrivals = 0  # Set() identity pushes since the daemon started — the
               # paste gate's freshness anchor (VS-7: a focus cache older
               # than the last activation push is UNKNOWN, decision-18)


def process(raw: object) -> None:
    """Store one pushed identity. Keep-last: empty/whitespace and
    non-string pushes are ignored, never overwrite."""
    global _cache, _arrivals
    if isinstance(raw, str) and raw.strip():
        with _LOCK:
            _cache = raw
            _arrivals += 1


def get() -> str | None:
    """The cached identity, lower-cased (KWin forwards WM_CLASS verbatim —
    classic Firefox ships `Firefox`/`Navigator`, window.h's "always lowercase"
    comment is stale), or None until the first push lands."""
    with _LOCK:
        raw = _cache
    return raw.lower() if raw else None


def clear() -> None:
    """Drop the caches (KWin restart: the pushed identity, window title and
    client geometry are stale — the new KWin has pushed nothing yet)."""
    global _cache, _title_cache, _geom_cache
    with _LOCK:
        _cache = None
        _title_cache = None
        _geom_cache = None


def title_process(raw: object) -> None:
    """Store one pushed window title. Keep-last exactly like `process`: a
    blank push (no window focused, a window on its way out) never clears the
    cache, because the previous caption is the only answer there is and the AT-SPI
    side treats a wrong title as "no match" — never as a guess."""
    global _title_cache, _title_arrivals
    if isinstance(raw, str) and raw.strip():
        with _LOCK:
            _title_cache = raw
            _title_arrivals += 1


def title() -> str | None:
    """The cached active-window title, lower-cased (mirrors `get`; the hub
    normalizes before matching), or None until the first push lands.

    This is a CACHE of what KWin pushed when focus last moved, not a live read:
    a browser renames its window on every page load, so the caption can be
    minutes older than the page. Anyone who must not act on a stale caption
    checks it against the app's own frame names first (`AtspiHub.interactive`).
    """
    with _LOCK:
        raw = _title_cache
    return raw.lower() if raw else None


def _note(msg: str) -> None:
    """One status line on stderr — the daemon's debug run log records it
    (the fd2 tee), so a push that arrives, and one that gets dropped, both
    leave a trace (VS-8 lesson 2026-12-09: a silently-dropped SetGeometry
    turned the host's hint overlay into a silent no-op fix)."""
    print(f"voicectl.identity: {msg}", file=sys.stderr)


def geom_process(raw: object) -> None:
    """Store one pushed client geometry, sent as "x,y,w,h" (a plain string:
    the wire contract is one string per method, same as Set and SetTitle).
    The fields are floats, not ints: KWin scripting hands out QRectF values
    snapped to the output's device-pixel grid, so a fractional-scale output
    legitimately sends "508.75,10,2002.5,1627.5" (owner host 125%,
    2026-12-09). Keep-last like the others, and a malformed push is dropped
    rather than guessed — a wrong geometry would move hint chips off their
    elements. Every drop, and every acceptance, is logged: the three
    coordinate-space producers (KWin, AT-SPI, the overlay) must be
    comparable from the capture alone."""
    global _geom_cache
    if not isinstance(raw, str):
        _note(f"SetGeometry dropped: payload is {type(raw).__name__}, "
              "not a string")
        return
    parts = raw.split(",")
    if len(parts) != 4:
        _note(f'SetGeometry dropped: "{raw}" is not four comma-separated '
              "fields")
        return
    try:
        values = tuple(float(part.strip()) for part in parts)
    except ValueError:
        _note(f'SetGeometry dropped: "{raw}" carries a non-numeric field')
        return
    with _LOCK:
        _geom_cache = values
    _note(f"SetGeometry cached {values}")


def geom() -> tuple[float, float, float, float] | None:
    """The active window's client-area (x, y, w, h) in global scene
    coordinates — fractional where the output's scale makes them so —
    the rectangle the AT-SPI hint rects must be measured against —
    or None until the first well-formed SetGeometry push lands."""
    with _LOCK:
        return _geom_cache


def title_arrivals() -> int:
    """How many title pushes have arrived since the daemon started — the count
    `kwinscript.refresh_title` watches (read it before injecting, wait until it
    grows, and the value in `title()` is current)."""
    with _LOCK:
        return _title_arrivals


def arrivals() -> int:
    """How many identity Set() pushes have arrived since the daemon started.
    The paste gate (VS-7, focusgate) anchors its cache freshness here: a
    focus cache stamped before the newest activation push predates the
    current window and answers UNKNOWN, never a guess."""
    with _LOCK:
        return _arrivals


def probe_result() -> str | None:
    """The last Probe payload, exactly as received ("uuid\\tid" from
    kwinscript.refresh_push's one-shot script), or None since the last
    clear_probe(). VS-36 v3: the round-trip receipt — receiving it proves
    the injected script ran and the bus path works, even when the id part
    is empty (no active window)."""
    with _LOCK:
        return _probe_cache


def clear_probe() -> None:
    """Drop the probe cache (before a refresh_push, so the next arrival is
    this injection's answer)."""
    global _probe_cache
    with _LOCK:
        _probe_cache = None


def short_name(identity_id: str) -> str:
    """The last component of a reverse-DNS identity: 'org.kde.konsole' ->
    'konsole', 'org.mozilla.firefox' -> 'firefox', 'konsole' unchanged.
    'org.gnome.Terminal' style ids and the flatpak trio behave the same.
    '_gtk:...:...' (_GTK_APPLICATION_ID form) keeps its final colon part
    first, and a trailing '.desktop' (the X11 _KDE_NET_WM_DESKTOP_FILE
    property carries the suffix — docs/research/kwin-identity-api.md §Q3/Q6)
    is removed before the dot split."""
    s = identity_id.strip().lower()
    if ":" in s:
        s = s.split(":")[-1]
    if s.endswith(".desktop"):
        s = s[: -len(".desktop")]
    return s.split(".")[-1]


def match(table: dict[str, str],
          app: str | None = None) -> tuple[str, str] | None:
    """Resolve an identity (default: the cached push) against a lower-cased
    per-app table. Tries the exact lower-cased id first — so today's X11
    behavior is untouched (`konsole` hits `konsole` directly) — then the
    reverse-DNS short name, so the Wayland app_id `org.kde.konsole` finds the
    same entry. Returns (value, matched_table_key), or None for no identity
    or no entry; a table miss is the caller's default-chord path."""
    ident = get() if app is None else (app or "").strip().lower()
    if not ident:
        return None
    hit = table.get(ident)
    if hit is not None:
        return hit, ident
    short = short_name(ident)
    if short != ident:
        hit = table.get(short)
        if hit is not None:
            return hit, short
    return None


class Service:
    """Owns BUS_NAME on the session bus and receives the pushes, on a
    dedicated asyncio loop thread (the daemon proper is threads-based, there
    is no loop to join). start() never raises: every failure comes back as a
    visible error string and the daemon degrades to default chords."""

    def __init__(self, on_kwin_restart=None, on_probe=None) -> None:
        self._on_kwin_restart = on_kwin_restart
        self._on_probe = on_probe
        self._ready = threading.Event()
        self._error: str | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_requested: asyncio.Event | None = None

    def start(self) -> str | None:
        """Connect, own the name, watch KWin. None on success, else the
        one-line reason (caller logs it; nothing here crash-loops)."""
        if _DBUS_IMPORT_ERROR is not None:
            return (f"dbus-fast not importable ({_DBUS_IMPORT_ERROR}) — "
                    "identity pushes disabled")
        self._thread = threading.Thread(target=self._run,
                                        name="voicectl-identity", daemon=True)
        self._thread.start()
        if not self._ready.wait(10.0):
            return "identity service did not reach the bus within 10 s"
        return self._error

    def stop(self) -> None:
        """Release the name cleanly and end the loop thread (idempotent)."""
        loop, stop = self._loop, self._stop_requested
        if loop is not None and stop is not None:
            loop.call_soon_threadsafe(stop.set)
        if self._thread is not None:
            self._thread.join(5.0)

    # -- loop-thread internals ---------------------------------------------

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except Exception as e:  # bus died mid-run: degrade, never kill daemon
            if not self._ready.is_set():
                self._error = f"identity service failed: {e.__class__.__name__}: {e}"
            else:
                print(f"voicectl.identity: service died ({e.__class__.__name__}: {e}) "
                      "— identity pushes stopped", file=sys.stderr)
        finally:
            self._ready.set()
            loop.close()

    async def _serve(self) -> None:
        try:
            bus = await MessageBus(bus_type=BusType.SESSION).connect()
        except Exception as e:
            self._error = (f"no session bus ({e.__class__.__name__}) — window "
                           "identity pushes disabled")
            self._ready.set()
            return
        bus.export(OBJECT_PATH, _make_interface(self._on_probe))
        bus.add_message_handler(self._on_message)
        # dbus only delivers signals to connections that asked: install the
        # NameOwnerChanged match rule (AddMatch, plain session-bus call) so
        # the KWin restart watcher below actually sees anything.
        add_match = Message(
            message_type=MessageType.METHOD_CALL,
            destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus", member="AddMatch",
            signature="s",
            body=["type='signal',sender='org.freedesktop.DBus',"
                  "interface='org.freedesktop.DBus',path='/org/freedesktop/DBus',"
                  "member='NameOwnerChanged'"])
        await bus.call(add_match)
        reply = await bus.request_name(BUS_NAME)
        if reply != RequestNameReply.PRIMARY_OWNER:
            bus.disconnect()
            self._error = (f"{BUS_NAME} is already owned — a second voicectl "
                           "daemon? This instance will not receive identity pushes")
            self._ready.set()
            return
        self._stop_requested = asyncio.Event()
        self._ready.set()
        await self._stop_requested.wait()
        # On a headless dev box another component's teardown can close the
        # bus socket under us (observed: pynput/Xlib failure-path fd
        # double-close on a DISPLAY-less box, before this daemon ever
        # touches the bus again). Shutdown then degrades with ONE visible
        # line instead of an asyncio future-dump pile: the broker reclaims
        # the name at process exit either way.
        try:
            released = await bus.release_name(BUS_NAME)
        except OSError as e:
            print(f"voicectl.identity: {BUS_NAME} release skipped "
                  f"({e.__class__.__name__}: {e}) — the broker reclaims "
                  "the name at exit", file=sys.stderr)
        else:
            if released != ReleaseNameReply.RELEASED:
                print(f"voicectl.identity: releasing {BUS_NAME} returned "
                      f"{released}", file=sys.stderr)
        try:
            bus.disconnect()
        except OSError as e:  # already-dead connection: nothing left to do
            print(f"voicectl.identity: disconnect ({e.__class__.__name__}: "
                  f"{e})", file=sys.stderr)

    def _on_message(self, msg: Message) -> None:
        """Runs on the loop thread: only NameOwnerChanged for org.kde.KWin
        matters — a KWin (re)start invalidates the pushed identity, and the
        fresh KWin has no script of ours at all (nothing persists on disk,
        owner ruling 2026-11-27), so the callback re-loads it."""
        if (msg.member == "NameOwnerChanged"
                and msg.message_type == MessageType.SIGNAL
                and msg.body and msg.body[0] == KWIN_SERVICE
                and len(msg.body) > 2 and msg.body[2]):
            if self._on_kwin_restart is not None:
                # The callback re-runs ensure_loaded (blocking subprocesses)
                # — keep it off the loop thread.
                threading.Thread(target=self._safe_restart_cb,
                                 name="voicectl-kwin-restarted",
                                 daemon=True).start()

    def _safe_restart_cb(self) -> None:
        try:
            self._on_kwin_restart()
        except Exception as e:  # a failed re-check must not kill the watcher
            print(f"voicectl.identity: KWin-restart handler failed "
                  f"({e.__class__.__name__}: {e})", file=sys.stderr)


def _make_interface(on_probe=None) -> "ServiceInterface":
    """The exported object: Set(s) writes straight to the identity cache;
    SetTitle(s) (VS-43) writes the active window's caption to the parallel
    title cache; Probe(s) (VS-36 v3) records the round-trip receipt and, when
    the Service was built with an on_probe callback, fires it (Event.set() is
    thread-safe, so a plain call from this loop thread needs no
    call_soon_threadsafe dance). Defined on call so the module imports
    cleanly without dbus-fast. The __annotations__ rewrite is needed
    because PEP 563 (future annotations) would hand dbus-fast the quoted
    source text of a literal signature."""

    class KwinIdentity(ServiceInterface):
        def __init__(self) -> None:
            super().__init__(INTERFACE)

    def Set(self, identity) -> None:  # noqa: N802 - the member name
        process(identity)

    def SetTitle(self, title) -> None:  # noqa: N802 - the member name
        title_process(title)

    def SetGeometry(self, geometry) -> None:  # noqa: N802 - the member name
        geom_process(geometry)

    def Probe(self, payload) -> None:  # noqa: N802 - the member name
        global _probe_cache
        if isinstance(payload, str):
            with _LOCK:
                _probe_cache = payload
        if on_probe is not None:
            on_probe(payload)

    Set.__annotations__ = {"identity": "s"}
    SetTitle.__annotations__ = {"title": "s"}
    SetGeometry.__annotations__ = {"geometry": "s"}
    Probe.__annotations__ = {"payload": "s"}
    KwinIdentity.Set = method()(Set)
    KwinIdentity.SetTitle = method()(SetTitle)
    KwinIdentity.SetGeometry = method()(SetGeometry)
    KwinIdentity.Probe = method()(Probe)
    return KwinIdentity()
