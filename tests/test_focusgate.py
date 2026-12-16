#!/usr/bin/env python
"""The paste focus gate: verdict ladder, UNKNOWN classes, delivery route.

Run: python tests/test_focusgate.py (headless: no live bus, no desktop).
"""
from __future__ import annotations

import asyncio
import io
import json
import re
import sys
import tempfile
import time
import contextlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.daemon as daemon
import voicectl.identity as identity
import voicectl.text as text
from voicectl import focusgate as fg
from voicectl import executors
from voicectl.debuglog import DebugLog
from voicectl.grammar import Command, CommandMap

from _support import check, summary  # noqa: E402


EDITABLE = 1 << fg.STATE_EDITABLE
FOCUSED = 1 << fg.STATE_FOCUSED
EF = EDITABLE | FOCUSED
READ_ONLY_HI = [EF, 1 << (fg.STATE_READ_ONLY - 32)]  # au words: bit 43 → word 1
EDITABLE_FOCUSED = [EF]
ETXT = fg.EDITABLE_TEXT_INTERFACE


# ------------------------------------------------------------------- doubles

class FakeGate:
    """paste_gate seam for the delivery-route checks: fixed answer, calls
    counted (the gate must be asked exactly once per paste attempt)."""

    def __init__(self, allowed: bool, reason: str = "") -> None:
        self.allowed = allowed
        self.reason = reason
        self.calls = 0

    def paste_allowed(self, app_id: str | None = None) -> tuple[bool, str]:
        self.calls += 1
        self.last_app = app_id
        return self.allowed, self.reason


class CountingGate(FakeGate):
    def __init__(self) -> None:
        super().__init__(True, "")


class Seams:
    """Records make_deliver's production calls toward X (test_lockgate
    pattern) and restores the module names on exit."""

    def __init__(self, app: str | None = "konsole", overview: bool = False):
        self.app = app
        self.overview = overview
        self.pastes: list[tuple] = []
        self.types: list[str] = []
        self.runs: list = []
        self._saved: dict = {}

    def __enter__(self):
        for mod, name in ((daemon, "paste_text"), (daemon, "type_text"),
                          (daemon, "focused_window_class"),
                          (daemon, "overview_active"),
                          (daemon, "text_probe_status"),
                          (executors, "run")):
            self._saved[(mod, name)] = getattr(mod, name)
        daemon.focused_window_class = lambda: self.app
        daemon.overview_active = lambda: self.overview
        daemon.text_probe_status = lambda: "test"
        daemon.paste_text = lambda t, **kw: self.pastes.append((t, kw))
        daemon.type_text = lambda t, **kw: self.types.append(t)
        executors.run = lambda cmd, app_class, **kw: self.runs.append(
            (cmd, app_class))
        return self

    def __exit__(self, *exc):
        for (mod, name), fn in self._saved.items():
            setattr(mod, name, fn)
        return False


class ClipboardSpies:
    """The real paste_text with voicectl.text's selection I/O and chord
    replaced by recorders: a refusal must leave EVERY one of them at zero
    calls (no clipboard write, no chord — the save/restore invariant is
    intact because nothing fires)."""

    def __init__(self):
        self.reads: list[str] = []
        self.writes: list[tuple[str, bytes]] = []
        self.chords: list[tuple] = []
        self._saved: dict = {}

    def __enter__(self):
        for name in ("_read_selection", "_write_selection", "_send_chord",
                     "clipboard_backend_available"):
            self._saved[name] = getattr(text, name)
        text.clipboard_backend_available = lambda *a, **kw: (True, "")
        text._read_selection = lambda sel: self.reads.append(sel) or b"old"
        text._write_selection = lambda sel, payload: self.writes.append(
            (sel, payload))
        text._send_chord = lambda mods, key: self.chords.append((mods, key))
        return self

    def __exit__(self, *exc):
        for name, fn in self._saved.items():
            setattr(text, name, fn)
        return False


class FakeReply:
    def __init__(self, body):
        self.body = body


