#!/usr/bin/env python3
"""Detection-pipeline performance probe (metrics only).

Drives the same production path the scoreboard uses (tests/bench/run.py:
one real LiveSession per take — reader thread, denoise stage, StreamVad,
command gate, energy rescue, worker, deliver router — with only the device
edges replaced), paced in WALL time: the fake mic releases one 160 ms frame
per 160 ms of wall clock. The workload is N paced passes over the full
tests/audio/corpus/ inside one process (protocol: the corpus
at real-time pacing is the reference workload). The frame-deadline
watchdog is active for every frame.

Artifacts written to --out (one directory per denoise variant):
  stage_cpu.csv / stage_cpu.md  per-stage CPU (time.thread_time) and wall
  rss.csv                       process RSS sampled at 1 Hz
  frame_misses.log              capture frames whose processing exceeded the
                                frame budget, each with the reader thread's
                                watchdog stack samples for that window
  tracemalloc.txt               Python-heap top-10 at pass 1 / middle / last
  stats.json                    session tallies, env, pacing, pass boundaries
  flame-whole-run.svg/.speed      py-spy -i 20ms, whole run
  flame-focus-window.svg/.speed   py-spy -i 1ms, 60 s window triggered while
                                  ASR work is active

py-spy needs ptrace; outside a user namespace the container's yama scope
denies it, so launch the whole probe under `unshare -Ur` (see the run README).

    taskset -c 0-7 unshare -Ur .venv/bin/python tests/bench/perf_probe.py \
        --passes 6 --denoise off --out tests/bench/results/perf-2026-12-14/off
    taskset -c 8-15 unshare -Ur .venv/bin/python tests/bench/perf_probe.py \
        --passes 4 --denoise on --out .../on
"""

from __future__ import annotations

import argparse
import csv
import functools
import json
import os
import signal
import subprocess
import sys
import threading
import time
import tracemalloc
import wave
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "4")  # AGENTS.md host rule: off the LLM server

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run import Seams  # noqa: E402  (bench runner seam reuse)
from linux_voice_access import daemon, decide, executors  # noqa: E402
from linux_voice_access.commandgate import CommandGate  # noqa: E402
from linux_voice_access.debuglog import DebugLog  # noqa: E402
from linux_voice_access.denoise import DenoiseStage  # noqa: E402
from linux_voice_access.grammar import load_map  # noqa: E402
from linux_voice_access.ptt import (  # noqa: E402 - linux-voice-access imports need the src/ path set above
    ptt_dynamic_config,
    ptt_end_silence_s,
    ptt_min_speech_duration,
    ptt_preroll_s,
    ptt_vad_threshold,
)
from linux_voice_access.rescue import EnergyRescuer  # noqa: E402
from linux_voice_access.stt.engines import (  # noqa: E402 - linux-voice-access imports need the src/ path set above
    SAMPLE_RATE,
    get_engine,
    load_profile,
)
from linux_voice_access.vad import StreamVad  # noqa: E402

CORPUS = REPO / "tests/audio/corpus"
PYSPY = REPO / ".venv/bin/py-spy"


