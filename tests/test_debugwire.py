#!/usr/bin/env python3
"""test_debugwire.py — HS-76.8 integration: daemon wiring of the debug
capture. The unit suites (test_debuglog.py writer, test_missed_speech_audit.py
reader) own the file format; THIS suite owns the seams:

  1. debug off = byte-identical daemon: no directory, no events, pastes as
     before (the privacy floor — proves every call site is a real no-op)
  2. live session with debug on: tee audio + event flow through the fakes
  3. missed-audio end-to-end: audio in the session WAV with NO vad event
     (test-double VAD never reports bounds) -> the analyzer classifies the
     loud window as CANDIDATE — the owner's corpus, proven in one process
  4. real StreamVad end-to-end (skips without sherpa/model/corpus): VAD
     transition events, seg-gN.wav byte-identical to its sample-offset
     slice of the continuous file, analyzer covers every spoken utterance
  5. make_deliver event routing (paste / command / failed command), with
     the worker's sid/g context merged in
  6. worker_died: a paste raising outside the caught classes lands in the
     event log while the drain still completes
  7. [debug] config parsing + --debug flag wiring

Style copied from test_live.py (plain script, check() accumulating FAILS).
No X, no mic, no network: everything is fakes, tmp dirs and patched
module attributes.
"""
import array
import json
import math
import sys
import tempfile
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voicectl import daemon
from voicectl.daemon import DebugLog, LiveSession, debug_config, make_deliver
from voicectl.missed_speech_audit import analyze
from voicectl.grammar import load_map
from voicectl.stt.engines import SAMPLE_RATE, pcm_float, pcm_int16

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    if not cond:
        FAILS.append(name)
        print(f"FAIL: {name}")
    else:
        print(f"ok:   {name}")


def wait_until(pred, timeout: float = 5.0) -> bool:
    import time
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


# ----------------------------------------------------------- synthetic audio

def burst(dur_s: float, freq: float = 440.0, level: int = 12000) -> bytes:
    n = int(dur_s * SAMPLE_RATE)
    a = array.array("h", [0]) * n
    for i in range(n):
        a[i] = int(level * math.sin(2 * math.pi * freq * i / SAMPLE_RATE))
    return a.tobytes()


def silence(dur_s: float) -> bytes:
    return bytes(int(dur_s * SAMPLE_RATE) * 2)


def loud(frame: bytes) -> bool:
    return bool(frame) and max(abs(x) for x in array.array("h", frame)) > 2000


class FakeRec:
    def __init__(self, frames=()) -> None:
        self._q = list(frames)
        self.stopped = False
        self.starts = 0
        self.stops = 0

    def start(self) -> None:
        self.starts += 1

    def frame(self) -> bytes | None:
        if self._q:
            return self._q.pop(0)
        return None if self.stopped else b""

    def stop(self) -> None:
        self.stopped = True
        self.stops += 1


class FakeVad:
    """No bounds_out on purpose: debug events must skip cleanly when the
    VAD is a test double (the tee keeps the audio truth regardless)."""

    def __init__(self, end_n: int) -> None:
        self.end_n = end_n
        self._open = False
        self._cur = bytearray()
        self._sil = 0

    def reset(self) -> None:
        self._open = False
        self._cur = bytearray()
        self._sil = 0

    def feed(self, frame: bytes) -> list[list[float]]:
        if not frame:
            return []
        if loud(frame):
            if not self._open:
                self._open, self._cur = True, bytearray()
            self._cur.extend(frame)
            self._sil = 0
            return []
        if not self._open:
            return []
        self._sil += len(frame) // 2
        if self._sil >= self.end_n:
            self._open = False
            return [pcm_float(bytes(self._cur))]
        return []

    def flush(self) -> list[float]:
        if self._open:
            self._open = False
            return pcm_float(bytes(self._cur))
        return []

    def close(self) -> None:
        pass


class StubEngine:
    def __init__(self, texts) -> None:
        self._texts = iter(texts)
        self.sizes: list[int] = []

    def transcribe(self, source) -> str:
        _sr, samples = source
        self.sizes.append(len(samples))
        return next(self._texts, "")


