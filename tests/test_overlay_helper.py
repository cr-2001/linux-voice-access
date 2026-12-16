#!/usr/bin/env python
"""OverlayHelper: the JSON-lines client of the overlay helper process.

Run: python tests/test_overlay_helper.py (fake process; no PySide6 needed).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicectl.overlay_helper import OverlayHelper  # noqa: E402

from _support import check, summary  # noqa: E402


class FakeProc:
    """Records stdin lines; answers each request with one canned response.
    No fileno() — _read_answer takes the instant-readline path, like a
    helper that always answers."""

    def __init__(self, responder=None):
        self.requests: list[dict] = []
        # canned answers for the next request (responder=None path)
        self.responses: list[str] = ["{\"ok\":true}\n"]
        self.dead = False
        self.waited = False
        self.killed = False
        self._out: list[str] = []
        self._responder = responder
        self.stdin: Any = None   # replaced by _Stdin/_Stdout in make()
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
            if self.owner._responder:
                self.owner._out.append(self.owner._responder(req))
            else:
                # drain the canned queue — a test may stage blank lines
                # before the real answer; an empty queue answers ok.
                if not self.owner.responses:
                    self.owner.responses.append("{\"ok\":true}\n")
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
    helper = OverlayHelper(python="py", script="s.py",
                           popener=lambda argv, **k: proc,
                           log=logs.append, timeout=0.2, **kw)
    helper.start()
    proc.stdin = _Stdin(proc)
    proc.stdout = _Stdout(proc)
    return helper, proc, logs


CHIPS = [{"num": 1, "label": "Save", "x": 10, "y": 20}]

TOAST_CARD = {"heading": "Command mode",
              "detail": "Voice commands only - dictation is off",
              "muted": False}


def test_show_hide_and_quit_return_ok_and_put_their_op_on_the_wire_with_quit_waiting_for_the_process_to_exit():
    h, p, logs = make()
    check("show answers ok", h.show(CHIPS) is True)
    check("show op+chips on the wire",
          p.requests[0] == {"op": "show", "chips": CHIPS})
    check("hide answers ok", h.hide() is True)
    check("hide op on the wire", p.requests[1] == {"op": "hide"})
    check("alive before quit", h.alive() is True)
    h.quit()
    check("quit op on the wire", p.requests[2] == {"op": "quit"})
    check("quit waited for exit", p.waited)
    check("not alive after quit", h.alive() is False)


def test_the_confirm_panel_crosses_the_wire_unchanged_while_the_log_keeps_fixed_words_and_refusals_name_themselves():
    """The wire carries the panel dict unchanged; the log keeps fixed words."""
    panel = {"title": "Confirm", "action": "Click 'Empty Trash' (push button)",
             "target": "org.kde.dolphin", "gesture": 'say YES  or  say "empty trash"',
             "cancel": 'or any other words cancel it', "seconds": 10}
    h, p, logs = make()
    check("confirm answers ok", h.confirm(panel) is True)
    check("confirm op+panel on the wire",
          p.requests[0] == {"op": "confirm", "panel": panel})
    check("confirm_off sends a null panel", h.confirm_off() is True)
    check("the down request is on the wire",
          p.requests[1] == {"op": "confirm", "panel": None})
    joined = " | ".join(logs)
    check("the panel's strings never reach the log",
          "Trash" not in joined and "YES" not in joined)
    check("the confirm log lines are fixed words",
          any("overlay confirm shown" in m for m in logs)
          and any("overlay confirm hidden" in m for m in logs))
    dead = make(responder=lambda req: "{\"ok\":false,\"error\":\"no screen\"}\n")
    h2, _p2, logs2 = dead
    check("a refused panel is False", h2.confirm(panel) is False)
    check("the refusal is named", any("no screen" in m for m in logs2))
    check("a refused panel logs no shown line",
          not any("overlay confirm shown" in m for m in logs2))


def test_the_toast_card_crosses_the_wire_unchanged_while_the_log_names_it_by_heading():
    """The wire carries the card dict unchanged; a null card takes it down."""
    h, p, logs = make()
    check("show_toast answers ok", h.show_toast(TOAST_CARD) is True)
    check("toast op+card on the wire",
          p.requests[0] == {"op": "toast", "card": TOAST_CARD})
    check("hide_toast sends a null card", h.hide_toast() is True)
    check("the down request is on the wire",
          p.requests[1] == {"op": "toast", "card": None})
    one_line = {"heading": "Microphone off", "detail": None, "muted": True}
    check("a null-detail card answers ok", h.show_toast(one_line) is True)
    check("the null detail survives the wire",
          p.requests[2]["card"]["detail"] is None)
    joined = " | ".join(logs)
    check("the shown line names the card heading (static strings only)",
          any("overlay toast shown: Command mode" in m for m in logs))
    check("the card body stays off the log (heading names the card, "
          "the detail never echoes)",
          not any("Voice commands only" in m for m in logs))
    check("the toast log lines are fixed words",
          any("overlay toast hidden" in m for m in logs))


def test_a_refused_toast_returns_false_and_the_log_names_the_refusal_reason():
    h2, _p2, logs2 = make(
        responder=lambda req: "{\"ok\":false,\"error\":\"no screen\"}\n")
    check("a refused card is False", h2.show_toast(TOAST_CARD) is False)
    check("the refusal is named", any("no screen" in m for m in logs2))
    check("a refused card logs no shown line",
          not any("overlay toast shown" in m for m in logs2))


def test_a_hung_helper_times_the_toast_out_to_false_and_the_log_names_the_timeout():
    h3, _p3, logs3 = make(responder=lambda req: "")  # a hung helper
    check("a silent helper times the toast out to False",
          h3.show_toast(TOAST_CARD) is False)
    check("the timeout names itself",
          any("stopped answering" in m for m in logs3))


def test_show_toast_on_a_helper_that_died_before_the_request_returns_false_without_writing_to_stdin():
    h4, p4, _logs4 = make()
    p4.dead = True
    check("a dead helper answers False with no request",
          h4.show_toast(TOAST_CARD) is False and p4.requests == [])


def test_the_log_counts_chips_and_never_carries_their_labels():
    h, p, logs = make()
    h.show(CHIPS)
    text = " | ".join(logs)
    check("label never logged", "Save" not in text)
    check("count logged", "1 chips" in text)


def test_a_refused_request_returns_false_and_the_log_names_the_refusal_reason():
    h, p, logs = make(responder=lambda req: "{\"ok\":false,\"error\":\"no screen\"}\n")
    check("refusal is False", h.show(CHIPS) is False)
    check("refusal names itself", any("no screen" in m for m in logs))


def test_show_on_a_helper_that_died_before_the_request_returns_false_without_writing_to_stdin():
    h, p, logs = make()
    p.dead = True
    check("dead helper: show False", h.show(CHIPS) is False)
    check("dead helper logged nothing fake", p.requests == [])


def test_show_returns_false_and_logs_pipe_closed_when_stdin_raises_on_a_closed_pipe():
    h, p, logs = make()

    class Closed(_Stdin):
        def write(self, s):
            raise ValueError("I/O operation on closed file")

    p.stdin = Closed(p)
    check("closed pipe is False", h.show(CHIPS) is False)
    check("closed pipe logged", any("pipe closed" in m for m in logs))


def test_a_helper_that_never_answers_times_out_to_false_and_the_log_names_the_timeout():
    h, p, logs = make(responder=lambda req: "")  # answers nothing
    check("silence times out to False", h.show(CHIPS) is False)
    check("silence names itself", any("stopped answering" in m for m in logs))


def test_a_non_json_answer_is_treated_as_failure_and_named_in_the_log():
    h, p, logs = make(responder=lambda req: "hello\n")
    check("non-JSON is False", h.show(CHIPS) is False)
    check("non-JSON names itself", any("non-JSON" in m for m in logs))


def test_a_blank_line_before_the_answer_is_skipped_and_the_answer_is_kept():
    h, p, logs = make()
    p.responses = ["\n", "{\"ok\":true}\n"]
    check("blank line skipped, answer kept", h.show(CHIPS) is True)


def test_a_spawn_failure_makes_start_return_false_names_the_exception_in_the_log_and_leaves_show_returning_false():
    logs: list[str] = []

    def boom(argv, **k):
        raise OSError("no such python")

    h = OverlayHelper(python="py", script="s.py", popener=boom,
                      log=logs.append)
    check("start False on spawn failure", h.start() is False)
    check("failure names OSError", any("OSError" in m for m in logs))
    check("show on never-started is False", h.show(CHIPS) is False)


def test_the_default_overlay_helper_script_path_is_the_shipped_scripts_overlay_qt_file():
    h = OverlayHelper()
    check("default helper is scripts/overlay_qt.py",
          h.script.endswith("scripts/overlay_qt.py")
          and Path(h.script).name == "overlay_qt.py")


def test_every_suite_in_this_file_runs_under_a_single_pytest_entry_point():
    """pytest entry point: runs the whole script suite (import-time execution
    would make `pytest -x -q` report "no tests ran" and exit 5)."""
    for _test in (test_show_hide_and_quit_return_ok_and_put_their_op_on_the_wire_with_quit_waiting_for_the_process_to_exit,
                  test_the_confirm_panel_crosses_the_wire_unchanged_while_the_log_keeps_fixed_words_and_refusals_name_themselves,
                  test_the_toast_card_crosses_the_wire_unchanged_while_the_log_names_it_by_heading,
                  test_a_refused_toast_returns_false_and_the_log_names_the_refusal_reason,
                  test_a_hung_helper_times_the_toast_out_to_false_and_the_log_names_the_timeout,
                  test_show_toast_on_a_helper_that_died_before_the_request_returns_false_without_writing_to_stdin,
                  test_the_log_counts_chips_and_never_carries_their_labels,
                  test_a_refused_request_returns_false_and_the_log_names_the_refusal_reason,
                  test_show_on_a_helper_that_died_before_the_request_returns_false_without_writing_to_stdin,
                  test_show_returns_false_and_logs_pipe_closed_when_stdin_raises_on_a_closed_pipe,
                  test_a_helper_that_never_answers_times_out_to_false_and_the_log_names_the_timeout,
                  test_a_non_json_answer_is_treated_as_failure_and_named_in_the_log,
                  test_a_blank_line_before_the_answer_is_skipped_and_the_answer_is_kept,
                  test_a_spawn_failure_makes_start_return_false_names_the_exception_in_the_log_and_leaves_show_returning_false,
                  test_the_default_overlay_helper_script_path_is_the_shipped_scripts_overlay_qt_file):
        print(f"--- {_test.__name__}")
        _test()
    summary()


if __name__ == "__main__":
    test_every_suite_in_this_file_runs_under_a_single_pytest_entry_point()
