"""engines.py — the STT boundary (HS-76.4): engine-agnostic transcribe() + adapters.

B2 daemon code must never touch vosk / faster-whisper / sherpa-onnx APIs; it imports
voicectl.stt only. Every third-party ENGINE import is lazy (inside load()), so
`import voicectl.stt` needs nothing beyond the stdlib and numpy — numpy is a base
requirement (scripts/requirements.txt), not an engine extra, and the daemon imports
it at module level anyway.

Engine set follows tests/bench/results/DECISION.md: parakeet-unified-en is the tier-1 lane,
whisper the slower equal-accuracy swap (no prompt — glossary lane retired, decision-5),
vosk the lightweight command-grammar option.
moonshine and tdt-v3-multilingual were benchmarked and rejected — no profiles for them.
KWS is out of scope here (HS-76.2).
"""
from __future__ import annotations

import importlib.util  # stdlib only, like the rest here: find_spec never imports
import json
import os
import subprocess  # VS-9 import probe (throwaway interpreter, see Whisper.missing_reason)
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Union

import numpy as np  # base requirement, not an engine extra: pcm_* conversions below

SAMPLE_RATE = 16000

# A transcribe() source is either a wav file or raw PCM already at the mic rate:
# (sample_rate:int, samples:list[float] normalized to [-1, 1)).
Source = Union[str, Path, tuple[int, list[float]]]

# Repo root: src/voicectl/stt/engines.py -> parents[3].
_REPO_ROOT = Path(__file__).resolve().parents[3]


def resolve_offload() -> Path:
    """Root holding models/ and cache/. Same rule as bench_asr.py: the host path lives
    under agent-models/; the container bind exposes the same subvol as /offload/voicectl."""
    default = ("/run/media/<user>/offload/agent-models/voicectl" if Path("/run/media/<user>/offload").exists()
               else "/offload/voicectl")
    return Path(os.environ.get("VOICECTL_OFFLOAD", default))


def pcm_float(raw: bytes) -> list[float]:
    """int16 PCM bytes -> normalized float list (what every engine API wants).

    Vectorized (VS-96): the per-sample loop was the reader-thread term in the
    only 160 ms frame-deadline miss of the paced perf run, and its ~28
    bytes/sample of throwaway floats multiplied allocator pressure under
    live load. int16/32768 is exact in binary, so values are identical to
    the loop's, bit for bit."""
    return (np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0).tolist()


def pcm_int16(samples: list[float]) -> bytes:
    """float list -> int16 PCM bytes (the one API needing ints: vosk AcceptWaveform).

    np.rint rounds half-to-even like Python's round(), and the clip
    reproduces the old loop's clamp value for value (VS-96 vectorization)."""
    scaled = np.asarray(samples, dtype=np.float64) * 32768.0
    return np.clip(np.rint(scaled), -32768, 32767).astype(np.int16).tobytes()


def _check_rate(sr: int, what: str) -> None:
    if sr != SAMPLE_RATE:
        raise ValueError(f"{what}: {sr} Hz; the stt boundary is 16 kHz — resample first")


@dataclass
class Profile:
    """The [stt] table of voicectl.toml; the defaults below are the built-in profile."""
    engine: str = "parakeet"
    threads: int = 4
    cpus: list[int] | None = None


def load_profile(path: Path | None = None) -> Profile:
    """Read the [stt] table from TOML (stdlib tomllib). Search order: explicit path,
    $VOICECTL_CONFIG, repo-root voicectl.toml, built-in defaults. An explicit or
    env-pointed config that does not exist is an error; the repo default is optional."""
    import tomllib
    env_path = os.environ.get("VOICECTL_CONFIG")
    if path is None and env_path:
        path = Path(env_path)
    required = path is not None
    cfg = path if path is not None else _REPO_ROOT / "voicectl.toml"
    if not cfg.is_file():
        if required:
            raise FileNotFoundError(f"voicectl config not found: {cfg}")
        return Profile()
    with cfg.open("rb") as fh:
        table = tomllib.load(fh).get("stt", {})
    return Profile(
        engine=str(table.get("engine", "parakeet")),
        threads=int(table.get("threads", 4)),
        cpus=[int(c) for c in table["cpus"]] if table.get("cpus") else None,
    )


