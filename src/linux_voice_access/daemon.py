"""daemon.py — the resident linux-voice-access daemon: one process that puts speech
into the focused app.

    python -m linux_voice_access.daemon     # the desktop shortcut arms/disarms
    kill -TERM <pid>              # or Ctrl-C: graceful shutdown

One press opens a capture stream (pw-record -> pipe, never a file), the
streaming VAD closes each segment after its end-of-speech window, and one
worker thread transcribes and pastes every segment. Exact phrases in
grammar/commands.toml fire their action instead of pasting. With
[activation].hotword_enabled (the default) the daemon starts ASLEEP: the
same pipeline runs, but only a wake phrase ("voice access activate")
opens the routing gate, and a sleep phrase ("voice access deactivate")
closes it again. Captured audio
and transcripts never persist; when the paste path is unavailable the daemon
says so once at startup and prints transcripts to stdout (degraded, not a
crash). SIGINT/SIGTERM stop the recorder, tray, lock poller and the
three session-bus names (identity, activation, status).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from collections.abc import Callable
from typing import NamedTuple, TypedDict, cast

from reactivex import operators as op
from reactivex.scheduler import EventLoopScheduler
from reactivex.subject import Subject

from . import executors
from . import (
    activation,
    atspi,
    confirm,
    decide,
    events,
    focusgate,
    grid,
    identity,
    kwinscript,
    statusbus,
    toast,
)
from .commandgate import CommandGate
from .config import (
    REPO_ROOT,
    DEFAULT_COMMAND_TOASTS,
    DEFAULT_END_SILENCE_LONG_S,
    DEFAULT_END_SILENCE_SHORT_S,
    DEFAULT_LONG_AFTER_S,
    DEFAULT_MIN_SPEECH_DURATION,
    DEFAULT_PREROLL_S,
    DEFAULT_VAD_THRESHOLD,
    load_table,
)
from .debuglog import DebugLog
from .grammar import Command, CommandMap, load_map
from .lane import call_lane, named_lane
from .lockgate import LockGate, delivery_allowed
from .segmentation import (
    segmentation_min_speech_duration,
    segmentation_preroll_s,
    segmentation_vad_threshold,
    segmentation_windows_config,
)
from .session import (
    DEFAULT_AGC_TARGET_DBFS,
    DEFAULT_RESCUE_MIN_SNR_DB,
    DEFAULT_RESCUE_OFFER_DELAY_S,
    LiveSession,
)
from .stt.engines import (
    ENGINES,
    get_engine,
    load_profile,
    pin_threads,
    rss_mib,
)
from .text import (
    PASTE_KEYS,
    PASTE_KEYS_BY_CLASS,
    RESTORE_MS,
    clipboard_backend_available as paste_available,
    chord_for_app,
    clipboard_tool,
    focused_window_class,
    overview_active,
    parse_chord,
    paste_text,
    probe_status as text_probe_status,
    search_text,
    type_text,
)
from .uinput import VirtualKeyboard
from .vad import StreamVad


class _DaemonParts(TypedDict, total=False):
    """The late-bound cross-reference bag main() fills as it constructs: a
    callback may read a key before the line that assigns it exists, so every
    read goes through .get and every key is optional."""

    live: LiveSession
    killed: bool


TRAY_NAME = "linux-voice-access"
# PipeWire alias, not a node id: the mute follows the mic across device swaps.
DEFAULT_AUDIO_SOURCE = "@DEFAULT_AUDIO_SOURCE@"
# Clamp bounds for the AGC and rescue values read by the config helpers
# below; their shipped defaults live beside the session that applies them.
AGC_TARGET_RANGE = (-24.0, -6.0)
RESCUE_MIN_SNR_RANGE = (4.0, 16.0)
RESCUE_OFFER_DELAY_RANGE = (0.0, 2.0)


def emit_transcript(text: str) -> None:
    """Degraded-mode sink (no clipboard path). Transcripts are never
    logged, but a systemd user unit sends stdout to the journal: the text
    goes to a real TTY only; under the unit a pointer is logged, never
    bytes."""
    if sys.stdout.isatty():
        print(text)  # noqa: T201 - transcripts reach a real TTY only (privacy: never journalled)
    else:
        sys.stderr.write(
            f"linux_voice_access.daemon: transcript suppressed ({len(text)} chars) — stdout is not a TTY (journal); fix the paste path or run in a terminal\n"
        )


def exec_restore_ms(config_path: Path | None = None) -> int:
    """[exec].restore_ms: milliseconds paste_text waits after the paste
    chord before restoring the previous clipboard (the paste target fetches
    the selection during that window). RESTORE_MS when the key is absent."""
    table = load_table("exec", config_path)
    return int(table.get("restore_ms", RESTORE_MS))


def exec_paste_keys(config_path: Path | None = None) -> tuple[str, dict[str, str]]:
    """[exec].paste_keys + [exec].paste_keys_by_class: the global paste chord
    and per-app overrides keyed by WM_CLASS class, merged over the text
    executor's built-ins (PASTE_KEYS / PASTE_KEYS_BY_CLASS). Every value is
    parse-validated here, so a chord typo fails at startup. Returns
    (chord, overrides)."""
    table = load_table("exec", config_path)
    chord = str(table.get("paste_keys", PASTE_KEYS))
    user = table.get("paste_keys_by_class", {})
    if not isinstance(user, dict):
        raise ValueError('[exec].paste_keys_by_class must be a table of class = "chord" entries')
    overrides = dict(PASTE_KEYS_BY_CLASS)
    for cls, spec in user.items():
        overrides[str(cls).lower()] = str(spec)
    try:
        parse_chord(chord)
    except ValueError as e:
        raise ValueError(f"[exec].paste_keys: {e}") from e
    for cls, spec in overrides.items():
        try:
            parse_chord(spec)
        except ValueError as e:
            raise ValueError(f"[exec].paste_keys_by_class.{cls}: {e}") from e
    return chord, overrides


def exec_paste_gate(config_path: Path | None = None) -> str:
    """[exec].paste_gate: the dictation paste policy — "off" (default: the
    focus gate is never consulted, dictation pastes directly) or "on" (paste
    only on a positive focused-editable verdict, a definite negative refuses
    visibly, an unknown caret arms the confirmation panel). Any other value
    raises ValueError at startup."""
    table = load_table("exec", config_path)
    value = str(table.get("paste_gate", "off")).strip().lower()
    if value not in ("off", "on"):
        raise ValueError(f'[exec].paste_gate must be "on" or "off" (got {value!r})')
    return value


def app_aliases_table(config_path: Path | None = None) -> dict[str, str]:
    """[apps].aliases: the owner's words for installed apps — a table of
    `alias = "app"` strings the `open` and `switch to` ladders resolve
    before the desktop's own names. An empty or absent table is normal."""
    table = load_table("apps", config_path)
    raw = table.get("aliases", {})
    if not isinstance(raw, dict):
        raise ValueError(f'[apps].aliases must be a table of alias = "app" strings (got {raw!r})')
    aliases: dict[str, str] = {}
    for alias, name in raw.items():
        if not isinstance(alias, str) or not alias.strip():
            raise ValueError(f"[apps].aliases keys must be non-empty strings (got {alias!r})")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"[apps].aliases values must be non-empty strings (got {name!r})")
        aliases[alias] = name
    return aliases


def exec_paste_gate_allow(config_path: Path | None = None) -> frozenset[str]:
    """[exec].paste_gate_allow: app ids that force-allow the dictation paste
    while paste_gate = on (the escape hatch for roles the built-in ladder
    refuses, e.g. 'terminal'). A listed id pastes whenever the cached focus
    object reports STATE_FOCUSED; a password field refuses before any
    allow-list effect. Ids resolve through identity.table_entry_for_identity, the same way the
    paste-chord tables resolve. Default (key absent): ["org.kde.konsole"].
    A non-list or a non-string entry raises ValueError at startup."""
    table = load_table("exec", config_path)
    raw = table.get("paste_gate_allow", sorted(focusgate.DEFAULT_ALLOW_APPS))
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"[exec].paste_gate_allow must be a list of app-id strings (got {raw!r})")
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(
                f"[exec].paste_gate_allow must hold only non-empty strings (got {item!r})"
            )
    return frozenset(item.strip() for item in raw)


def exec_confirm(config_path: Path | None = None) -> tuple[bool, float]:
    """[exec].confirm + confirm_timeout_s: the destructive-action
    confirmation lane. confirm is "on" (default) or "off"; on, a tier-2
    destructive action (a blocklisted element name, a map entry flagged
    `confirm = true`, a paste on an unknown caret) is shown on screen and
    fired only by a spoken confirmation; off, that tier fires on first
    contact, while the never-permit catalog stays refused either way.
    confirm_timeout_s is the armed window in seconds (default 10, floor 1).
    An unknown value or a non-number raises ValueError at startup."""
    table = load_table("exec", config_path)
    value = str(table.get("confirm", "on")).strip().lower()
    if value not in ("on", "off"):
        raise ValueError(f'[exec].confirm must be "on" or "off" (got {value!r})')
    raw = table.get("confirm_timeout_s", confirm.DEFAULT_TIMEOUT_S)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"[exec].confirm_timeout_s must be a number of seconds (got {raw!r})")
    return value == "on", max(confirm.MIN_TIMEOUT_S, float(raw))


def delivery_backend(config_path: Path | None = None) -> str:
    """[delivery].backend: how the `keys` executor delivers chords —
    "xdotool" (default, X11) or "uinput" (kernel virtual keyboard, works
    under Wayland, see uinput.py). An unknown value raises ValueError at
    startup."""
    table = load_table("delivery", config_path)
    return executors.validated_delivery_backend(str(table.get("backend", "xdotool")))


def overlay_command_toasts(config_path: Path | None = None) -> bool:
    """[overlay].command_toasts: show each fired command's canonical map
    phrase as an overlay toast — 3 s at top-center of the primary screen,
    drawn by ModeToast.show_segment. False (default): fired commands paint
    nothing on the overlay surface. The mode/mic/startup/failure cards are
    not gated by this key. A non-bool value raises ValueError at
    startup."""
    value = load_table("overlay", config_path).get("command_toasts", DEFAULT_COMMAND_TOASTS)
    if not isinstance(value, bool):
        raise ValueError(f"[overlay].command_toasts must be true or false (got {value!r})")
    return value


def exec_command_map_path(config_path: Path | None = None) -> Path:
    """[exec].command_map: the command-map TOML. Relative values resolve
    against the repo root; the default is grammar/commands.toml, and an
    absent file is the empty map (paste-only daemon)."""
    value = load_table("exec", config_path).get("command_map")
    if value is not None:
        configured_path = Path(str(value)).expanduser()
        if configured_path.is_absolute():
            return configured_path
        return REPO_ROOT / configured_path
    return REPO_ROOT / "grammar" / "commands.toml"


def debug_config(config_path: Path | None = None) -> tuple[bool, int]:
    """[debug].enabled + chunk_s: the debug capture is off unless the TOML
    or --debug turns it on. chunk_s is the continuous-audio WAV rotation
    step in seconds. A non-positive or non-integer chunk_s raises."""
    table = load_table("debug", config_path)
    chunk_s = table.get("chunk_s", 300)
    if not isinstance(chunk_s, int) or chunk_s < 1:
        raise ValueError("[debug].chunk_s must be a positive integer (seconds)")
    return bool(table.get("enabled", False)), int(chunk_s)


def denoise_config(config_path: Path | None = None) -> tuple[bool, float]:
    """[denoise].enabled + agc_target_dbfs: the optional cleanup stage
    (denoise.py) is off unless the TOML turns it on. agc_target_dbfs is the
    AGC loudness target in dBFS (default -14.0), clamped into
    AGC_TARGET_RANGE (-24..-6). A non-numeric value raises."""
    table = load_table("denoise", config_path)
    target = table.get("agc_target_dbfs", DEFAULT_AGC_TARGET_DBFS)
    if isinstance(target, bool) or not isinstance(target, (int, float)):
        raise ValueError("[denoise].agc_target_dbfs must be a number (dBFS)")
    return (
        bool(table.get("enabled", False)),
        float(min(max(float(target), AGC_TARGET_RANGE[0]), AGC_TARGET_RANGE[1])),
    )


def activation_hotword_config(config_path: Path | None = None) -> bool:
    """[activation].hotword_enabled: the hotword wake lane, default
    ON. On, the daemon starts ASLEEP: capture, VAD and the command gate
    run, but the routing gate in deliver() refuses every command and
    dictation result until one of the wake phrases opens it, and a sleep
    phrase closes it again. Off, the mic stays fully off until the toggle
    key arms it; the sleep phrases stop the mic like any other disarm. A
    non-bool value raises ValueError at startup."""
    value = load_table("activation", config_path).get("hotword_enabled", True)
    if not isinstance(value, bool):
        raise ValueError(f"[activation].hotword_enabled must be true or false (got {value!r})")
    return value


