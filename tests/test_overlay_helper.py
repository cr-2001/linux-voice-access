#!/usr/bin/env python


from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from linux_voice_access.overlay_helper import OverlayHelper  # noqa: E402


class FakeProc:
    def __init__(self, responder=None):
        self.requests: list[dict] = []
        self.responses: list[str] = ['{"ok":true}\n']
        self.dead = False
        self.waited = False
        self.killed = False
        self._out: list[str] = []
        self._responder = responder
        self.stdin: Any = None  # replaced by _Stdin/_Stdout in make()
        self.stdout: Any = None

    def poll(self):
        return 0 if self.dead else None

    def wait(self, timeout=None):
        self.waited = True
        return 0

    def kill(self):
        self.killed = True


class _Stdin:
    def __init__(self, owner: FakeProc):
        self.owner = owner

    def write(self, s: str) -> None:
        for line in s.splitlines():
            if not line.strip():
                continue
            req = json.loads(line)
            self.owner.requests.append(req)
            if req.get("op") == "toast":
                continue
            if self.owner._responder:
                self.owner._out.append(self.owner._responder(req))
            else:
                if not self.owner.responses:
                    self.owner.responses.append('{"ok":true}\n')
                while self.owner.responses:
                    self.owner._out.append(self.owner.responses.pop(0))

    def flush(self) -> None:
        pass


class _Stdout:
    def __init__(self, owner: FakeProc):
        self.owner = owner

    def readline(self):
        return self.owner._out.pop(0) if self.owner._out else ""


def make(**kw) -> tuple[OverlayHelper, FakeProc, list[str]]:
    logs: list[str] = []
    responder = kw.pop("responder", None)
    proc = FakeProc(responder=responder)
    helper = OverlayHelper(
        python="py",
        script="s.py",
        popener=lambda argv, **k: proc,
        log=logs.append,
        timeout=0.2,
        **kw,
    )
    helper.start()
    proc.stdin = _Stdin(proc)
    proc.stdout = _Stdout(proc)
    return helper, proc, logs


CHIPS = [{"num": 1, "label": "Save", "x": 10, "y": 20}]

TOAST_CARD = {
    "heading": "Command mode",
    "detail": "Voice commands only - dictation is off",
    "muted": False,
}


def test_show_hide_and_quit_return_ok_and_put_their_op_on_the_wire_with_quit_waiting_for_the_process_to_exit():
    h, p, _logs = make()
    assert h.show(CHIPS) is True, "show answers ok"
    assert p.requests[0] == {"op": "show", "chips": CHIPS}, "show op+chips on the wire"
    assert h.hide() is True, "hide answers ok"
    assert p.requests[1] == {"op": "hide"}, "hide op on the wire"
    assert h.alive() is True, "alive before quit"
    h.quit()
    assert p.requests[2] == {"op": "quit"}, "quit op on the wire"
    assert p.waited, "quit waited for exit"
    assert h.alive() is False, "not alive after quit"


def test_the_confirm_panel_crosses_the_wire_unchanged_while_the_log_keeps_fixed_words_and_refusals_name_themselves():
    panel = {
        "title": "Confirm",
        "action": "Click 'Empty Trash' (push button)",
        "target": "org.kde.dolphin",
        "gesture": 'say YES  or  say "empty trash"',
        "cancel": "or any other words cancel it",
        "seconds": 10,
    }
    h, p, logs = make()
    assert h.confirm(panel) is True, "confirm answers ok"
    assert p.requests[0] == {"op": "confirm", "panel": panel}, "confirm op+panel on the wire"
    assert h.confirm_off() is True, "confirm_off sends a null panel"
    assert p.requests[1] == {"op": "confirm", "panel": None}, "the down request is on the wire"
    joined = " | ".join(logs)
    assert "Trash" not in joined and "YES" not in joined, "the panel's strings never reach the log"
    assert any("overlay confirm shown" in m for m in logs) and any(
        "overlay confirm hidden" in m for m in logs
    ), "the confirm log lines are fixed words"
    dead = make(responder=lambda req: '{"ok":false,"error":"no screen"}\n')
    h2, _p2, logs2 = dead
    assert h2.confirm(panel) is False, "a refused panel is False"
    assert any("no screen" in m for m in logs2), "the refusal is named"
    assert not any("overlay confirm shown" in m for m in logs2), (
        "a refused panel logs no shown line"
    )