def pin_threads(profile: Profile) -> None:
    """Affinity + thread env. Call once, BEFORE get_engine/load: OMP_NUM_THREADS is
    read when the engine native libs import, so it must be set first (and this module
    imports no engine libs at module level for exactly that reason). setdefault keeps
    an operator's pre-set env authoritative; affinity is applied only when cpus is set.
    Pinning exists because Strata owns other cores (AGENTS.md, host safety)."""
    os.environ.setdefault("OMP_NUM_THREADS", str(profile.threads))
    if profile.cpus:
        os.sched_setaffinity(0, set(profile.cpus))


def rss_mib() -> float:
    """Whole-process peak RSS in MiB (ru_maxrss is KiB on Linux). Same instrument as
    bench_asr.rss_mb, in MiB for the B2 RAM budget."""
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


# ---------------- adapters ----------------

def restricted_grammar(phrases: Iterable[str]) -> str:
    """The grammar json a restricted decode needs: one allowed utterance per
    phrase, plus the escape token '[unk]' so everything else decodes to THAT
    instead of being forced onto the nearest phrase (a grammar without it
    makes every clip sound like a command).

    Phrases arrive already normalized (voicectl.grammar.normalize: lowercase,
    punctuation collapsed) — this function only de-duplicates and joins
    whitespace, so an unchanged command map always rebuilds the identical
    string. Vosk's grammar is a word-sequence model, not a text filter: the
    phrases must be words it can spell."""
    seen: list[str] = []
    for raw in phrases:
        p = " ".join(str(raw).split())
        if p and p not in seen:
            seen.append(p)
    return json.dumps(seen + ["[unk]"])


class Engine:
    """Base: load() constructs the resident model; transcribe() is the only hot API."""
    name = "engine"
    # A grammar-forced decode (decode_restricted) is optional: the command gate
    # (commandgate.py) uses it when True and falls back to transcribe() when not.
    # It is a routing-only decode — its text may decide WHICH engine answers,
    # never what gets dictated.
    has_restricted_support = False

    def __init__(self, profile: Profile) -> None:
        self.profile = profile

    @classmethod
    def missing_reason(cls) -> str | None:
        """Short reason this engine cannot load in this process — module import
        and model presence only, never a model load — or None if it is ready.
        Daemon startup diagnostics (owner host 2026-11-22: a rebuilt venv
        silently lost the engine stack; each reason names its fix)."""
        return None

    def load(self) -> None:
        raise NotImplementedError

    def transcribe(self, source: Source) -> str:
        raise NotImplementedError

    def decode_restricted(self, source: Source, grammar_phrases: Iterable[str]) -> str:
        """Decode with the decoder's vocabulary forced to grammar_phrases (+
        '[unk]'). Only engines that can build such a recognizer implement it;
        callers must check has_restricted_support first, never try/except."""
        raise NotImplementedError(f"{self.name}: no grammar-forced decode")

    @staticmethod
    def _check_wav(path: str | Path) -> Path:
        """Reject non-16 kHz wav up front: a wrong sample rate decoded silently is the
        classic dictation bug — raise, never emit confident garbage."""
        import wave
        p = Path(path)
        with wave.open(str(p), "rb") as w:
            sr = w.getframerate()
        _check_rate(sr, str(p))
        return p