def commands_rescue_config(config_path: Path | None = None) -> tuple[bool, float, float]:
    """[commands].energy_rescue + rescue_min_snr_db + rescue_offer_delay_s:
    the energy rescue lane (rescue.py), default ON. rescue_min_snr_db is the
    burst threshold above the rolling p20 noise floor, clamped into
    RESCUE_MIN_SNR_RANGE (4..16 dB). rescue_offer_delay_s is the minimum
    hold before offering a closed candidate, clamped into
    RESCUE_OFFER_DELAY_RANGE (0..2 s, default 0.5). A wrong type raises at
    startup; a boolean is not a number."""
    table = load_table("commands", config_path)
    energy_rescue_on = table.get("energy_rescue", True)
    if not isinstance(energy_rescue_on, bool):
        raise ValueError("[commands].energy_rescue must be a boolean")
    snr = table.get("rescue_min_snr_db", DEFAULT_RESCUE_MIN_SNR_DB)
    if isinstance(snr, bool) or not isinstance(snr, (int, float)):
        raise ValueError("[commands].rescue_min_snr_db must be a number (dB)")
    delay = table.get("rescue_offer_delay_s", DEFAULT_RESCUE_OFFER_DELAY_S)
    if isinstance(delay, bool) or not isinstance(delay, (int, float)):
        raise ValueError("[commands].rescue_offer_delay_s must be a number (s)")
    return (
        bool(energy_rescue_on),
        float(min(max(float(snr), RESCUE_MIN_SNR_RANGE[0]), RESCUE_MIN_SNR_RANGE[1])),
        float(min(max(float(delay), RESCUE_OFFER_DELAY_RANGE[0]), RESCUE_OFFER_DELAY_RANGE[1])),
    )


def _atspi_capture(
    dbg, trace: dict[str, object], app: str | None, error: str | None = None
) -> None:
    # Two artifacts, one directory: `atspi-<sid>-<g>.jsonl` (header: what the
    # walk saw and what the resolver did, then one line per interactive
    # element in the `bench/probe_atspi.py --dump-nodes` schema, so the tree
    # replays through `bench/bench_atspi_resolve.py`) and one `atspi` event
    # line naming the file. A dump write that fails leaves `file` out of the
    # event; the line still lands.
    # trace["nodes"] is the atspi walk's dump rows (atspi.py) or absent.
    nodes = cast("list[object]", trace.get("nodes") or [])
    resolution = {
        field_name: trace[field_name]
        for field_name in ("query", "normalized", "alias", "rung", "role_filter", "matches")
        if field_name in trace
    }
    verdict = trace.get("verdict") or "ERROR"
    detail = trace.get("detail") or (error or "no outcome recorded")
    sid = dbg.context.get("sid") or dbg.sid or "s0"
    segment_id = dbg.context.get("g", "-")
    header = {
        "kind": "atspi-dump",
        # ISO-8601 local with offset: the sidecar must be datable on
        # its own across utterances.
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "identity": trace.get("identity"),
        "app": app,
        "candidates": trace.get("candidates", []),
        "picked_frame": trace.get("picked_frame", ""),
        "frames": trace.get("frames", []),
        "pages": trace.get("pages", []),
        "docs": trace.get("docs", []),
        # prune counts what the visibility gate dropped; gate names
        # the signal that judged the walk ("unavailable" with
        # non-zero counts is a bug report, not a clean run).
        "prune": trace.get("prune", {}),
        "gate": trace.get("gate", ""),
        # Which namespace answered the state-constant lookup: without
        # it a capture full of `no-states-fallback` cannot say whether
        # the resolver found nothing or was never asked.
        "states_api": trace.get("states_api", ""),
        "helper_restarts": trace.get("helper_restarts", 0),
        "walked": trace.get("walked", 0),
        "nodes": len(nodes),
        "truncated": trace.get("truncated", False),
        "ms": trace.get("ms", 0),
        "resolution": resolution,
        "verdict": verdict,
        "detail": detail,
    }
    # Each key is conditional so a plain walk's header stays minimal.
    for key in (
        "action",
        "action_index",
        "helper_error",
        "chips_error",
        "title_refreshed",
        "bus_apps",
        "bus_apps_total",
        "role_read_errors",
        # the selection-open lane: which count gated Return, whether
        # the key went, and if not, why
        "selection_count",
        "key",
        "open_note",
        # the capture contract: was the acted-on snapshot VALID, and how
        # old was its walk when the command read it
        "capture_valid",
        "capture_age_ms",
        # which nodes carried rects, and what shift moved them into
        # screen space
        "rects",
        "rect_translation",
        # the placed chip payload (num,label,x,y per chip)
        "chips",
        # what each chip numbers (num/role/name per chip)
        "tagged",
    ):
        if key in trace:
            header[key] = trace[key]
    if error:
        header["error"] = error
    lines = [json.dumps(header, default=str)]
    lines += [json.dumps(node, default=str) for node in nodes]
    name = dbg.write_text(f"atspi-{sid}-{segment_id}.jsonl", "\n".join(lines) + "\n")
    # The event line alone must answer whether a selection click opened its
    # row: selection_count is the readback, key the pressed key or null,
    # open_note the skip reason or null. A key the walk did not record
    # arrives as null, the field's resting value.
    # The segment context (sid/g) travels into the event at publish; the
    # node dump beside it keeps its own naming from the same context.
    events.publish(
        events.AtspiTrace(
            app=app,
            query=cast("str | None", resolution.get("normalized")),
            verdict=cast("str", verdict),
            nodes=len(nodes),
            walked=cast("int", trace.get("walked", 0)),
            ms=cast("int", trace.get("ms", 0)),
            truncated=cast("bool", trace.get("truncated", False)),
            detail=cast("str", detail),
            file=name,
            selection_count=cast("int | None", trace.get("selection_count")),
            key=cast("str | None", trace.get("key")),
            open_note=cast("str | None", trace.get("open_note")),
        ),
        dbg.context,
    )


#: The two hotword targets of the map's reserved hotword entries.
HOTWORD_TARGETS = ("wake", "sleep")


class ActivationReply:
    """One door's request/response slot on an activation intent: the
    activation lane writes the Toggle reply line and opens the event; the
    door waits on it. The Toggle door stays request/response because the
    D-Bus reply line is its contract — the decision moved to the lane."""

    __slots__ = ("done", "line")

    def __init__(self) -> None:
        self.line = "error: no answer"
        self.done = threading.Event()


# Two threads because a release joins the live worker (bounded by
# DRAIN_TIMEOUT_S): the utterance lane must not queue behind a session
# wait.
EFFECT_SCHEDULER = EventLoopScheduler(
    thread_factory=lambda target: threading.Thread(
        target=target, name="linux-voice-access-effects", daemon=True
    )
)
SESSION_SCHEDULER = EventLoopScheduler(
    thread_factory=lambda target: threading.Thread(
        target=target, name="linux-voice-access-session", daemon=True
    )
)
# Each service's handle — tray icon, toast card, status snapshot — has
# exactly one owning lane thread; every other thread schedules its
# transition there and waits on a reply slot (lane.call_lane).
TRAY_SCHEDULER = named_lane("linux-voice-access-tray")
TOAST_SCHEDULER = named_lane("linux-voice-access-toast")
STATUS_SCHEDULER = named_lane("linux-voice-access-status")


class _Utterance(NamedTuple):
    """One finished utterance crossing the routing gate; `done` opens
    when the lane ran the effect or refused it at the gate, `error`
    carries an exception the blocked caller re-raises."""

    text: str
    matched: Command | None
    app: str | None
    locked: str | None  # the guard's per-utterance refusal reason (its
    # poll/window readings); None means these readings do not refuse
    done: threading.Event
    error: list[Exception]


class _Gate(NamedTuple):
    """The effective routing gate one utterance is judged against: the
    activation claim and the screen-lock stream, composed once so the
    utterance lane reads a single truth."""

    act: events.ActivationChanged
    locked: bool


def command_segment_text(phrase: str, arg: str | None) -> str:
    """The segment line for a fired command, shown by the panel caption and
    the command toast: the canonical map phrase, then the spoken argument
    wrapped in the same curly quotes the widget puts around dictated words
    (U+201C/U+201D — the pair plasmoid/contents/ui/main.qml renders for the
    dictation kind), so the dynamic part of the utterance is visible: the
    `open` verb answered with `console` shows the verb and the quoted
    argument instead of the verb alone. A command with no argument —
    `page down`, a mode switch — is the phrase alone; surrounding
    whitespace in the argument is trimmed."""
    spoken = (arg or "").strip()
    if not spoken:
        return phrase
    return f"{phrase} \u201c{spoken}\u201d"


def counted_segment_text(phrase: str, count: int) -> str:
    """The segment line for one counted gesture (VS-87): the canonical
    map phrase and the digit count — `up 10` — the whole burst is ONE
    outcome of N dispatches, so one line names it."""
    return f"{phrase} {count}"


# VS-87: the pause between the dispatches of one counted command. The
# receiver must take every keystroke and the view must keep up with it;
# 0.08 s sits above the per-key repaint cost of the guest apps. The b24
# scenario is the check that a counted burst lands complete at this pace
# (a ten-step list move reads ten steps, both stacks). This is a
# constant on purpose — the gesture is one utterance, not a tuned knob
# (decision: no config key).
REPEAT_PACE_S = 0.08


