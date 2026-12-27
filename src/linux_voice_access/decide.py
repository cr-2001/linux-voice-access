"""decide.py — the words decision of the live pipeline.

One live VAD segment, or one finished transcript: this module answers
"which map command does this mean, if any — or is it text?". Pure decision:
no execution, no paste, no D-Bus, no logging. Every input is data — the
reality probes (overview open, hint dialogue up) arrive as zero-arg callables
called at the same points the rules always called them, so their cost stays
where it was designed to be. The daemon calls these functions and performs
the effects; a test or the corpus runner calls the same functions and reads
the verdict. The rules live here once.
"""

from __future__ import annotations

from typing import NamedTuple
from collections.abc import Callable

from . import hints
from .commandgate import CommandGate
from .grammar import Command, CommandMap, normalize

# The map entry that launches a Konsole window. Every other command — the
# overview toggle above all, and navigation — fires normally while the
# overview is open.
CONSOLE_LAUNCH = ("launch", "konsole")


def opens_new_console(cmd: Command) -> bool:
    return (cmd.action, cmd.target) == CONSOLE_LAUNCH


def click_verb(cmap: CommandMap) -> Command | None:
    """The map's `click` entry: the route a spoken number takes when
    it answers a disambiguation dialogue, so a number answered by voice runs
    the reviewed row — same action, target, tier ladder — never a hand-built
    command. None when the map has no click verb, which is also the case
    that made the dialogue impossible to open."""
    return next(
        (
            command
            for command in cmap.commands
            if command.action == "atspi" and command.target == "click" and command.args
        ),
        None,
    )


_FOCUS_PICK_CANCEL = frozenset({"cancel", "escape"})

# VS-87: the ceiling of a spoken repeat count. A count above it fires
# nothing and is refused with the reason on the report lane — never
# silently clamped, never pasted as words. The parse itself reaches no
# further than the number table (1..999); the ceiling is the SAFETY
# limit, deliberately below the parse limit.
REPEAT_COUNT_CEILING = 50

# The only word allowed after the count: "page down five times".
_TIMES_SUFFIX = " times"


def _trailing_count(tail: str) -> int | None:
    """The count part of a counted utterance, or None: the number table
    (hints.spoken_number — words or digits, 1..999) and optionally the
    word `times` after it. Nothing else counts; guessing is forbidden."""
    number = hints.spoken_number(tail)
    if number is not None:
        return number
    if tail.endswith(_TIMES_SUFFIX):
        return hints.spoken_number(tail[: -len(_TIMES_SUFFIX)])
    return None


def match_repeated_command(cmap: CommandMap, text: str) -> tuple[Command, int] | None:
    """(entry, count) when this utterance is a `repeatable` map phrase
    followed by a count — `up ten` -> (up, 10), `page down five times` ->
    (page down, 5), `up 10` -> (up, 10) — else None, the normal answer.

    This is NOT a replacement for match_command(): the caller routes exact
    and `args`-verb matches first, so this is consulted only on a whole-
    utterance miss and can never steal "move window to desktop two" (exact
    match) or "close window five" (the entry is not repeatable, so no
    count route exists for it). The LONGEST phrase-shaped head wins; the
    count parses through the single number table (VS-87 ruling 5), and the
    ceiling is NOT applied here — an over-ceiling count is still the count
    route, so the ladder can refuse it by name instead of dictating it."""
    key = normalize(text)
    if not key:
        return None
    tokens = key.split()
    for head_words in range(len(tokens) - 1, 0, -1):
        tail = " ".join(tokens[head_words:])
        count = _trailing_count(tail)
        if count is None:
            continue
        head = " ".join(tokens[:head_words])
        for command in cmap.commands:
            if command.repeatable and (head == command.say or head in command.aliases):
                return command, count
    return None


# The grid dialogue's words: `hide grid` is the map's own row and the
# pick card's own cancel words carry over unchanged — the vocabulary
# stays minimal (show grid, hide grid, nine numbers, cancel), mirroring
# the vendor grid the owner uses.
_GRID_DISMISS = frozenset({"hide grid", "cancel", "escape"})

# Overlay rows that replace the grid (owner's AC: a competing overlay
# command while the grid is up replaces it cleanly): the hint-chip rows.
# Everything else — map phrases and dictation alike — is swallowed while
# the grid is up, exactly like the pick card swallows.
_GRID_REPLACING_ATSPI_TARGETS = frozenset({"show_numbers", "show_names", "hide_numbers"})

# The map's click-family atspi targets and the button each fires on the
# grid (owner ruling 2026-12-26: grid clicks are intentional, chosen by
# the row spoken). The words never decide the button — the reviewed map
# row does — and `left click` shares `click`'s target, so it fires left.
_GRID_CLICK_BUTTONS = {"click": "left", "right_click": "right", "middle_click": "middle"}