class Vosk(Engine):
    """vosk-model-small-en-us-0.15: lightweight, offline, no threads knob of its own
    (threading comes from process env — pin_threads sets OMP_NUM_THREADS before load)."""
    name = "vosk-small"
    # KaldiRecognizer takes the grammar as a constructor argument, so this
    # engine can decode inside a closed phrase list — 11x faster than the
    # default language model on the gate's short windows, and it cannot say
    # anything the command map does not contain.
    has_restricted_support = True

    @classmethod
    def missing_reason(cls) -> str | None:
        if not (resolve_offload() / "models/vosk-model-small-en-us-0.15").is_dir():
            return ("model missing: "
                    f"{resolve_offload() / 'models/vosk-model-small-en-us-0.15'} "
                    "— run bench/fetch_models.sh")
        if importlib.util.find_spec("vosk") is None:
            return "python module 'vosk' missing — re-run bench/setup_env.sh"
        return None

    def load(self) -> None:
        mdir = resolve_offload() / "models/vosk-model-small-en-us-0.15"
        if not mdir.is_dir():
            raise FileNotFoundError(f"vosk model missing: {mdir} — run bench/fetch_models.sh")
        from vosk import Model, SetLogLevel
        import vosk
        SetLogLevel(-1)
        self._K = vosk.KaldiRecognizer
        self._m = Model(str(mdir))
        self._recs: dict = {}   # (sample rate, grammar json) -> KaldiRecognizer

    def transcribe(self, source: Source) -> str:
        """Grammar-free dictation decode (vosk's own language model): open
        vocabulary, the slow path (~11x the restricted one on the gate's
        windows). The command gate prefers decode_restricted and reaches this
        only with no command map to build a grammar from."""
        return self._decode(source, None)

    def decode_restricted(self, source: Source, grammar_phrases: Iterable[str]) -> str:
        """Same model, same audio, closed vocabulary: the recognizer may only
        emit one of grammar_phrases (normalized map phrases) or '[unk]'.

        Vosk compiles the grammar into its own FST inside the recognizer, and
        every construction logs `Ignoring word missing in vocabulary: 'x'` to
        stderr for each map word the model has never seen (proper nouns, app
        names — bench/check_map_vocab.py lists them for a given map). Building
        a fresh recognizer per decode therefore printed a warning per decoded
        segment. The grammar is compiled once per distinct grammar string
        instead; a reloaded command map yields a different string, so a decode
        can still never run on a stale grammar."""
        return self._decode(source, restricted_grammar(grammar_phrases))

    def _recognizer(self, sr: int, grammar: str | None):
        """Recognizer for this decode: the grammar FST is expensive and is the
        only state that has to be rebuilt, so one recognizer is kept per
        distinct (sample rate, grammar) pair and Reset() between decodes. The
        dictation decode (grammar None) and every restricted decode get their
        own objects — a grammar can never reach the dictation path, because
        that path only ever asks for the None key."""
        key = (sr, grammar)
        rec = self._recs.get(key)
        if rec is None:
            rec = self._K(self._m, sr) if grammar is None else self._K(self._m, sr, grammar)
            self._recs[key] = rec
        else:
            rec.Reset()
        return rec

    def _decode(self, source: Source, grammar: str | None) -> str:
        """One decode through the cached recognizer for (rate, grammar):
        grammar None = vosk's default language model, else the grammar json
        from restricted_grammar. The two paths differ in that one argument and
        nowhere else, so a grammar can never leak into the dictation decode."""
        if isinstance(source, tuple):
            sr, samples = source
            _check_rate(sr, "raw pcm")
            rec = self._recognizer(sr, grammar)
            rec.AcceptWaveform(pcm_int16(samples))
        else:
            self._check_wav(source)
            import wave
            rec = self._recognizer(SAMPLE_RATE, grammar)
            with wave.open(str(source), "rb") as w:
                while chunk := w.readframes(4000):
                    rec.AcceptWaveform(chunk)
        return json.loads(rec.FinalResult())["text"]