def test_the_toast_card_crosses_the_wire_unchanged_while_the_log_names_it_by_heading():
    h, p, logs = make()
    assert h.show_toast(TOAST_CARD) is True, "show_toast reports the write"
    assert p.requests[0] == {"op": "toast", "card": TOAST_CARD}, "toast op+card on the wire"
    assert h.hide_toast() is True, "hide_toast sends a null card"
    assert p.requests[1] == {"op": "toast", "card": None}, "the down request is on the wire"
    one_line = {"heading": "Microphone off", "detail": None, "muted": True}
    assert h.show_toast(one_line) is True, "a null-detail card crosses too"
    assert p.requests[2]["card"]["detail"] is None, "the null detail survives the wire"
    assert p._out == [], "no toast queued an answer line"
    assert any("overlay toast shown: Command mode" in m for m in logs), (
        "the shown line names the card heading (static strings only)"
    )
    assert not any("Voice commands only" in m for m in logs), (
        "the card body stays off the log (heading names the card, the detail never echoes)"
    )
    assert any("overlay toast hidden" in m for m in logs), "the toast log lines are fixed words"


def test_the_toast_card_is_fire_and_forget_the_answer_line_never_reaches_the_caller():
    h2, helper_process, logs2 = make(responder=lambda req: '{"ok":false,"error":"no screen"}\n')
    assert h2.show_toast(TOAST_CARD) is True, "a refused answer still leaves the card written"
    assert helper_process.requests[0] == {"op": "toast", "card": TOAST_CARD}, (
        "the card is on the wire"
    )
    assert any("overlay toast shown: Command mode" in m for m in logs2), (
        "the shown line records what was handed to the helper"
    )
    h3, _p3, logs3 = make(responder=lambda req: "")  # a hung helper
    assert h3.show_toast(TOAST_CARD) is True, "a silent helper never times the card out"
    assert not any("stopped answering" in m or "pipe closed" in m for m in logs3), (
        "the card never waits for the answer, so there is nothing to name"
    )


def test_a_toast_leaves_no_line_so_the_next_request_reads_its_own_answer():
    h, p, _logs = make()
    assert h.show_toast(TOAST_CARD) is True
    assert p._out == [], "the toast queued nothing on the answer stream"
    p.responses = ['{"ok":false,"error":"overlay busy"}\n']
    panel = {
        "title": "Confirm",
        "action": "Click 'Empty Trash' (push button)",
        "target": "org.kde.dolphin",
        "gesture": "say YES",
        "cancel": "or any other words cancel it",
        "seconds": 10,
    }
    assert h.confirm(panel) is False, (
        "the answer read is the confirm's own refusal, not a stale toast line"
    )
    assert p.requests[1] == {"op": "confirm", "panel": panel}


def test_show_toast_on_a_helper_that_died_before_the_request_returns_false_without_writing_to_stdin():
    h4, p4, _logs4 = make()
    p4.dead = True
    assert h4.show_toast(TOAST_CARD) is False and p4.requests == [], (
        "a dead helper answers False with no request"
    )


PICK_CARD = {
    "title": "Focus which window?",
    "rows": [{"num": 1, "text": "Konsole — ~/src"}, {"num": 2, "text": "Konsole Settings"}],
}


def test_the_pick_card_crosses_the_wire_unchanged_while_the_log_counts_rows_never_captions():
    helper, proc, log_lines = make()
    assert helper.show_pick(PICK_CARD) is True, "show_pick answers ok"
    assert proc.requests[0] == {"op": "pick", "card": PICK_CARD}, "pick op+card on the wire"
    assert helper.hide_pick() is True, "hide_pick sends a null card"
    assert proc.requests[1] == {"op": "pick", "card": None}, "the down request is on the wire"
    joined = " | ".join(log_lines)
    assert "Konsole" not in joined, "a caption never reaches the log"
    assert any("overlay pick shown: 2 rows" in line for line in log_lines), (
        "the shown line counts rows"
    )
    assert any("overlay pick hidden" in line for line in log_lines), "the down line is a fixed word"
    helper2, _proc2, log_lines2 = make(responder=lambda req: '{"ok":false,"error":"no screen"}\n')
    assert helper2.show_pick(PICK_CARD) is False, "a refused pick card is False"
    assert any("no screen" in line for line in log_lines2), "the refusal is named"
    assert not any("overlay pick shown" in line for line in log_lines2), (
        "a refused card logs no shown line"
    )


