"""The paste gate on a real desktop — pytest e2e (both stacks).

One pytest item per matrix cell (refusal legs defined first: a refusal
must change nothing for the legs that follow). The gate verdict and the
paste are asserted from machine evidence — the deliver event (route +
reason), the daemon's visible stderr lines, the armed/fired confirm
events, the clipboard/PRIMARY sentinel, and the app-side reader for each
target — never from a screenshot. Each cell still leaves a full-desktop
evidence shot in the artifact dir for the human read.

Both-flow tolerance (freshness race -> UNKNOWN arms -> YES answers; armed
refusal -> CANCELLED) is parsed by the shared evidence model — see
lib/evidence.py; what remains here is the per-cell policy.

"""

from __future__ import annotations

import contextlib
import shlex

import pytest

from e2e.conftest import E2E_KATE_FILE
from e2e.lib import field_reader, kit
from e2e.lib import guest as guest_mod
from e2e.lib.evidence import CONFIRM_YES, InjectEvidence
from e2e.lib.focus_ops import focus_cmd, role_focus_cmd, send_chord
from e2e.lib.poll import PollTimeoutError, wait_for

pytestmark = pytest.mark.e2e

DICT = "alpha bravo gate charlie"
YES = CONFIRM_YES  # answers an armed paste; otherwise an ordinary 3-char dictation
# the reader asserts tolerate
NOTES_NAME = "Notes field"
KONSOLE_ID = "org.kde.konsole"
# Choreography: every externally-driven focus move is an inject_main hook
# that runs after the warm-up phrase, and the run waits for the move to
# LAND (wait_focus / wait_active hooks, both predicate polls) before
# dictating — a focus move that does not land fails the test by name
# instead of silently dictating into the wrong window.
WARMUP = "hide numbers"

# Expected direction per cell. A str = same on both stacks; a dict =
# per-stack, citing the measured rows.
EXPECT: dict[str, str | dict[str, str]] = {
    "konsole-strict": "refuse",  # terminal branch refuses pre-evidence
    "dolphin-fileview": "refuse",  # no focus event: empty-or-stale cache
    "ff-link": "refuse",  # focused + non-editable: no evidence
    "focus-lost": "refuse",  # focus moved away mid-utterance
    "kate-editor": "paste",  # evidence -> paste; read back from disk
    "konsole-default": "paste",  # allow-list force-paste, focused object
}


def set_gate(ctx, allow: list[str] | bool | None = True) -> None:
    """The gate posture this cell measures, stated PER CELL so no item can
    silently inherit the previous item's config: allow=True writes no
    paste_gate_allow line (shipped default: konsole allowed), None an
    explicit empty list (strict: konsole refuses again), a list an
    explicit allow set."""
    if allow is True:
        allow_line, label = "", "default (konsole allowed)"
    else:
        vals = "[]" if not allow else ('["' + '", "'.join(allow) + '"]')
        allow_line, label = "paste_gate_allow = " + vals + "\n", f"paste_gate_allow = {vals}"
    guest_mod.set_config_keys(
        ctx.g,
        ctx.log,
        "exec",
        'paste_gate = "on"\n' + allow_line,
        ("paste_gate", "paste_gate_allow"),
    )
    ctx.log(f"gate posture: {label}")


async def restored(ctx, read, sentinel: str) -> bool:
    """True when a selection reads the sentinel within the bound."""
    try:
        await wait_for("selection restored", lambda: (read(ctx) == sentinel) or None, timeout=6.0, interval=1.5)
        return True
    except PollTimeoutError:
        return False