class StageAcc:
    """Per-stage thread-CPU/wall accumulation. thread_time() counts only the
    calling thread's own CPU, so a sleeping or queue-blocked call contributes
    wall time but ~no CPU — the two columns together separate busy work from
    waiting."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self._lock = threading.Lock()

    def record(self, name: str, cpu_s: float, wall_s: float, exc: bool) -> None:
        with self._lock:
            row = self.rows.setdefault(
                name,
                {
                    "calls": 0,
                    "cpu_s": 0.0,
                    "wall_s": 0.0,
                    "max_wall_s": 0.0,
                    "errors": 0,
                    "threads": set(),
                },
            )
            row["calls"] += 1
            row["cpu_s"] += cpu_s
            row["wall_s"] += wall_s
            row["max_wall_s"] = max(row["max_wall_s"], wall_s)
            row["threads"].add(threading.current_thread().name)
            if exc:
                row["errors"] += 1

    def wrap(self, name: str, fn):
        @functools.wraps(fn)
        def inner(*a, **kw):
            c0, w0 = time.thread_time(), time.monotonic()
            try:
                out = fn(*a, **kw)
            except BaseException:
                self.record(name, time.thread_time() - c0, time.monotonic() - w0, True)
                raise
            self.record(name, time.thread_time() - c0, time.monotonic() - w0, False)
            return out

        return inner


ACC = StageAcc()
T0 = time.monotonic()  # the run's origin for every timestamp here


def now_iso() -> str:
    return time.strftime("%H:%M:%S", time.localtime()) + f".{int(time.time() % 1 * 1000):03d}"


class Watchdog:
    """Stack sampler for miss attribution: every interval, grab
    sys._current_frames() for the live-session threads and keep the samples.
    A frame miss is detected by the mic wrapper (which knows the frame supply
    timestamps), and every sample inside that processing window is written to
    frame_misses.log with the miss — so the stacks come from inside the
    over-budget processing, not from after it moved on."""

    def __init__(self, interval_s: float, log_path: Path) -> None:
        self.interval_s = interval_s
        self.log_path = log_path
        self.samples: list[tuple[float, int, tuple[str, ...]]] = []
        self.names: dict[int, str] = {}
        self.misses: list[dict] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="perf-watchdog")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5.0)

    def _loop(self) -> None:
        for t in threading.enumerate():
            self.names[t.ident] = t.name
        while not self._stop.wait(self.interval_s):
            ts = time.monotonic()
            while self.samples and ts - self.samples[0][0] > 60.0:
                self.samples.pop(0)  # oldest first: a flat 60 s ring
            for ident, frame in sys._current_frames().items():
                name = self.names.get(ident)
                if name is None:  # refresh thread names occasionally
                    name = next((t.name for t in threading.enumerate() if t.ident == ident), None)
                    self.names[ident] = name or "?"
                if not (name or "").startswith(("linux-voice-access-live", "perf-watchdog")):
                    continue
                stack = []
                fr: object | None = frame
                while fr is not None:
                    code = fr.f_code
                    stack.append(f"{code.co_name} ({Path(code.co_filename).name}:{fr.f_lineno})")
                    fr = fr.f_back
                self.samples.append((ts, ident, tuple(stack)))

    def stacks_in(self, lo: float, hi: float) -> list[tuple[float, str, tuple]]:
        return [
            (ts - lo, self.names.get(ident, "?"), stack)
            for ts, ident, stack in self.samples
            if lo < ts <= hi
        ]

    def report_miss(
        self, take: int, frame_idx: int, proc_s: float, lo: float, hi: float, frame_s: float
    ) -> None:
        self.misses.append(
            {
                "take": take,
                "frame": frame_idx,
                "proc_s": round(proc_s, 4),
                "budget_s": frame_s,
                "at_wall": now_iso(),
            }
        )
        with self.log_path.open("a") as fh:
            fh.write(
                f"MISS take={take} frame={frame_idx} "
                f"proc={proc_s * 1000:.0f}ms budget={frame_s * 1000:.0f}ms "
                f"at={now_iso()} elapsed={hi - T0:.1f}s\n"
            )
            for off, name, stack in self.stacks_in(lo, hi):
                if name == "perf-watchdog":
                    continue
                fh.write(f"  +{off * 1000:6.0f}ms [{name}] " + " <- ".join(stack) + "\n")

    def write_summary(self, variant: str) -> None:
        with self.log_path.open("a") as fh:
            fh.write(
                f"\nSUMMARY variant={variant} misses={len(self.misses)} "
                f"(threshold: processing time > frame budget)\n"
            )


class PacedMic:
    """The paced mic seam: frame i is released at t0 + (i+1)*frame_s, exactly
    like a 16 kHz capture delivering 160 ms chunks. Exhausted queue yields
    b"" while the session is open (silent live mic), None after stop()
    (closed pipe) — the FakeRec protocol test_live.py and run.py use.

    The wrapper also owns frame-deadline accounting: processing of frame i
    runs between frame() returning and the next next_frame() being entered, so
    gap = entry - prev_return > budget means the reader fell behind the
    capture deadline by that much."""

    def __init__(
        self, pcm: bytes, frame_samples: int, frame_s: float, take: int, watchdog: Watchdog
    ) -> None:
        self._q = [pcm[i : i + frame_samples * 2] for i in range(0, len(pcm), frame_samples * 2)]
        self._frame_s = frame_s
        self._take = take
        self._wd = watchdog
        self._t0: float | None = None
        self._idx = 0
        self._prev_return: float | None = None
        self.stopped = False

    def start(self) -> None:
        pass

    def next_frame(self) -> bytes | None:
        entry = time.monotonic()
        if self._t0 is None:
            self._t0 = entry
        if self._prev_return is not None and self._frame_s > 0:
            gap = entry - self._prev_return
            if gap > self._frame_s:
                self._wd.report_miss(
                    self._take, self._idx, gap, self._prev_return, entry, self._frame_s
                )
        if self._q:
            if self._frame_s > 0:
                due = self._t0 + (self._idx + 1) * self._frame_s
                wait = due - entry
                if wait > 0:
                    time.sleep(wait)
            self._idx += 1
            out = self._q.pop(0)
            self._prev_return = time.monotonic()
            return out
        self._prev_return = entry
        if self.stopped:
            return None
        time.sleep(0.0005)
        return b""

    def stop(self) -> None:
        self.stopped = True

    def idle(self) -> bool:
        return not self._q


class PerfSeams(Seams):
    """run.py's effect-edge stubs, plus timers around the stubbed paste and
    executor so the deliver stage's last two calls are accounted for."""

    def __enter__(self):
        seams = super().__enter__()
        daemon.paste_text = ACC.wrap("edge.paste_stub", daemon.paste_text)
        executors.run = ACC.wrap("edge.executor_stub", executors.run)
        return seams