def focus_verb(cmap: CommandMap) -> Command | None:
    """The map's `switch to` entry: the route a spoken number takes when it
    answers a focus pick card, so the number re-fires the reviewed
    verb row against the armed candidates — same shape as `click_verb`,
    None when the map has no such verb."""
    return next(
        (command for command in cmap.commands if command.action == "focus_window" and command.args),
        None,
    )


def is_transcription_class(speech: float, long_after: float) -> bool:
    """The transcription-class rule, in one place: a span of at
    least long_after seconds of speech is transcription-class — never a
    command candidate. Every consumer compares through this function:
    the end-of-speech hold (vad._pop_with_hold_and_merge) and
    the segment router below. Both
    arguments carry the caller's unit — seconds where the caller
    measured seconds, sample counts where it counted samples — and the
    comparison is the rule: no rounding, no margin."""
    return speech >= long_after


class SegmentDecision(NamedTuple):
    """One live segment from the worker loop: what the command lane makes of it."""

    route: str  # "command" | "transcribe" | "skip"
    phrase: str | None = None  # the map phrase to deliver when route == "command"
    reason: str = ""  # "delivered" | "gate_wired_off" | "speech_mode"
    # | "gate_disabled" | "gate_miss"
    error: str = ""  # the raising exception's text when gate_disabled


def segment_route(
    gate: CommandGate | None,
    gate_match: Callable[[str], bool] | None,
    gctx_bytes: bytes | None,
    dur_s: float | None,
    long_after_s: float,
    overlap_delivered: bool = False,
) -> SegmentDecision:
    """The live-segment rules, in order:

    1. One utterance, one command: a rescue already delivered this exact
       audio (the caller computes the overlap for a word-class segment), so
       neither a gate re-match nor a text paste may follow.
    2. The gate runs only when both seams are wired and its engine has not
       raised this session (caller folds that into gctx/gate being None).
    3. Speech mode: the end-silence machine classified this much speech as
       transcription-class — the command lane does not accept it. A
       mid-sentence phrase whose restricted decode contains a map phrase
       must never route the whole segment (the live double-fire bug); the
       sentence is transcribed instead.
    4. A decode that raises permanently disables the gate for the session.
    5. Only a gate_match hit routes; anything else is transcribed.
    """
    if overlap_delivered:
        return SegmentDecision("skip", reason="delivered")
    if gate is None or gate_match is None or gctx_bytes is None:
        return SegmentDecision("transcribe", reason="gate_wired_off")
    if dur_s is not None and is_transcription_class(dur_s, long_after_s):
        return SegmentDecision("transcribe", reason="speech_mode")
    from .stt.engines import decode_pcm_int16_to_float

    try:
        gtxt = gate.routing_text(decode_pcm_int16_to_float(gctx_bytes), dur_s)
    except (RuntimeError, ValueError) as e:
        return SegmentDecision(
            "transcribe", reason="gate_disabled", error=f"{e.__class__.__name__}: {e}"
        )
    if gate_match(gtxt):
        return SegmentDecision("command", phrase=gtxt)
    return SegmentDecision("transcribe", reason="gate_miss")


class UtteranceDecision(NamedTuple):
    """One finished transcript: how the router answers it."""

    kind: str  # "mode" | "hotword" | "command" | "refuse" | "dictate"
    command: Command | None = None
    arg: str | None = None  # argument of an `args = true` verb entry
    repeat_count: int = 1  # dispatches the command asks for: N from a
    #               trailing count on a `repeatable` entry (VS-87),
    #               1 for every ordinary route
    mode: str | None = None  # switch target when kind == "mode"
    hotword: str | None = None  # wake/sleep target when kind == "hotword"
    demoted: Command | None = None  # phrase demoted by dictation mode
    declined: Command | None = None  # console entry declined by open overview
    hint_dismiss: bool = False  # dialogue chips were up and must come down
    focus_pick_cancel: bool = False  # the focus pick card is up and the
    # utterance was its cancel word: take the card down, fire nothing
    focus_pick_ignore: bool = False  # the focus pick card is up and the
    # utterance is neither a shown number nor cancel: swallow it, card stays
    grid_cancel: bool = False  # the voice-mouse grid is up and the
    # utterance dismisses it ("hide grid"/"cancel"/"escape"): zones come
    # down, pointer restored, nothing fires
    grid_drill: int = 0  # the grid is up and the utterance is a shown
    # zone number (1..9): drill one level and hover — never a button
    grid_click: int = 0  # the grid is up and the utterance is the map's
    # click family naming a shown number (1..9): grid.py acts at that
    # zone's center at the CURRENT level with grid_button's button
    grid_button: str = ""  # "left" | "right" | "middle" for grid_click,
    # taken from the matched row's target — never from the words
    grid_ignore: bool = False  # the grid is up and the utterance is
    # none of the above: swallow it, the grid stays (the pick rule)
    grid_replace: bool = False  # the grid is up and the utterance is a
    # competing overlay row: take the grid down cleanly, then route it
    overview_open: bool | None = None  # deferred probe outcome (None: not
    # probed — dictation may still need it)
    reason: str = ""