class GateRun:
    """One matrix cell's measurement: focus setup -> one inject -> every
    event/stderr/clipboard assertion. Raises AssertionError (pytest
    failure) naming the cell and the observed evidence; the evidence shot
    is taken either way."""

    def __init__(self, ctx, shots, name: str):
        self.ctx = ctx
        self.shots = shots
        self.name = name
        exp = EXPECT[name]
        stack = getattr(ctx, "stack", "wayland")
        self.want = exp[stack] if isinstance(exp, dict) else exp
        self.row: dict = {"cell": name, "expect": self.want}
        self.inj = None

    def _shot(self) -> None:
        stack = getattr(self.ctx, "stack", "wayland")
        try:
            self.row["screenshot"] = self.shots.take(f"{stack}-{self.name}")
        except self.ctx.probes.ProbeError as e:
            # evidence only — a missing shot never decides a verdict
            self.ctx.log(f"shot {self.name} failed: {e}")

    async def run(self, phrases: list[str], sentinel: str, hooks: list[str]) -> None:
        try:
            await self._run(phrases, sentinel, hooks)
        finally:
            self._shot()

    async def _run(self, phrases: list[str], sentinel: str, hooks: list[str]) -> None:
        ctx = self.ctx
        inj = self.inj = await kit.inject(ctx, phrases, hooks=hooks)
        evidence = InjectEvidence(inj)
        # the injector prints its startup table (incl. the gate line) to
        # stdout; the daemon's visible refusal/paste lines go to stderr
        streams = f"{inj.stdout}\n{inj.stderr}"
        assert "paste gate: on" in streams, (
            f"{self.name}: injector streams never logged 'paste gate: on' — "
            "this run did not measure the gate"
        )
        # both-flow tolerance (freshness race arms, YES answers, armed
        # refusal ends CANCELLED) is parsed by the shared evidence model —
        # see lib/evidence.py; the asserts below are this file's policy
        gate_verdict = evidence.verdict_of(phrases)
        deliver_event = evidence.deliver(gate_verdict)
        self.row["route"] = evidence.route(gate_verdict)
        self.row["reason"] = evidence.reason(gate_verdict)
        refuse_lines = evidence.refusals
        paste_lines = evidence.pastes
        self.row["stderr_refuse"] = refuse_lines
        self.row["stderr_paste"] = paste_lines
        dict_pastes = evidence.pastes_of_length(len(DICT))
        armed = evidence.armed("paste", gate_verdict)
        self.row["armed"] = bool(armed)
        if self.want == "refuse":
            if armed:
                # UNKNOWN armed instead of refusing: the utterance must
                # still land NOWHERE — no deliver event, no paste line,
                # and the injector's exit cancels the arm unfired.
                self.row["flow"] = "armed-cancelled"
                assert deliver_event is None and not paste_lines and not refuse_lines, (
                    self._observed("an armed refusal must fire nothing")
                )
                assert "CANCELLED" in streams, self._observed(
                    "the injector exit must cancel the armed refusal"
                )
            else:
                self.row["flow"] = "refused"
                assert self.row["route"] == "paste_refused" and self.row["reason"], (
                    self._observed("expected a paste_refused verdict naming a reason")
                )
                assert len(refuse_lines) == 1 and self.row["reason"] in refuse_lines[0], (
                    self._observed("expected exactly one visible refusal line naming the reason")
                )
                assert not paste_lines, self._observed("a refusal must not paste anywhere")
        else:  # paste leg — same shape for every paste cell incl. kate
            fired = evidence.fired("paste")
            if armed:
                # The daemon fires the stored paste BEFORE the router, so
                # the answering YES carries no deliver event of its own —
                # the arm+FIRED pair plus exactly one 24-char paste line
                # is the evidence the phrase landed. The app-side reader
                # assert in the test proves the paste is on screen.
                self.row["flow"] = "armed-yes"
                assert len(fired) == 1 and len(dict_pastes) == 1, self._observed(
                    "expected the arm to fire exactly one paste of the dictation"
                )
                assert not refuse_lines, self._observed("an allowed paste must not refuse")
            else:
                self.row["flow"] = "direct"
                assert self.row["route"] == "paste" and len(dict_pastes) == 1, self._observed(
                    "expected one direct paste of the dictation"
                )
        # the clipboard invariant on every cell: refusals never touch it,
        # allowed pastes restore both selections to the sentinel
        ok_clip = await restored(ctx, kit.clipboard_read, sentinel)
        ok_prim = await restored(ctx, kit.primary_read, sentinel)
        self.row["clipboard_restored"] = ok_clip and ok_prim
        assert ok_clip and ok_prim, self._observed(
            "clipboard/PRIMARY must hold the sentinel after the run"
        )

    async def assert_active(self, title_rx: str) -> None:
        """The delayed focus move actually landed (active window matches)."""
        landed, active = await kit.active_wait(self.ctx, title_rx, timeout=12.0)
        self.row["active_window"] = active
        assert landed, self._observed(
            f"the delayed focus move never made a window matching {title_rx!r} active"
        )

    def _observed(self, what: str) -> str:
        return (
            f"{self.name}: {what} — route={self.row.get('route')!r} "
            f"reason={self.row.get('reason')!r} flow={self.row.get('flow')} "
            f"armed={self.row.get('armed')} stderr={self.row.get('stderr_refuse')} "
            f"{self.row.get('stderr_paste')}"
        )


