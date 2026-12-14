#!/usr/bin/env python3
"""tests/bench/sidecar.py - the one reader/writer pair for paired
expectation files (TOML, owner ruling 2026-12-14: human-readable like
grammar/commands.toml, stdlib-readable via tomllib).

Schema (fixed field order, written deterministically):
  audio, description, tags, script_ref, sha256?, script?, then one
  [[expected]] table per utterance: text?, result, how?, defect?,
  start_s?, end_s?. Unset optional fields are omitted, so a fresh stub
  reads cleanly and align.py fills in what recording measured. `defect`
  is the owner's annotation of a recording blemish (a misread, a
  stumble): the result then records what the AUDIO contains, and the
  defect says why that differs from the sheet. Read -> write round
  trips preserve it; make_scripts.py does not regenerate a sidecar that
  carries measured times.
"""
from __future__ import annotations

import tomllib
from pathlib import Path


def _str(value: str) -> str:
    """One-line basic TOML string with the minimal escaping."""
    out = value.replace("\\", "\\\\").replace('"', '\\"')
    for ctrl, esc in (("\n", "\\n"), ("\t", "\\t"), ("\r", "\\r")):
        out = out.replace(ctrl, esc)
    return f'"{out}"'


def write_sidecar(path: Path, doc: dict) -> None:
    """Deterministic TOML: same dict, same bytes."""
    lines = [f"audio = {_str(doc['audio'])}",
             f"description = {_str(doc['description'])}",
             "tags = [" + ", ".join(_str(t) for t in doc["tags"]) + "]",
             f"script_ref = {_str(doc['script_ref'])}"]
    if doc.get("sha256"):
        lines.append(f"sha256 = {_str(doc['sha256'])}")
    script = doc.get("script") or []
    if isinstance(script, str):
        # tomllib returns a multiline block as one string; the writer wants
        # lines so a read -> write round trip keeps the file stable.
        script = script.splitlines()
    if script:
        assert not any("'''" in ln for ln in script), "literal block guard"
        lines.append("script = '''\n" + "\n".join(script) + "\n'''")
    elif "script" in doc:
        lines.append("script = []")
    for ent in doc["expected"]:
        lines.append("")
        lines.append("[[expected]]")
        if ent.get("text") is not None:
            lines.append(f"text = {_str(ent['text'])}")
        lines.append(f"result = {_str(ent['result'])}")
        if ent.get("how"):
            lines.append(f"how = {_str(ent['how'])}")
        if ent.get("defect"):
            lines.append(f"defect = {_str(ent['defect'])}")
        for key in ("start_s", "end_s"):
            if ent.get(key) is not None:
                lines.append(f"{key} = {ent[key]!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def read_sidecar(path: Path) -> dict:
    """The paired file as a dict, with the optional fields defaulted so
    callers can rely on every key existing."""
    doc = tomllib.loads(path.read_text())
    doc.setdefault("script", [])
    doc.setdefault("sha256", None)
    doc.setdefault("expected", [])  # ambient takes expect NOTHING at all
    for ent in doc["expected"]:
        for key in ("text", "how", "defect", "start_s", "end_s"):
            ent.setdefault(key, None)
    return doc
