"""AST style gate for the WRITING.md naming rules (VS-110 W5).

WHAT: three checks over src/, scripts/ and tests/, run by the ordinary unit
suite (no run_tests.sh wiring needed):
  1. N3 type-tag suffixes (id_to_name_dict) - hard zero, with a documented
     vocabulary whitelist for names where the tail is a real phrase
     (allow_list, state_set, sine_bytes, is_set...).
  2. N2 short names (< 3 chars) - ratchet: new violations fail, the frozen
     legacy ledger in tests/style-naming-baseline.json may only shrink.
     Ledger keys are (file, name) with an occurrence count, so editing a
     file above a ledger entry never re-anchors anything.
  3. Redundant local annotations (`x: int = 5`, `hub: Hub = Hub()`) - hard
     zero; pyright has no such rule (probed), so this file locks the ruling.
REGENERATE LEDGER: `python tests/test_style.py --write-baseline` after
deliberately accepting names; the diff of the ledger is the review surface.
"""

from __future__ import annotations

import argparse
import ast
import collections
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCANS = ("src", "scripts", "tests")
BASELINE = ROOT / "tests" / "style-naming-baseline.json"

# N3: a name may not end in a container/type word used as a tag.
BANNED_SUFFIXES = ("_dict", "_set", "_list", "_tuple", "_str", "_int", "_float", "_bool")
# Whitelist: the tail is load-bearing prose or a domain term, not a tag.
N3_VOCABULARY = {
    "state_set",  # AT-SPI domain term: an accessibility state set
    "tab_list",  # AT-SPI domain term: the tab-list widget (ROLE_TAB_LIST)
    "bit_set",  # verb phrase ("every editable bit is set")
    "allow_list",  # "allowlist" is one concept, not a list of allow
    "is_set",  # verb phrase ("the bit is set")
    "as_int",
    "as_float",  # converter verb phrases ("the value as int")
    "to_float",  # sample-format conversion (pcm int16 -> float)
}

# N2 ratchet exemptions: `_` is the discard, `e` the exception bind the whole
# repo uses, one-letter loop indices are allowed where N2 allows them by hand.
N2_EXEMPT = {"_", "__", "e"}

# Annotation lock: annotation equals the obvious type of the literal/ctor RHS.
_ANNOT_BUILTINS = {"int", "float", "str", "bool", "bytes", "complex"}
_CONTAINER_ANNOT = {"list": ast.List, "dict": ast.Dict, "set": ast.Set, "tuple": ast.Tuple}


def _python_files():
    for root in SCANS:
        for path in (ROOT / root).rglob("*.py"):
            if path.resolve() != pathlib.Path(__file__).resolve():
                yield path


def _store_names(tree: ast.AST):
    """(lineno, name) for every binding the N2 ratchet watches."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            yield node.lineno, node.id
        elif isinstance(node, ast.arg):
            yield node.lineno, node.arg
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node.lineno, node.name
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            yield node.lineno, node.attr


def _annotation_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    return None


def _redundant_annotation_name(node: ast.AnnAssign) -> str | None:
    """The target name when the annotation restates the obvious RHS type."""
    if node.value is None or not isinstance(node.target, ast.Name):
        return None
    ann = _annotation_name(node.annotation)
    if ann is None:
        return None
    value = node.value
    if isinstance(value, ast.Constant) and isinstance(value.value, (int, float, str, bytes)):
        # bool is a subclass of int: only the exact builtin name matches.
        return node.target.id if ann == type(value.value).__name__ else None
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == ann:
        # x: Hub = Hub() (or x: int = int()) restates the type.
        return node.target.id if ann in _ANNOT_BUILTINS or ann[0].isupper() else None
    container = _CONTAINER_ANNOT.get(ann)
    if container is not None and isinstance(value, container):
        return node.target.id
    return None


def _findings():
    n3, short, redundant = [], [], []
    for path in _python_files():
        rel = str(path.relative_to(ROOT))
        tree = ast.parse(path.read_text())
        for lineno, name in _store_names(tree):
            if name.endswith(BANNED_SUFFIXES) and not any(word in name for word in N3_VOCABULARY):
                n3.append((rel, lineno, name))
            if len(name) < 3 and name not in N2_EXEMPT:
                short.append((rel, lineno, name))
        parents: dict[int, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[id(child)] = node
        for node in ast.walk(tree):
            if not (isinstance(node, ast.AnnAssign) and _redundant_annotation_name(node)):
                continue
            # Function-body only: class-body AnnAssign are NamedTuple/dataclass
            # fields and module constants keep their declared types by policy.
            has_fn = has_class = False
            cur: ast.AST | None = node
            while (cur := parents.get(id(cur))) is not None:
                if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    has_fn = True
                if isinstance(cur, ast.ClassDef):
                    has_class = True
            if has_fn and not has_class:
                redundant.append((rel, node.lineno, node.target.id))
    return n3, short, redundant


def test_n3_no_type_tag_suffixes():
    n3, _, _ = _findings()
    assert not n3, "N3 type-tag names:\n" + "\n".join(f"  {f}:{lineno} {n}" for f, lineno, n in n3)


def test_n2_short_names_ratchet():
    _, short, _ = _findings()
    legacy: dict[str, int] = {}
    if BASELINE.exists():
        legacy = json.loads(BASELINE.read_text())["entries"]
    counts = collections.Counter((rel, name) for rel, _, name in short)
    grew = [
        f"  {rel}::{name} x{got} (ledger {legacy.get(f'{rel}::{name}', 0)}) at "
        + ",".join(str(lineno) for rel2, lineno, name2 in short if (rel2, name2) == (rel, name))
        for (rel, name), got in sorted(counts.items())
        if got > legacy.get(f"{rel}::{name}", 0)
    ]
    assert not grew, (
        f"N2: {len(grew)} short-name sites above the ledger (ledger holds "
        f"{sum(legacy.values())} in {len(legacy)} keys):\n" + "\n".join(grew)
    )


def test_no_redundant_local_annotations():
    _, _, redundant = _findings()
    assert not redundant, (
        "redundant annotations (drop them; the value types the name):\n"
        + "\n".join(f"  {f}:{lineno} {n}" for f, lineno, n in redundant)
    )


def _write_baseline() -> None:
    _, short, _ = _findings()
    counts = collections.Counter(f"{rel}::{name}" for rel, _, name in short)
    payload = {
        "note": (
            "N2 ratchet ledger (WRITING.md N2): short-name occurrences that"
            " predate the gate (VS-110 W5), keyed file::name -> count; line"
            " moves never re-anchor it. Counts may only shrink; regenerate"
            " with `python tests/test_style.py --write-baseline` after renames."
        ),
        "entries": dict(sorted(counts.items())),
        "total": sum(counts.values()),
    }
    BASELINE.write_text(json.dumps(payload, indent=0) + "\n")
    print(
        f"style baseline written: {payload['total']} short-name occurrences in {len(counts)} keys"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AST style gate ledger (VS-110 W5)")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args()
    if args.write_baseline:
        _write_baseline()
    else:
        raise SystemExit("usage: python tests/test_style.py --write-baseline")