class FakeBus:
    """Scripted org.a11y.atspi.Accessible answers for verdict_for: member
    -> value, or member -> exception to raise. Records every member asked."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.asked: list[str] = []

    async def call(self, msg):
        self.asked.append(msg.member)
        a = self.answers.get(msg.member)
        if isinstance(a, BaseException):
            raise a
        return FakeReply([a])


class Arrivals:
    """identity.identity_push_count seam: an explicit counter so freshness is scripted."""

    def __init__(self, value: int = 0):
        self.value = value

    def __call__(self) -> int:
        return self.value


CMD = Command(say="page down", raw="page down", action="keys", target="Next",
              in_={})
MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x", commands=(CMD,))
EMPTY = CommandMap(path=Path("/test/none.toml"), sha256="")


def deliver_for(gate, cmap=EMPTY, dbg=None, **seams):
    """Run make_deliver with the gate wired and one utterance through the
    Seams recorder; returns (seams, captured stderr, events)."""
    s = Seams(**seams)
    err = io.StringIO()
    with s, contextlib.redirect_stderr(err):
        daemon.make_deliver(cmap, 0, "ctrl+v", {}, dbg,
                            paste_gate=gate)(DICT)
    return s, err.getvalue()


DICT = "down the harbor"


def mk_verdict(editable: bool, reason: str = "", seq: int = 0,
               role: str = "entry", states: list[int] | None = None) -> fg.Verdict:
    return fg.Verdict(editable, reason, role,
                      states if states is not None else EDITABLE_FOCUSED,
                      [ETXT], ":1.9 /org/a11y/atspi/accessible/1", seq)


#: paste-time re-verification seam: the scripted second GetState answer
#: for headless gates (no loop thread to ask).
FOCUS_OK = lambda source: EDITABLE_FOCUSED


# --- 1. the pure ladder -----------------------------------------------------

def test_an_editable_focused_object_with_the_editable_text_interface_allows_paste():
    ok, why = fg.verdict_from("entry", EDITABLE_FOCUSED, [ETXT])
    check("entry + EDITABLE + EditableText -> allow", ok and why == "")
    ok, _ = fg.verdict_from("text", EDITABLE_FOCUSED, [ETXT])
    check("text (Qt editors) is allowed by evidence", ok)


def test_the_ladder_allows_editors_by_interface_evidence_not_role_names():
    # The toolkits name the same editable widget class four ways; the
    # decision is the evidence pair EditableText + EDITABLE, never the
    # role name. Rows from
    # tests/bench/results/focus-gate-2026-12-08-x11.jsonl.
    ok, _ = fg.verdict_from("combo box", EDITABLE_FOCUSED, [ETXT])
    check("Firefox URL bar ('combo box' + evidence) is allowed", ok)
    ok, _ = fg.verdict_from("text box", EDITABLE_FOCUSED, [ETXT])
    check("GTK entry ('text box' + evidence) is allowed", ok)
    ok, why = fg.verdict_from("text", [EF], ["org.a11y.atspi.Text"])
    check("EDITABLE without the EditableText interface still refuses "
          "(wayland Gecko 'text' rows)", not ok and ETXT in why)


def test_the_terminal_role_refuses_paste_even_with_every_editable_bit_set():
    ok, why = fg.verdict_from(fg.TERMINAL_ROLE, [FOCUSED], [])
    check("Konsole's measured terminal cell (FOCUSED only) refuses",
          not ok and fg.REASON_NOT_EDITABLE in why)
    ok, why = fg.verdict_from(fg.TERMINAL_ROLE, EDITABLE_FOCUSED, [ETXT])
    check("'terminal' refuses pre-evidence even with every bit set "
          "(pending owner ruling), naming the allow config",
          not ok and "paste_gate_allow" in why)


def test_a_password_field_refuses_even_with_every_editable_bit_set():
    ok, why = fg.verdict_from(fg.PASSWORD_ROLE, EDITABLE_FOCUSED, [ETXT])
    check("password text refuses even with every editable bit set",
          not ok and why == fg.REASON_PASSWORD)


def test_an_object_missing_ladder_evidence_refuses_naming_the_missing_piece():
    ok, why = fg.verdict_from("paragraph", [FOCUSED], [])
    check("no evidence (page content) refuses, naming the role",
          not ok and "paragraph" in why and fg.REASON_NOT_EDITABLE in why)
    ok, why = fg.verdict_from("entry", [FOCUSED], [ETXT])
    check("no EDITABLE bit refuses", not ok and "EDITABLE" in why)
    ok, why = fg.verdict_from("entry", READ_ONLY_HI, [ETXT])
    check("READ_ONLY (au word 1, bit 43) refuses", not ok and "READ_ONLY" in why)
    ok, why = fg.verdict_from("entry", EDITABLE_FOCUSED, ["org.a11y.atspi.Text"])
    check("no EditableText interface refuses", not ok and ETXT in why)


def test_a_defunct_stale_or_unfocused_object_answers_unknown_with_its_own_reason():
    ok, why = fg.verdict_from("entry", [EF | (1 << fg.STATE_DEFUNCT)], [ETXT])
    check("DEFUNCT answers UNKNOWN (not 'not editable')",
          not ok and why == fg.REASON_DEFUNCT)
    ok, why = fg.verdict_from("entry", [EF | (1 << fg.STATE_STALE)], [ETXT])
    check("STALE answers UNKNOWN", not ok and why == fg.REASON_STALE_OBJ)
    ok, why = fg.verdict_from("entry", [EDITABLE], [ETXT])
    check("FOCUSED gone (focus raced the read) answers UNKNOWN",
          not ok and why == fg.REASON_NO_FOCUS)


# --- 2. check(): the UNKNOWN classes and freshness ----------------------------

def test_paste_allowed_reports_the_seeded_verdict_and_refuses_a_no_event_reason_for_an_empty_cache():
    g = fg.FocusGate(arrivals=Arrivals(0), recheck=FOCUS_OK)
    allowed, why = g.paste_allowed()
    check("empty cache refuses with the no-event reason",
          not allowed and why == fg.REASON_NO_EVENT)
    g.seed_verdict(mk_verdict(True, seq=0))
    check("positive verdict allows", g.paste_allowed() == (True, ""))
    g.seed_verdict(mk_verdict(False, fg.REASON_NOT_EDITABLE + " (role 'frame')", 0))
    allowed, why = g.paste_allowed()
    check("negative verdict refuses with its own reason",
          not allowed and "frame" in why)


def test_a_verdict_older_than_the_last_window_change_is_refused_as_stale():
    arr = Arrivals(3)
    g = fg.FocusGate(arrivals=arr, recheck=FOCUS_OK)
    g.seed_verdict(mk_verdict(True, seq=3))
    check("verdict stamped at the current push count is fresh",
          g.paste_allowed()[0])
    arr.value = 4  # a window activation pushed after the focus event
    allowed, why = g.paste_allowed()
    check("cache older than the last activation push is UNKNOWN",
          not allowed and why == fg.REASON_STALE)
    g.clear()
    allowed, why = g.paste_allowed()
    check("clear() (KWin restart) falls back to the no-event reason",
          not allowed and why == fg.REASON_NO_EVENT)


def test_a_real_window_identity_push_makes_the_cached_verdict_stale():
    base = identity.identity_push_count()
    g = fg.FocusGate(recheck=FOCUS_OK)
    g.seed_verdict(mk_verdict(True, seq=base))
    check("gate reads the real identity counter", g.paste_allowed()[0])
    identity.push_identity("org.kde.konsole")  # one activation push
    allowed, why = g.paste_allowed()
    check("a real Set() push makes the cache stale",
          not allowed and why == fg.REASON_STALE)
    check("identity_push_count() counts pushes", identity.identity_push_count() == base + 1)


def test_a_dead_listener_refuses_visibly_and_never_fails_open():
    g = fg.FocusGate(arrivals=Arrivals(0))
    g._error = "no accessibility bus address (FileNotFoundError: x)"
    allowed, why = g.paste_allowed()
    check("a dead listener refuses, visibly, never fails open",
          not allowed and why.startswith(fg.REASON_DOWN) and "x" in why)


# --- 3. verdict_for against a fake bus ---------------------------------------

def test_a_verdict_asks_role_then_state_then_interfaces_and_measures_each_latency():
    bus = FakeBus({"GetRoleName": "entry", "GetState": EDITABLE_FOCUSED,
                   "GetInterfaces": ["org.a11y.atspi.Action", ETXT]})
    v = asyncio.run(fg.FocusGate.verdict_for(bus, ":1.5", "/p", 0))
    check("three reads, in ruling order",
          bus.asked == ["GetRoleName", "GetState", "GetInterfaces"])
    check("positive verdict from the fake bus",
          v.editable and v.reason == "" and v.role == "entry")
    lat = getattr(v, "latencies", {})
    check("latencies measured per read",
          set(lat) == {"role", "state", "ifaces"}
          and all(isinstance(x, float) for x in lat.values()))


def test_an_app_absent_from_the_accessibility_bus_refuses_with_the_off_bus_reason():
    bus = FakeBus({"GetRoleName": ValueError(
        "org.freedesktop.DBus.Error.ServiceUnknown: The name :1.5 "
        "was not provided by any .service files")})
    v = asyncio.run(fg.FocusGate.verdict_for(bus, ":1.5", "/p", 0))
    check("app absent from the a11y bus -> named off-bus refusal",
          not v.editable and v.reason == fg.REASON_OFF_BUS)


def test_a_raising_or_timing_out_read_answers_unknown_naming_the_query():
    bus = FakeBus({"GetRoleName": "entry",
                   "GetState": TimeoutError("call timed out")})
    v = asyncio.run(fg.FocusGate.verdict_for(bus, ":1.5", "/p", 0))
    check("raising/timing-out read -> UNKNOWN naming the query",
          not v.editable and v.reason.startswith(fg.REASON_QUERY)
          and "TimeoutError" in v.reason)


# --- 4. the signal parser (both emit shapes on the wire) ----------------------

def _sig(body, signature="siiva{sv}", sender=None,
         path="/org/a11y/atspi/accessible/1"):
    from dbus_fast import Message, MessageType
    kw = {}
    if sender is not None:
        kw["sender"] = sender
    return Message(message_type=MessageType.SIGNAL,
                   path=path,
                   interface=fg.EVENT_INTERFACE, member="StateChanged",
                   signature=signature, body=body, **kw)


def test_a_focused_true_property_change_schedules_one_verdict_whatever_the_toolkit_shape():
    seen: list[tuple] = []

    async def drive():
        g = fg.FocusGate(arrivals=Arrivals(0))

        async def fake_eval(source, seq):
            seen.append((source, seq))

        g._cache_verdict_for_source = fake_eval  # capture instead of querying
        from dbus_fast import Variant
        ctx = Variant("(so)", (":1.5", "/org/a11y/atspi/accessible/3"))
        # Qt bridge shape: (s state, i enabled, i 0, v, a{sv})
        g._on_message(_sig(["focused", 1, 0, ctx, {}]))
        # atk bridge shape: (s category, s state, b enabled, v)
        g._on_message(_sig(["focus", "focused", True, ctx], signature="ssbv"))
        # Gecko shape: variant context is (i)0 — the
        # object rides on the signal's own path+sender headers
        g._on_message(_sig(["focused", 1, 0, Variant("i", 0), {}],
                           sender=":1.7"))
        # ignored: focus LOST, another state, no source at all
        g._on_message(_sig(["focused", 0, 0, ctx, {}]))
        g._on_message(_sig(["showing", 1, 0, ctx, {}]))
        g._on_message(_sig(["focused", 1, 0, Variant("i", 0), {}]))
        await asyncio.sleep(0)
        return g

    asyncio.run(drive())
    check("Qt-shape focused=1 schedules one verdict",
          len(seen) >= 1 and seen[0][0] == (":1.5", "/org/a11y/atspi/accessible/3"))
    check("atk-shape focused=True schedules one verdict", len(seen) >= 2)
    check("Gecko header-fallback schedules the (sender, path) source",
          len(seen) >= 3 and seen[2][0] == (":1.7",
                                            "/org/a11y/atspi/accessible/1"))
    check("focused=false / other states / no source never schedule",
          len(seen) == 3)


def test_a_missing_or_garbled_focus_context_is_ignored_as_no_source():
    check("missing/garbled context is ignored",
          fg._bus_name_and_path_from_context("nope") is None
          and fg._bus_name_and_path_from_context((":", 1)) is None)


# --- 5. [exec] paste_gate config validation ------------------------------------

def test_exec_paste_gate_defaults_to_off_and_refuses_an_unknown_value_at_startup():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "v.toml"
        p.write_text('[exec]\npaste_gate = "on"\n', encoding="utf-8")
        check("on accepted", daemon.exec_paste_gate(p) == "on")
        p.write_text('[exec]\n', encoding="utf-8")
        check("absent key defaults to off", daemon.exec_paste_gate(p) == "off")
        p.write_text('[exec]\npaste_gate = "ask"\n', encoding="utf-8")
        try:
            daemon.exec_paste_gate(p)
            ok, why = False, "no ValueError"
        except ValueError as e:
            ok, why = "paste_gate" in str(e), str(e)
        check("unknown value raises at startup naming the key", ok)
        p.write_text('[exec]\npaste_gate = "block"\n', encoding="utf-8")
        check("the pre-VS-82 word \"block\" stays accepted as \"on\" so an "
              "installed host config keeps starting (VS-82)",
              daemon.exec_paste_gate(p) == "on")
        p.write_text('[exec]\npaste_gate = "ON"\n', encoding="utf-8")
        check("case-insensitive like the other tables",
              daemon.exec_paste_gate(p) == "on")


def test_exec_paste_gate_allow_ships_konsole_as_the_default_and_refuses_a_malformed_list_at_startup():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "v.toml"
        p.write_text("", encoding="utf-8")
        check("missing key = the shipped default (konsole, owner ruling)",
              daemon.exec_paste_gate_allow(p) == {"org.kde.konsole"})
        p.write_text('[exec]\npaste_gate_allow = []\n', encoding="utf-8")
        check("explicit empty list = strict (konsole refuses again)",
              daemon.exec_paste_gate_allow(p) == frozenset())
        p.write_text('[exec]\npaste_gate_allow = ["org.kde.konsole"]\n',
                     encoding="utf-8")
        check("app ids load as a validated set",
              daemon.exec_paste_gate_allow(p) == {"org.kde.konsole"})
        p.write_text('[exec]\npaste_gate_allow = "org.kde.konsole"\n',
                     encoding="utf-8")
        try:
            daemon.exec_paste_gate_allow(p)
            ok = False
        except ValueError as e:
            ok = "paste_gate_allow" in str(e)
        check("a non-list raises at startup naming the key", ok)
        p.write_text('[exec]\npaste_gate_allow = [42]\n', encoding="utf-8")
        try:
            daemon.exec_paste_gate_allow(p)
            ok = False
        except ValueError as e:
            ok = "paste_gate_allow" in str(e)
        check("a non-string entry raises at startup", ok)


def focused_terminal_verdict() -> fg.Verdict:
    """A listed-app object that is focused but refused by the ladder."""
    return fg.Verdict(False, fg.REASON_NOT_EDITABLE + " (role 'terminal')",
                      fg.TERMINAL_ROLE, [FOCUSED], [],
                      ":1.9 /org/a11y/atspi/accessible/1", 0)


def gate_with_allow_list(allow_apps) -> fg.FocusGate:
    return fg.FocusGate(arrivals=Arrivals(0), allow_apps=allow_apps,
                        recheck=FOCUS_OK)


def gate_with_the_shipped_default_allow_list() -> fg.FocusGate:
    return fg.FocusGate(arrivals=Arrivals(0), recheck=FOCUS_OK)


def seeded_gate(gate: fg.FocusGate, verdict: fg.Verdict) -> fg.FocusGate:
    gate.seed_verdict(verdict)
    return gate


def test_an_explicit_empty_allow_list_refuses_even_the_app_id_it_would_allow_by_default():
    term = focused_terminal_verdict()
    strict = gate_with_allow_list(set())
    strict.seed_verdict(term)
    ok, _ = strict.paste_allowed()
    check("explicit empty allow list keeps Konsole refusing", not ok)
    ok, _ = strict.paste_allowed("org.kde.konsole")
    check("explicit empty allow list refuses even the konsole id", not ok)


def test_the_default_allow_list_force_allows_only_a_listed_focused_app():
    term = focused_terminal_verdict()
    default = seeded_gate(gate_with_the_shipped_default_allow_list(), term)
    ok, why = default.paste_allowed("org.kde.konsole")
    check("DEFAULT allow list (konsole) + focused object force-allows",
          ok and why == "")
    ok, _ = default.paste_allowed("org.kde.dolphin")
    check("an unlisted app is unaffected by the default", not ok)
    ok, _ = default.paste_allowed()
    check("no app id at all never force-allows", not ok)


def test_an_allow_list_short_name_matches_the_reverse_dns_id_of_the_focused_app():
    short = seeded_gate(gate_with_allow_list({"konsole"}), focused_terminal_verdict())
    ok, _ = short.paste_allowed("org.kde.konsole")
    check("identity short-name resolution: table key 'konsole' hits the "
          "reverse-DNS app id (paste-chord semantics, both stacks)", ok)


def test_an_allow_list_entry_written_as_an_exact_id_matches_the_bare_app_id():
    short = seeded_gate(gate_with_allow_list({"konsole"}), focused_terminal_verdict())
    ok, _ = short.paste_allowed("konsole")
    check("exact-id resolution: 'konsole' hits the bare app id", ok)


def test_the_allow_list_force_allow_still_requires_the_focused_state_on_the_verdict():
    default = seeded_gate(gate_with_the_shipped_default_allow_list(),
                          focused_terminal_verdict())
    unfocused = fg.Verdict(False, fg.REASON_NO_FOCUS, fg.TERMINAL_ROLE,
                           [], [], ":1.9 /x", 0)
    default.seed_verdict(unfocused)
    ok, _ = default.paste_allowed("org.kde.konsole")
    check("force-allow still needs the FOCUSED state", not ok)


def test_a_password_refusal_outranks_the_allow_list_force_allow():
    """The refusal reasons that name a dangerous object are decided before
    the allow list is consulted, whatever it lists."""
    default = seeded_gate(gate_with_the_shipped_default_allow_list(),
                          focused_terminal_verdict())
    pw = fg.Verdict(False, fg.REASON_PASSWORD, fg.PASSWORD_ROLE,
                    [FOCUSED], [], ":1.9 /pw", 0)
    default.seed_verdict(pw)
    allowed, why = default.paste_allowed("org.kde.konsole")
    check("a password field refuses BEFORE any allow-list effect",
          not allowed and why == fg.REASON_PASSWORD)


def test_the_no_event_refusal_outranks_the_allow_list_force_allow():
    default = gate_with_the_shipped_default_allow_list()
    default.seed_verdict(focused_terminal_verdict())
    default.clear()
    ok, _ = default.paste_allowed("org.kde.konsole")
    check("force-allow never outranks the no-event refusal", not ok)


def test_the_cached_allow_is_re_verified_with_one_state_read_at_paste_time_and_never_fails_open():
    """ALLOW is re-verified at paste time with ONE GetState on the cached
    source: FOCUSED must be present and DEFUNCT/STALE absent on that
    read; a raise refuses, never fails open."""
    def mkgate(states=None, raises=None):
        def recheck(source):
            if raises is not None:
                raise raises
            return states if states is not None else EDITABLE_FOCUSED
        g = fg.FocusGate(arrivals=Arrivals(0), recheck=recheck)
        g.seed_verdict(mk_verdict(True, seq=0))
        return g

    ok, why = mkgate().paste_allowed()
    check("re-check sees the object still focused -> allow", ok and why == "")
    ok, why = mkgate(states=[EDITABLE]).paste_allowed()
    check("focus lost between the event and the paste -> refuse",
          not ok and why == fg.REASON_NO_FOCUS)
    ok, why = mkgate(states=[FOCUSED | (1 << fg.STATE_DEFUNCT)]).paste_allowed()
    check("dead object at paste time -> refuse naming defunct",
          not ok and why == fg.REASON_DEFUNCT)
    ok, why = mkgate(raises=TimeoutError("no reply")).paste_allowed()
    check("re-check raising/timing out -> refuse naming the re-check",
          not ok and fg.REASON_RECHECK in why and "TimeoutError" in why)
    g = mkgate(states=[])
    ok, _ = g.paste_allowed()
    check("refusals from the cache never trigger the round trip "
          "(reason is the verdict's own)", ok is False)
    strict = fg.FocusGate(arrivals=Arrivals(0), allow_apps=set(),
                          recheck=lambda s: [])
    strict.seed_verdict(mk_verdict(False, fg.REASON_NOT_EDITABLE + " (role 'frame')",
                           0))
    allowed, why = strict.paste_allowed()
    check("a negative verdict refuses with its reason, no round trip needed",
          not allowed and "frame" in why)


# --- 6. the delivery route ------------------------------------------------------

def test_deliver_skips_the_paste_and_logs_one_refusal_line_naming_the_reason():
    g = FakeGate(False, fg.REASON_NOT_EDITABLE + " (role 'frame')")
    s, err = deliver_for(g)
    check("refusal: paste_text never called", s.pastes == [])
    check("refusal lands one visible stderr line naming the reason",
          "paste gate" in err and "frame" in err and "NOT pasted" in err)
    check("the gate was consulted exactly once", g.calls == 1)


def test_deliver_pastes_once_when_the_gate_allows_and_asks_it_with_the_focused_app():
    g = FakeGate(True)
    s, err = deliver_for(g)
    check("positive verdict pastes exactly once",
          len(s.pastes) == 1 and s.pastes[0][0] == DICT)
    check("allowed route pastes without a gate line", "paste gate" not in err)
    check("gate consulted once", g.calls == 1)
    check("the gate is asked with the focused window class (allow-list key)",
          g.last_app == "konsole")


def test_a_config_without_the_paste_gate_key_pastes_directly_and_writes_no_gate_lines_or_events():
    """[exec] paste_gate absent parses to "off" and the daemon then wires
    NO gate (paste_gate=None at this seam), so the paste route fires
    directly — no gate.check call is even possible, no refusal line, no
    paste_refused event, no confirm event."""
    with tempfile.TemporaryDirectory() as cfg_td, \
            tempfile.TemporaryDirectory() as td:
        absent = Path(cfg_td) / "v.toml"
        absent.write_text("[exec]\n", encoding="utf-8")
        check("the absent-key config is what wires no gate",
              daemon.exec_paste_gate(absent) == "off")
        dbg = DebugLog(enabled=True, root=Path(td))
        sid = dbg.open_session("gate", live=True, cfg={})
        dbg.context = {"sid": sid, "g": "i1"}
        with Seams() as s:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                daemon.make_deliver(EMPTY, 0, "ctrl+v", {}, dbg)(DICT)
        dbg.close_session()
        rows = []
        for f in Path(td).glob("session-*/events.jsonl"):
            rows += [json.loads(ln) for ln in
                     f.read_text(encoding="utf-8").splitlines()]
        check("default off pastes exactly once",
              len(s.pastes) == 1 and s.pastes[0][0] == DICT)
        check("default off pastes without any gate line",
              "paste gate" not in err.getvalue())
        check("no paste_refused event on disk",
              not [r for r in rows if r.get("route") == "paste_refused"])
        check("no confirm event on disk",
              not [r for r in rows if r.get("ev") == "confirm"])


def test_a_command_delivery_never_consults_the_paste_gate():
    g = CountingGate()
    with Seams() as s:
        daemon.make_deliver(MAP, 0, "ctrl+v", {}, paste_gate=g)("page down")
    check("a keys command fires through the executor", len(s.runs) == 1)
    check("the paste gate is not on the command route", g.calls == 0)


def test_typing_into_the_overview_is_not_the_paste_route_and_never_meets_the_gate():
    g = FakeGate(False, "any reason")
    s, err = deliver_for(g, overview=True, app="plasmashell")
    check("overview typing is not the paste route: no refusal",
          s.types == [DICT] and g.calls == 0)


def test_refusal_leaves_the_clipboard_untouched():
    """The hard invariant, on the REAL paste_text: a gate refusal touches
    neither selection, nor chord — the save/restore contract holds because
    nothing fires at all."""
    for allowed in (False, True):
        g = FakeGate(allowed, "not editable" if not allowed else "")
        with ClipboardSpies() as c:
            daemon.make_deliver(EMPTY, 0, "ctrl+v", {}, paste_gate=g)(DICT)
        if not allowed:
            check("refusal: zero selection reads/writes, zero chords",
                  c.reads == [] and c.writes == [] and c.chords == [])
        else:
            check("allowed: the paste route really touches clipboard+chord",
                  "clipboard" in c.reads and c.writes
                  and c.chords != [])


def test_a_refusal_lands_on_disk_as_a_paste_refused_event_naming_its_reason():
    """The real DebugLog leg for the extended deliver contract: the refusal
    line lands on disk with route=paste_refused and the named reason."""
    with tempfile.TemporaryDirectory() as td:
        dbg = DebugLog(enabled=True, root=Path(td))
        sid = dbg.open_session("gate", live=True, cfg={})
        dbg.context = {"sid": sid, "g": "i1"}
        g = FakeGate(False, fg.REASON_NO_EVENT)
        with Seams():
            daemon.make_deliver(EMPTY, 0, "ctrl+v", {}, dbg,
                                paste_gate=g)(DICT)
        dbg.close_session()
        rows = []
        for f in Path(td).glob("session-*/events.jsonl"):
            rows += [json.loads(ln) for ln in
                     f.read_text(encoding="utf-8").splitlines()]
        refused = [r for r in rows if r.get("route") == "paste_refused"]
        check("paste_refused event on disk with the reason",
              len(refused) == 1 and refused[0].get("reason") == fg.REASON_NO_EVENT)


# --- 8. self-report lines (silence must name itself) ---

class FakeConnReply:
    def __init__(self, message_type, body):
        self.message_type = message_type
        self.body = body


class FakeConn:
    def __init__(self, reply):
        self.reply = reply
        self.handlers = []

    async def call(self, msg):
        return self.reply

    def add_message_handler(self, fn):
        self.handlers.append(fn)

    def disconnect(self):
        pass


class FakeBusFactory:
    """fg.MessageBus stand-in for _serve: connect() -> scripted FakeConn."""

    def __init__(self, reply=None, connect_error=None):
        self.reply = reply
        self.connect_error = connect_error

    def __call__(self, bus_address=None):
        return self

    async def connect(self):
        if self.connect_error is not None:
            raise self.connect_error
        return FakeConn(self.reply)


async def _fake_address(addr="unix:abstract=fake"):
    return addr


def test_the_focus_gate_reports_listening_startup_and_names_every_startup_failure():
    """Startup line, named failure lines, and the first-event line — the
    loop-thread paths run against scripted fakes, never a live bus."""
    lines: list[str] = []
    g = fg.FocusGate(arrivals=Arrivals(0), log=lines.append)
    g._report_listening()
    check("listening line names the accepted registration",
          lines == ["focus gate: listening (RegisterEvent accepted)"]
          and g._registered_at is not None)

    lines.clear()
    g2 = fg.FocusGate(log=lines.append)

    async def bad_address():
        raise RuntimeError("no org.a11y.Bus on this session")
    g2._query_a11y_bus_address = bad_address
    asyncio.run(g2._serve())
    check("address failure names itself and fails closed",
          len(lines) == 1
          and lines[0].startswith("focus gate: no accessibility bus address")
          and "no org.a11y.Bus" in lines[0] and g2._error is not None)

    lines.clear()
    g3 = fg.FocusGate(log=lines.append)
    g3._query_a11y_bus_address = _fake_address
    saved = fg.MessageBus
    fg.MessageBus = FakeBusFactory(connect_error=ConnectionRefusedError("gone"))
    try:
        asyncio.run(g3._serve())
    finally:
        fg.MessageBus = saved
    check("connect failure names itself",
          len(lines) == 1
          and lines[0].startswith("focus gate: cannot connect to the a11y bus")
          and g3._error is not None)

    lines.clear()
    g4 = fg.FocusGate(log=lines.append)
    g4._query_a11y_bus_address = _fake_address
    fg.MessageBus = FakeBusFactory(
        FakeConnReply(fg.MessageType.ERROR,
                      ["org.a11y.atspi.Registry.Error.NotPermitted: no"]))
    try:
        asyncio.run(g4._serve())
    finally:
        fg.MessageBus = saved
    check("RegisterEvent rejection names the rejecting body",
          len(lines) == 1 and lines[0].startswith("focus gate: RegisterEvent")
          and "NotPermitted" in lines[0] and g4._error is not None)

    lines.clear()
    g5 = fg.FocusGate(arrivals=Arrivals(0), log=lines.append)

    async def scripted_verdict(bus, bus_name, path, seq):
        return fg.Verdict(True, "", "text", EDITABLE_FOCUSED, [ETXT],
                          f"{bus_name} {path}", seq)
    g5.verdict_for = scripted_verdict
    g5._eval_seq = 1
    asyncio.run(g5._cache_verdict_for_source((":1.42", "/a/b"), 1))
    asyncio.run(g5._cache_verdict_for_source((":1.43", "/a/c"), 1))
    check("first focused event line names source and role, once",
          lines == ["focus gate: first focused event from :1.42 (role 'text')"]
          and g5.verdict() is not None)


def test_the_silence_watchdog_reports_zero_events_once_and_stays_quiet_while_events_flow():
    """The watchdog line fires once, only for a refusal that lands after
    SILENCE_REPORT_S of zero events, and never while events flow or for
    a lane that was never asked to paste."""
    lines: list[str] = []
    g = fg.FocusGate(arrivals=Arrivals(0), log=lines.append)
    g._report_listening()
    g._registered_at = time.monotonic() - fg.SILENCE_REPORT_S - 1
    allowed, reason = g.paste_allowed(None)
    check("refusal on an empty cache after old silence",
          not allowed and reason == fg.REASON_NO_EVENT)
    check("silence line states the fact and the doubt",
          sum(ln.startswith(
              "focus gate: registered, 0 focused events seen in 30 s")
              and "toolkits may not route to this connection" in ln
              for ln in lines) == 1)
    n = len(lines)
    for _ in range(3):
        g.paste_allowed(None)
    check("the watchdog never spams per refusal", len(lines) == n)

    lines2: list[str] = []
    g2 = fg.FocusGate(arrivals=Arrivals(0), log=lines2.append)
    g2._report_listening()
    g2.paste_allowed(None)  # registration is young: no silence to report
    check("young silence is not reported",
          lines2 == ["focus gate: listening (RegisterEvent accepted)"])

    lines3: list[str] = []
    g3 = fg.FocusGate(arrivals=Arrivals(0), log=lines3.append)
    g3._report_listening()
    g3._registered_at = time.monotonic() - fg.SILENCE_REPORT_S - 1
    g3._focused_seen = 1  # events DID arrive (they just are not editable)
    g3.paste_allowed(None)
    check("a lane that heard events never claims silence",
          lines3 == ["focus gate: listening (RegisterEvent accepted)"])


# --- runner ----------------------------------------------------------------

for case in (test_an_editable_focused_object_with_the_editable_text_interface_allows_paste,
             test_the_ladder_allows_editors_by_interface_evidence_not_role_names,
             test_the_terminal_role_refuses_paste_even_with_every_editable_bit_set,
             test_a_password_field_refuses_even_with_every_editable_bit_set,
             test_an_object_missing_ladder_evidence_refuses_naming_the_missing_piece,
             test_a_defunct_stale_or_unfocused_object_answers_unknown_with_its_own_reason,
             test_paste_allowed_reports_the_seeded_verdict_and_refuses_a_no_event_reason_for_an_empty_cache,
             test_a_verdict_older_than_the_last_window_change_is_refused_as_stale,
             test_a_real_window_identity_push_makes_the_cached_verdict_stale,
             test_a_dead_listener_refuses_visibly_and_never_fails_open,
             test_a_verdict_asks_role_then_state_then_interfaces_and_measures_each_latency,
             test_an_app_absent_from_the_accessibility_bus_refuses_with_the_off_bus_reason,
             test_a_raising_or_timing_out_read_answers_unknown_naming_the_query,
             test_a_focused_true_property_change_schedules_one_verdict_whatever_the_toolkit_shape,
             test_a_missing_or_garbled_focus_context_is_ignored_as_no_source,
             test_exec_paste_gate_defaults_to_off_and_refuses_an_unknown_value_at_startup,
             test_exec_paste_gate_allow_ships_konsole_as_the_default_and_refuses_a_malformed_list_at_startup,
             test_an_explicit_empty_allow_list_refuses_even_the_app_id_it_would_allow_by_default,
             test_the_default_allow_list_force_allows_only_a_listed_focused_app,
             test_an_allow_list_short_name_matches_the_reverse_dns_id_of_the_focused_app,
             test_an_allow_list_entry_written_as_an_exact_id_matches_the_bare_app_id,
             test_the_allow_list_force_allow_still_requires_the_focused_state_on_the_verdict,
             test_a_password_refusal_outranks_the_allow_list_force_allow,
             test_the_no_event_refusal_outranks_the_allow_list_force_allow,
             test_the_cached_allow_is_re_verified_with_one_state_read_at_paste_time_and_never_fails_open,
             test_deliver_skips_the_paste_and_logs_one_refusal_line_naming_the_reason,
             test_deliver_pastes_once_when_the_gate_allows_and_asks_it_with_the_focused_app,
             test_a_config_without_the_paste_gate_key_pastes_directly_and_writes_no_gate_lines_or_events,
             test_a_command_delivery_never_consults_the_paste_gate,
             test_typing_into_the_overview_is_not_the_paste_route_and_never_meets_the_gate,
             test_refusal_leaves_the_clipboard_untouched,
             test_a_refusal_lands_on_disk_as_a_paste_refused_event_naming_its_reason,
             test_the_focus_gate_reports_listening_startup_and_names_every_startup_failure,
             test_the_silence_watchdog_reports_zero_events_once_and_stays_quiet_while_events_flow):
    print(f"--- {case.__name__}")
    case()

print()
summary()
