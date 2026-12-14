#!/usr/bin/env python3
"""tests/bench/make_scripts.py - generate the VS-95 recording system.

Design (owner ruling 2026-12-14): every recording is one audio file plus one
sidecar file saying what the pipeline must produce from it - a list of
expected utterances, each with its words, whether it must fire a command or
stay text, and (after alignment) its start/stop seconds. The runner replays
each recording and compares. There are no test "modes": silence, dictation,
commands and traps are all just different contents of the same list.
Sidecars with no start/stop times yet (fresh recordings) are checked for
words and routing only until align.py fills the times in.

Outputs, all deterministic from the inputs (grammar bytes seed the shuffle):
  recordings/sheets/*.md       printable recording scripts for the owner
  recordings/expected/<id>.json  sidecars for the owner's future takes
  sidecars beside every tracked legacy clip in tests/audio/

Run:  <venv>/bin/python tests/bench/make_scripts.py   (stdlib only)
"""
from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
AUDIO = REPO / "tests" / "audio"
RECORDINGS = AUDIO / "recordings"
SHEETS = RECORDINGS / "sheets"
EXPECTED = RECORDINGS / "expected"
CORPUS = AUDIO / "corpus"
GRAMMAR = REPO / "grammar" / "commands.toml"

TAKES_READTHROUGH = 1
REPEATS_LOUD = 5
GAPS_MS = (200, 400, 800)
MAX_TRAPS = 5
PAIRS = [("up", "down"), ("left", "right"),
         ("page up", "page down"), ("volume up", "volume down")]
AMBIENT = [("quiet-room-300s", 300, "sit normally silent; leave the room if you must"),
           ("typing-180s", 180, "type at your desk as you normally work"),
           ("tv-fan-180s", 180, "tv or fan noise at comfortable room volume")]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def norm(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9 ]+", "", text.lower()).split()


def entry(text: str | None, result: str,
          start: float | None = None, end: float | None = None) -> dict:
    """One expected utterance. result: 'command <phrase>', 'text', or 'none'."""
    return {"text": text, "result": result, "start_s": start, "end_s": end}


def write_sidecar(path: Path, wav: Path, tags: list[str],
                  script_ref: str, expected: list[dict]) -> None:
    """One recording = one sidecar. Idempotent: same inputs, same bytes."""
    doc = {"audio": wav.name,
           "tags": tags,
           "script_ref": script_ref,
           "sha256": (hashlib.sha256(wav.read_bytes()).hexdigest()
                      if wav.is_file() else None),
           "expected": expected}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")


def load_text_blocks(name: str) -> list[tuple[str, list[str], str]]:
    """'#'-comment file with '## id [extra]' blocks -> (id, extra_tokens, text)."""
    blocks, cur, cid, cextra = [], None, None, []
    for raw in (RECORDINGS / "texts" / name).read_text().splitlines():
        if raw.startswith("## "):
            if cur is not None:
                blocks.append((cid, cextra, cur))
            parts = raw[3:].split()
            cid, cextra, cur = parts[0], parts[1:], []
        elif raw.strip() and not raw.lstrip().startswith("#"):
            if cur is None:
                cur = []
            cur.append(raw.strip())
    if cur is not None:
        blocks.append((cid, cextra, cur))
    return [(i, e, " ".join(ls)) for i, e, ls in blocks]


HEADER = ["# voicectl eval recording sheet",
          "",
          "Each sheet = ONE continuous recording: 16 kHz mono s16le, start",
          "~1 s before speaking, end ~1 s after. Save it in",
          "tests/audio/recordings/wavs/ under the name printed at the bottom.",
          "Do not edit generated sheets - change the inputs and re-run",
          "tests/bench/make_scripts.py.", ""]


