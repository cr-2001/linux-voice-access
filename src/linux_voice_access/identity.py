"""identity.py — the focused app's identity, pushed by KWin.

One implementation, both stacks: a KWin JavaScript script
(src/linux_voice_access/kwin_script/, loaded from the repo into the running KWin by
kwinscript.py — nothing installed on disk) calls `callDBus` on every
`workspace.windowActivated` — plus once at load time, for the current
window — and this module's service receives it. A pull is not possible:
org.kde.KWin exposes no active-window method or signal.

The wire contract is one method, Set(s), on BUS_NAME/OBJECT_PATH/INTERFACE
below; the JS asset hard-codes the same four literals and
tests/test_identity.py fails on drift. A second served method, Probe(s),
answers the daemon's one-shot refresh injection with a "uuid\\tid"
round-trip receipt (probe_result()/clear_probe(), and the Service's optional
on_probe callback) — the identity-probe CLI's proof. A push carries KWin's
raw identity string (desktopFileName, else resourceClass — KWin's own
precedence): X11 WM_CLASS class values (`konsole`) and Wayland app_ids
(`org.kde.konsole`) both arrive here as-is.

Cache policy (keep-last): the last non-empty push wins; an empty string or
the script's silence when focus leaves the workspace never clears the cache.
Callers already treat active_app_id() -> None as "identity unavailable" (default paste
chord, lock-guard unknown).

Headless import purity: the dbus-fast imports are wrapped, so importing this
module (text.py does, for table_entry_for_identity()/active_app_id()) never needs a bus; only
Service.start() requires dbus-fast at runtime (pyproject dependency).
"""

from __future__ import annotations

import asyncio
import sys
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, ClassVar

# --- the wire contract (tests read main.js and compare against these) -----
BUS_NAME = "org.linuxvoiceaccess.Identity"
OBJECT_PATH = "/Identity"
INTERFACE = "org.linuxvoiceaccess.Identity"
METHOD = "Set"  # Set(s identity), no return; the script sends no callback
TITLE_METHOD = "SetTitle"  # SetTitle(s title), no return; the window caption
GEOM_METHOD = "SetGeometry"  # SetGeometry(s "x,y,w,h"), client-area global
# geometry: on Wayland no client knows its window's screen position —
# Qt/GTK report AT-SPI rects anchored at (0,0) and Gecko at its CSD margin
# ((44,44), move-immune) — so the daemon shifts walked rects by the
# difference between this and the frame's own AT-SPI box. KWin's geometry
# is qreal on the output's device-pixel grid: fractional scaling (125%)
# makes fields like "508.75" NORMAL (kwin core/pixelgrid.h snapToPixels),
# so the parser reads floats — int() would drop every push there.

KWIN_SERVICE = "org.kde.KWin"  # watched for NameOwnerChanged (restart)
_RESTART_NEW_OWNER_ARG = 2  # NameOwnerChanged(s,s,s): field 2 is the new owner
_GEOMETRY_FIELDS = 4  # SetGeometry payload: "x,y,w,h"

try:  # lazy-but-module-level: importing linux_voice_access.identity never needs a bus
    from dbus_fast import BusType, Message, MessageType, ReleaseNameReply, RequestNameReply
    from dbus_fast.aio import MessageBus
    from dbus_fast.service import ServiceInterface, method

    _dbus_import_error: str | None = None
except ImportError as e:  # pragma: no cover - dev box without the dep
    _dbus_import_error = str(e)
    if TYPE_CHECKING:
        # Static fallback so the names below are bound for the type checker
        # on both import paths; at runtime this branch is dead when the
        # import failed, exactly as before.
        from dbus_fast import BusType, Message, MessageType, ReleaseNameReply, RequestNameReply
        from dbus_fast.aio import MessageBus
        from dbus_fast.service import ServiceInterface, method

_LOCK = threading.Lock()
_cache: str | None = None  # last non-empty raw push, exactly as KWin sent it
_probe_cache: str | None = None  # last Probe payload (see probe_result)
_title_cache: str | None = None  # last non-empty raw title push
# last client geometry; floats — see GEOM_METHOD above
_geom_cache: tuple[float, float, float, float] | None = None
_title_arrivals = 0  # title pushes since the daemon started
_arrivals = 0  # Set() identity pushes since the daemon started — the
# paste gate's freshness anchor: a focus cache older than
# the last activation push is UNKNOWN


def push_identity(raw: object) -> None:
    """Store one pushed identity. Keep-last: empty/whitespace and
    non-string pushes are ignored, never overwrite."""
    global _cache, _arrivals
    if isinstance(raw, str) and raw.strip():
        with _LOCK:
            _cache = raw
            _arrivals += 1