# --------------------------------------------------------------------------
# REFUSALS FIRST (a refusal must change nothing for the legs that follow)
# --------------------------------------------------------------------------


async def test_a_terminal_outside_the_allow_list_refuses_the_dictation_and_no_word_reaches_its_screen(
    ctx, desktop, shots
):
    """konsole-strict: the terminal branch refuses pre-evidence when the
    allow list is explicitly empty; the screen must never carry a word."""
    set_gate(ctx, allow=None)
    cell = GateRun(ctx, shots, "konsole-strict")
    await cell.run(
        [WARMUP, DICT],
        desktop,
        hooks=[
            "after:1:run:"
            + focus_cmd(ctx, r"(?i)konsole", click_at=(640, 400), app_name="konsole"),
            "after:1:wait_focus:^terminal$",
        ],
    )
    await cell.assert_active(r"(?i)konsole")
    screen = ctx.fixture.konsole_screen_text()
    cell.row["konsole_screen_has_dictation"] = bool(screen) and (DICT in screen)
    assert not (screen and DICT in screen), cell._observed(
        "the strict terminal must never show the dictated words"
    )


async def test_a_file_view_window_activated_without_a_focus_event_refuses_the_dictation(
    ctx, desktop, shots
):
    """dolphin-fileview: window activation emits no focus event — the gate
    refuses from the empty-or-stale cache, naming the class."""
    set_gate(ctx, allow=None)
    cell = GateRun(ctx, shots, "dolphin-fileview")
    await cell.run(
        [WARMUP, DICT],
        desktop,
        hooks=[
            "after:1:run:" + focus_cmd(ctx, r"(?i)Dolphin", app_name="dolphin"),
            "after:1:wait_active:dolphin",
        ],
    )
    await cell.assert_active(r"(?i)Dolphin")


async def test_a_focused_hyperlink_refuses_the_dictation_though_the_page_holds_focus(
    ctx, desktop, shots
):
    """ff-link: non-editable page content gets the focus. Deterministic
    lane: focus a hyperlink node directly over AT-SPI (role_focus —
    keyboard Tab order is app-state-dependent and the seat does not
    reliably follow a WM activation), then dictate."""

    set_gate(ctx, allow=None)
    cell = GateRun(ctx, shots, "ff-link")
    await cell.run(
        [WARMUP, DICT],
        desktop,
        hooks=[
            "after:1:run:"
            + focus_cmd(
                ctx,
                r"(?i)Mozilla Firefox",
                app_name="firefox",
            ),
            "after:1:run:" + role_focus_cmd("firefox", r"^link$", name="contact"),
            "after:1:wait_focus:^link$",
        ],
    )
    await cell.assert_active(r"(?i)Mozilla Firefox")


async def test_a_window_switch_mid_utterance_makes_the_dictation_land_nowhere(
    ctx, desktop, shots
):
    """focus-lost: the Notes field is focused by the production lane,
    ANOTHER window is activated while the run is still open — after the
    gate has confirmed the field focus — and the dictation must not paste
    anywhere. The scroll+raise is an after:0 hook because the focus-on
    name-walk only reaches on-screen nodes (b8's rule: scroll before
    focus); wait_focus makes a missing entry verdict fail instead of
    dictating into the wrong window."""
    set_gate(ctx, allow=None)
    cell = GateRun(ctx, shots, "focus-lost")
    await cell.run(
        [f"focus on {NOTES_NAME}", DICT],
        desktop,
        hooks=[
            "after:0:run:" + focus_cmd(ctx, r"(?i)Mozilla Firefox", app_name="firefox"),
            "after:0:wait_active:firefox",
            "after:1:wait_focus:^entry$",  # the production lane moved focus — believe the bus
            "after:1:run:" + focus_cmd(ctx, r"(?i)Dolphin", app_name="dolphin"),
            "after:1:wait_active:dolphin",
        ],
    )
    await cell.assert_active(r"(?i)Dolphin")
    field = await field_reader.read_field(ctx, "firefox", NOTES_NAME)
    cell.row["notes_field"] = {"text": field.get("text"), "role": field.get("role")}
    assert not field.get("text"), cell._observed(
        "the Notes field must stay empty while focus was gone"
    )


