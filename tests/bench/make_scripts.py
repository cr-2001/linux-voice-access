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
  recordings/expected/<id>.toml  sidecars for the owner's future takes
  sidecars beside every tracked legacy clip in tests/audio/

Run:  <venv>/bin/python tests/bench/make_scripts.py   (stdlib only)
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sidecar import read_sidecar, write_sidecar as write_toml  # noqa: E402
AUDIO = REPO / "tests" / "audio"
RECORDINGS = AUDIO / "recordings"
SHEETS = RECORDINGS / "sheets"
EXPECTED = RECORDINGS / "expected"
CORPUS = AUDIO / "corpus"
GRAMMAR = REPO / "grammar" / "commands.toml"

TAKES_READTHROUGH = 1
REPEATS_LOUD = 5
MAX_TRAPS = 5
AMBIENT = [("record-300s-silence-in-quiet-room", 300,
            "sit normally silent; leave the room if you must"),
           ("record-180s-normal-keyboard-typing", 180,
            "type at your desk as you normally work"),
           ("record-180s-tv-or-fan-noise", 180,
            "tv or fan noise at comfortable room volume")]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def dash(text: str) -> str:
    """File-name form of a phrase: lower, hyphen-separated (owner naming
    rule 2026-12-14: file names must read as descriptions)."""
    return slug(text).replace("_", "-")


def norm(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9 ]+", "", text.lower()).split()


def entry(text: str | None, result: str, start: float | None = None,
          end: float | None = None, how: str | None = None) -> dict:
    """One expected utterance. result: 'command <phrase>', 'text', or 'none'.
    how = what the sheet asked for on this utterance (level, gap size); it
    lets a developer read one sidecar without opening the sheet."""
    doc = {"text": text, "result": result, "start_s": start, "end_s": end}
    if how:
        doc["how"] = how
    return doc


def write_sidecar(path: Path, wav: Path, tags: list[str], script_ref: str,
                  expected: list[dict], description: str,
                  script: list[str]) -> None:
    """One recording = one paired TOML file, self-describing: `description`
    states in one sentence what the take is, `script` carries the printed
    prompt it was recorded from, so the pair (wav + toml) is readable without
    any other file. Idempotent: same inputs, same bytes. A sidecar that
    already carries measured times describes a recorded take — regeneration
    rewrites stubs, never align.py's data or the owner's defect notes."""
    if path.is_file() and any(e.get("start_s") is not None
                              for e in read_sidecar(path)["expected"]):
        return
    write_toml(path, {"audio": wav.name,
                      "description": description,
                      "script": script,
                      "tags": tags,
                      "script_ref": script_ref,
                      "sha256": (hashlib.sha256(wav.read_bytes()).hexdigest()
                                 if wav.is_file() else None),
                      "expected": expected})