class Whisper(Engine):
    """faster-whisper large-v3-turbo int8, CPU only (GPU is Strata's). No prompt:
    the glossary `initial_prompt` lane was retired by decision-5 — corpus-level WER
    tied parakeet at 32x the cost, and the prompt can echo back as fake dictation
    (tests/bench/results/page-down-tuning-2026-11-23.md; openai/whisper#1150)."""
    name = "whisper-turbo-int8"

    @classmethod
    def missing_reason(cls) -> str | None:
        root = resolve_offload()
        if not (root / "cache/hf").is_dir():
            return (f"whisper HF cache missing: {root / 'cache/hf'} "
                    "— run bench/fetch_models.sh")
        if importlib.util.find_spec("faster_whisper") is None:
            return "python module 'faster_whisper' missing — re-run bench/setup_env.sh"
        # VS-9: find_spec sees the top-level package only — it missed the
        # 2026-11-22 venv drift (h11/six/typing_extensions/urllib3 dropped
        # under faster_whisper's chain): startup said "ready", the first
        # transcription died at import. Probe the real import instead — in a
        # throwaway interpreter, because startup_diagnostics() checks EVERY
        # engine on every daemon start and importing the whisper stack here
        # (ctranslate2 natives, hundreds of MB) would tax boots that select
        # parakeet. A failing chain names itself in the last stderr line.
        try:
            probe = subprocess.run([sys.executable, "-c", "import faster_whisper"],
                                   capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return "faster_whisper import probe timed out (120 s) — engine unhealthy"
        if probe.returncode != 0:
            err = (probe.stderr.strip().splitlines() or ["unknown error"])[-1]
            return f"faster_whisper import chain broken: {err} — re-run bench/setup_env.sh"
        return None

    def load(self) -> None:
        root = resolve_offload()
        os.environ.setdefault("HF_HOME", str(root / "cache/hf"))  # before faster_whisper import
        if not (root / "cache/hf").is_dir():
            raise FileNotFoundError(f"whisper HF cache missing: {root / 'cache/hf'} "
                                    "— run bench/fetch_models.sh")
        from faster_whisper import WhisperModel
        self._m = WhisperModel("mobiuslabsgmbh/faster-whisper-large-v3-turbo",
                               device="cpu", compute_type="int8",
                               cpu_threads=self.profile.threads,
                               local_files_only=True)  # pre-staged cache; never fetch mid-run

    def transcribe(self, source: Source) -> str:
        if isinstance(source, tuple):
            sr, samples = source
            _check_rate(sr, "raw pcm")
            audio = np.asarray(samples, dtype=np.float32)
        else:
            self._check_wav(source)
            audio = str(source)
        segs, _ = self._m.transcribe(audio, vad_filter=True)
        return " ".join(s.text for s in segs).strip()


class ParakeetEn(Engine):
    """sherpa-onnx OfflineRecognizer on NVIDIA Parakeet TDT unified-en 0.6B int8
    (English, punctuation + casing). B1 winner: WER med 0.00, RTF 0.021, ~1 s cold."""
    name = "parakeet-unified-en-0.6b"
    dirpat = "models/sherpa-onnx-nemo-parakeet-unified-en*"

    @classmethod
    def missing_reason(cls) -> str | None:
        if next(iter(sorted(resolve_offload().glob(cls.dirpat))), None) is None:
            return (f"model dir missing ({resolve_offload() / cls.dirpat}) "
                    "— run bench/fetch_models.sh")
        if importlib.util.find_spec("sherpa_onnx") is None:
            return "python module 'sherpa_onnx' missing — re-run bench/setup_env.sh"
        return None

    def load(self) -> None:
        d = next(iter(sorted(resolve_offload().glob(self.dirpat))), None)
        if d is None:
            raise FileNotFoundError(f"parakeet model dir missing "
                                    f"({resolve_offload() / self.dirpat}) — run bench/fetch_models.sh")
        import sherpa_onnx
        self._r = sherpa_onnx.OfflineRecognizer.from_transducer(
            str(d / "encoder.int8.onnx"), str(d / "decoder.int8.onnx"),
            str(d / "joiner.int8.onnx"), str(d / "tokens.txt"),
            num_threads=self.profile.threads, provider="cpu",
            decoding_method="greedy_search", model_type="nemo_transducer")

    def transcribe(self, source: Source) -> str:
        if isinstance(source, tuple):
            sr, samples = source
            _check_rate(sr, "raw pcm")
        else:
            import wave
            self._check_wav(source)
            with wave.open(str(source), "rb") as w:
                sr, data = w.getframerate(), w.readframes(w.getnframes())
            samples = pcm_float(data)
        s = self._r.create_stream()
        s.accept_waveform(sr, samples)
        self._r.decode_stream(s)
        return s.result.text.strip()


ENGINES: dict[str, type[Engine]] = {"parakeet": ParakeetEn, "whisper": Whisper, "vosk": Vosk}

_RESIDENT: dict[str, Engine] = {}


def get_engine(name: str, profile: Profile | None = None) -> Engine:
    """The resident engine for this process: first call builds+loads (parakeet cold
    load ~1 s — warm it at daemon start), later calls reuse it. The profile is honored
    on the first call only; a second call with a different profile gets the first one."""
    if name not in ENGINES:
        raise KeyError(f"unknown engine {name!r}; known: {', '.join(sorted(ENGINES))}")
    if name not in _RESIDENT:
        eng = ENGINES[name](profile or Profile())
        eng.load()
        _RESIDENT[name] = eng
    return _RESIDENT[name]
