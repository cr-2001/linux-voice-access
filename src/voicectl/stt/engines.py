"""engines.py — the STT boundary (HS-76.4): engine-agnostic transcribe() + registry.

B2 daemon code must never touch vosk / faster-whisper / sherpa-onnx APIs; it imports
voicectl.stt only. Each engine adapter lives in its own handler module (vosk_engine.py,
whisper_engine.py, parakeet_engine.py) which imports its engine library
unconditionally at module top — the adapter and its library always agree, no lazy
import inside a method to keep in sync. This module imports no engine library:
`import voicectl.stt` and every availability probe need nothing beyond the stdlib
and numpy (a base requirement per scripts/requirements.txt; the daemon imports it
at module level anyway). The single conditional import of the whole boundary is
EngineSpec.build(): the registry pulls in exactly the handler module of the engine
selected (owner ruling 2026-12-15).

Engine set follows tests/bench/results/DECISION.md: parakeet-unified-en is the tier-1 lane,
whisper the slower equal-accuracy swap (no prompt — glossary lane retired, decision-5),
vosk the lightweight command-grammar option.
moonshine and tdt-v3-multilingual were benchmarked and rejected — no profiles for them.
KWS is out of scope here (HS-76.2).
"""
from __future__ import annotations

import importlib
import importlib.util  # find_spec never imports its target (probes stay stdlib-only)
import json
import os
import subprocess  # VS-9 import probe (throwaway interpreter, see _whisper_chain)
import sys
import wave
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Union

import numpy as np  # base requirement, not an engine extra: pcm_* conversions below

SAMPLE_RATE = 16000


def wav_seconds(path: Path) -> float:
    """Playback duration of a wav, read from its header (frames / rate)."""
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


# A transcribe() source is either a wav file or raw PCM already at the mic rate:
# (sample_rate:int, samples:list[float] normalized to [-1, 1)).
Source = Union[str, Path, tuple[int, list[float]]]

# Repo root: src/voicectl/stt/engines.py -> parents[3].
_REPO_ROOT = Path(__file__).resolve().parents[3]


def resolve_offload() -> Path:
    """Root holding models/ and cache/: the host path lives under
    agent-models/; the container bind exposes the same subvol as /offload/voicectl."""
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
    """Whole-process peak RSS in MiB (ru_maxrss is KiB on Linux), the
    instrument of the B2 RAM budget."""
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


# ---------------- contract (shared by every adapter) ----------------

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
    # never what gets dictated. Registry engines get the real value from their
    # ENGINES row (EngineSpec.has_restricted_support, assigned by build());
    # False is the safe default for hand-built engines and test doubles.
    has_restricted_support = False

    def __init__(self, profile: Profile) -> None:
        self.profile = profile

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


# ---------------- registry ----------------

# The model dir arrives versioned from scripts/fetch_models.sh; the probe below
# and the handler's load() share this one pattern.
PARAKEET_DIRPAT = "models/sherpa-onnx-nemo-parakeet-unified-en*"


def _vosk_model(root: Path) -> str | None:
    if not (root / "models/vosk-model-small-en-us-0.15").is_dir():
        return ("model missing: "
                f"{root / 'models/vosk-model-small-en-us-0.15'} "
                "— run scripts/fetch_models.sh")
    return None


def _whisper_model(root: Path) -> str | None:
    if not (root / "cache/hf").is_dir():
        return (f"whisper HF cache missing: {root / 'cache/hf'} "
                "— run scripts/fetch_models.sh")
    return None


def _whisper_chain() -> str | None:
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
        return f"faster_whisper import chain broken: {err} — re-run scripts/setup_env.sh"
    return None


def _parakeet_model(root: Path) -> str | None:
    if next(iter(sorted(root.glob(PARAKEET_DIRPAT))), None) is None:
        return (f"model dir missing ({root / PARAKEET_DIRPAT}) "
                "— run scripts/fetch_models.sh")
    return None


@dataclass
class EngineSpec:
    """One row of the engine registry: everything needed to report readiness
    without importing an engine library, and to build the adapter once an
    engine is selected.

    Readiness is asked by daemon startup_diagnostics() of EVERY engine on
    every boot, so missing_reason() stays stdlib-only: model presence,
    find_spec of the pip package, at most the throwaway-interpreter chain
    probe — never an import of vosk/faster_whisper/sherpa_onnx into the
    daemon process. build() is the whole boundary's single conditional
    import: it pulls in exactly the handler module of the engine chosen."""
    module: str                              # handler module in this package
    cls: str                                 # adapter class in the handler module
    pip_package: str                         # find_spec target for the wheel
    model: Callable[[Path], str | None]      # model-presence probe -> reason
    chain: Callable[[], str | None] | None = None  # import-chain probe (VS-9)
    # Same attribute name commandgate reads off the instance: build() copies
    # the row value onto the adapter, so the registry claim and the routing
    # check are one word, and probes never import the handler to answer it.
    has_restricted_support: bool = False

    def missing_reason(self) -> str | None:
        """Short reason this engine cannot load in this process — module import
        and model presence only, never a model load — or None if it is ready.
        Daemon startup diagnostics (owner host 2026-11-22: a rebuilt venv
        silently lost the engine stack; each reason names its fix)."""
        reason = self.model(resolve_offload())
        if reason:
            return reason
        if importlib.util.find_spec(self.pip_package) is None:
            return (f"python module '{self.pip_package}' missing — "
                    "re-run scripts/setup_env.sh")
        if self.chain is not None:
            return self.chain()
        return None

    def build(self, profile: Profile) -> Engine:
        """Import the handler module now — the conditional the old lazy-in-
        load() pattern hid (owner ruling 2026-12-15: adapters import their
        engine library unconditionally; only here decides whether to import
        at all) — and construct the adapter; get_engine() loads it. The
        registry row owns the grammar-decode capability flag, so the routing
        claim in commandgate and the registry can never disagree."""
        handler = importlib.import_module(self.module, __package__)
        eng = getattr(handler, self.cls)(profile)
        eng.has_restricted_support = self.has_restricted_support
        return eng


ENGINES: dict[str, EngineSpec] = {
    # vosk is the only engine with a grammar-forced decode: KaldiRecognizer
    # takes the grammar as a constructor argument, so it can decode inside a
    # closed phrase list — 11x faster than the default language model on the
    # gate's short windows, and it cannot say anything the command map does
    # not contain. has_restricted_support=True is what commandgate routes on.
    "parakeet": EngineSpec(".parakeet_engine", "ParakeetEn", "sherpa_onnx",
                           _parakeet_model),
    "whisper": EngineSpec(".whisper_engine", "Whisper", "faster_whisper",
                          _whisper_model, _whisper_chain),
    "vosk": EngineSpec(".vosk_engine", "Vosk", "vosk", _vosk_model,
                       has_restricted_support=True),
}

_RESIDENT: dict[str, Engine] = {}


def get_engine(name: str, profile: Profile | None = None) -> Engine:
    """The resident engine for this process: first call builds+loads (parakeet cold
    load ~1 s — warm it at daemon start), later calls reuse it. The profile is honored
    on the first call only; a second call with a different profile gets the first one."""
    if name not in ENGINES:
        raise KeyError(f"unknown engine {name!r}; known: {', '.join(sorted(ENGINES))}")
    if name not in _RESIDENT:
        eng = ENGINES[name].build(profile or Profile())
        eng.load()
        _RESIDENT[name] = eng
    return _RESIDENT[name]
