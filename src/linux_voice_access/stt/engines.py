"""engines.py — the STT boundary: engine-agnostic transcribe() + registry.

Daemon code must never touch vosk / faster-whisper / sherpa-onnx APIs; it imports
linux_voice_access.stt only. Each engine adapter lives in its own handler module (vosk_engine.py,
whisper_engine.py, parakeet_engine.py) which imports its engine library
unconditionally at module top — the adapter and its library always agree, no lazy
import inside a method to keep in sync. This module imports no engine library:
`import linux_voice_access.stt` and every availability probe need nothing beyond the stdlib
and numpy (a base requirement per requirements.txt; the daemon imports it
at module level anyway). The single conditional import of the whole boundary is
EngineSpec.build(): the registry pulls in exactly the handler module of the engine
selected.

Engine set from the corpus benchmarks: parakeet-unified-en is the tier-1 lane,
whisper the slower equal-accuracy swap (no prompt — the glossary lane is
retired), vosk the lightweight command-grammar option.
moonshine and tdt-v3-multilingual were benchmarked and rejected — no profiles
for them. KWS is out of scope here.
"""

from __future__ import annotations

import importlib
import importlib.util  # find_spec never imports its target (probes stay stdlib-only)
import json
import os
import subprocess  # import probe (throwaway interpreter, see _whisper_import_chain_failure_reason)
import sys
import wave
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np  # base requirement, not an engine extra: pcm_* conversions below

from ..config import load_table

SAMPLE_RATE = 16000


def wav_seconds(path: Path) -> float:
    """Playback duration of a wav, read from its header (frames / rate)."""
    with wave.open(str(path), "rb") as wav_reader:
        return wav_reader.getnframes() / wav_reader.getframerate()


# A transcribe() source is either a wav file or raw PCM already at the mic rate:
# (sample_rate:int, samples:list[float] normalized to [-1, 1)).
Source = str | Path | tuple[int, list[float]]

#: Fallback root for machines (containers) that cannot mount the
#: machine-local path the tracked config carries.
CONTAINER_MODELS_DIR = Path("/offload/linux-voice-access/models")


def _find_repo_models() -> Path | None:
    """The checkout's models/ dir: the nearest ancestor of this package
    that carries a pyproject.toml (the package location, not the cwd,
    decides, so the answer is stable from any working directory)."""
    for ancestor in Path(__file__).resolve().parents:
        if (ancestor / "pyproject.toml").is_file():
            return ancestor / "models"
    return None


#: Used when the higher-precedence roots are not directories here. A
#: checkout's models/ is complete; the container copy can be partial
#: (gate assets only), so the checkout is tried first.
REPO_MODELS_DIR: Path | None = _find_repo_models()


def _configured_models_dir() -> Path | None:
    """[stt].models_dir from linux-voice-access.toml, ~-expanded; a value
    that is not an absolute path is a config error and raises."""
    configured = load_table("stt").get("models_dir")
    if configured is None:
        return None
    expanded = Path(str(configured)).expanduser()
    if not expanded.is_absolute():
        raise ValueError(
            f"linux-voice-access.toml [stt].models_dir must be an absolute "
            f"path (or start with ~): {configured!r}"
        )
    return expanded


def models_dir() -> Path:
    """Root holding models/ and cache/ — the single resolver.

    Resolution order: $LINUX_VOICE_ACCESS_MODELS if set (the automation
    override — VM guests and CI pass it as a flag; people use the config
    key below); else [stt].models_dir in linux-voice-access.toml (the
    user-facing knob: point it at a data volume); else, when running from a
    git checkout, <repo>/models; else the packaged-install dir
    $XDG_DATA_HOME/linux-voice-access/models ($XDG_DATA_HOME defaulting to
    ~/.local/share). A resolved root that is not a directory here falls
    back to the checkout's models/ and then to the container model copy at
    /offload/linux-voice-access/models, whichever exists, so a
    host-specific config path never hides the models from a containerized
    run. Read-only: resolving never creates anything. A [stt].models_dir
    that is not an absolute path (after ~-expansion) is a config error and
    raises."""
    env = os.environ.get("LINUX_VOICE_ACCESS_MODELS")
    if env:
        return Path(env)
    expanded = _configured_models_dir()
    if expanded is None:
        expanded = REPO_MODELS_DIR
    if expanded is None:
        xdg_data = os.environ.get("XDG_DATA_HOME", "")
        base = Path(xdg_data) if os.path.isabs(xdg_data) else Path.home() / ".local" / "share"
        expanded = base / "linux-voice-access" / "models"
    if expanded.is_dir():
        return expanded
    for fallback in (REPO_MODELS_DIR, CONTAINER_MODELS_DIR):
        if fallback is not None and fallback.is_dir():
            return fallback
    return expanded