def make_session(tmp: Path, frames, texts, end_n: int = 4800,
                 paste=None, dbg_enabled: bool = False):
    dbg = DebugLog(root=tmp / "captures", enabled=dbg_enabled, chunk_s=300)
    rec, vad, eng = FakeRec(frames), FakeVad(end_n), StubEngine(texts)
    states, pastes, emitted, logs = [], [], [], []
    sess = LiveSession(set_state=states.append, engine=eng,
                       paste=paste if paste is not None else pastes.append,
                       emit=emitted.append, end_silence_s=end_n / SAMPLE_RATE,
                       recorder=lambda: rec, stream_vad=lambda: vad,
                       log=logs.append, dbg=dbg,
                       engine_snapshot={"engine": "stub", "threads": 4})
    return sess, {"rec": rec, "vad": vad, "eng": eng, "dbg": dbg,
                  "states": states, "pastes": pastes, "emitted": emitted,
                  "logs": logs}


def session_dirs(tmp: Path) -> list[Path]:
    root = tmp / "captures"
    return sorted(p for p in root.iterdir()) if root.is_dir() else []


def read_events(d: Path) -> list[dict]:
    return [json.loads(line) for line in
            (d / "events.jsonl").read_text().splitlines()]


def ev_names(events: list[dict]) -> list[str]:
    return [e["ev"] for e in events]


# --------------------------------------------------- 1. off = zero change

def t_off_is_no_change():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sess, p = make_session(tmp, [burst(0.4, 300), silence(0.35)], ["one"],
                               dbg_enabled=False)
        sess.press()
        ok = wait_until(lambda: bool(p["pastes"]))
        sess.release()
        check("off: paste still lands", ok and p["pastes"] == ["one "])
        check("off: NO capture root is ever created",
              not (tmp / "captures").exists())
        sess2, p2 = make_session(tmp, [burst(0.4, 300), silence(0.35)], ["x"],
                                 dbg_enabled=False)
        sess2.press()
        sess2.teardown()  # kill-switch path with debug off: also silent
        check("off: teardown creates nothing either",
              not (tmp / "captures").exists())


# ------------------------------------------- 2. live session with debug on

def t_debug_live_flow():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        frames = [burst(0.4, 300), silence(0.35), burst(0.4, 500), silence(0.35)]
        sess, p = make_session(tmp, frames, ["one", "two"], dbg_enabled=True)
        sess.press()
        ok = wait_until(lambda: len(p["pastes"]) == 2)
        sess.release()
        dirs = session_dirs(tmp)
        check("on: one session dir", len(dirs) == 1 and
              dirs[0].name.startswith("session-"))
        evs = read_events(dirs[0])
        names = ev_names(evs)
        check("on: session_open first, session_close last",
              names[0] == "session_open" and names[-1] == "session_close")
        open_ev = evs[0]
        check("on: session_open carries the config snapshot",
              open_ev["live"] is True and open_ev["mode"] == "toggle"
              and open_ev["cfg"]["engine"] == "stub")
        check("on: sid consistent across events",
              {e["sid"] for e in evs} == {open_ev["sid"]})
        check("on: transcribe events match the two segments",
              [e["text"] for e in evs if e["ev"] == "transcribe"]
              == ["one", "two"])
        check("on: transcribe reports latency and length",
              all(isinstance(e["ms"], int) and e["chars"] == len(e["text"])
                  for e in evs if e["ev"] == "transcribe"))
        eof = [e for e in evs if e["ev"] == "recorder_eof"]
        check("on: recorder_eof reports the frame count",
              len(eof) == 1 and eof[0]["frames"] >= 4
              and eof[0]["zero_frames"] is False)
        check("on: a session with real audio writes NO dead_input",
              not any(e["ev"] == "dead_input" for e in evs))
        close_ev = [e for e in evs if e["ev"] == "session_close"][0]
        check("on: session_close counts frames and segments",
              close_ev["frames"] >= 4 and close_ev["segments"] == 0)
        check("on: test-double VAD -> NO position events (skipped, not faked)",
              not {"vad_onset", "vad_offset", "segment_emit"} & set(names))
        check("on: close patched the chunk into a parseable WAV",
              list(dirs[0].glob("chunk-*.wav")) == [dirs[0] / "chunk-000.wav"])
        import wave
        with wave.open(str(dirs[0] / "chunk-000.wav"), "rb") as fh:
            n = fh.getnframes()
            data = fh.readframes(n)
        fed = sum(len(f) for f in frames) // 2
        check("on: continuous WAV holds every frame fed, incl. the silences",
              n == fed and data[:4096] == frames[0][:4096])


# -------------------------------------- 3. missed audio -> CANDIDATE (fake)

