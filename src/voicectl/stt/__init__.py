"""voicectl.stt — the STT boundary (HS-76.4).

Public API: get_engine / load_profile / pin_threads / rss_mib / resolve_offload.
Engine libraries (vosk, faster_whisper, sherpa_onnx) import lazily inside adapters,
so importing this package is stdlib-only; the B2 daemon must go through this package
instead of touching engine APIs directly. Owner test: `python -m voicectl.stt FILE.wav`.
"""
from .engines import get_engine, load_profile, pin_threads, resolve_offload, rss_mib

__all__ = ["get_engine", "load_profile", "pin_threads", "resolve_offload", "rss_mib"]