def decode_pcm_int16_to_float(raw: bytes) -> list[float]:
    """int16 PCM bytes -> normalized float list (what every engine API wants).

    Vectorized: the per-sample loop was the reader-thread term in a 160 ms
    frame-deadline miss, and its ~28 bytes/sample of throwaway floats
    multiplied allocator pressure under live load. int16/32768 is exact in
    binary, so values are identical to the loop's, bit for bit."""
    return (np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0).tolist()


def encode_float_to_pcm_int16(samples: list[float]) -> bytes:
    """float list -> int16 PCM bytes (the one API needing ints: vosk AcceptWaveform).

    np.rint rounds half-to-even like Python's round(), and the clip
    reproduces the loop's clamp value bit for bit."""
    scaled = np.asarray(samples, dtype=np.float64) * 32768.0
    return np.clip(np.rint(scaled), -32768, 32767).astype(np.int16).tobytes()


def _reject_unsupported_sample_rate(sample_rate: int, what: str) -> None:
    if sample_rate != SAMPLE_RATE:
        raise ValueError(f"{what}: {sample_rate} Hz; the stt boundary is 16 kHz — resample first")


@dataclass
class Profile:
    """The [stt] table of linux-voice-access.toml; the defaults below are the built-in profile."""

    engine: str = "parakeet"
    threads: int = 4
    cpus: list[int] | None = None


def load_profile(path: Path | None = None) -> Profile:
    """Read the [stt] table of linux-voice-access.toml. The search order and the
    missing-file rules live in config.load_table: explicit path,
    $LINUX_VOICE_ACCESS_CONFIG, repo-root linux-voice-access.toml, built-in defaults. An
    explicit or env-pointed config that does not exist is an error; the
    repo default is optional. The Profile field defaults are the built-in
    profile."""
    table = load_table("stt", path)
    base = Profile()
    return Profile(
        engine=str(table.get("engine", base.engine)),
        threads=int(table.get("threads", base.threads)),
        cpus=[int(cpu) for cpu in table["cpus"]] if table.get("cpus") else base.cpus,
    )


def pin_threads(profile: Profile) -> None:
    """Affinity + thread env. Call once, BEFORE get_engine/load: OMP_NUM_THREADS is
    read when the engine native libs import, so it must be set first (and this module
    imports no engine libs at module level for exactly that reason). setdefault keeps
    an operator's pre-set env authoritative; affinity is applied only when cpus is set.
    Pinning exists because Strata owns other cores."""
    os.environ.setdefault("OMP_NUM_THREADS", str(profile.threads))
    if profile.cpus:
        os.sched_setaffinity(0, set(profile.cpus))


def rss_mib() -> float:
    """Whole-process peak RSS in MiB (ru_maxrss is KiB on Linux), the
    instrument of the B2 RAM budget."""
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


# ---------------- contract (shared by every adapter) ----------------


def restricted_grammar_json(phrases: Iterable[str]) -> str:
    """The grammar json a restricted decode needs: one allowed utterance per
    phrase, plus the escape token '[unk]' so everything else decodes to THAT
    instead of being forced onto the nearest phrase (a grammar without it
    makes every clip sound like a command).

    Phrases arrive already normalized (linux_voice_access.grammar.normalize: lowercase,
    punctuation collapsed) — this function only de-duplicates and joins
    whitespace, so an unchanged command map always rebuilds the identical
    string. Vosk's grammar is a word-sequence model, not a text filter: the
    phrases must be words it can spell."""
    seen: list[str] = []
    for raw in phrases:
        phrase = " ".join(str(raw).split())
        if phrase and phrase not in seen:
            seen.append(phrase)
    return json.dumps([*seen, "[unk]"])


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
    def _require_16k_wav(path: str | Path) -> Path:

        import wave

        clip_path = Path(path)
        with wave.open(str(clip_path), "rb") as wav_reader:
            sample_rate = wav_reader.getframerate()
        _reject_unsupported_sample_rate(sample_rate, str(clip_path))
        return clip_path


# ---------------- registry ----------------

# The model dir arrives versioned from scripts/fetch_models.sh; the probe below
# and the handler's load() share this one pattern.
PARAKEET_DIRPAT = "models/sherpa-onnx-nemo-parakeet-unified-en*"


def _vosk_model_missing_reason(root: Path) -> str | None:
    if not (root / "models/vosk-model-small-en-us-0.15").is_dir():
        return (
            "model missing: "
            f"{root / 'models/vosk-model-small-en-us-0.15'} "
            "— run scripts/fetch_models.sh"
        )
    return None


def _whisper_hf_cache_missing_reason(root: Path) -> str | None:
    if not (root / "cache/hf").is_dir():
        return f"whisper HF cache missing: {root / 'cache/hf'} — run scripts/fetch_models.sh"
    return None


