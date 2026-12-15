#!/usr/bin/env python
"""Engine readiness: whisper's missing_reason() probes the real import chain.

Run: python tests/test_engine_ready.py (temp dirs only; no wheel needed).
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from voicectl.stt import engines as E  # noqa: E402

from _support import check, summary  # noqa: E402


def with_fake_cache(tmp: pathlib.Path):
    """Point resolve_offload at a temp root that has a cache/hf directory."""
    root = tmp / "offload"
    (root / "cache" / "hf").mkdir(parents=True, exist_ok=True)
    E.resolve_offload = lambda: root
    return root


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="vs9-"))
    with_fake_cache(tmp)

    (tmp / "offload" / "cache" / "hf").rmdir()
    (tmp / "offload" / "cache").rmdir()
    why = E.ENGINES["whisper"].missing_reason()
    check("missing cache dir reports fetch_models.sh",
          why is not None and "fetch_models.sh" in why)
    with_fake_cache(tmp)  # restore the cache for the import cases

    shim = tmp / "shim"
    (shim / "faster_whisper").mkdir(parents=True)
    (shim / "faster_whisper" / "__init__.py").write_text(
        "import _vs9_missing_dep  # noqa: F401 — simulate dropped transitive dep\n")
    # The probe subprocess inherits PYTHONPATH, so the shim lands in it.
    old_pp = os.environ.get("PYTHONPATH", "")
    os.environ["PYTHONPATH"] = str(shim) + (os.pathsep + old_pp if old_pp else "")
    try:
        why = E.ENGINES["whisper"].missing_reason()
        check("broken transitive chain is NOT reported ready", why is not None)
        check("the reason names the missing module",
              why is not None and "_vs9_missing_dep" in why)
        check("the reason names the fix",
              why is not None and "setup_env.sh" in why)
    finally:
        os.environ["PYTHONPATH"] = old_pp

    import importlib.util as iu
    why = E.ENGINES["whisper"].missing_reason()
    if iu.find_spec("faster_whisper") is None:
        check("no wheel -> module-missing line",
              why is not None and "faster_whisper" in why)
    else:
        check("intact chain reports ready", why is None)

    check("probe did not import faster_whisper into this process",
          "faster_whisper" not in sys.modules)

    summary()
    return 0


if __name__ == "__main__":
    sys.exit(main())
