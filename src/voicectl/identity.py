"""identity.py — VS-36: the focused app's identity, pushed by KWin.

One implementation, both stacks (owner ruling 2026-11-26): a KWin JavaScript
script (src/voicectl/kwin_script/, self-installed by kwinscript.py) calls
`callDBus` on every `workspace.windowActivated` and this module's service
receives it. A pull from KWin was never possible — org.kde.KWin exposes no
active-window method or signal (docs/research/kwin-identity-api.md §Q1-Q2,
docs/research/kwin-push-mechanisms.md §1.4).

The wire contract is exactly one method, Set(s), on BUS_NAME/OBJECT_PATH/
INTERFACE below; the JS asset hard-codes the same four literals and
tests/test_identity.py fails on drift. A push carries KWin's raw identity
string (desktopFileName, else resourceClass — KWin's own precedence,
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


def process(raw: object) -> None:
    """Store one pushed identity. Keep-last: empty/whitespace and
    non-string pushes are ignored, never overwrite."""
    global _cache
    if isinstance(raw, str) and raw.strip():
        with _LOCK:
            _cache = raw


def get() -> str | None:
    """The cached identity, lower-cased (KWin forwards WM_CLASS verbatim —
    classic Firefox ships `Firefox`/`Navigator`, window.h's "always lowercase"
    comment is stale), or None until the first push lands."""
    with _LOCK:
        raw = _cache
    return raw.lower() if raw else None


def clear() -> None:
    """Drop the cache (KWin restart: the pushed identity is stale)."""
    global _cache
    with _LOCK:
        _cache = None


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

    def __init__(self, on_kwin_restart=None) -> None:
        self._on_kwin_restart = on_kwin_restart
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
        bus.export(OBJECT_PATH, _make_interface())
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
        released = await bus.release_name(BUS_NAME)
        if released != ReleaseNameReply.RELEASED:
            print(f"voicectl.identity: releasing {BUS_NAME} returned {released}",
                  file=sys.stderr)
        bus.disconnect()

    def _on_message(self, msg: Message) -> None:
        """Runs on the loop thread: only NameOwnerChanged for org.kde.KWin
        matters — a KWin (re)start invalidates the pushed identity, and the
        kwinrc-enabled script reloads itself inside KWin (scripting.cpp:637,
        709-721), so there is nothing to re-inject, only to re-verify."""
        if (msg.member == "NameOwnerChanged"
                and msg.message_type == MessageType.SIGNAL
                and msg.body and msg.body[0] == KWIN_SERVICE
                and len(msg.body) > 2 and msg.body[2]):
            if self._on_kwin_restart is not None:
                # The callback re-runs ensure_installed (blocking subprocesses)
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


def _make_interface() -> "ServiceInterface":
    """The exported object: one method, Set(s), writing straight to the cache.
    Defined on call so the module imports cleanly without dbus-fast. The
    __annotations__ rewrite is needed because PEP 563 (future annotations)
    would hand dbus-fast the quoted source text of a literal signature."""

    class KwinIdentity(ServiceInterface):
        def __init__(self) -> None:
            super().__init__(INTERFACE)

    def Set(self, identity) -> None:  # noqa: N802 - the member name
        process(identity)

    Set.__annotations__ = {"identity": "s"}
    KwinIdentity.Set = method()(Set)
    return KwinIdentity()