def script_of(lines: list[str]) -> list[str]:
    """The sheet's printed prompt (everything after the shared header),
    embedded verbatim into the sidecar."""
    return [ln for ln in lines[len(HEADER):]
            if ln.strip() and not ln.lstrip().startswith("->")]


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

    # Owner speak-form overrides (ruling 2026-12-14): phrases the owner
    # says differently from the canonical `say`. Both forms fire the same
    # command (grammar `also` aliases); the sheet prints what the owner
    # says, the expectation keeps the canonical command.
    OWNER_SPEAKS = {"switch window": "cycle", "show overview": "overview"}

    def cmd_entries(say: str, times: int, how: str | None = None,
                    spoken: str | None = None) -> list[dict]:
        return [entry(spoken or say, f"command {say}", how=how)
                for _ in range(times)]

    # Read-through: the fixed list in texts/readthrough.txt, each phrase
    # once. Coverage sample, not exhaustive — grammar growth does not grow
    # this take; the list changes only on a re-record.
    readthrough = [ln.strip() for ln in
                   (RECORDINGS / "texts" / "readthrough.txt").read_text()
                   .splitlines() if ln.strip() and not ln.startswith("#")]
    missing = [p for p in readthrough if p not in phrases]
    if missing:
        raise SystemExit(f"readthrough.txt not in grammar: {missing}")
    for tk in range(1, TAKES_READTHROUGH + 1):
        order = readthrough
        name = f"read-all-{len(order)}-commands-once"
        lines = HEADER + [f"# Read-through: {len(order)} commands",
                          "",
                          "RECORD ONE CONTINUOUS WAV for this sheet",
                          f"({name}.wav). One utterance per line, about two",
                          "seconds apart. Say exactly the printed phrase.", ""]
        exp = []
        for k, say in enumerate(order, 1):
            spoken = OWNER_SPEAKS.get(say, say)
            exp += cmd_entries(say, 1, None, spoken)
            lines.append(f"{k:2d}. {spoken}")
        lines += ["", f"    -> save as {name}.wav"]
        write_sidecar(EXPECTED / f"{name}.toml",
                      RECORDINGS / "wavs" / f"{name}.wav",
                      ["command", "conversational"], name, exp,
                      f"Read the {len(order)} listed commands once each, "
                      "~2 s apart, exactly as printed.", script_of(lines))
        sheets.append((name, lines))

    # Deep sheets: one per main command; one recording works through the
    # delivery levels in order.
    for say in mains:
        spoken = OWNER_SPEAKS.get(say, say)
        name = f"say-{dash(spoken)}-eight-times"
        lines = HEADER + [f"# Repeats: `{spoken}`", "",
                          f"RECORD ONE CONTINUOUS WAV ({name}.wav), working",
                          "through the blocks in order.", ""]
        exp = []
        k = 0
        # 8 utterances total per command (owner caps 2026-12-14): loud x5,
        # quiet x2, off-mic x1. Whisper and keypress blocks dropped by owner.
        blocks = [(f"Repeat {REPEATS_LOUD} times, ~1.5-2 s between (rough guide)",
                   1, REPEATS_LOUD, "normal volume"),
                  ("Quiet level (half volume), say it 2 times", 1, 2,
                   "half volume"),
                  ("Arm's length off-mic, say it once", 1, 1,
                   "arm's length off-mic")]
        for instr, rounds, times, how in blocks:
            for _ in range(rounds):
                k += 1
                exp += cmd_entries(say, times, how, spoken)
                lines.append(f"{k:2d}. {instr}")
        lines.append("")
        lines.append(f"    -> save as {name}.wav")
        write_sidecar(EXPECTED / f"{name}.toml",
                      RECORDINGS / "wavs" / f"{name}.wav",
                      ["command", "main"], name, exp,
                      f"Say '{spoken}' 8 times: 5 at normal volume, 2 at half "
                      "volume, 1 an arm's length from the mic. Fires the "
                      f"'{say}' command." if spoken != say else
                      f"Say '{say}' 8 times: 5 at normal volume, 2 at half "
                      "volume, 1 an arm's length from the mic.",
                      script_of(lines))
        sheets.append((name, lines))

    # Desktop numbers: one recording, the ten word-number desktop switches
    # in order (owner ruling 2026-12-14, replaces the previous-desktop
    # sheet). The sheet prints number WORDS because that is what the
    # recognizer decodes - grammar/commands.toml says so explicitly.
    name = "say-desktop-one-through-ten"
    desktop_says = [p for p in phrases if p.startswith("desktop ")]
    if len(desktop_says) != 10:
        raise SystemExit(f"expected desktop one..ten in grammar, got {desktop_says}")
    lines = HEADER + ["# Desktop numbers", "",
                      f"RECORD ONE CONTINUOUS WAV ({name}.wav).",
                      "Say each line in order, ~1.5-2 s between (rough",
                      "guide). Number words, not digits.", ""]
    exp = []
    for k, say in enumerate(desktop_says, 1):
        exp += cmd_entries(say, 1, how="normal volume")
        lines.append(f"{k:2d}. {say}")
    lines += ["", f"    -> save as {name}.wav"]
    write_sidecar(EXPECTED / f"{name}.toml", RECORDINGS / "wavs" / f"{name}.wav",
                  ["command", "main", "desktop-numbers"], name, exp,
                  "Say 'desktop one' through 'desktop ten' in order, once "
                  "each; every one must fire its desktop switch.",
                  script_of(lines))
    sheets.append((name, lines))

    # Dictation: all paragraphs in one recording; each paragraph must come
    # out as its own text segment and never fire anything.
    name = "read-dictation-paragraphs"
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
    lines += [f"    -> save as {name}.wav"]
    write_sidecar(EXPECTED / f"{name}.toml", RECORDINGS / "wavs" / f"{name}.wav",
                  ["dictation"], name, exp,
                  f"Read {k} dictation paragraphs straight through; every "
                  "paragraph must come out as text and never fire a command.",
                  script_of(lines))
    sheets.append((name, lines))

    # Traps: a handful of sentences containing command words - text in, text
    # out, never a command. One recording, one entry per sentence.
    sentences = [ln.strip() for ln in
                 (RECORDINGS / "texts" / "must_not_fire.txt").read_text().splitlines()
                 if ln.strip() and not ln.lstrip().startswith("#")][:MAX_TRAPS]
    name = f"read-{len(sentences)}-trap-sentences-none-may-fire"
    lines = HEADER + ["# Trap sentences", "",
                      f"RECORD ONE CONTINUOUS WAV ({name}.wav).",
                      "Read naturally, ~2 s between sentences. None of these",
                      "may trigger an action.", ""]
    exp = []
    k = 0
    for sent in sentences:
        k += 1
        exp.append(entry(sent, "text"))
        lines.append(f"{k:2d}. {sent}")
    lines += ["", f"    -> save as {name}.wav"]
    write_sidecar(EXPECTED / f"{name}.toml", RECORDINGS / "wavs" / f"{name}.wav",
                  ["dictation", "trap"], name, exp,
                  f"Read {len(sentences)} sentences that contain command "
                  "words; every one must stay text, none may fire.",
                  script_of(lines))
    sheets.append((name, lines))

    # Fast commands: the latency/segmentation benchmark (owner request
    # 2026-12-14). Eight commands in order, spoken as fast as feels
    # natural - no spacing guidance at all. Expectations demand every
    # command fires; merges are the failure this file exists to measure
    # (VS-96 latency work). Red at first is the accepted starting state.
    fast8 = mains[:8]
    name = f"say-{len(fast8)}-commands-as-fast-as-possible"
    lines = HEADER + ["# Fast commands", "",
                      f"RECORD ONE CONTINUOUS WAV ({name}.wav).",
                      "Say each command right after the previous one, in",
                      "this order, as fast as feels natural. No pauses,",
                      "no counting - just read them like a fast list.", ""]
    exp = []
    for k, say in enumerate(fast8, 1):
        spoken = OWNER_SPEAKS.get(say, say)
        exp += cmd_entries(say, 1, "as fast as possible", spoken)
        lines.append(f"{k:2d}. {spoken}")
    lines += ["", f"    -> save as {name}.wav"]
    write_sidecar(EXPECTED / f"{name}.toml", RECORDINGS / "wavs" / f"{name}.wav",
                  ["command", "fast", "latency-baseline"], name, exp,
                  "Eight commands back to back as fast as feels natural; "
                  "every one must fire. Merges are the failure this file "
                  "measures - the VS-96 latency baseline.", script_of(lines))
    sheets.append((name, lines))

    # Silence and room noise: three separate recordings, expected empty.
    for name, secs, instr in AMBIENT:
        lines = HEADER + [f"# {name}", "", f"Record {secs} s: {instr}.",
                          "No speech at all; zero activations expected.", "",
                          f"    -> save as {name}.wav"]
        write_sidecar(EXPECTED / f"{name}.toml",
                      RECORDINGS / "wavs" / f"{name}.wav", ["no-speech"], name,
                      [], f"Record {secs} s of {instr}; no speech at all, "
                      "zero activations expected.", script_of(lines))
        sheets.append((name, lines))

    return sheets, len(sheets)