def make_deliver(
    cmap: CommandMap,
    restore_ms: int,
    paste_keys: str,
    paste_keys_by_class: dict[str, str],
    dbg: DebugLog | None = None,
    lock_gate: LockGate | None = None,
    backend: str = "xdotool",
    keyboard: VirtualKeyboard | None = None,
    clipboard: str = "xclip",
    paste_gate: focusgate.FocusGate | None = None,
    confirm_gate: confirm.ConfirmGate | None = None,
) -> Callable[[str], None]:
    if dbg is None:
        dbg = DebugLog(enabled=False)
    # (An enabled sink already joined the bus in DebugLog.__init__.)

    def publish(evt: events.DomainEvent) -> None:
        # Publish with the worker's ambient segment fields captured now:
        # the context is rewritten per segment, and dispatch on the pump
        # happens later, possibly after the rewrite.
        events.publish(evt, dbg.context)

    # The routing gate: the pairing sits AFTER the hop, so the
    # gate reads activation and lock where the effect runs. combine_latest
    # here would re-pair the old phrase on every toggle and re-run it.
    recognized: Subject[_Utterance] = Subject()

    # The effective gate composed once: the activation claim AND the
    # screen-lock stream, so the utterance lane pairs onto one truth.
    gate_state = events.activation_changed.pipe(
        op.combine_latest(events.screen_locked),
        op.map(lambda pair: _Gate(act=pair[0], locked=pair[1].value)),
    )

    def _accepted(pair: tuple[_Utterance, _Gate]) -> bool:
        utterance, gate = pair
        if gate.locked or utterance.locked is not None:
            # A locked desktop refuses everything, wake phrase included.
            return False
        return gate.act.value != "asleep" or (
            utterance.matched is not None
            and utterance.matched.action == "hotword"
            and utterance.matched.target == "wake"
        )

    accepted, refused = recognized.pipe(
        op.observe_on(EFFECT_SCHEDULER),
        op.with_latest_from(gate_state),
        op.partition(_accepted),
    )

    def _run_effect(pair: tuple[_Utterance, _Gate]) -> None:
        """The accepted effect, on the effect scheduler's frame: a
        reserved hotword switch, or the routing of an ordinary
        utterance. A raise is carried to the blocked caller, never into
        the lane — one failed utterance must not end the lane."""
        utterance, gate = pair
        try:
            matched = utterance.matched
            if matched is not None and matched.action == "hotword":
                _switch(utterance, gate.act)
            else:
                _route(utterance)
        except Exception as error:
            utterance.error.append(error)
        finally:
            utterance.done.set()

    def _switch(utterance: _Utterance, act: events.ActivationChanged) -> None:
        matched = utterance.matched
        assert matched is not None  # the caller checked the action
        if matched.target not in HOTWORD_TARGETS:
            # A typo'd map row: loud and consumed like any failed
            # command — never a silent fall-through to prior state.
            publish(
                events.Deliver(
                    route=events.DeliveryRoute.HOTWORD,
                    cmd=matched.raw,
                    target=matched.target,
                    error=f"unknown hotword target {matched.target!r}",
                )
            )
            sys.stderr.write(
                f"linux_voice_access.daemon: hotword switch to {matched.target!r} FAILED"
                " — not a hotword target (wake|sleep)\n"
            )
            return
        if act.value == "asleep":
            # The wake phrase at the closed gate IS the wake door: an
            # intent — the activation lane runs the press and claims
            # "on" only on that answer. It is no delivery of its own.
            events.publish(events.ActivationIntent(intent=events.IntentAction.WAKE))
            return
        if confirm_gate is not None:
            # The state switch clears an armed destructive command: the
            # utterance after it belongs to the new capture state.
            confirm_gate.cancel("hotword switch")
        if matched.target == "sleep" and act.value == "on":
            # The sleep phrase closes the routing gate like the disarm
            # door does; the activation lane sequences gate-close vs
            # full close against its own truth of the lane.
            events.publish(events.ActivationIntent(intent=events.IntentAction.RELEASE))
        elif matched.target == "wake" and act.value == "off":
            # Lane off: the wake phrase arms like the key does — the
            # lane presses and claims "on" on its success.
            events.publish(events.ActivationIntent(intent=events.IntentAction.WAKE))
        # A wake phrase said while listening changes nothing: consumed,
        # accounted, no intent.
        publish(
            events.Deliver(
                route=events.DeliveryRoute.HOTWORD,
                cmd=matched.raw,
                action="hotword",
                target=matched.target,
            )
        )

    def _refused_lane(pair: tuple[_Utterance, _Gate]) -> None:
        utterance, gate = pair
        if gate.locked or utterance.locked is not None:
            # A locked refusal is the guard's own account: both readings
            # reach the capture (a refusal that never reached the file is
            # indistinguishable from the utterance never arriving). The
            # pump dispatches what this lane publishes in publish order,
            # so the Locked row precedes every row any later utterance
            # publishes without anyone waiting on the pump.
            reason = utterance.locked if utterance.locked is not None else "screen locked"
            publish(
                events.Locked(
                    action=events.LockAction.BLOCKED,
                    reason=reason,
                    route="command" if utterance.matched is not None else "dictation",
                    poll=lock_gate.is_locked() if lock_gate is not None else None,
                    wm_class=utterance.app,
                )
            )
            sys.stderr.write(
                f"linux_voice_access.daemon: utterance NOT sent — screen locked ({reason})\n"
            )
            # Fail closed: an arm the speaker cannot confirm in person — or
            # a surface behind the locker — is no arm.
            if confirm_gate is not None:
                confirm_gate.cancel("screen locked")
            # Same for a live grid: zones behind the locker cannot be
            # drilled, and its timer must not keep arming dialogue.
            grid.dismiss_grid("screen locked")
        else:
            # ASLEEP: capture, VAD and recognition ran for this
            # utterance — the routing gate stops every effect. The words
            # said reach neither log line nor debug event. The refusal
            # FACT is the lane's whole output: once-per-period named lines
            # and counts are consumer folds (tests/bench/hotword.py), not
            # production state.
            publish(
                events.Deliver(
                    route=events.DeliveryRoute.ASLEEP_REFUSED, reason="hotword gate closed"
                )
            )
        utterance.done.set()

    # Both lanes hop once more on to the SAME scheduler: with_latest_from
    # holds its lock across the subscriber callback, so an effect — or a
    # draining refusal — running under it would block every gate edge on
    # the pump.
    accepted.pipe(op.observe_on(EFFECT_SCHEDULER)).subscribe(on_next=_run_effect)
    refused.pipe(op.observe_on(EFFECT_SCHEDULER)).subscribe(on_next=_refused_lane)

    # The two things a route can do: both are also the confirmation lane's
    # stored actions, so the direct and the confirmed path cannot drift.
    def run_command(
        cmd: Command, app: str | None, arg: str | None, confirmed: bool = False, count: int = 1
    ) -> None:
        """Execute one routed command: the executors call, the atspi debug
        capture, the loud line. `count` > 1 (VS-87) is one gesture of N
        paced dispatches of the SAME entry — one segment line, one outcome
        event, REPEAT_PACE_S between dispatches. `atspi.ConfirmRequiredError`
        passes through — it is the confirmation lane's signal, not a
        failure. Every other raise is reported here and consumed (no paste
        fallback)."""
        # The target in the loud line comes from text.chord_for_app — the
        # same function executors.run applies — so line and chord cannot
        # disagree about which override fired.
        target = chord_for_app(app, cmd.target, cmd.in_)
        # The argument never reaches a log line, and the published event's
        # copy is process-memory only: it is transcript content, while
        # cmd.raw/target are reviewed map config. What fired is reported by
        # the executor in element names — the app's words, not the
        # speaker's. Only the atspi lane gets a trace dict, which becomes
        # one event plus one node dump when the command ends. The transient
        # segment line shows the argument in quotes on the widget and the
        # toast, with no history kept.
        trace: dict[str, object] | None = {} if (dbg.enabled and cmd.action == "atspi") else None
        # One compose for every publish below: all three sites report the
        # same routed argument, so the widget line cannot depend on which
        # outcome branch ran. A counted gesture names the count instead —
        # the digit, not the spoken word, and no quotes: `up 10`.
        if count > 1:
            segment = counted_segment_text(cmd.say, count)
        else:
            segment = command_segment_text(cmd.say, arg)
        # Published before the executor runs: a fired command is an outcome
        # even when its action fails, and the text is the canonical map
        # phrase with its quoted argument (or its count), never the
        # utterance the speaker said. A counted gesture publishes ONCE,
        # before the burst: the whole gesture is one outcome (VS-87). The
        # atspi tier is the exception: its first answer can be a
        # confirmation arm, and an arm is not a completed outcome. That tier
        # publishes where its outcome is known — in the failure branch and
        # after a successful run, and a confirmed click publishes in
        # arm_click.
        if cmd.action != "atspi":
            publish(
                events.SegmentShown(text=segment, kind=statusbus.KIND_COMMAND, confirmed=confirmed)
            )
        try:
            for dispatch in range(count):
                # Constant pacing (VS-87): the app must take every
                # keystroke and repaint its view before the next one, or a
                # ten-row move lands as a five-row move.
                if dispatch:
                    time.sleep(REPEAT_PACE_S)
                executors.run(
                    cmd, app, backend=backend, keyboard=keyboard, arg=arg, trace=trace
                )
        except atspi.ConfirmRequiredError:
            # No publish: the dialog is this utterance's whole outcome, and
            # the confirmed click publishes its own marked segment.
            if trace is not None:
                _atspi_capture(dbg, trace, app)
            raise
        except Exception as e:  # RuntimeError/ValueError from the executors
            if trace is not None:
                _atspi_capture(dbg, trace, app, error=f"{e.__class__.__name__}: {e}")
            if cmd.action == "atspi":
                # For the atspi tier this raise is the outcome: publish it.
                publish(
                    events.SegmentShown(
                        text=segment, kind=statusbus.KIND_COMMAND, confirmed=confirmed
                    )
                )
            publish(
                events.Deliver(
                    route=events.DeliveryRoute.COMMAND,
                    cmd=cmd.raw,
                    action=cmd.action,
                    target=target,
                    app=app,
                    error=f"{e.__class__.__name__}: {e}",
                    arg=arg,
                    count=count if count > 1 else None,
                )
            )
            sys.stderr.write(
                f"linux_voice_access.daemon: command {cmd.raw!r} -> {cmd.action} FAILED: {e.__class__.__name__}: {e}\n"
            )
            return
        if cmd.action == "atspi":
            # The activation ran: this is the atspi tier's outcome.
            publish(
                events.SegmentShown(text=segment, kind=statusbus.KIND_COMMAND, confirmed=confirmed)
            )
        if trace is not None:
            _atspi_capture(dbg, trace, app)
        publish(
            events.Deliver(
                route=events.DeliveryRoute.COMMAND,
                cmd=cmd.raw,
                action=cmd.action,
                target=target,
                app=app,
                arg=arg,
                count=count if count > 1 else None,
            )
        )
        sys.stderr.write(
            (
                f"linux_voice_access.daemon: command {cmd.raw!r} -> {cmd.action} {target}"
                + (f" x{count}" if count > 1 else "")
                + (f" (app {app})" if cmd.in_ else "")
            )
            + "\n"
        )

    def run_paste(text: str, app: str | None, confirmed: bool = False) -> None:
        """The dictation paste: clipboard write, chord, restore, event,
        line. A raise means the paste path failed and propagates. With the
        defaults (xclip, no uinput keyboard) paste_text is reached with its
        own defaults."""
        # The paste ATTEMPT is the dictation outcome, published before the
        # clipboard write: whatever the paste does next, the surfaces can
        # already name this segment.
        publish(events.SegmentShown(text=text, kind=statusbus.KIND_DICTATION, confirmed=confirmed))
        if (clipboard, keyboard) == ("xclip", None):
            paste_text(
                text,
                restore_ms=restore_ms,
                paste_keys=paste_keys,
                paste_keys_by_class=paste_keys_by_class,
            )
        else:
            paste_text(
                text,
                restore_ms=restore_ms,
                paste_keys=paste_keys,
                paste_keys_by_class=paste_keys_by_class,
                clipboard=clipboard,
                keyboard=keyboard,
            )
        publish(
            events.Deliver(
                route=events.DeliveryRoute.PASTE,
                app=app,
                overview=text_probe_status(),
                paste_text=text,
            )
        )
        sys.stderr.write(
            f"linux_voice_access.daemon: pasted {len(text)} chars (clipboard restored after {restore_ms} ms)\n"
        )

    def run_grid(cmd: Command, app: str | None) -> None:
        """A `grid` row (`show grid`/`hide grid`) — daemon-owned like
        mode/hotword/insert, intercepted before executors.run, which
        refuses the action by contract. The session itself (zones, drill,
        click, teardown) is grid.py on this lane; here it is reporting:
        the canonical phrase on the segment line, the outcome on Deliver,
        the loud line on stderr. `hide grid` with no session is a silent
        no-op, the `hide numbers` precedent."""
        publish(
            events.SegmentShown(text=cmd.say, kind=statusbus.KIND_COMMAND, confirmed=False)
        )
        if cmd.target == "show":
            why = grid.show_grid()
        elif cmd.target == "hide":
            grid.dismiss_grid("dismissed by name")
            why = None
        else:
            # A typo'd map row: loud and consumed like any failed
            # command — never a silent fall-through to a guess.
            why = f"unknown grid target {cmd.target!r} — not show|hide"
        publish(
            events.Deliver(
                route=events.DeliveryRoute.COMMAND,
                cmd=cmd.raw,
                action="grid",
                target=cmd.target,
                app=app,
                error=why,
            )
        )
        if why is not None:
            sys.stderr.write(
                f"linux_voice_access.daemon: command {cmd.raw!r} -> grid FAILED: {why}\n"
            )
            return
        sys.stderr.write(
            f"linux_voice_access.daemon: command {cmd.raw!r} -> grid {cmd.target}\n"
        )

    def arm_command(cmd: Command, app: str | None, arg: str | None) -> None:
        """Store and show a `confirm = true` map entry. The confirmation
        re-runs this exact routed command against the app that was focused
        when the phrase was spoken."""
        assert confirm_gate is not None  # deliver() arms only with a live gate
        target = chord_for_app(app, cmd.target, cmd.in_)
        confirm_gate.arm(
            label=cmd.say,
            kind="command",
            app=app or "",
            log_line=f"command {cmd.raw!r} -> {cmd.action} {target}",
            action=f"Run {cmd.raw!r}",
            target=f"{app or '<no focused app>'} — {cmd.action} {target}",
            fire=lambda: run_command(cmd, app, arg, confirmed=True),
        )

    def arm_click(req: atspi.ConfirmRequiredError, app: str | None, cmd: Command) -> None:
        """Store and show a resolved element the blocklist claims. The
        confirmation fires THAT element after re-reading its name and role
        through the stored handle: a confirmation never fires a substitute.
        The routed command rides along so the confirmed segment carries its
        phrase — the same line shape every other fired command shows."""
        assert confirm_gate is not None  # the atspi lane raises ConfirmRequiredError
        # only while the confirmation lane (and so the gate) is enabled
        node = req.node

        def describe_shown_element_change() -> str | None:
            hub = executors.get_hub()
            state = hub.node_state(node) if hub is not None else None
            if state is None:
                return f"the element shown ({node.name!r}) is gone or unreadable"
            name, role = state
            if (name, role) != (node.name, node.role):
                return (
                    f"the element shown is now {name!r} ({role}), was {node.name!r} ({node.role})"
                )
            return None

        def fire_shown_element() -> None:
            # ConfirmGate.fire() ignores the returned line; the loud lane
            # lives inside fire_confirmed itself. The publish comes AFTER
            # the activation — a click that failed to fire has no outcome
            # — and shows the fired phrase with the dialog's own word (the
            # arm's label) quoted, like every other command line.
            executors.fire_confirmed(node, keyboard=keyboard)
            publish(
                events.SegmentShown(
                    text=command_segment_text(cmd.say, req.word),
                    kind=statusbus.KIND_COMMAND,
                    confirmed=True,
                )
            )

        confirm_gate.arm(
            label=req.word,
            kind="click",
            app=app or "",
            log_line=f"{node.name!r} ({node.role}) [{node.path}]",
            action=f"Click {node.name!r} ({node.role})",
            target=f"{app or '<no focused app>'}",
            revalidate=describe_shown_element_change,
            fire=fire_shown_element,
        )

    def arm_paste(text: str, app: str | None, why: str) -> None:
        """Store and show a dictation paste the paste gate could not place
        (UNKNOWN caret). Counts only: the panel names the app and how many
        characters, never what they are."""
        assert confirm_gate is not None  # deliver() arms only with a live gate
        confirm_gate.arm(
            label="paste",
            kind="paste",
            app=app or "",
            chars=len(text),
            log_line=f"paste {len(text)} chars into {app or '<no focused app>'} (caret unknown)",
            action=f"Paste {len(text)} characters",
            target=f"{app or '<no focused app>'} — {why}",
            fire=lambda: run_paste(text, app, confirmed=True),
        )

    def deliver(text: str) -> None:
        # The guard's readings run on the caller's thread (one cached
        # lock answer, at most one focus query): they carry the window
        # evidence the ScreenLocked stream cannot — disagreement, locker
        # focus, unknown with or without proof. The routing itself is
        # the lane's. The call blocks until the lane has run the effect
        # or refused the utterance at the gate — a queued utterance is
        # answered when the lane reaches it — then re-raises what the
        # effect raised: a worker sees a failure exactly like a raise
        # from the effect itself.
        app: str | None = None
        locked_reason: str | None = None
        if lock_gate is not None:
            app = focused_window_class()
            allowed, reason = delivery_allowed(lock_gate, app)
            if not allowed:
                locked_reason = reason
        done = threading.Event()
        error: list[Exception] = []
        # `matched` never routes — the routing is decide's ladder in
        # _route — it labels this utterance for the wake-through check and
        # the guard's refusal line. A counted phrase is a command for that
        # label too, so the count route is consulted on an exact miss.
        matched = cmap.match_command(text)
        if matched is None:
            repeated = decide.match_repeated_command(cmap, text)
            if repeated is not None:
                matched = repeated[0]
        recognized.on_next(_Utterance(text, matched, app, locked_reason, done, error))
        done.wait()
        if error:
            raise error[0]

    def _route(utterance: _Utterance) -> None:
        """The routing of one accepted utterance, on the effect
        scheduler: the confirmation lane, the router, and every effect a
        route can produce."""
        text = utterance.text
        app: str | None = utterance.app
        focus_read = lock_gate is not None  # one query per utterance
        # A locked utterance never reaches this routing: the gate refused
        # it and the refusal lane published the guard's account.
        if confirm_gate is not None:
            # With an arm live this utterance belongs to the confirmation
            # lane, which answers for yes, the shown phrase, no, and (by
            # clearing itself) anything else. None means no arm is up.
            outcome = confirm_gate.handle_utterance(text)
            if outcome in (confirm.FIRE, confirm.CANCEL):
                return
        # The routing rules — router modes, the dictation demotion, the
        # console decline, argument capture, the disambiguation dialogue,
        # the command-mode refusal — are decide.utterance_route, the same
        # function the corpus runner imports to grade recorded audio.
        # Everything below is effect: report, state, paste, execute.
        decision = decide.utterance_route(
            text,
            cmap,
            events.router_mode_changed.value.mode,
            overview_open=overview_active,
            hint_dialogue_open=lambda: (
                (current_hint_session := executors.hint_session()) is not None
                and current_hint_session.mode == executors.PICK_MODE
            ),
            focus_pick_size=focus_pick_count,
            grid_zone_count=grid.grid_zone_count,
        )
        if decision.kind == "mode":
            # Reserved switch: recognized from every mode, never passed
            # through as text, and daemon-owned state — no executor, no
            # subprocess (executors.run refuses the action by contract).
            cmd, name = decision.command, decision.mode
            # utterance_route: a "mode" decision always carries the matched
            # map entry that requested the switch.
            assert cmd is not None
            if name not in events.ROUTER_MODES:
                # A typo'd map row: loud and consumed like any failed
                # command — never a silent fall-through to the prior mode.
                publish(
                    events.Deliver(
                        route=events.DeliveryRoute.ROUTER_MODE,
                        cmd=cmd.raw,
                        target=name,
                        error=f"unknown mode {name!r}",
                    )
                )
                sys.stderr.write(
                    f"linux_voice_access.daemon: mode switch to {name!r} FAILED — not a router mode (command|default|dictation)\n"
                )
                return
            if confirm_gate is not None:
                # The mode switch clears an armed destructive command.
                confirm_gate.cancel("router mode switch")
            # It ends a live grid session the same way (decision-23's rule
            # for arms): the grid swallows utterances, and a speaker who
            # just switched modes means the new mode, not the zones.
            grid.dismiss_grid("router mode switch")
            publish(events.RouterModeChanged(mode=name))
            publish(
                events.Deliver(
                    route=events.DeliveryRoute.ROUTER_MODE,
                    cmd=cmd.raw,
                    action="mode",
                    target=name,
                )
            )
            sys.stderr.write(f"linux_voice_access.daemon: router mode -> {name}\n")
            return
        if decision.demoted is not None:
            # Dictation mode: the router is off — even a reviewed map phrase
            # is words now ("scroll down" types its letters).
            publish(
                events.Deliver(
                    route=events.DeliveryRoute.ROUTER_OFF,
                    cmd=decision.demoted.raw,
                    action=decision.demoted.action,
                    target=decision.demoted.target,
                )
            )
        if decision.declined is not None:
            # A new Konsole must never open on top of the open overview:
            # decline the match and let the dictation route type the
            # utterance into the overview's search field.
            publish(
                events.Deliver(
                    route=events.DeliveryRoute.COMMAND_DECLINED,
                    cmd=decision.declined.raw,
                    action=decision.declined.action,
                    target=decision.declined.target,
                    overview=text_probe_status(),
                )
            )
            sys.stderr.write(
                f"linux_voice_access.daemon: overview open — command {decision.declined.raw!r} declined, dictated to the search field instead\n"
            )
        if decision.hint_dismiss:
            # A number must never fire an element the screen no longer
            # shows: the dialogue's chips come down before anything else
            # routes (names the reason, never the words said).
            executors.dismiss_hint_session("another utterance")
        if decision.kind == "grid":
            # The grid owns the utterance (decide rule 5): the cancel word
            # retires the session, a shown number drills it, anything else
            # is swallowed with the zones still up, and a competing overlay
            # row tears the zones down first — every path restores the
            # pointer and fires zero button events. As everywhere in this
            # lane, no line or event carries the words said.
            if decision.grid_cancel:
                grid.dismiss_grid("dismissed by name")
                publish(events.Deliver(route=events.DeliveryRoute.GRID_CANCELLED))
                return
            if decision.grid_drill:
                # Drill, redraw and the hover warp are grid.py's own
                # reporting (shown, drill and hover lines); a bare
                # number never fires a button.
                grid.drill(decision.grid_drill)
                return
            if decision.grid_click:
                # The click family acts at the zone center at the
                # CURRENT level, fires the row's button, and ends the
                # session with the pointer restored — all grid.py's
                # reporting on this lane.
                grid.click(decision.grid_click, decision.grid_button)
                return
            if decision.grid_ignore:
                publish(events.Deliver(route=events.DeliveryRoute.GRID_IGNORED))
                sys.stderr.write(
                    "linux_voice_access.daemon: grid open — neither a shown "
                    "number nor cancel; the grid stays\n"
                )
                return
            # grid_replace: clean teardown (zones cleared, pointer
            # restored, no button event), then the decision's own command
            # routes below like any other map hit.
            grid.dismiss_grid("replaced by an overlay command")
        if decision.kind == "focus_pick":
            # The pick card owns the utterance: cancel retires the card and
            # fires nothing, anything else is swallowed with the card still
            # up. As everywhere in this lane, no line or event carries the
            # words said.
            if decision.focus_pick_cancel:
                executors.dismiss_focus_pick("cancelled")
                publish(events.Deliver(route=events.DeliveryRoute.FOCUS_PICK_CANCELLED))
            else:
                publish(events.Deliver(route=events.DeliveryRoute.FOCUS_PICK_IGNORED))
                sys.stderr.write(
                    "linux_voice_access.daemon: focus pick open — neither a shown "
                    "number nor cancel; the card stays\n"
                )
            return
        if decision.kind == "refuse":
            # Command mode: a map miss is logged only — never typed, never
            # pasted, no overview keystroke either. A mis-heard phrase has
            # no path to any app. No line or event carries the words said.
            if not focus_read:
                app = focused_window_class()
            publish(
                events.Deliver(
                    route=events.DeliveryRoute.DICTATE_REFUSED, app=app, reason=decision.reason
                )
            )
            # The reason names which guard refused: "command mode" (the
            # map miss) or the VS-87 count ceiling. The tail names the
            # outcome, so one line says both.
            tail = (
                "(miss logged only)"
                if decision.reason == "command mode"
                else "(nothing fired)"
            )
            sys.stderr.write(
                f"linux_voice_access.daemon: utterance NOT dictated — {decision.reason} {tail}\n"
            )
            return
        cmd = decision.command
        arg = decision.arg  # the argument of an `args = true` command
        overview_is_open = decision.overview_open
        if cmd is None or cmd.action == "insert":
            # An insert row is a reviewed payload, not a subprocess: the
            # glyph replaces the utterance and lands through the exact
            # dictation route below — verbatim, no implicit whitespace,
            # paste gate and caret confirmation governing it like any
            # other pasted text.
            if cmd is not None:
                text = cmd.target
            # One overview probe per dictation (the console decline above
            # reuses its outcome); it and the focused window class land in
            # the debug event, so a field session where text vanished is
            # diagnosable from events.jsonl alone.
            if overview_is_open is None:
                overview_is_open = overview_active()
            if not focus_read:  # the guard above already looked, once
                app = focused_window_class()
            if overview_is_open:
                # The paste chord never reaches the overview's search
                # field, keystrokes do — type instead of paste. The search
                # box gets the NAME: trailing " ." or "," would filter every
                # window title out.
                search = search_text(text)
                if not search:
                    publish(
                        events.Deliver(
                            route=events.DeliveryRoute.TYPE,
                            app=app,
                            overview=text_probe_status(),
                            error="pure punctuation — nothing to search",
                        )
                    )
                    sys.stderr.write(
                        (
                            "linux_voice_access.daemon: overview dictation was pure punctuation — nothing typed"
                        )
                        + "\n"
                    )
                    return
                if search != text:
                    publish(events.Deliver(route=events.DeliveryRoute.TYPE_TRIMMED))
                text = search
                try:
                    type_text(text, keyboard=keyboard)
                except Exception as e:
                    publish(
                        events.Deliver(
                            route=events.DeliveryRoute.TYPE,
                            app=app,
                            overview=text_probe_status(),
                            error=f"{e.__class__.__name__}: {e}",
                        )
                    )
                    raise
                publish(
                    events.Deliver(
                        route=events.DeliveryRoute.TYPE, app=app, overview=text_probe_status()
                    )
                )
                sys.stderr.write(
                    f"linux_voice_access.daemon: typed {len(text)} chars into the open overview (kwin effect detected)\n"
                )
                return
            # Paste gate ([exec] paste_gate = on): the dictation paste
            # needs a positive focused-editable verdict — a keep-last cache
            # read, never a D-Bus round trip here. Every other answer (no
            # focus event, stale cache, app off the a11y bus, password
            # field, non-editable role, listener down) refuses visibly and
            # touches nothing: no clipboard write, no paste chord. The
            # keys/kde/launch executors are not the paste path and never
            # consult the gate.
            if paste_gate is not None:
                if not focus_read:
                    app = focused_window_class()
                    focus_read = True
                gate_ok, gate_why = paste_gate.paste_allowed(app)
                if not gate_ok:
                    # An UNKNOWN caret arms the same confirmation panel —
                    # the paste shown by app and character count, never
                    # content. A definite verdict (not editable, password)
                    # stays a plain refusal: confirming does not change
                    # what the focused object is.
                    if confirm_gate is not None and focusgate.is_unknown_verdict(gate_why):
                        arm_paste(text, app, gate_why)
                        return
                    publish(
                        events.Deliver(
                            route=events.DeliveryRoute.PASTE_REFUSED, app=app, reason=gate_why
                        )
                    )
                    sys.stderr.write(
                        f"linux_voice_access.daemon: dictation NOT pasted — paste gate: {gate_why}\n"
                    )
                    return
            run_paste(text, app)
            return
        if not focus_read:  # the guard above already looked, once
            app = focused_window_class()
        if cmd.action == "grid":
            # Daemon-owned like mode/hotword/insert: the grid session is
            # lane state and executors.run refuses the action by
            # contract, so this intercept is the only path a `grid` row
            # can take.
            run_grid(cmd, app)
            return
        if cmd.confirm and confirm_gate is not None:
            # Tier 2 by declaration: the reviewed entry says it is
            # destructive, so the first utterance shows it and the
            # confirmation runs it. With [exec] confirm = off there is no
            # gate and the entry fires as any other command.
            arm_command(cmd, app, arg)
            return
        try:
            run_command(cmd, app, arg, count=decision.repeat_count)
        except atspi.ConfirmRequiredError as req:
            # Tier 2 by name: the atspi lane resolved the spoken name to
            # one element the blocklist claims and handed it over un-fired.
            arm_click(req, app, cmd)

    return deliver