def gen_generated() -> tuple[list[tuple[str, list[str]]], int]:
    """One printed sheet = one continuous recording = one paired file whose
    expected list covers every numbered line on the sheet, in order."""
    grammar = GRAMMAR.read_bytes()
    entries = tomllib.loads(grammar.decode())["command"]
    phrases = [e["say"] for e in entries]
    mains = [ln.strip() for ln in
             (RECORDINGS / "main_commands.txt").read_text().splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    missing = [m for m in mains if m not in phrases]
    if missing:
        raise SystemExit(f"main_commands.txt not in grammar: {missing}")

    sheets: list[tuple[str, list[str]]] = []

    def cmd_entries(say: str, times: int) -> list[dict]:
        return [entry(say, f"command {say}") for _ in range(times)]

    # Read-through: every command once, in grammar order. One recording.
    for tk in range(1, TAKES_READTHROUGH + 1):
        name = f"readthrough-take{tk}"
        order = phrases[:]
        lines = HEADER + [f"# Read-through: all {len(order)} commands",
                          "",
                          "RECORD ONE CONTINUOUS WAV for this sheet",
                          f"({name}.wav). One utterance per line, about two",
                          "seconds apart. Say exactly the printed phrase.", ""]
        exp = []
        for k, say in enumerate(order, 1):
            exp += cmd_entries(say, 1)
            lines.append(f"{k:2d}. {say}")
        write_sidecar(EXPECTED / f"{name}.json",
                      RECORDINGS / "wavs" / f"{name}.wav",
                      ["command", "conversational"], name, exp)
        lines += ["", f"    -> save as {name}.wav"]
        sheets.append((name, lines))

    # Deep sheets: one per main command; one recording works through the
    # delivery levels in order.
    for say in mains:
        name = f"main-{slug(say)}"
        lines = HEADER + [f"# Repeats: `{say}`", "",
                          f"RECORD ONE CONTINUOUS WAV ({name}.wav), working",
                          "through the blocks in order.", ""]
        exp = []
        k = 0
        # 8 utterances total per command (owner caps 2026-12-14): loud x5,
        # quiet x2, off-mic x1. Whisper and keypress blocks dropped by owner.
        blocks = [(f"Repeat {REPEATS_LOUD} times, ~1.5-2 s between (rough guide)",
                   1, REPEATS_LOUD),
                  ("Quiet level (half volume), say it 2 times", 1, 2),
                  ("Arm's length off-mic, say it once", 1, 1)]
        for instr, rounds, times in blocks:
            for _ in range(rounds):
                k += 1
                exp += cmd_entries(say, times)
                lines.append(f"{k:2d}. {instr}")
        write_sidecar(EXPECTED / f"{name}.json",
                      RECORDINGS / "wavs" / f"{name}.wav",
                      ["command", "main"], name, exp)
        lines.append("")
        lines.append(f"    -> save as {name}.wav")
        sheets.append((name, lines))

    # Dictation: all paragraphs in one recording; each paragraph must come
    # out as its own text segment and never fire anything.
    name = "dictation-paragraphs"
    lines = HEADER + ["# Dictation paragraphs", "",
                      f"RECORD ONE CONTINUOUS WAV ({name}.wav). Read each",
                      "paragraph straight through; leave ~3 s between them;",
                      "pause only at commas and periods.", ""]
    exp = []
    k = 0
    for pid, _, text in load_text_blocks("dictation.txt"):
        k += 1
        exp.append(entry(text, "text"))
        lines += [f"{k:2d}. {pid}:", "", f"    {text}", ""]
    write_sidecar(EXPECTED / f"{name}.json", RECORDINGS / "wavs" / f"{name}.wav",
                  ["dictation"], name, exp)
    lines += [f"    -> save as {name}.wav"]
    sheets.append((name, lines))

    # Traps: a handful of sentences containing command words - text in, text
    # out, never a command. One recording, one entry per sentence.
    name = "traps-must-not-fire"
    lines = HEADER + ["# Trap sentences", "",
                      f"RECORD ONE CONTINUOUS WAV ({name}.wav).",
                      "Read naturally, ~2 s between sentences. None of these",
                      "may trigger an action.", ""]
    exp = []
    k = 0
    sentences = [ln.strip() for ln in
                 (RECORDINGS / "texts" / "must_not_fire.txt").read_text().splitlines()
                 if ln.strip() and not ln.lstrip().startswith("#")][:MAX_TRAPS]
    for sent in sentences:
        k += 1
        exp.append(entry(sent, "text"))
        lines.append(f"{k:2d}. {sent}")
    write_sidecar(EXPECTED / f"{name}.json", RECORDINGS / "wavs" / f"{name}.wav",
                  ["dictation", "trap"], name, exp)
    lines += ["", f"    -> save as {name}.wav"]
    sheets.append((name, lines))

    # Pause marks: one recording. The predicted split points below are
    # PROVISIONAL: align.py measures the actual pause at every marker
    # after the take and re-derives them from the measured gaps before
    # grading, so the expectations never depend on the spoken pause
    # matching the stated one.
    name = "pause-marks"
    lines = HEADER + ["# Pause marks", "",
                      f"RECORD ONE CONTINUOUS WAV ({name}.wav). At every '||'",
                      "marker stop speaking for the block's stated time -",
                      "approximate: the real pauses are measured from the",
                      "recording afterwards.", ""]
    exp = []
    k = 0
    for pid, extra, text in load_text_blocks("pause_sweep.txt"):
        pause_ms = int(extra[0])
        parts = [p.strip() for p in text.split("||")]
        cut = pause_ms >= 1500
        k += 1
        if cut:
            exp += [entry(" ".join(parts[:1]), "text"),
                    entry(" ".join(parts[1:]), "text")]
        else:
            exp.append(entry(" ".join(parts), "text"))
        lines += [f"{k:2d}. pause {pause_ms} ms"
                  f"{'  (predicted to end the utterance)' if cut else ''}",
                  f"    {text}", ""]
    write_sidecar(EXPECTED / f"{name}.json", RECORDINGS / "wavs" / f"{name}.wav",
                  ["pause-behavior", "provisional-timing"], name, exp)
    lines += [f"    -> save as {name}.wav"]
    sheets.append((name, lines))

    # Back-to-back pairs: one recording; each pair spoken once per gap
    # length. Two entries per pair, so a merged segment fails the count.
    name = "back-to-back-pairs"
    lines = HEADER + ["# Back-to-back pairs", "",
                      f"RECORD ONE CONTINUOUS WAV ({name}.wav).",
                      "Speak each pair once at the stated gap (approximate -",
                      "the real gaps are measured afterwards); ~3 s",
                      "between pairs.", ""]
    exp = []
    k = 0
    for gap in GAPS_MS:
        for first, second in PAIRS:
            k += 1
            exp += cmd_entries(first, 1) + cmd_entries(second, 1)
            lines.append(f"{k:2d}. gap ~{gap} ms: `{first}` ... `{second}`")
    write_sidecar(EXPECTED / f"{name}.json",
                  RECORDINGS / "wavs" / f"{name}.wav",
                  ["gap-200-400-800ms", "command"], name, exp)
    lines += ["", f"    -> save as {name}.wav"]
    sheets.append((name, lines))

    # Fast commands: the latency/segmentation benchmark (owner request
    # 2026-12-14). Eight commands in order, spoken as fast as feels
    # natural - no spacing guidance at all. Expectations demand every
    # command fires; merges are the failure this file exists to measure
    # (VS-96 latency work). Red at first is the accepted starting state.
    name = "fast-commands"
    fast8 = mains[:8]
    lines = HEADER + ["# Fast commands", "",
                      f"RECORD ONE CONTINUOUS WAV ({name}.wav).",
                      "Say each command right after the previous one, in",
                      "this order, as fast as feels natural. No pauses,",
                      "no counting - just read them like a fast list.", ""]
    exp = []
    for k, say in enumerate(fast8, 1):
        exp += cmd_entries(say, 1)
        lines.append(f"{k:2d}. {say}")
    write_sidecar(EXPECTED / f"{name}.json", RECORDINGS / "wavs" / f"{name}.wav",
                  ["command", "fast", "latency-baseline"], name, exp)
    lines += ["", f"    -> save as {name}.wav"]
    sheets.append((name, lines))

    # Silence and room noise: three separate recordings, expected empty.
    for aid, secs, instr in AMBIENT:
        name = f"room-{aid}"
        write_sidecar(EXPECTED / f"{name}.json",
                      RECORDINGS / "wavs" / f"{name}.wav", ["no-speech"], name, [])
        lines = HEADER + [f"# {name}", "", f"Record {secs} s: {instr}.",
                          "No speech at all; zero activations expected.", "",
                          f"    -> save as {name}.wav"]
        sheets.append((name, lines))

    return sheets, len(sheets)


def gen_legacy_sidecars() -> int:
    """Sidecars for the tracked clips that already exist, from the
    expectations recorded beside them. Times fill in where the extraction
    manifest carries sample offsets."""
    n = 0

    def side(wav: Path, tags: list[str], expected: list[dict]) -> None:
        nonlocal n
        write_sidecar(wav.with_suffix(".expected.json"), wav, tags,
                      "legacy", expected)
        n += 1

    for w in sorted(CORPUS.glob("u*.wav")):
        txt = w.with_suffix(".txt")
        if txt.is_file():
            side(w, ["dictation", "b1-corpus"],
                 [entry(txt.read_text().strip(), "text")])

    pdir = CORPUS / "page-down-20261123"
    mpath = pdir / "manifest.json"
    if mpath.is_file():
        for e in json.loads(mpath.read_text())["entries"]:
            w = pdir / e["file"]
            if not w.is_file():
                continue
            if "command " in e["expected"]:
                say = e["expected"].split("command ")[-1]
                side(w, ["command", "extracted"],
                     [entry(say, f"command {say}",
                            e["start_sample"] / 16000, e["end_sample"] / 16000)])
            else:
                side(w, ["dictation", "trap", "must-not-fire: page down"],
                     [entry(None, "text")])

    for w in sorted((CORPUS / "page-down-missed").glob("pmd_*.wav")):
        side(w, ["command", "quiet", "extracted"],
             [entry("page down", "command page down")])

    gdir = AUDIO / "pagedown"
    for fname, meta in json.loads((gdir / "expected.json").read_text()).items():
        w = gdir / fname
        if meta.get("expect") == "not-command":
            side(w, ["dictation", "trap", "must-not-fire: page down"],
                 [entry(None, "text")])
        else:
            side(w, ["command"], [entry(meta["expect"], f"command {meta['expect']}")])

    # Noisy gate fixtures: RAW room-noise clips; the cleanup variant is
    # derived by the test itself (raw-only storage rule).
    ndir = AUDIO / "pagedown-noisy-raw"
    ep = ndir / "expected.json"
    if ep.is_file():
        for fname, meta in json.loads(ep.read_text()).items():
            side(ndir / fname, ["command", "room-noise"],
                 [entry(meta["expect"], f"command {meta['expect']}")])

    sdir = AUDIO / "short-words"
    for fname, expect in json.loads((sdir / "expected.json").read_text()).items():
        w = sdir / fname
        if expect is None:
            side(w, ["no-speech"], [])
        else:
            side(w, ["command", "short-word"], [entry(expect, f"command {expect}")])
    return n


def main() -> int:
    SHEETS.mkdir(parents=True, exist_ok=True)
    for old in SHEETS.glob("*.md"):
        old.unlink()
    for old in EXPECTED.glob("*.json"):
        old.unlink()
    for old in (RECORDINGS / "manifest.draft.jsonl", RECORDINGS / "manifest.jsonl"):
        if old.is_file():
            old.unlink()
    sheets, gen_n = gen_generated()
    for name, lines in sheets:
        (SHEETS / f"{name}.md").write_text("\n".join(lines) + "\n")
    legacy_n = gen_legacy_sidecars()
    print(f"recordings to make: {gen_n} (one per sheet)  "
          f"clips already present: {legacy_n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
