#!/usr/bin/env python3
"""Grade every recorded corpus take through the real voice pipeline.

No second implementation of detection or routing lives here. Each take
drives the daemon's own live-session machinery — LiveSession: reader
thread, denoise stage, StreamVad segmentation, command-gate context
slice, speech-mode guard, energy rescue, delivered ledger, worker,
deliver router — with only the device edges replaced, the same seams the
unit suite uses: the microphone becomes a queue streaming the take's
wav (test_live.py's FakeRec protocol) and the paste/execute calls become
recording stubs (test_commands.py's Seams pattern).

The grade reads the daemon's OWN debug events — segment_emit,
segment_skip, transcribe, deliver, vad_onset — the same lines a live
run writes, so a take is GREEN when the daemon's own sequence of
actions equals the sidecar's expectations.

Grading contract — the paired expected/*.toml is ground truth of what
SHOULD fire, never a loose wish list:
- Every spoken phrase has a line, `text` quotes what the recording
  says, `result` names the command that must fire. Matching is
  NAME-EXACT and positional: phrase N must fire the command named on
  line N, so a mishearing that fires a neighbor command fails.
- Argument verbs (map `args = true`: `open`, `click`, `focus on`,
  `switch to`): the line adds `arg = "<spoken argument>"`. Firing the
  bare verb is NOT enough — the take fails unless that argument routed
  with it. Arguments never reach the daemon's event log (privacy: they
  are transcript content, see daemon.run_command), so the executor
  seam records them in memory; the board entry shows `command <verb>
  <arg>` and what actually rode along.
- Retired commands keep their audio forever. Their line becomes
  `result = "paste <phrase>"`: no command may fire; the words must
  arrive as dictation instead.
- When the map changes, update the affected lines of the paired file.
  The recordings are never re-recorded.

    .venv/bin/python tests/bench/run.py [--only NAME]... [--frame-ms 160]
                                         [--rescue-floor-s S]

Order is fixed: ambient first (no speech), then text takes in default
router mode, then command takes, and the router-mode phrases LAST — a
"command mode" take switches the live session and the next take's fresh
session resets the mode at startup, like a restarted daemon.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import wave
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "4")  # AGENTS.md host rule: off the LLM server

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sidecar import read_sidecar  # noqa: E402
from linux_voice_access import daemon, executors  # noqa: E402
from linux_voice_access.debuglog import DebugLog  # noqa: E402
from linux_voice_access.denoise import FRAME  # noqa: E402
from linux_voice_access.grammar import load_map  # noqa: E402
from linux_voice_access.segmentation import (  # noqa: E402 - linux-voice-access imports need the src/ path set above
    segmentation_windows_config,
    segmentation_min_speech_duration,
    segmentation_preroll_s,
    segmentation_vad_threshold,
)
from linux_voice_access.stt.engines import (  # noqa: E402 - linux-voice-access imports need the src/ path set above
    SAMPLE_RATE,
    get_engine,
    load_profile,
)

RECORDINGS = REPO / "tests/audio/recordings"
MODE_PHRASES = ("command mode", "dictation mode", "default mode")


def take_order(names: list[str]) -> list[str]:
    """ambient < text < commands < router-mode phrases."""

    def rank(n: str) -> tuple[int, str]:
        doc = read_sidecar(RECORDINGS / "expected" / f"{n}.toml")
        results = [str(e.get("result", "")) for e in doc["expected"]]
        if n.startswith("record-"):
            return (0, n)
        if any(r.startswith("command") and r.split(" ", 1)[-1] in MODE_PHRASES for r in results):
            return (3, n)
        if any(r.startswith("command") for r in results):
            return (2, n)
        return (1, n)

    return sorted(names, key=rank)


class WavMic:
    """The mic seam: identical protocol to test_live.py's FakeRec —
    next_frame() pops the next daemon-sized frame; while the session is open
    an exhausted queue yields b"" (a silent live mic), after stop()
    None (a closed pipe)."""

    def __init__(self, pcm: bytes, frame_samples: int = FRAME) -> None:
        self._q = [pcm[i : i + frame_samples * 2] for i in range(0, len(pcm), frame_samples * 2)]
        self.stopped = False

    def start(self) -> None:
        pass

    def next_frame(self) -> bytes | None:
        if self._q:
            return self._q.pop(0)
        if self.stopped:
            return None
        time.sleep(0.0005)  # a real mic never delivers an empty spin
        return b""

    def stop(self) -> None:
        self.stopped = True

    def idle(self) -> bool:
        return not self._q


class Seams:
    """Recording stubs for deliver's effect edges (test_commands.py's
    pattern): the paste lands in a list, the focused window is fixed,
    the executor lands in a list, the overview is closed. Restores on
    exit. Detection and routing stay production."""

    def __init__(self) -> None:
        self.pastes: list[tuple] = []
        self.runs: list[tuple] = []
        # (cmd.raw, arg) per executor call: the ONLY place a take can see
        # a spoken argument — the daemon never logs it (privacy rule in
        # daemon.run_command: arguments are transcript content).
        self.arg_calls: list[tuple[str, str | None]] = []
        self._saved: dict = {}

    def __enter__(self):
        for mod, name in (
            (daemon, "paste_text"),
            (daemon, "focused_window_class"),
            (daemon, "overview_active"),
            (daemon, "text_probe_status"),
            (executors, "run"),
        ):
            self._saved[(mod, name)] = getattr(mod, name)
        daemon.paste_text = lambda text, **kw: self.pastes.append((text, kw))
        daemon.focused_window_class = lambda: "corpus-take"
        daemon.overview_active = lambda: False
        daemon.text_probe_status = lambda: "test"

        def run(cmd, app_class, **kw):
            self.runs.append((cmd.raw, app_class))
            self.arg_calls.append((cmd.raw, kw.get("arg")))

        executors.run = run
        return self

    def __exit__(self, *exc):
        for (mod, name), fn in self._saved.items():
            setattr(mod, name, fn)
        return False


def run_take(
    wav: Path, cmap, gate, eng, dbg, frame_samples: int = FRAME, rescue_floor_s: float | None = None
) -> dict:
    """One take through one real LiveSession: press, stream the file as
    the mic, release (which flushes the tail and waits for the worker to
    drain). Returns the take's raw daemon events."""
    before = {p.name for p in dbg.root.glob("session-*")}
    mode = daemon.RouterMode()  # fresh session: mode at daemon startup
    deliver = daemon.make_deliver(
        cmap, 750, "ctrl+v", {"konsole": "ctrl+shift+v"}, dbg, router_mode=mode
    )
    with wave.open(str(wav), "rb") as fh:
        assert (fh.getframerate(), fh.getnchannels(), fh.getsampwidth()) == (SAMPLE_RATE, 1, 2), (
            f"{wav.name} must be 16 kHz mono s16le"
        )
        pcm = fh.readframes(fh.getnframes())
    mic = WavMic(pcm, frame_samples)
    short, long_s, after = segmentation_windows_config()
    denoise_on, agc = daemon.denoise_config()
    rescue_on, snr, cfg_delay = daemon.commands_rescue_config()
    offer_delay = cfg_delay if rescue_floor_s is None else rescue_floor_s
    logs: list[str] = []
    sess = daemon.LiveSession(
        set_state=lambda s: None,
        engine=eng,
        paste=deliver,
        emit=lambda t: logs.append(f"EMIT {t!r}"),
        vad_threshold=segmentation_vad_threshold(),
        end_silence_short_s=short,
        end_silence_long_s=long_s,
        long_after_s=after,
        preroll_s=segmentation_preroll_s(),
        min_speech_duration=segmentation_min_speech_duration(),
        denoise=denoise_on,
        agc_target_dbfs=agc,
        gate=gate,
        gate_match=daemon.make_gate_match(cmap, mode),
        energy_rescue=rescue_on,
        rescue_min_snr_db=snr,
        rescue_offer_delay_s=offer_delay,
        recorder=lambda: mic,
        log=logs.append,
        dbg=dbg,
    )
    with Seams() as seams:
        if not sess.press():
            raise SystemExit(f"press refused for {wav.name}")
        while not mic.idle():
            time.sleep(0.002)  # yield the GIL to the reader thread
        sess.release()  # synchronous drain: the tail lands before return
    new = sorted({p.name for p in dbg.root.glob("session-*")} - before)
    events = "".join((dbg.root / s / "events.jsonl").read_text() for s in new)
    if logs:
        for line in logs:
            print(f"       [session] {line}")
    return {
        "events": events,
        "pastes": len(seams.pastes),
        "runs": [r for r, _ in seams.runs],
        "arg_calls": list(seams.arg_calls),
        # paste TEXT exists only here: the daemon's paste event omits it
        # (privacy), the seam catches it in memory for the retired-line check
        "paste_texts": [str(t) for t, _ in seams.pastes],
        # the daemon only logs a replacement to the session log, never
        # to the event stream, so the audit counts it here
        "rescue_replacements": sum(1 for line in logs if "pending candidate replaced" in line),
    }