def _flatten_message_to_one_line(msg: object) -> str:

    return " ".join(str(msg).split())


def mute_capture(alias: str = DEFAULT_AUDIO_SOURCE) -> None:
    """Kill switch, part one: mute the mic. The mic stays muted outside
    active sessions. The target is PipeWire's default *source* — the node
    pw-record captures — and the alias resolves through WirePlumber, so the
    mute keeps working when the default changes."""
    try:
        subprocess.run(["wpctl", "set-mute", alias, "1"], check=False)
    except OSError as e:  # wpctl absent (a container without pipewire)
        sys.stderr.write(f"linux_voice_access.daemon: could not run wpctl to mute capture: {e}\n")


def _start_tray(name: str, on_kill, on_toggle=None):
    """Build the panel icon and subscribe it to the bus. tray.py pulls
    pystray, so the import stays a runtime one; a tray that cannot be built
    leaves capture state and mode to the status bus and the cards."""

    try:
        from .tray import Tray

        tray = Tray(name, on_kill, on_toggle, scheduler=TRAY_SCHEDULER)
        tray.start()
        tray.open_consumer()
    except Exception as e:  # missing module, no D-Bus, bad icon theme — degrade once
        sys.stderr.write(
            f"linux_voice_access.daemon: no tray indicator ({e.__class__.__name__}: {_flatten_message_to_one_line(e)}) — capture state and router mode reach surfaces through the status bus only\n"
        )
        return None
    if not getattr(tray, "live", True):
        sys.stderr.write(
            (
                "linux_voice_access.daemon: tray has no session bus, it is a stderr-only backend — capture state is on stderr"
            )
            + "\n"
        )
    return tray