def _whisper_import_chain_failure_reason() -> str | None:
    # find_spec sees the top-level package only — it misses dropped
    # transitive deps (h11/six/typing_extensions/urllib3 under
    # faster_whisper's chain): startup says "ready", the first
    # transcription dies at import. Probe the real import instead — in a
    # throwaway interpreter, because print_startup_diagnostics() checks
    # EVERY engine on every daemon start and importing the whisper stack
    # here (ctranslate2 natives, hundreds of MB) would tax boots that
    # select parakeet. A failing chain names itself in the last stderr
    # line.
    try:
        probe = subprocess.run(
            [sys.executable, "-c", "import faster_whisper"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,  # the probe reports through returncode + stderr
        )
    except subprocess.TimeoutExpired:
        return "faster_whisper import probe timed out (120 s) — engine unhealthy"
    if probe.returncode != 0:
        err = (probe.stderr.strip().splitlines() or ["unknown error"])[-1]
        return f"faster_whisper import chain broken: {err} — pip install -r requirements-bench.txt"
    return None


def _parakeet_model_missing_reason(root: Path) -> str | None:
    if next(iter(sorted(root.glob(PARAKEET_DIRPAT))), None) is None:
        return f"model dir missing ({root / PARAKEET_DIRPAT}) — run scripts/fetch_models.sh"
    return None


@dataclass
class EngineSpec:
    """One row of the engine registry: everything needed to report readiness
    without importing an engine library, and to build the adapter once an
    engine is selected.

    Readiness is asked by daemon print_startup_diagnostics() of EVERY
    engine on every boot, so missing_reason() stays stdlib-only: model
    presence, find_spec of the pip package, at most the
    throwaway-interpreter chain probe — never an import of
    vosk/faster_whisper/sherpa_onnx into the
    daemon process. build() is the whole boundary's single conditional
    import: it pulls in exactly the handler module of the engine chosen."""

    module: str  # handler module in this package
    cls: str  # adapter class in the handler module
    pip_package: str  # find_spec target for the wheel
    fetch_key: str  # name scripts/fetch_models.sh gives the asset carrying this engine's model
    model: Callable[[Path], str | None]  # model-presence probe -> reason
    chain: Callable[[], str | None] | None = None  # import-chain probe
    # Same attribute name commandgate reads off the instance: build() copies
    # the row value onto the adapter, so the registry claim and the routing
    # check are one word, and probes never import the handler to answer it.
    has_restricted_support: bool = False

    def missing_reason(self) -> str | None:
        """Short reason this engine cannot load in this process — module import
        and model presence only, never a model load — or None if it is ready.
        Each reason names its fix (daemon startup diagnostics log it)."""
        reason = self.model(models_dir())
        if reason:
            return reason
        if importlib.util.find_spec(self.pip_package) is None:
            return f"python module '{self.pip_package}' missing — re-run scripts/setup_env.sh"
        if self.chain is not None:
            return self.chain()
        return None

    def build(self, profile: Profile) -> Engine:
        """Import the handler module now — the boundary's only conditional
        import: adapters import their engine library unconditionally, only
        here decides whether to import at all — and construct the adapter;
        get_engine() loads it. The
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
    "parakeet": EngineSpec(
        ".parakeet_engine",
        "ParakeetEn",
        "sherpa_onnx",
        "parakeet-unified-en",
        _parakeet_model_missing_reason,
    ),
    "whisper": EngineSpec(
        ".whisper_engine",
        "Whisper",
        "faster_whisper",
        "whisper-large-v3-turbo",
        _whisper_hf_cache_missing_reason,
        _whisper_import_chain_failure_reason,
    ),
    "vosk": EngineSpec(
        ".vosk_engine",
        "Vosk",
        "vosk",
        "vosk-small-en",
        _vosk_model_missing_reason,
        has_restricted_support=True,
    ),
}

# The daemon's command gate always decodes with vosk (daemon.make_command_gate
# builds get_engine("vosk")), whichever engine dictates. The VAD model belongs
# to every pipeline (vad.py loads models/silero_vad.onnx on every session).
COMMAND_GATE_ENGINE = "vosk"
VAD_FETCH_KEY = "silero-vad"


def required_model_keys(profile: Profile) -> list[str]:
    """The model keys scripts/fetch_models.sh must stage for this profile —
    the default fetch plan, derived from the registry so config,
    probe and fetch can never disagree.

    Always the VAD model and the command gate's asset; plus the configured
    engine's own asset (a vosk profile needs only the gate asset — same
    model, one key). Machine-readable contract: the stt CLI prints one
    'model:<key>' line per element; the fetch script plans from those."""
    keys = [VAD_FETCH_KEY]
    for name in (COMMAND_GATE_ENGINE, profile.engine):
        spec = ENGINES.get(name)
        if spec is None:
            raise ValueError(
                f"unknown [stt].engine {name!r}; known: {', '.join(sorted(ENGINES))}"
            )
        if spec.fetch_key not in keys:
            keys.append(spec.fetch_key)
    return keys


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