def active_app_id() -> str | None:
    """The cached identity, lower-cased (KWin forwards WM_CLASS verbatim —
    classic Firefox ships `Firefox`/`Navigator`), or None until the first
    push lands."""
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


def push_window_title(raw: object) -> None:
    """Store one pushed window title. Keep-last exactly like `process`: a
    blank push (no window focused, a window on its way out) never clears the
    cache, because the previous caption is the only answer there is and the AT-SPI
    side treats a wrong title as "no match" — never as a guess."""
    global _title_cache, _title_arrivals
    if isinstance(raw, str) and raw.strip():
        with _LOCK:
            _title_cache = raw
            _title_arrivals += 1


def active_window_title() -> str | None:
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


def _log_line(msg: str) -> None:

    sys.stderr.write(f"linux_voice_access.identity: {msg}\n")


def push_window_geometry(raw: object) -> None:
    """Store one pushed client geometry, sent as "x,y,w,h" (a plain string:
    the wire contract is one string per method, same as Set and SetTitle).
    The fields are floats, not ints: KWin scripting hands out QRectF values
    snapped to the output's device-pixel grid, so a fractional-scale output
    legitimately sends "508.75,10,2002.5,1627.5". Keep-last like the others,
    and a malformed push is dropped rather than guessed — a wrong geometry
    would move hint chips off their elements. Every drop, and every
    acceptance, is logged: the three coordinate-space producers (KWin,
    AT-SPI, the overlay) must be comparable from the capture alone."""
    global _geom_cache
    if not isinstance(raw, str):
        _log_line(f"SetGeometry dropped: payload is {type(raw).__name__}, not a string")
        return
    parts = raw.split(",")
    if len(parts) != _GEOMETRY_FIELDS:
        _log_line(f'SetGeometry dropped: "{raw}" is not four comma-separated fields')
        return
    try:
        x, y, width, height = (float(part.strip()) for part in parts)
    except ValueError:
        _log_line(f'SetGeometry dropped: "{raw}" carries a non-numeric field')
        return
    values = (x, y, width, height)
    with _LOCK:
        _geom_cache = values
    _log_line(f"SetGeometry cached {values}")


def active_window_geometry() -> tuple[float, float, float, float] | None:
    """The active window's client-area (x, y, w, h) in global scene
    coordinates — fractional where the output's scale makes them so —
    the rectangle the AT-SPI hint rects must be measured against —
    or None until the first well-formed SetGeometry push lands."""
    with _LOCK:
        return _geom_cache


def title_push_count() -> int:
    """How many title pushes have arrived since the daemon started — the count
    `kwinscript.refresh_title` watches (read it before injecting, wait until it
    grows, and the value in `active_window_title()` is current)."""
    with _LOCK:
        return _title_arrivals


def identity_push_count() -> int:
    """How many identity Set() pushes have arrived since the daemon started.
    The paste gate (focusgate) anchors its cache freshness here: a focus
    cache stamped before the newest activation push predates the current
    window and answers UNKNOWN, never a guess."""
    with _LOCK:
        return _arrivals