def print_startup_diagnostics() -> None:
    """Print which interpreter is running and what the engines can load
    here — one line per engine, ready or unavailable with the fix named.
    Metadata only: no audio, no transcripts."""
    sys.stderr.write(
        f"linux_voice_access.daemon: interpreter {sys.executable} (prefix {sys.prefix})\n"
    )
    for name in sorted(ENGINES):
        why = ENGINES[name].missing_reason()
        if why is None:
            sys.stderr.write(f"linux_voice_access.daemon: engine {name}: ready\n")
        else:
            sys.stderr.write(f"linux_voice_access.daemon: engine {name}: unavailable ({why})\n")


def focus_pick_count() -> int:
    """How many candidates the focus pick card shows right now, 0 when no
    card is up — decide's probe for the locked-down pick dialogue."""
    session = executors.focus_pick_session()
    return 0 if session is None else len(session.candidates)


def make_command_gate(profile, cmap: CommandMap) -> CommandGate | None:
    """Warm the vosk command gate armed with the map's phrases, or return
    None after one visible line — never fatal: dictation must survive a
    broken command lane.

    The decoder's vocabulary is the map's phrases (`say` plus every `also`
    alias) + '[unk]', and CommandGate matches its decode against the same
    list. Vosk decides routing only: its text reaches a paste solely as a
    phrase the daemon-side cmap.match predicate re-confirms.

    The gate is armed only when the map has commands — with an empty map
    the predicate can never fire and the +~220 MiB model would buy
    silence."""
    try:
        phrases = cmap.phrases()
        gate = CommandGate(get_engine("vosk", profile), phrases)
        sys.stderr.write(
            f"linux_voice_access.daemon: vosk command gate armed ({len(phrases)}-phrase grammar, +context slice)\n"
        )
        return gate
    except Exception as e:  # model/module missing, native lib failure
        sys.stderr.write(
            f"linux_voice_access.daemon: command gate unavailable ({e}) — router-only\n"
        )
        return None


def make_gate_match(cmap: CommandMap) -> Callable[[str], bool]:
    """The worker's command-lane predicate (LiveSession.gate_match): True
    when the gate's text is a map phrase, which the worker then delivers.

    The console command is declined while the overview is open HERE, not
    only in deliver: a declined gate hit sends the segment on to the
    transcription engine, so the overview's search field receives the
    utterance as heard instead of the gate's phrase-substituted
    near-string. The probe runs only when the matched entry is the console
    launch.

    In dictation mode only the reserved switch phrases route: sending
    everything else to the engine keeps the words as heard. Command mode
    needs no change here — the gate only ever routes hits, and the miss
    refusal lives in deliver."""

    def gate_match(text: str) -> bool:
        cmd = cmap.match_command(text)
        if cmd is None:
            return False
        if cmd.action in ("mode", "hotword"):
            return True  # reserved switches: recognized from every mode,
        # and for hotword the gate match is how a wake phrase
        # reaches deliver() fast while the daemon is asleep.
        if events.router_mode_changed.value.mode == "dictation":
            return False
        return not (decide.opens_new_console(cmd) and overview_active())

    return gate_match


def make_activation_lane(
    parts: _DaemonParts, hotword_enabled: bool
) -> tuple[Callable[[events.IntentAction], str], Callable[[], bool]]:
    """The intent lane's activation truth and the doors' predicate over it:
    returns (activation_action, session_open).

    activation_action(intent) runs one activation intent's session call and
    records the transition on events.activation_changed only on its success
    — the lane, not the door and not the spoken switch, is where state
    moves. publish() stamps a state stream's `.value` synchronously, on the
    lane's frame, in the same step as the claim: the Toggle door answers the
    reply line this returns, and the door's very next read, session_open,
    sees the claim — a back-to-back second Toggle press can never re-arm a
    session the first Toggle already armed. Subscriber notification still
    rides the pump, so the FIFO orders the surfaces against the utterance
    lanes.

    session_open() answers "listening", not "a recorder runs": while the
    daemon is asleep the capture stays live for the wake phrase, so the next
    toggle must WAKE (press), not disarm (release)."""

    def activation_action(intent: events.IntentAction) -> str:
        sess = parts.get("live")
        if intent is events.IntentAction.RELEASE:
            if (
                sess is not None
                and hotword_enabled
                and events.activation_changed.value.value == "on"
            ):
                # A RELEASE while listening — spoken sleep, the key, or the
                # lock edge — closes the routing gate and keeps the session:
                # capture stays live for the wake phrase.
                events.publish(events.ActivationChanged(value="asleep"))
            else:
                if sess is not None:
                    sess.release()
                events.publish(events.ActivationChanged(value="off"))
            return activation.DISARMED
        # WAKE: the kill switch outranks the wake; the press answers,
        # and a refusal records nothing and says why.
        if parts.get("killed"):  # kill switch raced this press (or raced startup)
            sys.stderr.write(
                ("linux_voice_access.daemon: capture refused — kill switch is active") + "\n"
            )
            return activation.REFUSED
        if sess is None or not sess.press():
            return activation.REFUSED
        # Record only on the press's success: the mic card, the log line
        # and the gate all ride the published transition, so a refused
        # press leaves every surface showing the old state.
        events.publish(events.ActivationChanged(value="on"))
        return activation.ARMED

    def session_open() -> bool:
        return events.activation_changed.value.value == "on"

    return activation_action, session_open