def rss_kb() -> int:
    with open("/proc/self/status") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    return -1


def _proc_cpu_s() -> float:
    """Own-process user+system CPU (utime+stime) from /proc/self/stat —
    os.times() would add the py-spy recorders' CPU."""
    fields = Path("/proc/self/stat").read_text().split(") ")[1].split()
    ticks = int(fields[11]) + int(fields[12])
    return ticks / os.sysconf("SC_CLK_TCK")


class RssSampler(threading.Thread):
    def __init__(self, csv_path: Path, interval_s: float) -> None:
        super().__init__(target=self._loop, name="perf-rss", daemon=True)
        self.csv_path, self.interval_s, self._stop = csv_path, interval_s, threading.Event()

    def _loop(self) -> None:
        with self.csv_path.open("w") as fh:
            w = csv.writer(fh)
            w.writerow(["elapsed_s", "wall_iso", "rss_kb"])
            while not self._stop.wait(self.interval_s):
                w.writerow([round(time.monotonic() - T0, 2), now_iso(), rss_kb()])
                fh.flush()

    def stop(self) -> None:
        self._stop.set()


def tracemalloc_snapshot(label: str, fh, prev):
    snap = tracemalloc.take_snapshot()
    total = sum(st.size for st in snap.statistics("filename"))
    fh.write(
        f"\n===== tracemalloc @{label} (elapsed {time.monotonic() - T0:.0f} s, "
        f"python heap total {total / 1e6:.1f} MiB) — top-10 by size =====\n"
    )
    for st in snap.statistics("lineno")[:10]:
        fh.write(f"{st}\n")
    if prev is not None:
        fh.write(f"--- {label} vs previous snapshot (top-10 diff) ---\n")
        for st in snap.compare_to(prev, "lineno")[:10]:
            fh.write(f"{st}\n")
    return snap


class PySpy:
    """py-spy record children (one SVG, one speedscope JSON — py-spy writes a
    single format per process). Must run inside the same user namespace as
    the probe (unshare -Ur) or the kernel's ptrace policy denies the attach."""

    def __init__(self, tag: str, out_dir: Path, interval: str, duration_s: float) -> None:
        self.tag = tag
        self.svg = out_dir / f"flame-{tag}.svg"
        self.speed = out_dir / f"flame-{tag}.speed"
        base = [
            str(PYSPY),
            "record",
            "-p",
            str(os.getpid()),
            "-i",
            interval,
            "-d",
            str(int(duration_s)),
            "--subprocesses",
        ]
        self.procs = []
        if not PYSPY.is_file():
            print(f"[probe] py-spy missing at {PYSPY}: flamegraphs skipped", flush=True)
            return
        for fmt, path in (("svg", self.svg), ("speedscope", self.speed)):
            log = (out_dir / f"py-spy-{tag}-{fmt}.log").open("w")
            args = [*base, "-o", str(path)]
            if fmt != "svg":
                args += ["--format", fmt]
            self.procs.append(subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT))

    def stop(self) -> None:
        for p in self.procs:
            if p.poll() is None:
                p.send_signal(signal.SIGINT)  # writes output, unlike SIGKILL
        for p in self.procs:
            try:
                p.wait(120)
            except subprocess.TimeoutExpired:
                p.kill()
        if self.speed.is_file() and self.speed.stat().st_size > 150e6:
            self.speed.unlink()  # keep the SVG, drop an oversized speed file


