#!/usr/bin/env python3
"""scripts/eval/make_scripts.py - generate the VS-95 recording system (DESIGN lane
bench/eval/README.md).

Reads grammar/commands.toml, bench/eval/main_commands.txt and the authored
texts/, and emits deterministic, printable recording sheets plus the matching
manifest.draft.jsonl rows. Same inputs always produce the same bytes, so the
generated manifest is diffable like the command map.

Run:  <venv>/bin/python scripts/eval/make_scripts.py   (stdlib only)

Owner workflow: print bench/eval/scripts/*.md, record one wav per numbered
line into bench/eval/wavs/<id>.wav, then align.py fills ground truth.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EVAL = REPO / "bench" / "eval"
GRAMMAR = REPO / "grammar" / "commands.toml"
WAVS = "bench/eval/wavs"

TAKES_READTHROUGH = 3
TAKES_QUICK = 2          # dictation, must-not-fire, pause-sweep, split
REPEATS_CONVERSATIONAL = 5
REPEATS_SOFT = 3         # quiet/whisper/attack/off-mick takes are shorter sittings
GAPS_SPLIT = (200, 400, 800)
SPLIT_PAIRS = [("up", "down"), ("left", "right"),
               ("page up", "page down"), ("volume up", "volume down")]
AMBIENT = [("quiet-room", 300, "sit normally silent; leave the room if you must"),
           ("typing", 180, "type at your desk as you normally work"),
           ("tv-fan", 180, "tv or fan noise at comfortable room volume")]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", text.lower()).split()


def load_texts(name: str) -> list[tuple[str, list[str], str]]:
    """'#'-comment file with '## id [extra]' blocks -> (id, extra_tokens, text)."""
    blocks, cur, cid, cextra = [], None, None, []
    for raw in (EVAL / "texts" / name).read_text().splitlines():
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


def main() -> int:
    grammar_bytes = GRAMMAR.read_bytes()
    entries = tomllib.loads(grammar_bytes.decode())["command"]
    phrases = {e["say"]: e for e in entries}
    mains = [ln.strip() for ln in (EVAL / "main_commands.txt").read_text().splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    missing = [m for m in mains if m not in phrases]
    if missing:
        raise SystemExit(f"main_commands.txt not in grammar: {missing}")

    rng = random.Random(hashlib.sha256(grammar_bytes).hexdigest())
    rows: list[dict] = []
    sheets: list[tuple[str, list[str]]] = []

    def add(mode: str, wav_id: str, expected: dict, sheet: str,
            level="conversational", distance="normal", gain=0.0) -> None:
        rows.append({"id": wav_id, "mode": mode, "wav": f"{WAVS}/{wav_id}.wav",
                     "sha256": None,
                     "condition": {"level": level, "distance": distance,
                                   "gain_offset_db": gain},
                     "script_ref": sheet, "expected": expected,
                     "ground_truth": None})

    header = ["# voicectl eval recording system",
              "",
              "Record ONE wav per numbered line: 16 kHz mono s16le, start ~1 s",
              "before speaking, end ~1 s after. Save as the printed id under",
              "bench/eval/wavs/. Do not edit generated sheets - change the",
              "inputs and re-run scripts/eval/make_scripts.py.", ""]

    # --- 01 read-through: every command once per take, order shuffled per take
    for tk in range(1, TAKES_READTHROUGH + 1):
        name = f"01-readthrough-take{tk}"
        order = list(phrases)
        rng.shuffle(order)
        lines = header + [f"# Read-through take {tk}: all {len(order)} commands, in order",
                          "",
                          "One utterance per line, spaced about two seconds apart.",
                          "Say exactly the printed phrase. If you mis-say a line,",
                          "record the whole take again (take name unchanged).", ""]
        for n, say in enumerate(order, 1):
            wid = f"rd_t{tk}_{n:02d}_{slug(say)}"
            add("repeat-count", wid, {"say": say, "count": 1}, f"scripts/{name}.md")
            lines.append(f"{n:2d}. {say}  ->  {wid}.wav")
        sheets.append((name, lines))

    # --- 02 deep sheets: one per main command
    for say in mains:
        name = f"02-main-{slug(say)}"
        lines = header + [f"# Deep sheet: `{say}`", ""]
        blocks = [
            ("rep", f"Repeat {REPEATS_CONVERSATIONAL} times, ~1.5 s silence between",
             "conversational", "normal", 0.0, "repeat-count",
             {"say": say, "count": REPEATS_CONVERSATIONAL}),
            ("quiet", f"Quiet level (half volume), repeat {REPEATS_SOFT} times",
             "quiet", "normal", 0.0, "repeat-count",
             {"say": say, "count": REPEATS_SOFT}),
            ("whisper", f"Whisper {REPEATS_SOFT} times as if not to wake the house",
             "whisper", "normal", -18.0, "rescue-quiet",
             {"say": say, "lane": "rescue"}),
            ("attack", f"Press a key, speak the word IMMEDIATELY after the click, "
                       f"{REPEATS_SOFT} times",
             "conversational", "normal", 0.0, "attack",
             {"say": say, "first_token": norm(say)[0]}),
            ("offmic", f"Arm's length off-mic, repeat {REPEATS_SOFT} times",  # distance probe
             "conversational", "off-mic", 0.0, "repeat-count",
             {"say": say, "count": REPEATS_SOFT}),
        ]
        n = 0
        for tag, instr, level, dist, gain, mode, expected in blocks:
            takes = 3 if tag == "rep" else 2
            for tk in range(1, takes + 1):
                n += 1
                wid = f"{slug(say)}_{tag}_t{tk}"
                add(mode, wid, expected, f"scripts/{name}.md", level, dist, gain)
                lines += [f"{n:2d}. [{tag}] {instr}", f"    -> {wid}.wav", ""]
        sheets.append((name, lines))

    # --- 03 dictation paragraphs
    name = "03-dictation"
    lines = header + ["# Dictation paragraphs (transcript mode)",
                      "", "One recording per paragraph per take; pause only at",
                      "commas and periods.", ""]
    n = 0
    for pid, _, text in load_texts("dictation.txt"):
        for tk in range(1, TAKES_QUICK + 1):
            n += 1
            wid = f"dict_{pid}_t{tk}"
            add("transcript", wid, {"text": text}, f"scripts/{name}.md")
            lines += [f"{n:2d}. {wid}:", "", f"    {text}", ""]
    sheets.append((name, lines))

    # --- 04 must-not-fire
    name = "04-must-not-fire"
    lines = header + ["# Must-not-fire utterances (dictation traps + near-neighbors)",
                      "", "Read naturally. None of these lines may trigger an",
                      "action no matter how they are transcribed.", ""]
    n = 0
    sent_lines = [ln.strip() for ln in (EVAL / "texts" / "must_not_fire.txt").read_text()
                  .splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    for tk in range(1, TAKES_QUICK + 1):
        for sn, sent in enumerate(sent_lines, 1):
            n += 1
            words = norm(sent)
            forbidden = sorted(
                p for p in phrases
                if any(words[i:i + len(norm(p))] == norm(p)
                       for i in range(len(words) - len(norm(p)) + 1)))
            wid = f"mnf_t{tk}_{sn:02d}_{slug(sent)[:32]}"
            add("must-not-fire", wid,
                {"text": sent, "must_not_fire": forbidden}, f"scripts/{name}.md")
            lines.append(f"{n:2d}. {sent}  ->  {wid}.wav")
    sheets.append((name, lines))

    # --- 05 pause-sweep
    name = "05-pause-sweep"
    lines = header + ["# Pause sweep (tail-time and pause-failure probes)",
                      "", "PAUSE_MS means: stop speaking for that long at every",
                      "'||' marker. Count it in your head; approximate is fine.", ""]
    n = 0
    for pid, extra, text in load_texts("pause_sweep.txt"):
        pause_ms = int(extra[0])
        cut = pause_ms >= 1500
        for tk in range(1, TAKES_QUICK + 1):
            n += 1
            wid = f"pau_{pid}_t{tk}"
            add("pause-sweep", wid,
                {"text": text.replace("||", " ").replace("  ", " "),
                 "min_pause_ms": pause_ms, "cut_expected": cut},
                f"scripts/{name}.md")
            lines += [f"{n:2d}. pause {pause_ms} ms{'  (this one SHOULD end the utterance)' if cut else ''}",
                      f"    {text}", f"    -> {wid}.wav", ""]
    sheets.append((name, lines))

    # --- 06 segment-split
    name = "06-segment-split"
    lines = header + ["# Segment split (back-to-back commands)", "",
                      "Speak the two commands as a pair with the named gap between",
                      "them; five pairs per recording, ~3 s between pairs. These",
                      "rows FAIL if the two words merge into one segment.", ""]
    n = 0
    for first, second in SPLIT_PAIRS:
        for gap in GAPS_SPLIT:
            for tk in range(1, TAKES_QUICK + 1):
                n += 1
                wid = f"split_{slug(first)}_{slug(second)}_{gap}_t{tk}"
                add("segment-split", wid,
                    {"events": [first, second], "gap_ms": gap}, f"scripts/{name}.md")
                lines += [f"{n:2d}. pair `{first}` ... `{second}` gap ~{gap} ms, x5 pairs",
                          f"    -> {wid}.wav", ""]
    sheets.append((name, lines))

    # --- 07 ambient
    name = "07-ambient"
    lines = header + ["# Ambient captures (false-activation probes)", "",
                      "No speech at all. Zero command activations expected.", ""]
    n = 0
    for aid, secs, instr in AMBIENT:
        n += 1
        wid = f"amb_{aid}"
        add("ambient", wid, {"duration_s": secs}, f"scripts/{name}.md")
        lines += [f"{n:2d}. {instr} - record {secs} s", f"    -> {wid}.wav", ""]
    sheets.append((name, lines))

    (EVAL / "scripts").mkdir(parents=True, exist_ok=True)
    for old in (EVAL / "scripts").glob("*.md"):
        old.unlink()
    for name, lines in sheets:
        (EVAL / "scripts" / f"{name}.md").write_text("\n".join(lines) + "\n")
    rows.sort(key=lambda r: r["id"])
    (EVAL / "manifest.draft.jsonl").write_text(
        "\n".join(json.dumps(r, sort_keys=True) for r in rows) + "\n")

    per_mode: dict[str, int] = {}
    for r in rows:
        per_mode[r["mode"]] = per_mode.get(r["mode"], 0) + 1
    print(f"sheets: {len(sheets)}  rows: {len(rows)}  modes: {per_mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