def probe_result() -> str | None:
    """The last Probe payload, exactly as received ("uuid\\tid" from
    kwinscript.refresh_push's one-shot script), or None since the last
    clear_probe(). The round-trip receipt: receiving it proves the injected
    script ran and the bus path works, even when the id part is empty (no
    active window)."""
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
    property carries the suffix) is removed before the dot split."""
    normalized_identity = identity_id.strip().lower()
    if ":" in normalized_identity:
        normalized_identity = normalized_identity.split(":")[-1]
    if normalized_identity.endswith(".desktop"):
        normalized_identity = normalized_identity[: -len(".desktop")]
    return normalized_identity.split(".")[-1]


def table_entry_for_identity(
    table: dict[str, str], app: str | None = None
) -> tuple[str, str] | None:
    """Resolve an identity (default: the cached push) against a lower-cased
    per-app table. Tries the exact lower-cased id first (`konsole` hits
    `konsole` directly) — then the reverse-DNS short name, so the Wayland
    app_id `org.kde.konsole` finds the same entry. Returns
    (value, matched_table_key), or None for no identity
    or no entry; a table miss is the caller's default-chord path."""
    ident = active_app_id() if app is None else (app or "").strip().lower()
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

    def __init__(self, on_kwin_restart: Callable[[], None] | None = None, on_probe=None) -> None:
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
        if _dbus_import_error is not None:
            return f"dbus-fast not importable ({_dbus_import_error}) — identity pushes disabled"
        self._thread = threading.Thread(target=self._run, name="linux-voice-access-identity", daemon=True)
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
                sys.stderr.write(
                    f"linux_voice_access.identity: service died ({e.__class__.__name__}: {e}) — identity pushes stopped\n"
                )
        finally:
            self._ready.set()
            loop.close()

    async def _serve(self) -> None:
        try:
            bus = await MessageBus(bus_type=BusType.SESSION).connect()
        except Exception as e:
            self._error = (
                f"no session bus ({e.__class__.__name__}) — window identity pushes disabled"
            )
            self._ready.set()
            return
        bus.export(OBJECT_PATH, _make_interface(self._on_probe))
        bus.add_message_handler(self._on_message)
        # dbus only delivers signals to connections that asked: install the
        # NameOwnerChanged match rule (AddMatch, plain session-bus call) so
        # the KWin restart watcher below actually sees anything.
        add_match = Message(
            message_type=MessageType.METHOD_CALL,
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member="AddMatch",
            signature="s",
            body=[
                "type='signal',sender='org.freedesktop.DBus',"
                "interface='org.freedesktop.DBus',path='/org/freedesktop/DBus',"
                "member='NameOwnerChanged'"
            ],
        )
        await bus.call(add_match)
        reply = await bus.request_name(BUS_NAME)
        if reply != RequestNameReply.PRIMARY_OWNER:
            bus.disconnect()
            self._error = (
                f"{BUS_NAME} is already owned — a second linux-voice-access "
                "daemon? This instance will not receive identity pushes"
            )
            self._ready.set()
            return
        self._stop_requested = asyncio.Event()
        self._ready.set()
        await self._stop_requested.wait()
        # On a headless dev box another component's teardown can close the
        # bus socket under us before this daemon touches the bus again.
        # Shutdown then degrades with ONE visible line instead of an asyncio
        # future-dump pile: the broker reclaims the name at process exit
        # either way.
        try:
            released = await bus.release_name(BUS_NAME)
        except OSError as e:
            sys.stderr.write(
                f"linux_voice_access.identity: {BUS_NAME} release skipped ({e.__class__.__name__}: {e}) — the broker reclaims the name at exit\n"
            )
        else:
            if released != ReleaseNameReply.RELEASED:
                sys.stderr.write(f"linux_voice_access.identity: releasing {BUS_NAME} returned {released}\n")
        try:
            bus.disconnect()
        except OSError as e:  # already-dead connection: nothing left to do
            sys.stderr.write(f"linux_voice_access.identity: disconnect ({e.__class__.__name__}: {e})\n")

    def _on_message(self, msg: Message) -> None:
        # A KWin (re)start invalidates the pushed identity, and the fresh KWin
        # has no script of ours at all (nothing persists on disk), so the
        # callback re-loads it.
        on_restart = self._on_kwin_restart
        if (
            msg.member == "NameOwnerChanged"
            and msg.message_type == MessageType.SIGNAL
            and msg.body
            and msg.body[0] == KWIN_SERVICE
            and len(msg.body) > _RESTART_NEW_OWNER_ARG
            and msg.body[2]
            and on_restart is not None
        ):
            # The callback re-runs ensure_loaded (blocking subprocesses)
            # — keep it off the loop thread.
            threading.Thread(
                target=self._safe_restart_callback,
                args=(on_restart,),
                name="linux-voice-access-kwin-restarted",
                daemon=True,
            ).start()

    def _safe_restart_callback(self, on_restart: Callable[[], None]) -> None:
        try:
            on_restart()
        except Exception as e:  # a failed re-check must not kill the watcher
            sys.stderr.write(
                f"linux_voice_access.identity: KWin-restart handler failed ({e.__class__.__name__}: {e})\n"
            )


def _make_interface(on_probe=None) -> ServiceInterface:
    # Defined at call time so the module imports without dbus-fast. The
    # __annotations__ rewrite is needed because PEP 563 would hand dbus-fast
    # the quoted source text of the literal D-Bus signatures.

    class KwinIdentity(ServiceInterface):
        # Declared here because the four members are attached below, once
        # `method()` has wrapped the plain functions (the wire contract).
        Set: ClassVar[Callable[..., None]]
        SetTitle: ClassVar[Callable[..., None]]
        SetGeometry: ClassVar[Callable[..., None]]
        Probe: ClassVar[Callable[..., None]]

        def __init__(self) -> None:
            super().__init__(INTERFACE)

    def Set(self, identity) -> None:  # noqa: N802 - the member name
        push_identity(identity)

    def SetTitle(self, title) -> None:  # noqa: N802 - the member name
        push_window_title(title)

    def SetGeometry(self, geometry) -> None:  # noqa: N802 - the member name
        push_window_geometry(geometry)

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
