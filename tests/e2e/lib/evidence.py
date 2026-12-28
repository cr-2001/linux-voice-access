"""Machine-evidence parsing for inject-based e2e tests — shared, scenario-
neutral.

Both-flows doctrine (every inject-based leg, every stack): an activation-
driven gate verdict can lose the freshness race — the KWin identity push
lands after the gate's read — and UNKNOWN now ARMS instead of refusing.
So a leg that expects a PASTE ends its phrase file with the confirm YES:
with no arm it is an ordinary short dictation the app-side reader
tolerates, with an arm it answers it and the phrase pastes once (arm +
FIRED + one paste line is the evidence). A leg that expects a REFUSAL
gets no YES: an armed refusal must end CANCELLED at injector exit —
nothing fired, nothing pasted — which the leg asserts either way.
"""

from __future__ import annotations

import re

CONFIRM_YES = "yes"  # linux_voice_access.confirm.YES — the utterance that answers an arm


class InjectEvidence:
    """Machine-evidence view of one finished injector run (any handle with
    `.events`, `.stderr_lines(pattern)` and `.g_of(index)` — the kit's
    `Inject` and the pytest cells' runner both qualify). Parsing only:
    what an answer means (a refusal required here, a paste required
    there) is the test's policy."""

    def __init__(self, inj) -> None:
        self.inj = inj

    def verdict_of(self, phrases: list[str]) -> str:
        """The `g` tag of the MEASURED utterance: the last spoken phrase,
        discounting a trailing CONFIRM_YES (it answers an arm; without an
        arm it is an ordinary short dictation, not the measurement)."""
        asked = bool(phrases) and phrases[-1].strip() == CONFIRM_YES
        spoken = sum(1 for phrase in phrases if phrase.strip())
        return self.inj.g_of(spoken - 1 if asked else spoken)

    def deliver(self, verdict: str) -> dict | None:
        return self.inj.deliver(verdict)

    def route(self, verdict: str) -> str:
        event = self.deliver(verdict)
        return str(event.get("route")) if event else ""

    def reason(self, verdict: str) -> str:
        event = self.deliver(verdict)
        return str(event.get("reason") or "") if event else ""

    @property
    def refusals(self) -> list[str]:
        return self.inj.stderr_lines(r"NOT pasted — paste gate")

    @property
    def pastes(self) -> list[str]:
        return self.inj.stderr_lines(r"pasted \d+ chars")

    def pastes_of_length(self, char_count: int) -> list[str]:
        return [line for line in self.pastes if f"{char_count} chars" in line]

    def armed(self, kind: str, verdict: str) -> list[dict]:
        return [
            event
            for event in self.inj.events
            if event.get("ev") == "confirm"
            and event.get("outcome") == "ARMED"
            and event.get("kind") == kind
            and event.get("g") == verdict
        ]

    def fired(self, kind: str) -> list[dict]:
        return [
            event
            for event in self.inj.events
            if event.get("ev") == "confirm"
            and event.get("outcome") == "FIRED"
            and event.get("kind") == kind
        ]

    def lines_matching(self, pattern: str) -> list[str]:
        """Lines of BOTH streams of the run matching a regex: the injector
        prints its own self-report to stdout while the daemon's visible
        gate lines go to stderr, so an oracle quoting either searches
        both."""
        matcher = re.compile(pattern)
        return [
            line.strip()
            for stream in (self.inj.stdout, self.inj.stderr)
            for line in stream.splitlines()
            if matcher.search(line)
        ]