def parse_events(text: str) -> dict:
    """One take's worth of daemon events, reduced to gradeable rows."""
    rows = {
        "segments": [],
        "skips": [],
        "commands": [],
        "pastes": [],
        "transcribes": [],
        "refusals": 0,
        "onsets": [],
        "seg_bounds": [],
        "rescue_bursts": 0,
        "rescue_fires": 0,
        "rescue_burst_detail": [],
    }
    for line in text.splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        ev = e.get("ev")
        if ev == "segment_emit":
            rows["segments"].append(e.get("g"))
            rows["seg_bounds"].append(
                (e.get("start_sample", 0) / SAMPLE_RATE, e.get("end_sample", 0) / SAMPLE_RATE)
            )
        elif ev == "segment_skip":
            rows["skips"].append(e.get("reason"))
        elif ev == "deliver" and e.get("route") in ("command", "router_mode"):
            rows["commands"].append(e.get("cmd"))
        elif ev == "deliver" and e.get("route") == "paste":
            rows["pastes"].append(e.get("app"))
        elif ev == "deliver" and e.get("route") == "dictate_refused":
            rows["refusals"] += 1
        elif ev == "transcribe":
            rows["transcribes"].append(e.get("text") or e.get("words") or "")
        elif ev == "vad_onset":
            rows["onsets"].append(e.get("sample", 0) / SAMPLE_RATE)
        elif ev == "rescue_burst":
            rows["rescue_bursts"] += 1
            rows["rescue_burst_detail"].append(
                {
                    "held_s": e.get("held_s"),
                    "released_by": e.get("released_by"),
                    "burst_start_s": round(e.get("start_sample", 0) / SAMPLE_RATE, 3),
                    "burst_end_s": round(e.get("stop_sample", 0) / SAMPLE_RATE, 3),
                }
            )
        elif ev == "rescue_decode" and e.get("fired"):
            rows["rescue_fires"] += 1
    return rows