GRID_CARD = {
    "zones": [
        {"num": 1, "x": 0, "y": 0, "w": 426, "h": 266},
        {"num": 2, "x": 427, "y": 0, "w": 426, "h": 266},
    ]
}


def test_the_grid_card_crosses_the_wire_unchanged_while_the_log_counts_zones():
    helper, proc, log_lines = make()
    assert helper.show_grid(GRID_CARD) is True, "show_grid answers ok"
    assert proc.requests[0] == {"op": "grid", "card": GRID_CARD}, "grid op+card on the wire"
    assert helper.hide_grid() is True, "hide_grid sends a null card"
    assert proc.requests[1] == {"op": "grid", "card": None}, "the down request is on the wire"
    assert any("overlay grid shown: 2 zones" in line for line in log_lines), (
        "the shown line counts zones"
    )
    assert any("overlay grid hidden" in line for line in log_lines), (
        "the down line is a fixed word"
    )
    helper2, _proc2, log_lines2 = make(responder=lambda req: '{"ok":false,"error":"no screen"}\n')
    assert helper2.show_grid(GRID_CARD) is False, "a refused grid is False"
    assert any("no screen" in line for line in log_lines2), "the refusal is named"
    assert not any("overlay grid shown" in line for line in log_lines2), (
        "a refused grid logs no shown line"
    )


def test_the_log_counts_chips_and_never_carries_their_labels():
    h, _proc, logs = make()
    h.show(CHIPS)
    text = " | ".join(logs)
    assert "Save" not in text, "label never logged"
    assert "1 chips" in text, "count logged"


def test_a_refused_request_returns_false_and_the_log_names_the_refusal_reason():
    h, _proc, logs = make(responder=lambda req: '{"ok":false,"error":"no screen"}\n')
    assert h.show(CHIPS) is False, "refusal is False"
    assert any("no screen" in m for m in logs), "refusal names itself"


def test_show_on_a_helper_that_died_before_the_request_returns_false_without_writing_to_stdin():
    h, p, _logs = make()
    p.dead = True
    assert h.show(CHIPS) is False, "dead helper: show False"
    assert p.requests == [], "dead helper logged nothing fake"


def test_show_returns_false_and_logs_pipe_closed_when_stdin_raises_on_a_closed_pipe():
    h, p, logs = make()

    class Closed(_Stdin):
        def write(self, s):
            raise ValueError("I/O operation on closed file")

    p.stdin = Closed(p)
    assert h.show(CHIPS) is False, "closed pipe is False"
    assert any("pipe closed" in m for m in logs), "closed pipe logged"


def test_a_helper_that_never_answers_times_out_to_false_and_the_log_names_the_timeout():
    h, _proc, logs = make(responder=lambda req: "")  # answers nothing
    assert h.show(CHIPS) is False, "silence times out to False"
    assert any("stopped answering" in m for m in logs), "silence names itself"


def test_a_non_json_answer_is_treated_as_failure_and_named_in_the_log():
    h, _proc, logs = make(responder=lambda req: "hello\n")
    assert h.show(CHIPS) is False, "non-JSON is False"
    assert any("non-JSON" in m for m in logs), "non-JSON names itself"


def test_a_blank_line_before_the_answer_is_skipped_and_the_answer_is_kept():
    helper, sent, _logs = make()
    sent.responses = ["\n", '{"ok":true}\n']
    assert helper.show(CHIPS) is True, "blank line skipped, answer kept"


def test_a_spawn_failure_makes_start_return_false_names_the_exception_in_the_log_and_leaves_show_returning_false():
    logs: list[str] = []

    def boom(argv, **k):
        raise OSError("no such python")

    h = OverlayHelper(python="py", script="s.py", popener=boom, log=logs.append)
    assert h.start() is False, "start False on spawn failure"
    assert any("OSError" in m for m in logs), "failure names OSError"
    assert h.show(CHIPS) is False, "show on never-started is False"


def test_the_default_overlay_helper_script_path_is_the_shipped_scripts_overlay_qt_file():
    h = OverlayHelper()
    assert h.script.endswith("scripts/overlay_qt.py") and Path(h.script).name == "overlay_qt.py", (
        "default helper is scripts/overlay_qt.py"
    )