def run(args) -> int:
    """Start every resident piece, then wait for a toggle or a signal."""
    profile = load_profile(args.config)
    if args.engine:
        profile.engine = args.engine
    pin_threads(profile)  # before any engine/VAD native lib import (OMP ordering)
    print_startup_diagnostics()  # before any warm/press path can fail
    # Debug capture: off unless [debug].enabled or --debug. The object
    # always exists; disabled means every call site is a no-op and no
    # directory is created. Built here, before any child process or native
    # warning can print: with --debug the whole run's stderr — daemon lines
    # and helper children's — is also recorded to a run log.
    dbg = DebugLog(
        enabled=getattr(args, "debug", False), chunk_s=getattr(args, "debug_chunk_s", 300)
    )
    if dbg.enabled:
        run_log = dbg.start_run_log()
        note = f"; everything printed here is recorded to {run_log}" if run_log is not None else ""
        sys.stderr.write(
            f"linux_voice_access.daemon: DEBUG capture ON — every session writes full audio + an event log under {dbg.root} until deleted by hand (README: debug mode){note}\n"
        )
    restore_ms = args.restore_ms if args.restore_ms is not None else exec_restore_ms(args.config)
    # main() validates these at startup; getattr keeps hand-built
    # Namespaces (probes, tools) working with the executor's own defaults.
    paste_keys = getattr(args, "paste_keys", PASTE_KEYS)
    paste_keys_by_class = getattr(args, "paste_keys_by_class", PASTE_KEYS_BY_CLASS)
    cmap = getattr(args, "command_map", None)  # main() loads + audits at startup
    if cmap is None:
        cmap = load_map(exec_command_map_path(args.config))
    # Key delivery backend: uinput opens the virtual keyboard once at
    # startup, so a broken device fails startup with the installer-naming
    # message instead of failing the first "page down" mid-dictation. The
    # xdotool default touches no device here. The instance lives for the
    # process lifetime (one fd, written only by the deliver closure).
    backend = getattr(args, "delivery_backend", "xdotool")
    keyboard = None
    if backend == "uinput":
        try:
            keyboard = VirtualKeyboard()
        except RuntimeError as e:
            sys.stderr.write(f"linux_voice_access.daemon: {e}\n")
            return 1
        # This line is the acceptance proof that the keys lane runs on the
        # virtual keyboard.
        sys.stderr.write(
            f"linux_voice_access.daemon: keys backend uinput: virtual keyboard '{keyboard.name}' created on /dev/uinput\n"
        )
    # Clipboard backend: the tool is session-specific — xclip on X11,
    # wl-copy >= 2.2 on Wayland. One decision at startup, one log line, and
    # the same choice threads into paste_text and the availability warning
    # below. The version probe runs only on Wayland. "disabled" is not
    # startup-fatal: keys and overview typing never touch the clipboard,
    # and a dictation paste raises visibly on every attempt.
    session_type = os.environ.get("XDG_SESSION_TYPE")
    wl_version = None
    if (session_type or "").strip().lower() == "wayland":
        try:
            wl_version = subprocess.run(
                ["wl-copy", "--version"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,  # missing/old wl-copy answers non-zero by design
            ).stdout
        except Exception:
            wl_version = None  # no wl-copy to ask: old by definition, gate decides
    clipboard, clip_note = clipboard_tool(session_type, wl_version)
    if clip_note:
        sys.stderr.write(f"linux_voice_access.daemon: clipboard: {clipboard} — {clip_note}\n")
    else:
        sys.stderr.write(f"linux_voice_access.daemon: clipboard: {clipboard} ({session_type})\n")

    # App identity: every per-app key table resolves against the focused
    # window's identity, which the linux-voice-access-identity KWin script pushes
    # over the session bus at load time and on every activation — one
    # mechanism on kwin_x11 and kwin_wayland. The service starts BEFORE
    # the script is loaded: a push with no name owner is silently dropped,
    # so the script's load-time push needs this receiver first. Nothing
    # installs on disk. Identity problems land as one visible line, and
    # the routes fall back to default chords.
    def on_kwin_restart() -> None:
        """KWin (re)started: the pushed identity is stale — clear it. A
        fresh KWin holds no script of ours, so ensure_loaded re-loads it
        and the load-time push re-primes the cache. The paste gate's focus
        cache clears with the identity: after a KWin restart, whatever
        focused before it is a guess until a fresh event lands."""
        identity.clear()
        if paste_gate is not None:
            paste_gate.clear()
        status = kwinscript.ensure_loaded()
        sys.stderr.write(
            f"linux_voice_access.daemon: identity: KWin (re)started — cache cleared, kwinscript {status}\n"
        )

    # The identity service publishes the NameOwnerChanged notice as the
    # typed KWinRestarted kind; the reload it triggers runs blocking qdbus
    # subprocesses, so it is observed on the effect lane — never on the
    # bus pump or the identity loop thread.
    events.kwin_restarted.pipe(op.observe_on(EFFECT_SCHEDULER)).subscribe(
        on_next=lambda _event: on_kwin_restart()
    )

    # Paste gate: [exec] paste_gate = on puts the dictation paste behind a
    # focused-editable verdict; off (the default) never consults it. The
    # listener (focusgate.FocusGate, a dbus-fast loop thread on the
    # accessibility bus) starts BEFORE the identity service so a verdict
    # can be cached from the first focus change on. A failed start() is one
    # visible line and the gate stays wired: on `on`, a listener that
    # cannot listen must refuse every paste by name — the escape hatch is
    # the flag off, never a silent fail-open.
    paste_gate: focusgate.FocusGate | None = None
    if getattr(args, "paste_gate", "off") == "on":
        allow_apps = getattr(args, "paste_gate_allow", frozenset())
        paste_gate = focusgate.FocusGate(allow_apps=allow_apps)
        paste_gate_err = paste_gate.start()
        # The spine ends the a11y-bus listener thread on the stop edge.
        events.stopping.subscribe(on_next=lambda _event: paste_gate.stop())
        if paste_gate_err:
            sys.stderr.write(
                f"linux_voice_access.daemon: paste gate: on, listener down ({paste_gate_err}) — dictation will NOT paste until the gate reads a focused editable field\n"
            )
        else:
            sys.stderr.write(
                (
                    "linux_voice_access.daemon: paste gate: on — dictation pastes only into a focused editable text field"
                    + (
                        f" (paste_gate_allow: {', '.join(sorted(allow_apps))})"
                        if allow_apps
                        else ""
                    )
                )
                + "\n"
            )
    else:
        sys.stderr.write(
            (
                "linux_voice_access.daemon: paste gate: off — dictation pastes directly, the focus gate is never consulted (a paste aimed at an unwritable or unknown focus lands wherever the keys go)"
            )
            + "\n"
        )

    # Confirmation lane: one gate for the whole daemon, armed by a
    # blocklisted element name, a map entry flagged `confirm = true`, or a
    # paste on an unknown caret. It draws through the display pipe
    # (one subscriber feeds the overlay helper process; the paint returns
    # as a DrawResult) and times the armed window itself, so a helper that
    # dies mid-window costs the arm, never an unshown action. The arm's
    # wait on its DrawResult is the fail-closed rule: no answer within the
    # helper's timeout is NOT ARMED, exactly as a refused stdin ack was.
    # `[exec] confirm = off` builds no gate: the tier-2 names fire on first
    # contact, and the never-permit catalog still refuses.
    confirm_on, confirm_timeout_s = getattr(args, "confirm", (True, confirm.DEFAULT_TIMEOUT_S))
    executors.set_confirm_enabled(confirm_on)
    confirm_gate: confirm.ConfirmGate | None = None
    if confirm_on:

        def _show_confirm_panel(panel: dict[str, object]) -> bool:
            return executors.overlay_draw(events.OverlayOp.SHOW_CONFIRM, panel).accepted

        def _hide_confirm_panel() -> bool:
            return executors.overlay_draw(events.OverlayOp.HIDE_CONFIRM).accepted

        def _emit_confirm_debug_event(outcome: str, arm: confirm.Arm, error: str | None) -> None:
            events.publish(
                events.Confirm(
                    outcome=events.ConfirmOutcome(outcome),
                    kind=events.ConfirmKind(arm.kind),
                    label=arm.label,
                    app=arm.app or None,
                    chars=arm.chars,
                    error=error,
                ),
                dbg.context,
            )

        confirm_gate = confirm.ConfirmGate(
            show=_show_confirm_panel,
            hide=_hide_confirm_panel,
            timeout_s=confirm_timeout_s,
            alive=lambda: executors.get_overlay().alive(),
            event=_emit_confirm_debug_event,
            # The arm's expiry is a transition of the gate state, and the
            # effect lane owns that state (deliver arms, answers and cancels
            # inline there) — so the timer is the lane's own, and the
            # expiry callback runs on the lane.
            timer_lane=EFFECT_SCHEDULER,
            # no log=: the gate's own default is stderr print, the exact
            # sink used here
        )
        sys.stderr.write(
            f'linux_voice_access.daemon: confirm: on — a destructive action arms on screen for {confirm_timeout_s:g}s and fires only on "yes" or the shown phrase (no per-app opt-outs; the never-permit catalog stays refused)\n'
        )
    else:
        sys.stderr.write(
            (
                "linux_voice_access.daemon: confirm: OFF — a blocklisted element name and a confirm=true command fire on first contact (the never-permit catalog still refuses)"
            )
            + "\n"
        )

    # Mode-state toast: the router mode, the mic arm state, the startup card
    # and the microphone-failure lanes name themselves on screen through
    # the same overlay helper as the confirmation panel. The gate owns
    # every hold — the QML card only fades in — and its payloads are fixed
    # strings, so the card reports daemon state, never speech. A helper
    # that cannot draw costs the card, never the route.
    def _show_mode_toast_card(card: dict[str, object]) -> bool:
        return executors.overlay_draw(events.OverlayOp.SHOW_TOAST, card).accepted

    def _hide_mode_toast_card() -> bool:
        return executors.overlay_draw(events.OverlayOp.HIDE_TOAST).accepted

    def _mode_toast_log(message: str) -> None:
        sys.stderr.write((message) + "\n")

    # [overlay].command_toasts gates the command card kind only; every
    # state card shows regardless.
    command_toasts = getattr(args, "command_toasts", DEFAULT_COMMAND_TOASTS)
    sys.stderr.write(
        f"linux_voice_access.daemon: overlay: command toasts: on — each fired command "
        f"names its canonical phrase top-center for {toast.COMMAND_HOLD_S:g} s\n"
        if command_toasts
        else (
            "linux_voice_access.daemon: overlay: command toasts: off — fired commands paint "
            "nothing on the overlay surface (the status bus still reports every segment)\n"
        )
    )
    mode_toast = toast.ModeToast(
        show=_show_mode_toast_card,
        hide=_hide_mode_toast_card,
        log=_mode_toast_log,
        command_toasts=command_toasts,
        # One lane owns the shown card and its hold timer; the holds fire
        # on that same lane (see the confirm gate above).
        scheduler=TOAST_SCHEDULER,
    )

    # Session-bus status API: one snapshot, three signals,
    # every caption surface a thin subscriber. Service.open_consumer (below)
    # projects the bus state kinds onto the signals; the lane swallows
    # its own failures, so a dead bus costs the surfaces, never the route.
    status_svc = statusbus.Service(scheduler=STATUS_SCHEDULER)

    # A hint session is drawn against the window it walked, so an identity
    # push IS the daemon's active-window-change listener and the dismissals
    # subscribe to it: chips left over from a window that lost focus would
    # otherwise sit clickable-looking over the new one. The typed
    # IdentityChanged kind, distinct_until_changed — KWin re-pushes the same
    # window (a re-activation, a load-time push of what is already cached),
    # and nothing moved, so nothing is dismissed.
    def dismiss_window_state(_event: events.IdentityChanged) -> None:
        executors.dismiss_hint_session("focus change")

        def dismiss_pick(*_args: object) -> None:
            # The focus pick card numbers windows of the desktop it was drawn
            # on; a focus change can mean any of them moved desktops. The pick
            # is effect-lane state (the utterance that armed it, answered it or
            # timed it out runs there), so the dismiss is scheduled on that lane
            # — the lane's FIFO puts the dismissal ahead of any utterance that
            # arrives after this push.
            executors.dismiss_focus_pick("focus change")

        def dismiss_grid_session(*_args: object) -> None:
            # Same rule for the grid: a focus change means the pointer's
            # window — or its output — is not what the zones were drawn
            # over; the session ends, nothing fires, pointer restored.
            grid.dismiss_grid("focus change")

        EFFECT_SCHEDULER.schedule(dismiss_pick)
        EFFECT_SCHEDULER.schedule(dismiss_grid_session)

    events.identity_changed.pipe(op.distinct_until_changed()).subscribe(
        on_next=dismiss_window_state
    )

    ident_svc = identity.Service()
    ident_err = ident_svc.start()
    if ident_err:
        sys.stderr.write(f"linux_voice_access.daemon: identity: {ident_err}\n")
        ident_svc = None
    if ident_svc is not None:
        # The spine returns the identity bus name on the stop edge, so the
        # next daemon instance can own it.
        events.stopping.subscribe(on_next=lambda _event: ident_svc.stop())
    ident_status = kwinscript.ensure_loaded()
    if ident_status.startswith("disabled"):
        sys.stderr.write(
            f"linux_voice_access.daemon: identity: {ident_status} — per-app keys unavailable, default chords until KWin is reachable\n"
        )
    else:
        # The load's push of the current window already primed the cache —
        # a daemon restart needs no separate refresh step.
        sys.stderr.write(f"linux_voice_access.daemon: identity: kwinscript {ident_status}\n")
    # Named activation: one AtspiHub for the process, installed as the
    # singleton the `atspi` executor reads and then started as the daemon's
    # state producer — it listens to the a11y bus for tree changes, walks the
    # focused app on a debounced schedule (one walk in flight, no queue), and
    # publishes versioned snapshots that delivery reads with a bounded wait.
    # Liveness is its business on that schedule: the IsEnabled write, the
    # health report, and the probe walk that heals a tree that answered empty.
    # Walks go through the AT-SPI child process
    # (linux_voice_access/atspi_host.py), which owns pyatspi: libatspi aborts, so
    # it lives somewhere the daemon can lose and restart. Constructing the hub
    # imports no AT-SPI library and never raises.
    atspi_hub = atspi.AtspiHub(
        config_path=args.config,
        title_refresher=kwinscript.refresh_title,
        focus_reader=lambda: (focused_window_class(), identity.active_window_title()),
    )
    executors.set_hub(atspi_hub)
    # Stack gate: the hint overlay maps a Wayland layer-shell surface, so
    # on X11 `show numbers`/`show names` raise the not-available sentence
    # and `hide_numbers` stays a silent no-op. Same XDG_SESSION_TYPE read
    # as the clipboard decision above.
    executors.set_overlay_allowed((session_type or "").strip().lower() == "wayland")
    # The owner's app vocabulary: the config's [apps].aliases plus any
    # `open <words>` launch rows the map still carries. Both `open` and
    # `switch to` resolve an alias word through this table.
    executors.set_app_aliases(cmap.commands, getattr(args, "app_aliases", None))
    # Stack gate: KWin's "Window Restore" action is kwin_wayland-only, and
    # on X11 the live invokeShortcut is a silent exit-0 no-op. On X11 the
    # `restore` phrase must name the refusal, never fire a shortcut KWin
    # does not know.
    executors.set_wayland_only_allowed((session_type or "").strip().lower() == "wayland")
    atspi_hub.start()
    events.stopping.subscribe(on_next=lambda _event: atspi_hub.stop())

    def log_state_health(report: atspi.AtspiHealth) -> None:
        # One journal line per transition, so "the tree answered empty" and "no
        # change events from the a11y bus" are named once instead of being
        # guessed from a command that found nothing.
        detail = f" — {report.reason}" if report.reason else ""
        sys.stderr.write(f"linux_voice_access.daemon: atspi: state {report.state}{detail}\n")

    # The health stream is how a degraded accessibility lane reaches the journal.
    atspi_hub.health.pipe(op.take_until(events.stopping)).subscribe(on_next=log_state_health)
    atspi_ok, atspi_why = executors.available("atspi")
    sys.stderr.write(
        (
            "linux_voice_access.daemon: atspi: named activation ready (click / focus on / show numbers / show names / hide numbers)"
            if atspi_ok
            else f"linux_voice_access.daemon: atspi: unavailable — {atspi_why}"
        )
        + "\n"
    )
    dbg_cfg: dict[str, object] = {
        "engine": profile.engine,
        "threads": profile.threads,
        # A debug session is unreadable without knowing which
        # segmentation windows produced it; getattr keeps hand-built
        # Namespaces on the shipped defaults.
        "end_silence_short_s": getattr(args, "end_silence_short_s", DEFAULT_END_SILENCE_SHORT_S),
        "end_silence_long_s": getattr(args, "end_silence_long_s", DEFAULT_END_SILENCE_LONG_S),
        "long_after_s": getattr(args, "long_after_s", DEFAULT_LONG_AFTER_S),
        # preroll + confirmation floor shape every segment slice
        "preroll_s": getattr(args, "preroll_s", DEFAULT_PREROLL_S),
        "min_speech_duration": getattr(args, "min_speech_duration", DEFAULT_MIN_SPEECH_DURATION),
        # which rescue policy produced this capture
        "energy_rescue": getattr(args, "energy_rescue", True),
        "rescue_min_snr_db": getattr(args, "rescue_min_snr_db", DEFAULT_RESCUE_MIN_SNR_DB),
    }
    stop = threading.Event()
    parts: _DaemonParts = {}  # tray/live cross-reference after construction

    # The routing truth is seeded BEFORE any door or subscription runs
    # (lane on starts ASLEEP, lane off starts "off"); the seed sets the
    # BehaviorSubject synchronously, so every subscriber that joins after
    # this replays the daemon's truth, never the import-time placeholder.
    hotword_enabled = getattr(args, "hotword_enabled", True)
    events.seed(events.ActivationChanged(value="asleep" if hotword_enabled else "off"))

    # Screen-lock guard: logind's LockedHint, polled on an interval
    # subscription of the guard's own lane (started below, once the pipeline
    # is known to come up). Every press and delivery route reads only the
    # cached answer, so no subprocess ever runs on the audio or injection
    # path. The guard's only output is its changes stream — confirmed
    # answers through distinct_until_changed: each confirmed change publishes
    # as the ScreenLocked stream's truth, and the routing gate and the
    # activation lane — never the guard — decide what a lock means.
    lock = LockGate()
    lock.changes.subscribe(on_next=lambda locked: events.publish(events.ScreenLocked(value=locked)))

    # Every surface is a subscription of its own: the toast consumer draws
    # the mic, mode, segment and microphone-failure cards, the status
    # consumer emits CaptureStateChanged, ModeChanged and SegmentShown on
    # the status lane, and the tray consumer — wired where the icon
    # starts — paints the icon on the tray lane. They are wired here, before
    # the startup press further down, so a surface sees the state that press
    # publishes instead of missing it. The daemon keeps only its own two
    # rows: the lane's memory of the routing truth, and the log line that
    # names every transition. Every row ends on the stop request, so
    # teardown carries no subscription bookkeeping.
    mode_toast.open_consumer()
    status_svc.open_consumer()

    # The lane's activation truth (events.activation_changed) and the
    # doors' predicate over it (see make_activation_lane): the Toggle reply
    # line and the next session_open read move together, on the lane's
    # frame.
    activation_action, session_open = make_activation_lane(parts, hotword_enabled)

    def _run_activation_intent(evt: events.ActivationIntent) -> None:
        """The intent lane: session calls run on the session
        scheduler, never on the pump's dispatch frame — a release joins
        the live worker (up to DRAIN_TIMEOUT_S) and a press drains its
        press line; an utterance lane must not queue behind either. The
        reply slot answers the Toggle door's D-Bus call; intents from the
        spoken switches and the unlock edge carry no reply."""
        reply = evt.reply
        line = activation.ERROR_PREFIX + "daemon stopping"
        if not stop.is_set():
            try:
                line = activation_action(evt.intent)
            except Exception as e:
                line = activation.ERROR_PREFIX + f"{e.__class__.__name__}: {e}"
                sys.stderr.write(
                    f"linux_voice_access.daemon: activation intent {evt.intent.value} failed ({e})\n"
                )
        if reply is not None:
            reply.line = line
            reply.done.set()

    def name_activation(pair: tuple[events.ActivationChanged, events.ActivationChanged]) -> None:
        """Every routing transition names itself: a lane whose failure
        mode is silence must say which state it opened in. The listening
        line fits both ways into "on" from asleep — the spoken wake and
        the key press run the same door."""
        was, now = pair
        if now.value == "asleep":
            sys.stderr.write(
                "linux_voice_access.daemon: hotword: asleep — capture stays live, only "
                '"voice access activate" (or the key) wakes it\n'
            )
        elif now.value == "on" and was.value == "asleep":
            sys.stderr.write(
                "linux_voice_access.daemon: hotword: listening — the wake phrase opened the gate "
                '(say "voice access deactivate" or press the key to go back to sleep)\n'
            )

    # The replayed value the daemon seeded is the first pair's past, so
    # a door re-claiming the current state (a no-op press while
    # listening, a double disarm) costs no second log line.
    events.activation_transitions.pipe(op.take_until(events.stopping)).subscribe(
        on_next=name_activation
    )
    # The intent lane is off the table: its observe_on hop puts every
    # session call on the session scheduler, off the pump's dispatch
    # frame. take_until before the hop: the stop ends the lane on the
    # pump, in order with every other row.
    events.activation_intent.pipe(
        op.take_until(events.stopping),
        op.observe_on(SESSION_SCHEDULER),
    ).subscribe(on_next=_run_activation_intent)
    # The lock edge: a confirmed lock runs the SAME
    # disarm the toggle door runs — a RELEASE intent the activation lane
    # sequences against its own truth of the lane. Nothing re-opens it:
    # after an unlock the owner re-arms by press or wake phrase. One
    # composition on the state stream (the daemon holds no lock dict) —
    # distinct_until_changed + pairwise make replays and repeats edgeless.
    events.screen_locked.pipe(
        op.take_until(events.stopping),
        op.distinct_until_changed(),
        op.pairwise(),
        op.filter(lambda edge: edge[1].value),
    ).subscribe(
        on_next=lambda _edge: events.publish(
            events.ActivationIntent(intent=events.IntentAction.RELEASE)
        )
    )

    deliver = make_deliver(
        cmap,
        restore_ms,
        paste_keys,
        paste_keys_by_class,
        dbg,
        lock_gate=lock,
        backend=backend,
        keyboard=keyboard,
        clipboard=clipboard,
        paste_gate=paste_gate,
        confirm_gate=confirm_gate,
    )
    # The numbered focus-pick card is effect-lane state too: deliver arms
    # it, answers a spoken number or retires it, so the card's expiry is
    # scheduled on this same lane (executors.set_focus_pick_scheduler).
    executors.set_focus_pick_scheduler(EFFECT_SCHEDULER)
    # The voice-mouse grid (VS-131) is utterance-lane state with no timer
    # (owner ruling 2026-12-26): show, drill and teardown all run inside
    # the deliver() call itself. The pointer backend is the per-stack
    # decision (Wayland: the KWin script channel reads and the virtual
    # device moves; X11: xdotool moves, clicks and reads the cursor, with
    # the KWin read for the output rectangle) — same XDG_SESSION_TYPE
    # read as the stack gates. The same instance serves the executors'
    # VS-127 buttoned-click lane (right/middle click on a named element):
    # one backend per daemon, read on the same utterance lane.
    _pointer_backend = grid.make_pointer_backend(
        (session_type or "").strip().lower() == "wayland", keyboard
    )
    grid.set_pointer_backend(_pointer_backend)
    executors.set_pointer_backend(_pointer_backend)
    _grid_wayland = (session_type or "").strip().lower() == "wayland"
    sys.stderr.write(
        "linux_voice_access.daemon: grid: pointer backend "
        + (
            "kwin-script read + uinput motion (wayland)"
            if _grid_wayland
            else "xdotool motion + kwin-script output read (x11)"
        )
        + "\n"
    )

    try:  # warm now, not on the first utterance
        eng = get_engine(profile.engine, profile)
    except Exception as e:
        sys.stderr.write(
            f"linux_voice_access.daemon: cannot start engine {profile.engine!r}: {e}\n"
        )
        sys.stderr.write(
            (
                "linux_voice_access.daemon: models root = models_dir in linux-voice-access.toml"
                " (default <repo>/models); stage weights with scripts/fetch_models.sh"
            )
            + "\n"
        )
        return 1
    sys.stderr.write(
        f"linux_voice_access.daemon: engine {eng.name} warm, rss={rss_mib():.0f} MiB, {profile.threads} threads\n"
    )

    # vad.py loads the silero model in the constructor (lazy sherpa
    # import), so the streaming segmenter must be built here, before any
    # press. The getattrs keep hand-built Namespaces (probes, tools) on the
    # shipped defaults.
    try:
        stream_vad = StreamVad(
            threshold=getattr(args, "vad_threshold", DEFAULT_VAD_THRESHOLD),
            min_speech_duration=getattr(args, "min_speech_duration", DEFAULT_MIN_SPEECH_DURATION),
            end_silence_short_s=getattr(args, "end_silence_short_s", DEFAULT_END_SILENCE_SHORT_S),
            end_silence_long_s=getattr(args, "end_silence_long_s", DEFAULT_END_SILENCE_LONG_S),
            long_after_s=getattr(args, "long_after_s", DEFAULT_LONG_AFTER_S),
            preroll_s=getattr(args, "preroll_s", DEFAULT_PREROLL_S),
        )
    except (RuntimeError, ValueError, ImportError) as e:
        sys.stderr.write(f"linux_voice_access.daemon: {e}\n")
        sys.stderr.write(
            (
                "linux_voice_access.daemon: the VAD needs the sherpa-onnx package and the silero model in the interpreter above — re-run scripts/setup_env.sh and scripts/fetch_models.sh"
            )
            + "\n"
        )
        return 1

    can_paste, why = paste_available(clipboard)  # the ONE startup decision
    if not can_paste:
        sys.stderr.write(
            f"linux_voice_access.daemon: cannot paste ({why}) — transcripts will print to stdout instead of landing in the focused app\n"
        )

    lock.start()  # start the poller only once the pieces that can deliver
    # exist, so no early return above leaves a thread behind
    events.stopping.subscribe(on_next=lambda _event: lock.stop())

    def request_stop() -> None:
        """The one stop door, and the only action a signal takes: publish
        the request. publish() is off-pump-safe — it schedules onto the
        pump and returns — so the handler never waits for or drains the
        pump. The pump's stop edge then runs the spine's subscriptions:
        every bus row ends via take_until, each resident piece ends its
        own thread or bus name on a row of its own, and the row below
        wakes the main loop — which stands the activation lane's intent
        step down through the same Event."""
        events.publish(events.StopRequested(value=True))

    # The spine's main-thread row: set before the wait loop, and the
    # BehaviorSubject's replay wakes a subscriber that joins after the
    # request. Its position (wired before every later stop row) only
    # orders the pump's dispatch; the finally drains the pump, so the
    # teardown rows below have all run before the exit moves on.
    events.stopping.subscribe(on_next=lambda _event: stop.set())

    for sig in (signal.SIGINT, signal.SIGTERM):  # main thread, before the threads start
        signal.signal(sig, lambda *_: request_stop())

    def on_kill() -> None:
        """The tray kill switch. Runs on the tray thread: mute first, then
        stop listening, then wake the main loop — nothing here touches X or
        ASR."""
        mute_capture()
        parts["killed"] = True  # also refuses a capture already being started
        if confirm_gate is not None:
            # The kill switch outranks a live arm: nothing fires after the
            # owner muted the mic, and the panel comes down with it. The
            # arm is effect-lane state, so the cancel runs there — this
            # door schedules and waits on the reply slot (bounded like the
            # press door) so the CANCELLED line lands before the exit.
            # The lane runs the closure later, off the tray frame: capture
            # the gate as it stands now.
            live_gate = confirm_gate
            with contextlib.suppress(TimeoutError):
                call_lane(
                    EFFECT_SCHEDULER,
                    lambda: live_gate.cancel("kill switch"),
                    LiveSession.DRAIN_TIMEOUT_S,
                )
        sys.stderr.write(
            f"linux_voice_access.daemon: KILLED — capture muted; unmute with `wpctl set-mute {DEFAULT_AUDIO_SOURCE} 0`\n"
        )
        request_stop()

    # The tray starts here, where the press()/release() closures exist:
    # its toggle menu item is fed the same wrapper the D-Bus door gets.
    #
    # Live dictation state machine: one object for the process, driven by
    # the toggle brain below. The StreamVad built at startup is shared
    # (warm detector, reset() per press); a raising paste in degraded mode
    # routes the worker to the emit sink.
    def paste_refused(text: str) -> None:
        raise RuntimeError(why)

    paste_transcript = deliver if can_paste else paste_refused

    # The vosk command gate is armed only when the map has commands;
    # cmap.match stays the confirmation predicate on the matched phrase.
    gate = None
    gate_match = None
    if cmap.commands:
        gate = make_command_gate(profile, cmap)
        if gate is not None:
            gate_match = make_gate_match(cmap)
    live = LiveSession(
        engine=eng,
        paste=paste_transcript,
        emit=emit_transcript,
        vad_threshold=getattr(args, "vad_threshold", DEFAULT_VAD_THRESHOLD),
        end_silence_short_s=getattr(args, "end_silence_short_s", DEFAULT_END_SILENCE_SHORT_S),
        end_silence_long_s=getattr(args, "end_silence_long_s", DEFAULT_END_SILENCE_LONG_S),
        long_after_s=getattr(args, "long_after_s", DEFAULT_LONG_AFTER_S),
        preroll_s=getattr(args, "preroll_s", DEFAULT_PREROLL_S),
        min_speech_duration=getattr(args, "min_speech_duration", DEFAULT_MIN_SPEECH_DURATION),
        denoise=getattr(args, "denoise_enabled", False),
        agc_target_dbfs=getattr(args, "denoise_agc_dbfs", DEFAULT_AGC_TARGET_DBFS),
        gate=gate,
        gate_match=gate_match,
        # Rescue arms with the gate (it decodes through it);
        # getattr defaults keep hand-built Namespaces on the
        # shipped config.
        energy_rescue=getattr(args, "energy_rescue", True),
        rescue_min_snr_db=getattr(args, "rescue_min_snr_db", DEFAULT_RESCUE_MIN_SNR_DB),
        rescue_offer_delay_s=getattr(args, "rescue_offer_delay_s", DEFAULT_RESCUE_OFFER_DELAY_S),
        # The same gate object deliver() has: press, the
        # live frame loop and the rescue lane all read one
        # cached screen-lock state.
        lock_gate=lock,
        stream_vad=lambda: stream_vad,
        dbg=dbg,
        engine_snapshot=dbg_cfg,
    )
    parts["live"] = live  # the doors and the intent lane reach the
    # session through this late-bound key only

    def press() -> bool:
        """The wake door: it asks the activation lane for the
        press and waits for the reply — the door claims nothing itself;
        "on" is published only when the lane's press succeeded, and the
        kill-switch refusal names itself there. The wait is bounded by
        the live drain timeout, the longest a session call may take: a
        lane that cannot answer inside the window reports a refusal,
        like the old synchronous refusal path did. While asleep this
        IS the wake."""
        reply = ActivationReply()
        events.publish(events.ActivationIntent(intent=events.IntentAction.WAKE, reply=reply))
        reply.done.wait(LiveSession.DRAIN_TIMEOUT_S)
        return reply.line == activation.ARMED

    def release() -> None:
        """The disarm door: the same handoff — the lane sequences
        gate-close versus full close against its own truth of the lane
        and publishes the claim; the door waits for the answer so the
        Toggle reply line still describes a state that has moved."""
        reply = ActivationReply()
        events.publish(events.ActivationIntent(intent=events.IntentAction.RELEASE, reply=reply))
        reply.done.wait(LiveSession.DRAIN_TIMEOUT_S)

    # The one toggle brain, fed to every door. The decision reads reality
    # (the lane's session_open), never a per-door bit, so a menu click
    # after a shortcut press — or the reverse — arms/disarms honestly in
    # both directions. It closes over the press/release closures, which is
    # also where the tray starts.
    toggle = activation.make_toggle(press, release, session_open)
    tray = _start_tray(TRAY_NAME, on_kill, toggle)
    if tray is not None:
        # The spine takes the icon down on the stop edge (the kill menu
        # runs the same door from the tray thread): a stopped tray ignores
        # later state lines instead of repainting.
        events.stopping.subscribe(on_next=lambda _event: tray.stop())

    # The ASLEEP start: with the lane on, capture, VAD and the
    # command gate come up now while the routing gate stays closed (the
    # seeded "asleep" claim), so the only thing that can arm delivery is
    # a wake phrase or the key. A refusal (locked screen, dead mic)
    # already printed its own named line and claimed nothing, so a
    # refused startup press leaves the daemon intending to be asleep and
    # nothing armed; the owner re-arms after the unlock; the toggle key
    # stays fully working either way. The press is a session transition:
    # it runs on the session lane, and this startup caller waits on its
    # answer like every door does. Every surface is subscribed by now, so
    # the capture state this press publishes reaches them all.
    if hotword_enabled and call_lane(SESSION_SCHEDULER, live.press, LiveSession.DRAIN_TIMEOUT_S):
        sys.stderr.write(
            "linux_voice_access.daemon: hotword: asleep — capture live, only "
            '"voice access activate" gets through; say "voice access deactivate" '
            "or press the key to stop listening; "
            "[activation].hotword_enabled = false turns the lane off\n"
        )

    # The startup card, once the mode is resolved and every trigger door
    # can reach the press/release closures the card reports. Its show call
    # starts the overlay helper lazily, and `muted` follows whether the
    # mic really runs at startup — with the hotword lane on, the daemon is
    # asleep (not listening) but NOT muted.
    mode_toast.show_ready(armed=live.is_open)

    # Bound activation: org.linuxvoiceaccess.Activation.Toggle on the session
    # bus. It must come after the press/release closures exist because they
    # ARE the handler — so the lock-guard refusal, tray state and
    # press debug events apply by construction. A Toggle lands on the
    # service loop thread; press() tolerates foreign-thread callers.
    # Nothing here is startup-fatal: one visible line, and the tray
    # toggle still works. It serves the same toggle the tray
    # menu click runs.
    act_svc = activation.Service(on_toggle=toggle)
    act_err = act_svc.start()
    if act_err:
        sys.stderr.write(f"linux_voice_access.daemon: activation: {act_err}\n")
        act_svc = None
    else:
        sys.stderr.write(
            f"linux_voice_access.daemon: activation: Toggle ready — `{activation.QDBUS_COMMAND}` (Fedora binary qdbus-qt6) or `python -m linux_voice_access.daemon toggle` arms or disarms\n"
        )
        # The spine returns the activation bus name on the stop edge.
        events.stopping.subscribe(on_next=lambda _event: act_svc.stop())
    # The status bus starts last, like the activation door: the bus
    # consumer above already projects onto status_svc, and nothing here is
    # startup-fatal — one visible line and capture runs without caption
    # subscribers. The service logs its own registration line on success.
    status_err = status_svc.start()
    if status_err:
        sys.stderr.write(f"linux_voice_access.daemon: status: {status_err}\n")
    # The spine returns the status bus name on the stop edge (idempotent,
    # so a service that never reached the bus ends quietly too).
    events.stopping.subscribe(on_next=lambda _event: status_svc.stop())
    sys.stderr.write(
        "linux_voice_access.daemon: the desktop shortcut or the tray arms live dictation — "
        "each utterance pastes when you stop speaking, toggle again to end; "
        "tray kill switch mutes the mic; Ctrl-C quits\n"
    )

    try:
        while not stop.wait(0.2):
            pass
    finally:  # graceful in every exit path: no orphaned recorder or icon
        # The live session ends here, not on a stop row: the wait joins
        # the worker and finalizes the recorder — the pw-record child must
        # die with its parent, not be orphaned — scheduled on the session
        # lane behind any queued press/release and bounded like the doors
        # use; a lane that cannot answer must not wedge the exit, the
        # threads are daemons.
        with contextlib.suppress(TimeoutError):
            call_lane(SESSION_SCHEDULER, live.teardown, 2 * LiveSession.DRAIN_TIMEOUT_S)
        # Every resident piece (icon, lock poller, bus names, listener
        # threads) ended itself on the stop edge, each on its own
        # subscription; this bounded wait lets those rows finish on the
        # pump before the exit moves on.
        if not events.drain(30.0):
            sys.stderr.write(
                "linux_voice_access.daemon: stop-edge teardown still running at exit "
                "(the threads are daemons and the broker reclaims every bus name)\n"
            )
        dbg.detach()  # the capture's bus views end with the run
        if keyboard is not None:  # the uinput device goes with the daemon
            keyboard.close()
        eng = None  # last reference; the process exits next and frees the model
        sys.stderr.write(("linux_voice_access.daemon: stopped") + "\n")
        dbg.stop_run_log()  # last: the line above belongs in the log too
    return 0


def kwinscript_cli(command: str) -> int:
    """Human-facing output for the install-kwin-script /
    uninstall-kwin-script subcommands. install = the same manual
    ensure_loaded the daemon runs at startup; uninstall = unloadScript
    only, because linux-voice-access installs nothing on disk. Exit 0 on
    loaded/unloaded, 1 when disabled."""
    if command == "install-kwin-script":
        status = kwinscript.ensure_loaded()
        print(  # noqa: T201 - subcommand answer is the CLI product output
            f"linux_voice_access.daemon: kwinscript {status} — loaded from "
            f"{kwinscript.ASSETS_DIR / 'main.js'}; nothing is installed "
            "on disk"
        )
    else:
        status = kwinscript.uninstall()
        print(f"linux_voice_access.daemon: kwinscript {status}")  # noqa: T201 - subcommand answer
    return 1 if status.startswith("disabled") else 0


def identity_probe_cli() -> int:
    """identity-probe: prove the KWin push path end to end from a
    terminal — which app KWin currently reports, and that a loaded
    script's push reaches org.linuxvoiceaccess.Identity. The probe must own the
    name (a push with no owner lands nowhere), so a name conflict with a
    running daemon exits 2 with the reason. An empty id part in the
    payload is a real answer: no active window."""
    got = threading.Event()

    def on_probe(payload) -> None:  # loop thread; Event.set is thread-safe
        got.set()

    identity.clear_probe()
    svc = identity.Service(on_probe=on_probe)
    err = svc.start()
    if err:
        sys.stderr.write(f"linux_voice_access.daemon: identity-probe: {err}\n")
        if "already owned" in err:
            sys.stderr.write(
                (
                    "linux_voice_access.daemon: identity-probe: a linux-voice-access daemon is running — identity-probe needs the bus name; stop the daemon or probe from its logs"
                )
                + "\n"
            )
        return 2
    status = kwinscript.refresh_push(probe=True)
    svc.stop()
    if status.startswith("disabled"):
        sys.stderr.write(f"linux_voice_access.daemon: identity-probe: {status}\n")
        return 1
    if not got.wait(1.0):
        sys.stderr.write(
            (
                "linux_voice_access.daemon: identity-probe: no push received (script load/run failed or KWin absent)"
            )
            + "\n"
        )
        return 1
    payload = identity.probe_result() or ""
    uuid, _, ident = payload.partition("\t")
    if not ident:
        sys.stderr.write(("linux_voice_access.daemon: probe: no active window") + "\n")
    else:
        sys.stderr.write(f"linux_voice_access.daemon: probe: uuid={uuid} identity={ident}\n")
    return 0


def toggle_cli() -> int:
    """toggle: one org.linuxvoiceaccess.Activation.Toggle() round trip against the
    running daemon, printed — the KDE global shortcut's CLI twin. Exit 0
    when the daemon answered (armed, disarmed and a screen-lock refusal
    are all real answers), 2 with one visible line when nothing answers.
    This path never loads a model."""
    code, line = activation.client_toggle()
    if code == 0:
        print(f"toggle: {line}")  # noqa: T201 - client answer on stdout (scriptable)
    else:
        sys.stderr.write(f"linux_voice_access.daemon: toggle: {line}\n")
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m linux_voice_access.daemon",
        description="linux-voice-access daemon: shortcut- or tray-toggled capture -> VAD "
        "-> ASR -> paste into the focused app, with a tray "
        "indicator and kill switch. Each utterance is pasted "
        "the moment you stop speaking.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="profile TOML (default: $LINUX_VOICE_ACCESS_CONFIG, else repo linux-voice-access.toml, else built-in)",
    )
    parser.add_argument(
        "--engine", choices=sorted(ENGINES), help="engine override (default: profile engine)"
    )
    parser.add_argument(
        "--restore-ms",
        type=int,
        metavar="MS",
        help=f"clipboard restore delay after the paste chord "
        f"(default: [exec].restore_ms, else {RESTORE_MS})",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="debug capture: every session writes full "
        "session audio + a timestamped event log under "
        "debug-captures/ until deleted by hand "
        "(default: [debug].enabled, root overridable via "
        "LINUX_VOICE_ACCESS_DEBUG_DIR)",
    )
    # Identity-script maintenance: the daemon loads the linux-voice-access-identity
    # KWin script fresh from the repo at every startup and installs nothing
    # on disk, so install-kwin-script is a manual re-load,
    # uninstall-kwin-script an unload, and identity-probe the end-to-end
    # check of the push path.
    sub = parser.add_subparsers(dest="command")
    sub.add_parser(
        "install-kwin-script",
        help="load the linux-voice-access-identity KWin script from the "
        "repo into the running KWin (the daemon runs this "
        "itself at startup; nothing is installed on disk)",
    )
    sub.add_parser(
        "uninstall-kwin-script",
        help="unload the linux-voice-access-identity KWin script from the "
        "running KWin (linux-voice-access installs nothing on disk)",
    )
    sub.add_parser(
        "identity-probe",
        help="one-shot identity check: inject a push of the "
        "current window through the loaded script and print "
        "what KWin reports (needs the bus name: stop the "
        "daemon first)",
    )
    # Bound activation: the client half of org.linuxvoiceaccess.Activation. The
    # KDE global shortcut stores the raw qdbus line; this subcommand is the
    # same call with a human line, for scripts and the test suite.
    sub.add_parser(
        "toggle",
        help="ask the running daemon to arm/disarm: one "
        "org.linuxvoiceaccess.Activation.Toggle() call, prints "
        "'toggle: armed' / 'toggle: disarmed' / "
        "'toggle: refused: screen locked' (exit 2 with a "
        "visible line when no daemon answers)",
    )
    args = parser.parse_args(argv)

    if args.command in ("install-kwin-script", "uninstall-kwin-script"):
        return kwinscript_cli(args.command)
    if args.command == "identity-probe":
        return identity_probe_cli()
    if args.command == "toggle":
        return toggle_cli()

    try:
        args.vad_threshold = segmentation_vad_threshold(args.config)
        args.preroll_s = segmentation_preroll_s(args.config)
        args.min_speech_duration = segmentation_min_speech_duration(args.config)
        (
            args.end_silence_short_s,
            args.end_silence_long_s,
            args.long_after_s,
        ) = segmentation_windows_config(args.config)
        args.denoise_enabled, args.denoise_agc_dbfs = denoise_config(args.config)
        args.energy_rescue, args.rescue_min_snr_db, args.rescue_offer_delay_s = (
            commands_rescue_config(args.config)
        )
        args.paste_keys, args.paste_keys_by_class = exec_paste_keys(args.config)
        args.paste_gate = exec_paste_gate(args.config)
        args.paste_gate_allow = exec_paste_gate_allow(args.config)
        args.app_aliases = app_aliases_table(args.config)
        args.confirm = exec_confirm(args.config)
        args.delivery_backend = delivery_backend(args.config)
        args.command_toasts = overlay_command_toasts(args.config)
        args.hotword_enabled = activation_hotword_config(args.config)
        atspi.atspi_config(args.config)  # validate [atspi] — the hub reads
        # the same table at startup; a typo'd blocklist entry exits 2 here,
        # never silently stops blocking mid-session.
        args.command_map = load_map(exec_command_map_path(args.config))
        dbg_on, args.debug_chunk_s = debug_config(args.config)
        args.debug = args.debug or dbg_on
    except (ValueError, FileNotFoundError) as e:
        # a [segmentation]/[exec] typo, a map failing schema/audit, or the
        # config
        # file itself: an explicit/$LINUX_VOICE_ACCESS_CONFIG path that does not
        # exist fails in the first reader now (config.load_table rule)
        sys.stderr.write(f"linux_voice_access.daemon: {e}\n")
        return 2
    try:
        return run(args)
    except FileNotFoundError as e:  # run()'s own load_profile + late reads
        sys.stderr.write(f"linux_voice_access.daemon: {e}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