def gen_legacy_sidecars() -> int:
    """Sidecars for the tracked clips that already exist, from the
    expectations recorded beside them. Times fill in where the extraction
    manifest carries sample offsets."""
    n = 0

    def side(wav: Path, tags: list[str], expected: list[dict]) -> None:
        nonlocal n
        write_sidecar(wav.parent / f"{wav.stem}.expected.toml", wav, tags,
                      "legacy", expected,
                      "Legacy tracked clip recorded before the sheet system; "
                      "expectations come from the answer key recorded beside "
                      "it (no spoken prompt sheet exists).", [])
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


def gen_manifest() -> int:
    """tests/audio/recordings/manifest.jsonl — the single index over every
    tracked clip: one JSON line per clip (repo-relative wav path, paired
    sidecar, lane, expectation). The lane says WHO scores it: gate = one
    production command-gate decode must fire the expected phrase
    (align.py --manifest); none = the gate must stay off on this clip
    (dictation text, traps, silence); timing = onset ground-truth clip,
    complete sidecar times required (align.py --manifest verifies);
    take = an owner recording session scored by run.py, its wav untracked
    by the size rule (recordings/README.md)."""
    rows = []
    for side in sorted(AUDIO.glob("**/*.expected.toml")):
        doc = read_sidecar(side)
        entries = doc["expected"]
        wav = side.parent / doc["audio"]
        row_gap = None
        cmds = [e for e in entries
                if str(e.get("result", "")).startswith("command")]
        rel_wav = wav.relative_to(AUDIO).as_posix()
        if any(e.get("start_s") is not None for e in entries):
            lane, expect = "timing", None
        elif "page-down-missed/" in rel_wav or "short-word" in doc["tags"]:
            # missed-utterance windows and short-word clips are scored on
            # the rescue seam (EnergyRescuer -> gate), not the raw gate
            lane, expect = "rescue", (cmds[0]["result"] if cmds else None)
            if "page-down-missed/" in rel_wav:
                row_gap = ("rescue candidate opens but decodes empty on "
                           "the current build (missed-window family, see "
                           "manifest_missed.json and VS-100)")
        elif cmds:
            lane, expect = "gate", cmds[0]["result"]
        else:
            lane, expect = "none", None
        rows.append({"path": wav.relative_to(REPO).as_posix(),
                     "expected": side.relative_to(REPO).as_posix(),
                     "lane": lane, "expect": expect,
                     **({"known_gap": row_gap} if row_gap else {})})
    for side in sorted(EXPECTED.glob("*.toml")):
        doc = read_sidecar(side)
        wav = RECORDINGS / "wavs" / doc["audio"]
        rows.append({"path": wav.relative_to(REPO).as_posix(),
                     "expected": side.relative_to(REPO).as_posix(),
                     "lane": "take", "expect": None})
    out = RECORDINGS / "manifest.jsonl"
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                           for r in rows))
    return len(rows)


def main() -> int:
    SHEETS.mkdir(parents=True, exist_ok=True)
    for old in SHEETS.glob("*.md"):
        old.unlink()
    for old in EXPECTED.glob("*.json"):
        old.unlink()
    for old in EXPECTED.glob("*.toml"):
        if not any(e.get("start_s") is not None
                   for e in read_sidecar(old)["expected"]):
            old.unlink()  # stub or ambient: regeneration rewrites it
    for old in (*AUDIO.glob("*.expected.json"), *AUDIO.glob("*/*.expected.json"),
                *AUDIO.glob("*/*/*.expected.json")):  # pre-TOML legacy sidecars
        old.unlink()
    draft = RECORDINGS / "manifest.draft.jsonl"  # pre-sidecar-era relic
    if draft.is_file():
        draft.unlink()
    sheets, gen_n = gen_generated()
    for name, lines in sheets:
        (SHEETS / f"{name}.md").write_text("\n".join(lines) + "\n")
    legacy_n = gen_legacy_sidecars()
    manifest_n = gen_manifest()
    print(f"recordings to make: {gen_n} (one per sheet)  "
          f"clips already present: {legacy_n}  manifest rows: {manifest_n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