def run_paced_take(
    wav: Path, seq: int, cmap, gate, eng, dbg, watchdog, frame_samples: int, frame_s: float
) -> dict:
    """One corpus take through one real LiveSession, paced (see run.py's
    run_take for the production machinery each argument wires)."""
    mode = daemon.RouterMode()
    deliver = daemon.make_deliver(
        cmap, 750, "ctrl+v", {"konsole": "ctrl+shift+v"}, dbg, router_mode=mode
    )
    deliver = ACC.wrap("router.deliver", deliver)
    gate_match = ACC.wrap("router.gate_match", daemon.make_gate_match(cmap, mode))
    with wave.open(str(wav), "rb") as fh:
        assert (fh.getframerate(), fh.getnchannels(), fh.getsampwidth()) == (SAMPLE_RATE, 1, 2), (
            f"{wav.name} must be 16 kHz mono s16le"
        )
        pcm = fh.readframes(fh.getnframes())
    mic = PacedMic(pcm, frame_samples, frame_s, seq, watchdog)
    dyn, short, long_s, after = ptt_dynamic_config()
    denoise_on, agc = daemon.denoise_config()
    rescue_on, snr, offer_delay = daemon.commands_rescue_config()
    sess = daemon.LiveSession(
        set_state=lambda s: None,
        engine=eng,
        paste=deliver,
        emit=lambda t: None,
        end_silence_s=ptt_end_silence_s(),
        vad_threshold=ptt_vad_threshold(),
        dynamic_end_silence=dyn,
        end_silence_short_s=short,
        end_silence_long_s=long_s,
        long_after_s=after,
        preroll_s=ptt_preroll_s(),
        min_speech_duration=ptt_min_speech_duration(),
        denoise=denoise_on,
        agc_target_dbfs=agc,
        gate=gate,
        gate_match=gate_match,
        energy_rescue=rescue_on,
        rescue_min_snr_db=snr,
        rescue_offer_delay_s=offer_delay,
        recorder=lambda: mic,
        log=lambda t: None,
        dbg=dbg,
    )
    with PerfSeams():
        if not sess.press():
            raise SystemExit(f"press refused for {wav.name}")
        while not mic.idle():
            time.sleep(0.002)  # yield the GIL to the reader thread
        sess.release()  # synchronous drain: the worker is done when we return


