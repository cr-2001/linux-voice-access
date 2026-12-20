#!/usr/bin/env python
"""The generated command reference page, checked against the map.

Run: python tests/test_command_reference.py (no network, no live host).
Pins docs/manual/commands.md to grammar/commands.toml: a regenerated
page must equal the committed bytes, every phrase must appear on the
page, and the README category table may only example real phrases.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import generate_command_reference

REPO = Path(__file__).resolve().parents[1]
MAP_PATH = REPO / "grammar" / "commands.toml"
PAGE_PATH = REPO / "docs" / "manual" / "commands.md"
README_PATH = REPO / "README.md"

BACKTICK_PHRASE = re.compile(r"`([^`]+)`")
CATEGORY_TABLE_HEADER = "| Category | Say, for example | What happens |"


def map_entries() -> list[dict[str, Any]]:
    """The map's command rows, in file order, as parsed TOML tables."""
    parsed = tomllib.loads(MAP_PATH.read_text(encoding="utf-8"))
    return parsed["command"]


def category_table_example_phrases(readme_text: str) -> list[str]:
    """Backticked phrases in the README table's example column."""
    examples: list[str] = []
    in_table = False
    for line in readme_text.splitlines():
        if line == CATEGORY_TABLE_HEADER:
            in_table = True
            continue
        if not in_table:
            continue
        if not line.startswith("|"):
            break
        if set(line) <= set("|- "):
            continue
        cells = line.split("|")
        examples.extend(BACKTICK_PHRASE.findall(cells[2]))
    return examples


def test_committed_command_reference_matches_a_fresh_regeneration() -> None:
    fresh_page = generate_command_reference.render_reference(
        MAP_PATH.read_text(encoding="utf-8")
    )
    committed_page = PAGE_PATH.read_bytes()
    assert fresh_page.encode("utf-8") == committed_page, (
        "docs/manual/commands.md is stale; regenerate it with "
        "python3 scripts/generate_command_reference.py"
    )


def test_every_command_phrase_in_the_map_is_rendered_on_the_page() -> None:
    page = PAGE_PATH.read_text(encoding="utf-8")
    for entry in map_entries():
        phrases = [entry["say"], *entry.get("also", [])]
        for phrase in phrases:
            assert f"`{phrase}`" in page, f"phrase `{phrase}` is missing from the page"


def test_readme_category_table_examples_are_all_real_phrases() -> None:
    exact_phrases: set[str] = set()
    phrases_taking_arguments: list[str] = []
    for entry in map_entries():
        exact_phrases.add(entry["say"])
        exact_phrases.update(entry.get("also", []))
        if entry.get("args"):
            phrases_taking_arguments.append(entry["say"])
    examples = category_table_example_phrases(README_PATH.read_text(encoding="utf-8"))
    assert examples, "the README category table was found and has examples"
    for example in examples:
        is_map_phrase = example in exact_phrases
        is_phrase_with_argument = any(
            example.startswith(verb + " ") for verb in phrases_taking_arguments
        )
        assert is_map_phrase or is_phrase_with_argument, (
            f"README example `{example}` matches no phrase in the command map"
        )