# --------------------------------------------------------------------------
# PASTE CELLS
# --------------------------------------------------------------------------


async def test_an_editor_answering_the_editability_probe_pastes_the_dictation_once_read_back_from_disk(
    ctx, desktop, shots
):
    """kate-editor: the editor answers every evidence read on both stacks,
    so the only alternate flow is the freshness race arming (then YES
    answers). Either branch must prove the same thing: exactly one 24-char
    paste AND the phrase inside the editor — the document is saved
    (Ctrl+S) and read back from disk, holding the dictation exactly once.
    The click inside the editor body is the focus re-anchor, the same
    lane the Konsole paste cells use."""
    set_gate(ctx, allow=None)
    # a fresh document every run: the scratch file survives across sessions,
    # and an earlier run's paste must not count toward this run's "exactly once"
    ctx.g.sh(f"pkill -x kate; : > {shlex.quote(E2E_KATE_FILE)}; true")
    ctx.fixture.kate_window(E2E_KATE_FILE)
    cell = GateRun(ctx, shots, "kate-editor")
    await cell.run(
        [WARMUP, DICT, YES],
        desktop,
        hooks=[
            # Konsole first, then back to Kate: the gate's cache fills only
            # from focused signals that arrive AFTER its listener registers,
            # and Kate holds focus from before the daemon starts to the
            # dictation. Clicking the already-focused window emits nothing
            # (no state change), so the gate would answer
            # "no focused-object event has arrived" forever. The detour
            # makes Kate actually lose and regain focus, and the Qt bridge
            # emits focused:1 for the editor right where the click lands.
            "after:1:run:"
            + focus_cmd(ctx, r"(?i)\bkonsole\b", app_name="konsole")
            + " && "
            + focus_cmd(ctx, r"(?i)\bkate\b", click_at=(640, 400), app_name="kate"),
            "after:1:wait_focus:^text$",
        ],
    )
    await cell.assert_active(r"(?i)\bkate\b")
    await kit.save_kate(ctx, E2E_KATE_FILE, DICT)
    saved = ctx.g.sh(f"cat {shlex.quote(E2E_KATE_FILE)} 2>/dev/null || true")
    cell.row["kate_file_text"] = saved.strip()[:120]
    assert saved.count(DICT) == 1, cell._observed(
        "the saved Kate document must hold the dictation exactly once"
    )


async def test_the_shipped_allow_list_lets_a_focused_terminal_paste_the_dictation_once(
    ctx, desktop, shots
):
    """konsole-default: with the shipped default allow list the terminal
    pastes (the focused-object force-allow). The click inside the
    terminal body is the re-anchor: konsole emits no focus event for any
    keyboard chord, and the click re-emits terminal focus push-free so
    the force-allow reads a FRESH terminal verdict instead of the
    activation race's coin flip."""
    set_gate(ctx)  # allow default (konsole) restored
    cell = GateRun(ctx, shots, "konsole-default")
    await cell.run(
        [WARMUP, DICT, YES],
        desktop,
        hooks=[
            "after:1:run:"
            + focus_cmd(ctx, r"(?i)konsole", click_at=(640, 400), app_name="konsole"),
            "after:1:wait_focus:^terminal$",
        ],
    )
    streams = f"{cell.inj.stdout}\n{cell.inj.stderr}"
    cell.row["allow_wired"] = "paste_gate_allow: " + KONSOLE_ID in streams
    assert cell.row["allow_wired"], cell._observed(
        "the injector table must show konsole on the allow list"
    )
    await cell.assert_active(r"(?i)konsole")
    screen = ctx.fixture.konsole_screen_text()
    if not (screen and DICT in screen):
        # the AT-SPI screen text can lag the paste render; give it a
        # bounded awaited wait before calling the landing missing
        with contextlib.suppress(PollTimeoutError):
            await wait_for(
                "konsole screen holds dictation",
                lambda: (DICT in (ctx.fixture.konsole_screen_text() or "")) or None,
                timeout=6.0,
                interval=1.5,
            )
        screen = ctx.fixture.konsole_screen_text()
    cell.row["konsole_screen_has_dictation"] = bool(screen) and (DICT in screen)
    assert screen and DICT in screen, cell._observed(
        "the terminal screen must show the dictated words"
    )
    send_chord(ctx, "ctrl+c")  # clear the dictated line before teardown
