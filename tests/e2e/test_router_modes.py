"""The three voice-switched router modes on a real desktop — pytest e2e.

The reserved phrases "command mode", "dictation mode" and "default mode"
change what the router does with every later utterance, at the deliver
seam both stacks share. Kate is the witness app: each item states its
posture, speaks its switch plus its one test utterance, and reads the
saved document exactly once — what landed there is what the mode did,
and the switch phrases themselves never pass through as text.
"""

from __future__ import annotations

import pytest

from e2e.lib import guest as guest_mod
from e2e.lib import kit
from e2e.lib.evidence import InjectEvidence
from e2e.lib.focus_ops import send_chord

pytestmark = pytest.mark.e2e

KATE_FILE = "/home/tester/e2e-router-modes-kate.txt"
KATE_BASE = "e2e-router-modes-kate.txt"  # the title anchor: only this document's window
SEED = "SEED"
COMMAND_MODE = "command mode"
DICTATION_MODE = "dictation mode"
DEFAULT_MODE = "default mode"
PAGE_DOWN = "page down"  # a map hit: fires in default mode, becomes words in dictation
FOX = "the quick brown fox"  # an ordinary sentence: refused in command mode, pasted in default
HELLO = "hello from the pilot"


@pytest.fixture(scope="module")
def witness(ctx, desktop) -> None:
    """The Kate document every item reads back exactly once. The Xwayland
    Video Bridge is masked first: its placeholder window can win
    activation, and then dictations land on the bridge instead of the
    witness."""
    ctx.g.sh_try(
        "systemctl --user mask --now 'app-org.kde.xwaylandvideobridge@*' 2>/dev/null; "
        "pkill -f xwaylandvideobridge; true"
    )
    ctx.g.sh(f"printf '{SEED}\\n' > {KATE_FILE}")
    ctx.fixture.kate_window(KATE_FILE)


def set_posture(ctx) -> None:
    """The posture every item measures on, stated PER ITEM so no item can
    inherit another's config: the paste gate off — no item here measures
    the gate, the router verdict is the subject — so dictations paste
    without an editability probe."""
    guest_mod.set_config_keys(ctx.g, ctx.log, "exec", 'paste_gate = "off"\n', ("paste_gate",))


async def focus_witness(ctx) -> None:
    """The witness window owns the seat before any phrase is spoken; the
    title anchor is this document's own file name, never the bare word
    kate, so the save below can only hit this document."""
    ctx.fixture.focus_window(rf"(?i){KATE_BASE}")
    landed, active = await kit.active_wait(ctx, rf"(?i){KATE_BASE}", 12.0)
    assert landed, f"the witness window never became the active window: {active!r}"
    # Park the caret at the buffer end: a fresh document opens with the
    # caret at position 0, and a dictation must land AFTER the seed,
    # never before it.
    send_chord(ctx, "ctrl+End")


async def witness_document(ctx, want: str) -> str:
    """Ctrl+S the witness and return the saved file — the document's one
    read for this item, after the awaited write lands."""
    await kit.save_kate(ctx, KATE_FILE, want)
    return kit.guest_cat(ctx, KATE_FILE)


async def test_command_mode_refuses_an_unmatched_utterance_loudly_without_touching_the_document(
    ctx, desktop, witness
):
    """"command mode" flips the router, and an unmatched sentence is then
    refused by name: the deliver row carries the refusal verdict, one
    visible line says it out loud, and the witness document still holds
    nothing but its seed."""
    set_posture(ctx)
    await focus_witness(ctx)
    inj = await kit.inject(ctx, [COMMAND_MODE, FOX])
    switch = inj.deliver(inj.g_of(1)) or {}
    assert switch.get("route") == "router_mode" and switch.get("target") == "command", (
        f"{inj.tag}: the mode switch read {kit.truncate(switch)}"
    )
    miss = inj.deliver(inj.g_of(2)) or {}
    assert miss.get("route") == "dictate_refused" and miss.get("reason") == COMMAND_MODE, (
        f"{inj.tag}: an unmatched utterance in command mode read {kit.truncate(miss)}"
    )
    loud = InjectEvidence(inj).lines_matching(r"NOT dictated — command mode")
    assert len(loud) == 1, (
        f"{inj.tag}: the refusal must be said once, out loud — got {loud}"
    )
    text = await witness_document(ctx, SEED)
    assert text.strip() == SEED, (
        f"the command-mode refusal left words in the document: {text.strip()[:160]!r}"
    )


async def test_dictation_mode_turns_a_command_phrase_into_plain_words_in_the_document(
    ctx, desktop, witness
):
    """In dictation mode the very phrase that fires as a command elsewhere
    becomes words: the map phrase routes router_off then paste, and the
    witness gains the literal words exactly once."""
    set_posture(ctx)
    await focus_witness(ctx)
    inj = await kit.inject(ctx, [DICTATION_MODE, PAGE_DOWN])
    switch = inj.deliver(inj.g_of(1)) or {}
    assert switch.get("route") == "router_mode" and switch.get("target") == "dictation", (
        f"{inj.tag}: the mode switch read {kit.truncate(switch)}"
    )
    assert inj.routes(inj.g_of(2)) == ["router_off", "paste"], (
        f"{inj.tag}: the map phrase did not become words: routes={inj.routes(inj.g_of(2))}"
    )
    text = await witness_document(ctx, PAGE_DOWN)
    lowered = text.lower()
    assert lowered.count(PAGE_DOWN) == 1 and lowered.startswith(SEED.lower()), (
        f"the dictated words must land exactly once after the seed: {text.strip()[:160]!r}"
    )


async def test_default_mode_pastes_the_dictation_and_no_mode_words_reach_the_document(
    ctx, desktop, witness
):
    """Back in default mode an ordinary sentence pastes again, and after
    all three switches the document carries this item's landing while
    none of the switch phrases ever passed through as text."""
    set_posture(ctx)
    await focus_witness(ctx)
    inj = await kit.inject(ctx, [DEFAULT_MODE, HELLO])
    switch = inj.deliver(inj.g_of(1)) or {}
    assert switch.get("route") == "router_mode" and switch.get("target") == "default", (
        f"{inj.tag}: the mode switch read {kit.truncate(switch)}"
    )
    assert inj.routes(inj.g_of(2)) == ["paste"], (
        f"{inj.tag}: the default-mode miss did not paste: routes={inj.routes(inj.g_of(2))}"
    )
    text = await witness_document(ctx, HELLO)
    lowered = text.lower()
    assert lowered.count(HELLO) == 1 and lowered.startswith(SEED.lower()), (
        f"the default-mode dictation must land exactly once: {text.strip()[:160]!r}"
    )
    assert "mode" not in lowered, (
        f"a switch phrase passed through as text: {text.strip()[:160]!r}"
    )