def _words(text: str) -> str:
    """Lowercased word-only form: STT capitalizes and punctuates at will
    ('What can I click? '), only the words are ground truth."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def grade(
    name: str,
    rows: dict,
    arg_calls: list[tuple[str, str | None]] = (),
    paste_texts: list[str] = (),
) -> dict:
    doc = read_sidecar(RECORDINGS / "expected" / f"{name}.toml")
    expected = [str(e.get("result", "")) for e in doc["expected"]]
    exp_cmds = [r.split(" ", 1)[1] for r in expected if r.startswith("command ")]
    exp_texts = [r for r in expected if r == "text"]
    exp_pastes = [r.split(" ", 1)[1] for r in expected if r.startswith("paste ")]
    # the argument an `arg`-keyed line expects the verb to have routed
    # with, aligned positionally with exp_cmds
    exp_args = [
        e.get("arg") for e in doc["expected"] if str(e.get("result", "")).startswith("command ")
    ]
    problems: list[str] = []
    if rows["commands"] != exp_cmds:
        problems.append(f"commands: got {rows['commands']} want {exp_cmds}")
    if exp_texts and not rows["transcribes"]:
        problems.append(
            f"{len(exp_texts)} text entries expected, daemon produced no transcribe text"
        )
    if not exp_cmds and rows["commands"]:
        problems.append(f"nothing may fire, daemon delivered {rows['commands']}")
    # A retired command (result = "paste ...") must arrive as dictated
    # words. Checked by CONTENT, never position: each retired phrase must
    # be among the pasted texts. The count is strict too — a read-through
    # ends in dictation mode, so exactly one extra drain paste is present
    # (the baseline carries it); more means phantom dictation.
    if exp_pastes:
        heard = [_words(t) for t in paste_texts]
        missing = [p for p in exp_pastes if _words(p) not in heard]
        if missing or len(paste_texts) != len(exp_pastes) + 1:
            problems.append(
                f"retired phrases: want {len(exp_pastes)} dictation pastes "
                f"+ 1 tail in dictation mode, got {paste_texts}"
            )
    timing = None
    if exp_cmds and rows["onsets"]:
        starts = [e["start_s"] for e in doc["expected"] if e.get("start_s")]
        ends = [e["end_s"] for e in doc["expected"] if e.get("end_s")]
        n = min(len(starts), len(rows["onsets"]))
        if n:
            # n above already cuts the pair to the shorter side, so a length
            # mismatch here is expected, not an error.
            deltas = [round(o - s, 2) for o, s in zip(rows["onsets"], starts, strict=False)]
            timing = {
                "deltas_s": deltas,
                "max_abs": max(abs(d) for d in deltas),
                "mean": round(sum(deltas) / len(deltas), 3),
                "rescue_bursts": rows["rescue_bursts"],
                "rescue_fires": rows["rescue_fires"],
                "vad_opens": len(rows["onsets"]),
            }
        # Close-side latency: where the pipeline CLOSED the speech vs the
        # recorded end. Pairs positionally with aligned ground-truth ends;
        # entries never detected carry no ground truth, so this covers the
        # detected subset only.
        m = min(len(ends), len(rows["seg_bounds"]))
        if m:
            # m above already cuts the pair to the shorter side, so a length
            # mismatch here is expected, not an error.
            closes = [round(b[1] - s, 2) for b, s in zip(rows["seg_bounds"], ends, strict=False)]
            timing = timing or {"max_abs": 0.0}
            timing.update(
                {
                    "close_deltas_s": closes,
                    "close_mean": round(sum(closes) / len(closes), 3),
                    "close_max": max(abs(c) for c in closes),
                }
            )
    # Per-entry verdicts (compare mode): the unit of comparison is the
    # entry, never the count.
    # Expected commands align positionally with the fired sequence, so a
    # false fire shifts the tail and fails it — rejection by construction.
    fired = rows["commands"]
    called = arg_calls
    entries: list[dict] = []
    for i, want in enumerate(exp_cmds):
        got = fired[i] if i < len(fired) else None
        ok = got == want
        entry = f"command {want}"
        want_arg = exp_args[i] if i < len(exp_args) else None
        if want_arg is not None:
            # Argument verbs (map `args = true`: open, click, ...) fire on
            # the verb alone — firing `open` proves nothing unless the
            # spoken argument rode with it. The board records both.
            heard = called[i][1] if i < len(called) else None
            entry = f"command {want} {want_arg}"
            if got is not None:
                got = f"{got} {heard!r}"
                if heard != want_arg:
                    problems.append(
                        f"command {want}: expected argument {want_arg!r}, routed {heard!r}"
                    )
            ok = ok and heard == want_arg
        entries.append({"entry": entry, "got": got, "pass": ok})
    entries.extend(
        {"entry": "unexpected command", "got": extra, "pass": False}
        for extra in fired[len(exp_cmds) :]
    )
    entries.extend(
        {
            "entry": f"paste {phrase}",
            "got": ", ".join(repr(t) for t in paste_texts),
            "pass": _words(phrase) in {_words(t) for t in paste_texts},
        }
        for phrase in exp_pastes
    )
    if exp_texts:
        entries.append(
            {
                "entry": f"dictation x{len(exp_texts)}",
                "got": f"{len(rows['transcribes'])} transcribes",
                "pass": bool(rows["transcribes"]),
            }
        )
    return {
        "take": name,
        "green": not problems,
        "problems": problems,
        "entries": entries,
        "segments": len(rows["segments"]),
        "rescue_burst_detail": rows["rescue_burst_detail"],
        "speech_mode_skips": rows["skips"].count("speech_mode"),
        "refusals": rows["refusals"],
        "pastes": len(rows["pastes"]),
        "defects": [e["text"] for e in doc["expected"] if e.get("defect")],
        "transcribed": rows["transcribes"],
        "timing": timing,
    }


def wav_duration_s(wav: Path) -> float:
    with wave.open(str(wav), "rb") as fh:
        return fh.getnframes() / fh.getframerate()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument(
        "--out",
        type=Path,
        default=None,
        help="scoreboard path (default: stamped name in the corpus)",
    )
    ap.add_argument(
        "--frame-ms",
        type=int,
        default=160,
        help="frame length fed to the session in ms (VS-3.22"
        " experiment; default 160 = capture.FRAME_S)",
    )
    ap.add_argument(
        "--rescue-floor-s",
        type=float,
        default=None,
        help="override [commands].rescue_offer_delay_s for the"
        " replay (VS-3.19 audit seam; default = config, i.e."
        " the production default 0.5 s)",
    )
    a = ap.parse_args()
    if a.frame_ms < 1:
        raise SystemExit("--frame-ms must be a positive number of ms")
    if a.rescue_floor_s is not None and a.rescue_floor_s < 0:
        raise SystemExit("--rescue-floor-s must be >= 0")
    frame_samples = a.frame_ms * SAMPLE_RATE // 1000  # int ms @ 16 kHz
    # Audit seam: the floor is a LiveSession constructor arg;
    # None follows config (run_take reads it per take), a flag value
    # overrides. The board records the EFFECTIVE value so it stays self-
    # describing without the flag.
    rescue_floor = (
        a.rescue_floor_s if a.rescue_floor_s is not None else daemon.commands_rescue_config()[2]
    )

    wavs = {p.stem: p for p in sorted((RECORDINGS / "wavs").glob("*.wav"))}
    names = [n for n in (a.only or wavs) if n in wavs]
    if not names:
        raise SystemExit("no takes with wavs")
    names = take_order(names)
    print(f"[run] {len(names)} takes: {names}")

    cmap = load_map(daemon.exec_command_map_path(None))
    profile = load_profile()
    gate = daemon.make_command_gate(profile, cmap)
    eng = get_engine(profile.engine, profile)
    print(
        f"[run] engines warm: dictation={eng.name} gate={'vosk' if gate else 'none'}",
        file=sys.stderr,
    )

    with tempfile.TemporaryDirectory(prefix="vc-corpus-") as tmp:
        dbg = DebugLog(root=Path(tmp), enabled=True)
        results = []
        for name in names:
            t0 = time.monotonic()
            cpu0 = os.times()
            wall0 = time.perf_counter()
            out = run_take(wavs[name], cmap, gate, eng, dbg, frame_samples, a.rescue_floor_s)
            cpu1 = os.times()
            # CPU accounting: process user+sys seconds (os.times
            # covers every thread, reader and worker included) for one
            # take's replay, against the take's own audio length.
            cpu_s = round(cpu1.user + cpu1.system - cpu0.user - cpu0.system, 3)
            wall_s = round(time.perf_counter() - wall0, 3)
            rows = parse_events(out["events"])
            r = grade(name, rows, out["arg_calls"], out["paste_texts"])
            audio_s = wav_duration_s(wavs[name])
            r["cpu_s"] = cpu_s
            r["wall_s"] = wall_s
            r["rescue_replacements"] = out["rescue_replacements"]
            r["audio_s"] = round(audio_s, 3)
            r["cpu_per_audio_s"] = round(cpu_s / audio_s, 3) if audio_s else None
            results.append(r)
            mark = "GREEN" if r["green"] else "RED  "
            print(
                f"[run] {mark} {name}: {r['segments']} segments, "
                f"{len(rows['transcribes'])} transcribes, "
                f"{len(rows['pastes'])} pastes, "
                f"{len(rows['commands'])} commands "
                f"({rows['commands']}), {time.monotonic() - t0:.0f} s"
            )
            for p in r["problems"]:
                print(f"       {p}")
            if r["defects"]:
                print(f"       (recorded defect annotations: {r['defects']})")

    stamp = time.strftime("%Y%m%dT%H%M%S")
    out_path = a.out or RECORDINGS / f"scoreboard-{stamp}.json"
    results.sort(key=lambda r: names.index(r["take"]))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(
            {"runner": "production-session", "rescue_floor_s": rescue_floor, "takes": results},
            indent=2,
        )
    )
    green = sum(1 for r in results if r["green"])
    print(f"[run] {green}/{len(results)} GREEN -> {out_path}")
    return 0 if green == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