def t_dead_input_event():
    # VS-53: a session whose source delivered only digital silence lands
    # ONE dead_input event in events.jsonl, contract fields and all.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        orig = daemon.default_source_name
        daemon.default_source_name = lambda: "Dead Mic"
        try:
            sess, p = make_session(tmp, [silence(0.05)] * 32, [],
                                   dbg_enabled=True)
            sess.press()
            wait_until(lambda: not p["rec"]._q)
            sess.release()
            evs = read_events(session_dirs(tmp)[0])
            di = [e for e in evs if e["ev"] == "dead_input"]
            check("on: dead session writes exactly one dead_input event",
                  len(di) == 1)
            check("on: dead_input carries samples, peak, duration, device",
                  di and di[0]["samples"] == int(32 * 0.05 * SAMPLE_RATE)
                  and di[0]["peak"] == 0 and di[0]["duration_s"] == 1.6
                  and di[0]["device"] == "Dead Mic")
            check("on: the event's sid matches the session's other events",
                  di and {di[0]["sid"]} == {e["sid"] for e in evs})
        finally:
            daemon.default_source_name = orig


def t_missed_audio_candidate():
    """The owner's loop in one process: a test-double VAD emits segments
    without bounds (its stand-in "never noticed" the second burst), yet the
    continuous tee + analyzer still surface the loud window as CANDIDATE."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        # frame-grid lengths (160 ms) and 2.08 s of leading silence: the
        # production detector warms its noise-floor window for 2 s and
        # quantizes burst edges to its 160 ms frames
        frames = [silence(2.08), burst(0.32, 300), silence(0.32),
                  burst(0.32, 700), silence(0.32)]
        sess, p = make_session(tmp, frames, ["one"], dbg_enabled=True)
        sess.press()  # StubEngine texts=["one", ...] -> second segment pastes
        wait_until(lambda: bool(p["pastes"]))
        sess.release()
        d = session_dirs(tmp)[0]
        _, rep = analyze(d)
        check("missed: analyzer saw the whole session",
              rep.totals.frames == sum(len(f) for f in frames) // 2)
        check("missed: loud bursts become exactly two detector bursts",
              rep.totals.bursts == 2)
        check("missed: with no VAD events AT ALL both bursts are candidates",
              rep.totals.candidates == 2 and rep.totals.covered == 0)
        row = sorted(rep.rows, key=lambda r: r.start_sample)[1]
        want = (len(frames[0]) + len(frames[1]) + len(frames[2])) // 2
        check(f"missed: candidate lands on the second burst "
              f"(frame grid): got {row.start_sample} want {want} "
              f"starts={[r.start_sample for r in sorted(rep.rows, key=lambda r: r.start_sample)]}",
              abs(row.start_sample - want) < int(0.06 * SAMPLE_RATE))


# --------------------------- 4. real StreamVad (skip cleanly without stack)

def real_stack():
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        print("SKIP real-stack checks: sherpa_onnx not importable here")
        return None
    from voicectl.stt.engines import resolve_offload
    model = resolve_offload() / "models/silero_vad.onnx"
    wav = Path(__file__).resolve().parents[1] / "tests" / "audio" / "corpus" / "u01.wav"
    if not model.is_file() or not wav.is_file():
        print("SKIP real-stack checks: silero model or tests/audio/corpus missing")
        return None
    import wave
    with wave.open(str(wav), "rb") as h:
        return h.readframes(h.getnframes())


def t_real_vad_positions():
    u1 = real_stack()
    if u1 is None:
        return
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        frame_n = int(0.16 * SAMPLE_RATE) * 2
        frames = [u1[i:i + frame_n] for i in range(0, len(u1), frame_n)]
        gap = bytes(int(2.0 * SAMPLE_RATE) * 2)
        frames += [gap[i:i + frame_n] for i in range(0, len(gap), frame_n)]
        dbg = DebugLog(root=tmp / "captures", enabled=True, chunk_s=300)
        vad_holder = {}

        def make_vad():
            from voicectl.vad import StreamVad
            v = StreamVad(end_silence_s=1.5)
            vad_holder["v"] = v
            return v

        eng = StubEngine(["alpha"])
        pastes = []
        sess = LiveSession(set_state=lambda s: None, engine=eng,
                           paste=pastes.append, emit=lambda t: None,
                           end_silence_s=1.5,
                           recorder=lambda: FakeRec(frames),
                           stream_vad=make_vad, dbg=dbg,
                           engine_snapshot={"engine": "stub"})
        sess.press()
        landed = wait_until(lambda: bool(pastes), timeout=30.0)
        sess.release()
        check("real: one paste while session open", landed and pastes == ["alpha "])
        d = session_dirs(tmp)[0]
        evs = read_events(d)
        onsets = [e for e in evs if e["ev"] == "vad_onset"]
        offsets = [e for e in evs if e["ev"] == "vad_offset"]
        emits = [e for e in evs if e["ev"] == "segment_emit"]
        check("real: one onset/offset/emit trio for the one utterance",
              len(onsets) == len(offsets) == len(emits) == 1)
        if len(emits) != 1:
            return
        on, off, em = onsets[0], offsets[0], emits[0]
        # HS-76.7: with the preroll ring live (default preroll_s=1.0) the emit
        # window starts up to a second BEFORE the detected onset by design —
        # the head back-fill is the feature. The window must still BRACKET the
        # transitions; the tail pad stays tight (0.16 s), the head tolerance is
        # the shipped preroll default + the pad (test_debugwire runs the real
        # StreamVad defaults; see tests/test_preroll.py for preroll=0 equality).
        check("real: padded emit window brackets the raw transitions",
              em["start_sample"] <= on["sample"] <= off["sample"]
              <= em["end_sample"]
              and on["sample"] - em["start_sample"] <= int(1.16 * SAMPLE_RATE)
              and em["end_sample"] - off["sample"] <= int(0.16 * SAMPLE_RATE))
        check("real: pad applied to the engine slice",
              em["pad_applied"] == int(0.15 * SAMPLE_RATE))
        import wave
        with wave.open(str(d / em["file"]), "rb") as fh:
            seg_bytes = fh.readframes(fh.getnframes())
        with wave.open(str(d / "chunk-000.wav"), "rb") as fh:
            cont = fh.readframes(fh.getnframes())
        sl = cont[em["start_sample"] * 2:em["end_sample"] * 2]
        check("real: segment file == byte-exact slice of the continuous file",
              sl == seg_bytes and (em["end_sample"] - em["start_sample"])
              == len(seg_bytes) // 2)
        check("real: continuous file is LONGER than the emitted audio "
              "(the silence around it — and anything missed — is on disk)",
              len(cont) // 2 > em["end_sample"])
        _, rep = analyze(d)
        check("real: analyzer covers the spoken utterance",
              rep.totals.covered >= 1)
        # speech bounds (not the preroll-padded emit window): audio the
        # VAD bracketed must never surface as a candidate; the detector's
        # own intra-segment re-opening is interval coverage (classify)
        cand = [r for r in rep.rows if r.classification == "CANDIDATE"
                and r.start_sample < off["sample"]
                and r.end_sample > on["sample"]]
        check(f"real: no candidate overlaps the detected speech "
              f"(cand={[(r.start_sample, r.end_sample) for r in cand]} "
              f"on={on['sample']} off={off['sample']})", not cand)


# ------------------------------------------------- 5. deliver event routing

def t_deliver_events():
    import io
    import contextlib
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cmap_toml = tmp / "cmds.toml"
        cmap_toml.write_text(
            'version = 1\n\n[[command]]\nsay = "page down"\n'
            'action = "keys"\ntarget = "Next"\n')
        # empty paste map for route=paste (no X here: paste_text is patched)
        empty_toml = tmp / "empty.toml"
        empty_toml.write_text("version = 1\n")
        import subprocess
        (tmp / "SHA256SUMS").write_text(  # bless like the host workflow
            subprocess.run(["sha256sum", "cmds.toml", "empty.toml"], cwd=tmp,
                           capture_output=True, text=True).stdout)
        dbg = DebugLog(root=tmp / "captures", enabled=True, chunk_s=300)
        sid = dbg.open_session("toggle", True, {})
        dbg.context = {"sid": sid, "g": "g1"}

        real_paste = daemon.paste_text
        real_fwc = daemon.focused_window_class
        real_run = daemon.executors.run
        try:
            daemon.paste_text = lambda *a, **kw: None
            deliver = make_deliver(load_map(empty_toml), 1, "ctrl+v", {}, dbg)
            with contextlib.redirect_stderr(io.StringIO()):
                deliver("some prose")
            daemon.focused_window_class = lambda: "konsole"
            daemon.executors.run = lambda cmd, app, **kw: None
            deliver2 = make_deliver(load_map(cmap_toml), 1, "ctrl+v", {}, dbg)
            with contextlib.redirect_stderr(io.StringIO()):
                deliver2("page down")

            def boom(cmd, app, **kw):
                raise RuntimeError("xdotool says no")
            daemon.executors.run = boom
            with contextlib.redirect_stderr(io.StringIO()):
                deliver2("page down")
        finally:
            daemon.paste_text = real_paste
            daemon.focused_window_class = real_fwc
            daemon.executors.run = real_run
            dbg.context = {}
            dbg.close_session()
        evs = read_events(session_dirs(tmp)[0])
        dvs = [e for e in evs if e["ev"] == "deliver"]
        check("deliver: three routed utterances logged", len(dvs) == 3)
        if len(dvs) != 3:
            return
        check("deliver: paste route recorded",
              dvs[0]["route"] == "paste" and "cmd" not in dvs[0])
        check("deliver: command route records cmd/action/target/app",
              dvs[1]["route"] == "command" and dvs[1]["cmd"] == "page down"
              and dvs[1]["target"] and dvs[1]["app"] == "konsole"
              and "error" not in dvs[1])
        check("deliver: failed command keeps the error text",
              dvs[2]["route"] == "command" and "RuntimeError" in dvs[2]["error"])
        check("deliver: sid/g context merged from the worker",
              all(e["sid"] == sid and e["g"] == "g1" for e in dvs))
        # disabled logger: event names still validated (typo dies anywhere)
        off = DebugLog(enabled=False)
        try:
            off.event("deliver", route="paste", not_a_contract_field=1)
            check("deliver: field validation active even when disabled", False)
        except ValueError:
            check("deliver: field validation active even when disabled", True)


# ------------------------------------------------------- 6. worker_died

def t_worker_died_event():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        def raiser(text: str) -> None:
            raise ValueError("executor exploded")  # NOT paste-failure class

        sess, p = make_session(tmp, [burst(0.4, 300), silence(0.35)], ["one"],
                               paste=raiser, dbg_enabled=True)
        sess.press()
        # the worker thread dies on the ValueError; drain must still finish
        # (finally), release must not hang past DRAIN_TIMEOUT_S.
        sess.release()
        check("died: release completed despite worker death", True)
        check("died: the uncaught class produced no count-only stderr line "
              "(it is not a paste failure — the thread simply died)",
              p["logs"] == [])
        d = session_dirs(tmp)[0]
        evs = read_events(d)
        names = ev_names(evs)
        check("died: worker_died event logged with the exception repr",
              "worker_died" in names
              and "ValueError" in [e for e in evs
                                   if e["ev"] == "worker_died"][0]["error"])
        check("died: transcribe happened before the death",
              names.index("transcribe") < names.index("worker_died"))
        check("died: session still closed cleanly", names[-1] == "session_close")


# -------------------------------------------------------- 7. config wiring

def t_debug_config():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        good = tmp / "a.toml"
        good.write_text('[debug]\nenabled = true\nchunk_s = 60\n')
        check("cfg: enabled + chunk_s read", debug_config(good) == (True, 60))
        bad = tmp / "b.toml"
        bad.write_text('[debug]\nchunk_s = 0\n')
        try:
            debug_config(bad)
            check("cfg: chunk_s 0 rejected at startup", False)
        except ValueError:
            check("cfg: chunk_s 0 rejected at startup", True)
        none = tmp / "c.toml"
        none.write_text("[ptt]\nkey = \"pause\"\n")
        check("cfg: absent [debug] table = off, default 300",
              debug_config(none) == (False, 300))
        empty = tmp / "empty.toml"
        empty.write_text("", encoding="utf-8")
        check("cfg: empty config = off", debug_config(empty) == (False, 300))
        # VS-103 single search-order semantics: an explicit-but-missing
        # file raises instead of silently falling back (test_config_single_source.py).
        try:
            debug_config(tmp / "nope.toml")
            check("cfg: missing explicit file raises FileNotFoundError", False)
        except FileNotFoundError:
            check("cfg: missing explicit file raises FileNotFoundError", True)
        import subprocess
        r = subprocess.run([sys.executable, "-m", "voicectl.daemon", "--help"],
                           capture_output=True, text=True,
                           cwd=str(Path(__file__).resolve().parents[1]),
                           env={"PYTHONPATH": "src", "PATH": "/usr/bin:/bin"})
        check("cfg: --debug is a real daemon flag",
              r.returncode == 0 and "--debug" in r.stdout)


for fn in [t_off_is_no_change, t_debug_live_flow, t_dead_input_event,
           t_missed_audio_candidate,
           t_real_vad_positions, t_deliver_events, t_worker_died_event,
           t_debug_config]:
    print(f"--- {fn.__name__}")
    fn()

print()
if FAILS:
    print(f"{len(FAILS)} FAILURES:")
    for f in FAILS:
        print(f"  {f}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