def patch_stages(eng) -> None:
    """The sanctioned instrumentation: wrap stage entry points from here.
    Every target is asserted to exist so a production rename fails loudly
    instead of silently zeroing a row."""
    targets = [
        (StreamVad, "feed", "reader.vad_feed"),
        (EnergyRescuer, "feed", "reader.rescuer_feed"),
        (DenoiseStage, "feed", "reader.denoise_feed"),
        (daemon.LiveSession, "_emit_segment", "reader.emit_segment"),
        (daemon.LiveSession, "_gate_slice", "reader.gate_slice"),
        (daemon.LiveSession, "_append_raw", "reader.gate_copy"),
        (daemon.LiveSession, "_offer_rescue", "reader.rescue_offer"),
        (daemon.LiveSession, "_rescue_route", "worker.rescue_route"),
        (decide, "segment_route", "worker.decide_route"),
        (CommandGate, "text", "worker.gate_decode"),
        (DebugLog, "frame", "debug.tee_raw"),
        (DebugLog, "event", "debug.event_io"),
    ]
    for owner, attr, stage in targets:
        assert hasattr(owner, attr), f"seam {owner}.{attr} vanished"
        setattr(owner, attr, ACC.wrap(stage, getattr(owner, attr)))
    eng.transcribe = ACC.wrap("worker.asr_transcribe", eng.transcribe)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--passes",
        type=int,
        default=6,
        help="full-corpus passes, real-time paced (VS-96 final protocol: OFF 6, ON 4)",
    )
    ap.add_argument(
        "--denoise",
        choices=["off", "on"],
        default="off",
        help="off = repo config with [denoise].enabled flipped "
        "to false; on = repo config as shipped (decision-30)",
    )
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--frame-ms", type=int, default=160)
    ap.add_argument(
        "--focus-after-transcribes",
        type=int,
        default=25,
        help="start the 1 ms focus flamegraph once this many "
        "ASR calls have completed (guarantees a busy window)",
    )
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    frame_s = a.frame_ms / 1000.0
    frame_samples = a.frame_ms * SAMPLE_RATE // 1000

    # The repo linux-voice-access.toml carries [denoise] enabled = true, so the
    # AS-IS repo config is the ON variant
    # and the OFF variant needs a copy with the table's enabled flipped to
    # false — a full rewrite would silently drop the [ptt]/[stt]/[commands]
    # tuning the scoreboard path runs on.
    repo_cfg = REPO / "linux-voice-access.toml"
    if not os.environ.get("LINUX_VOICE_ACCESS_CONFIG"):
        if a.denoise == "on":
            os.environ["LINUX_VOICE_ACCESS_CONFIG"] = str(repo_cfg)
        else:
            head, sep, tail = repo_cfg.read_text().partition("[denoise]")
            if not sep:
                raise SystemExit("no [denoise] table in repo config")
            body, nxt, rest = tail.partition("\n[")
            body = body.replace("enabled = true", "enabled = false", 1)
            cfg = Path(f"/tmp/vc-perf-denoise-off-{os.getpid()}.toml")
            cfg.write_text(head + sep + body + ("\n[" + rest if nxt else ""))
            os.environ["LINUX_VOICE_ACCESS_CONFIG"] = str(cfg)

    denoise_on, agc = daemon.denoise_config()
    rescue_on, snr, offer_delay = daemon.commands_rescue_config()
    if denoise_on != (a.denoise == "on"):
        raise SystemExit(
            f"--denoise {a.denoise} but effective config says "
            f"{denoise_on} via {os.environ['LINUX_VOICE_ACCESS_CONFIG']}"
        )

    wavs = sorted(CORPUS.glob("*.wav"))
    assert wavs, f"no corpus wavs in {CORPUS}"

    cmap = load_map(daemon.exec_command_map_path(None))
    profile = load_profile()
    gate = daemon.make_command_gate(profile, cmap)
    eng = get_engine(profile.engine, profile)
    patch_stages(eng)
    print(
        f"[probe] engine={eng.name} gate={'on' if gate else 'none'} "
        f"denoise={denoise_on} rescue={rescue_on} "
        f"cores={len(os.sched_getaffinity(0))} "
        f"OMP_NUM_THREADS={os.environ.get('OMP_NUM_THREADS')}",
        flush=True,
    )

    dbg_dir = Path(f"/tmp/vc-perf-dbg-{os.getpid()}")
    dbg = DebugLog(root=dbg_dir, enabled=True)  # the scoreboard path's tee
    watchdog = Watchdog(0.02, a.out / "frame_misses.log")
    rss = RssSampler(a.out / "rss.csv", 1.0)
    tracemalloc.start(1)
    tm_log = (a.out / "tracemalloc.txt").open("w")
    prev = tracemalloc_snapshot("start", tm_log, None)

    whole = PySpy("whole-run", a.out, "20ms", 3600)
    focus_slot: list[PySpy | None] = [None]
    watchdog.start()
    rss.start()

    seq = 0
    passes_total = a.passes
    total_takes = passes_total * len(wavs)
    pass_ends: list[float] = []
    tallies = {"transcribes": 0}
    transcribe_marks: list[float] = []
    raw = eng.transcribe  # wrapped method; count on successful returns

    def counted(sr_samples):
        out = raw(sr_samples)
        transcribe_marks.append(time.monotonic() - T0)
        tallies["transcribes"] += 1
        if focus_slot[0] is None and len(transcribe_marks) == a.focus_after_transcribes:
            print("[probe] focus flamegraph window: ASR is busy, starting 60 s @1 ms", flush=True)
            focus_slot[0] = PySpy("focus-window", a.out, "1ms", 60)
        return out

    eng.transcribe = counted

    session_t0 = time.monotonic()
    take_durs: list[float] = []
    while seq < total_takes:
        wav = wavs[seq % len(wavs)]
        t0 = time.monotonic()
        run_paced_take(wav, seq, cmap, gate, eng, dbg, watchdog, frame_samples, frame_s)
        take_durs.append(time.monotonic() - t0)
        seq += 1
        if seq % len(wavs) == 0:
            done_pass = seq // len(wavs)
            pass_ends.append(time.monotonic() - session_t0)
            print(
                f"[probe] pass {done_pass}/{passes_total} done at "
                f"{pass_ends[-1]:.0f}s, rss {rss_kb() // 1024} MiB",
                flush=True,
            )
            if done_pass in (1, passes_total // 2, passes_total):
                prev = tracemalloc_snapshot(f"pass{done_pass}-end", tm_log, prev)
    wall_s = time.monotonic() - session_t0

    eng.transcribe = raw
    if focus_slot[0] is not None:
        focus_slot[0].stop()
    whole.stop()
    watchdog.stop()
    rss.stop()
    prev = tracemalloc_snapshot("end", tm_log, prev)
    tracemalloc.stop()
    tm_log.close()
    watchdog.write_summary(a.denoise)

    wall_total = time.monotonic() - T0
    stage_rows = []
    for stage in sorted(ACC.rows):
        r = ACC.rows[stage]
        stage_rows.append(
            {
                "variant": a.denoise,
                "stage": stage,
                "threads": "+".join(sorted(r["threads"])),
                "calls": r["calls"],
                "cpu_s": round(r["cpu_s"], 3),
                "cpu_s_per_pass": round(r["cpu_s"] / passes_total, 4),
                "wall_s": round(r["wall_s"], 3),
                "max_wall_s": round(r["max_wall_s"], 4),
                "errors": r["errors"],
                "cpu_per_wall_s": round(r["cpu_s"] / wall_s, 6),
            }
        )
    with (a.out / "stage_cpu.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(stage_rows[0]))
        w.writeheader()
        w.writerows(stage_rows)

    stats = {
        "variant": a.denoise,
        "python": sys.version,
        "env": {
            "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS"),
            "LINUX_VOICE_ACCESS_CONFIG": os.environ.get("LINUX_VOICE_ACCESS_CONFIG"),
            "affinity_cores": sorted(os.sched_getaffinity(0)),
        },
        "denoise": {"enabled": denoise_on, "agc_target_dbfs": agc},
        "rescue": {"enabled": rescue_on, "min_snr_db": snr, "offer_delay_s": offer_delay},
        "engine": eng.name,
        "pacing": {
            "frame_ms": a.frame_ms,
            "paced": True,
            "passes": passes_total,
            "pass_ends_s": [round(p, 1) for p in pass_ends],
            "wall_s": round(wall_s, 1),
            "takes": seq,
            "audio_files": len(wavs),
            "per_take_wall_s_mean": round(sum(take_durs) / len(take_durs), 3),
        },
        "totals": {
            "asr_calls": tallies["transcribes"],
            "frame_misses": len(watchdog.misses),
            "first_misses": watchdog.misses[:20],
        },
        "focus_window_first_transcribe_elapsed_s": transcribe_marks[: a.focus_after_transcribes][-1]
        if len(transcribe_marks) >= a.focus_after_transcribes
        else None,
        "process_cpu_s_self_only": _proc_cpu_s(),
        "wall_total_s": round(wall_total, 1),
        "rss_end_kb": rss_kb(),
    }
    (a.out / "stats.json").write_text(json.dumps(stats, indent=2))
    print(
        f"[probe] done: {seq} takes in {wall_s:.0f}s wall, "
        f"{tallies['transcribes']} ASR calls, "
        f"{len(watchdog.misses)} frame misses -> {a.out}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