def utterance_route(
    text: str,
    cmap: CommandMap,
    router_mode: str | None,
    *,
    overview_open: Callable[[], bool] = lambda: False,
    hint_dialogue_open: Callable[[], bool] = lambda: False,
    focus_pick_size: Callable[[], int] = lambda: 0,
    grid_zone_count: Callable[[], int] = lambda: 0,
) -> UtteranceDecision:
    """The router rules for a transcript, in order:

    1. A mapped `action = "mode"` phrase is the reserved switch: recognized
       from every mode and never passed through as text (the daemon checks
       the target is a real mode, then applies it). A mapped
       `action = "hotword"` phrase (wake/sleep) is the same kind of
       reserved daemon-owned switch.
    2. Dictation mode: the router is off — even a reviewed map phrase is
       words now; the phrase is demoted (reported) and the utterance keeps
       its heard words.
    3. A console launch while the overview is open is declined (reported)
       and falls through as text, so the overview's search field receives
       the utterance as heard, not the gate's phrase-substituted near-string.
       The probe runs only for this one command.
    4. Argument capture: an `args = true` entry is a verb, so "click save
       as" is a command whose argument is "save as" — only after the exact
       match missed (that ordering keeps a static phrase on top). Count
       capture follows the same ordering: an entry flagged `repeatable`
       also answers "<phrase> <number>" and "<phrase> <number> times"
       ("up ten" is the `up` entry with count 10) only after both misses,
       and a count above REPEAT_COUNT_CEILING is a refusal — it fires
       nothing and is refused by name, never clamped, never dictated.
    5. The voice-mouse grid: while it is up the dialogue owns the
       utterance — a whole-transcript number word within the nine zones
       drills one level and hovers the pointer there (never a button;
       that is grid.py's arithmetic, not the router's), the map's click
       family naming a shown number (`click`/`left click`/`right click`/
       `middle click <n>`) acts grid-internally at that zone's center
       with the row's button (it never reaches the element ladder),
       "hide grid"/"cancel"/"escape" dismiss it,
       `show numbers`/`show names`/`hide numbers` replace it cleanly (the
       decision carries the command so the normal route runs after the
       teardown), and every other utterance is swallowed (the grid stays
       up; only the reserved mode/hotword switches above still reach
       through — like the confirmation arm, a mode switch ends the
       session daemon-side).
    6. The focus pick card: while it is up the dialogue owns the
       utterance — a whole-transcript number word within the shown range
       answers it through the map's own focus verb row, "cancel"/"escape"
       take the card down and fire nothing, and anything else is swallowed
       (the card stays up; only the reserved mode/hotword switches above
       still reach through).
    7. The disambiguation dialogue: while its chips are up, a
       whole-transcript number word answers it through the map's own click
       row; any other utterance takes the chips down first and routes as if
       no dialogue existed.
    8. Miss: command mode logs only — never typed, never pasted (the
       hands-free safety mode); otherwise the utterance is dictation.
    """
    cmd = cmap.match_command(text)
    if cmd is not None and cmd.action == "mode":
        return UtteranceDecision("mode", command=cmd, mode=cmd.target)
    if cmd is not None and cmd.action == "hotword":
        return UtteranceDecision("hotword", command=cmd, hotword=cmd.target)
    demoted = None
    if cmd is not None and router_mode == "dictation":
        demoted = cmd
        cmd = None
    declined = None
    overview_is_open: bool | None = None
    if cmd is not None and opens_new_console(cmd):
        overview_is_open = overview_open()
        if overview_is_open:
            declined = cmd
            cmd = None
    arg: str | None = None
    repeat_count = 1
    over_ceiling = 0
    if cmd is None and router_mode != "dictation":
        prefixed = cmap.match_prefixed_command(text)
        if prefixed is not None:
            cmd, arg = prefixed
    if cmd is None and router_mode != "dictation":
        # Count capture (rule 4): only a whole-utterance miss reaches it,
        # and only a `repeatable` entry can answer it. An over-ceiling
        # count stays the count route — the refusal below reports it by
        # name instead of letting it fall through as dictation.
        repeated = match_repeated_command(cmap, text)
        if repeated is not None:
            cmd, parsed_count = repeated
            if parsed_count > REPEAT_COUNT_CEILING:
                cmd = None
                over_ceiling = parsed_count
            else:
                repeat_count = parsed_count
    grid_zones = grid_zone_count()
    if grid_zones > 0:
        # The grid dialogue owns the utterance (rule 5): a shown number
        # drills, the cancel words dismiss, the hint-chip rows replace it
        # cleanly — and everything else is swallowed, because a stray
        # word must neither fire a command nor paste while zones wait
        # for their number (the pick card's rule, one swallow point).
        words = normalize(text)
        if words in _GRID_DISMISS:
            return UtteranceDecision("grid", grid_cancel=True, reason="grid dismissed")
        num = hints.spoken_number(words)
        if num is not None and 1 <= num <= grid_zones:
            return UtteranceDecision("grid", grid_drill=num, reason="grid drill")
        if (
            cmd is not None
            and cmd.action == "atspi"
            and cmd.target in _GRID_CLICK_BUTTONS
            and arg
        ):
            # The click family names a zone: it acts inside the grid at
            # that zone's center, and NEVER dismisses-and-routes to the
            # element ladder (the swallow extended to the whole family).
            # A name instead of a shown number is no grid act: it falls
            # through to the swallow below, the grid stays up.
            num = hints.spoken_number(arg)
            if num is not None and 1 <= num <= grid_zones:
                return UtteranceDecision(
                    "grid",
                    grid_click=num,
                    grid_button=_GRID_CLICK_BUTTONS[cmd.target],
                    reason="grid click",
                )
        if cmd is not None and (
            cmd.action == "grid"
            or (cmd.action == "atspi" and cmd.target in _GRID_REPLACING_ATSPI_TARGETS)
        ):
            return UtteranceDecision(
                "grid", grid_replace=True, command=cmd, arg=arg, reason="grid replaced"
            )
        return UtteranceDecision(
            "grid", grid_ignore=True, reason="grid open — not a shown number or cancel"
        )
    hint_dismiss = False
    focus_answered = False
    pick_size = focus_pick_size()
    if pick_size > 0:
        # The card's prompt is a number or cancel: like the chips only a
        # whole-transcript number word answers it (and only within the
        # shown range), the answer re-fires the reviewed verb row, and
        # every other utterance is swallowed instead of routed — a stray
        # word must neither fire a command nor paste while the dialogue
        # waits for its number.
        words = normalize(text)
        if words in _FOCUS_PICK_CANCEL:
            return UtteranceDecision(
                "focus_pick", focus_pick_cancel=True, reason="focus pick cancelled"
            )
        num = hints.spoken_number(words)
        verb = focus_verb(cmap) if num is not None and 1 <= num <= pick_size else None
        if verb is None:
            return UtteranceDecision(
                "focus_pick",
                focus_pick_ignore=True,
                reason="focus pick open — not a shown number or cancel",
            )
        cmd, arg = verb, str(num)
        focus_answered = True
    if hint_dialogue_open() and not focus_answered:
        answered = (
            cmd is not None
            and cmd.action == "atspi"
            and cmd.target == "click"
            and arg is not None
            and hints.spoken_number(arg) is not None
        )
        if not answered:
            num = hints.spoken_number(normalize(text))
            verb = click_verb(cmap) if num is not None else None
            if verb is None:
                hint_dismiss = True
            else:
                cmd, arg = verb, str(num)
    if cmd is None:
        if over_ceiling:
            # Ruling 4: a count above the ceiling is refused, reported as
            # the counted command it is — in EVERY router mode except
            # dictation (already excluded above), so "up sixty" is never
            # pasted as words and never clamped to fifty.
            return UtteranceDecision(
                "refuse",
                demoted=demoted,
                declined=declined,
                hint_dismiss=hint_dismiss,
                overview_open=overview_is_open,
                reason=(
                    f"repeat count {over_ceiling} exceeds the "
                    f"{REPEAT_COUNT_CEILING}-time ceiling"
                ),
            )
        if router_mode == "command":
            return UtteranceDecision(
                "refuse",
                demoted=demoted,
                declined=declined,
                hint_dismiss=hint_dismiss,
                overview_open=overview_is_open,
                reason="command mode",
            )
        return UtteranceDecision(
            "dictate",
            demoted=demoted,
            declined=declined,
            hint_dismiss=hint_dismiss,
            overview_open=overview_is_open,
        )
    return UtteranceDecision(
        "command",
        command=cmd,
        arg=arg,
        repeat_count=repeat_count,
        demoted=demoted,
        declined=declined,
        hint_dismiss=hint_dismiss,
        overview_open=overview_is_open,
    )
