#!/usr/bin/env python
"""tests/test_engine_ready.py — the VS-9 readiness-truthfulness checks for
the whisper registry probe (engines.ENGINES["whisper"].missing_reason()).

Incident pinned (2026-11-22, host): a venv rebuild silently dropped four
transitive deps of faster_whisper (h11, six, typing_extensions, urllib3).
missing_reason() still said "ready" — it only stat-ed the model cache and
find_spec'd the TOP-LEVEL package — so startup printed "ready" and the
first transcription died mid-utterance on `import h11`. The fix probes the
REAL import chain in a throwaway interpreter (startup_diagnostics checks
every engine every boot; importing the whisper stack in the daemon process
would tax parakeet boots too).

Run:  <venv>/bin/python tests/test_engine_ready.py   (plain script, no
framework — the test_gate/test_live convention). Hermetic: temp dirs only;
the real-environment case asserts whichever truth holds here (ready, or the
module-missing line) so the suite stays green without the whisper wheel.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from voicectl.stt import engines as E  # noqa: E402

FAILS = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


def with_fake_cache(tmp: pathlib.Path):
    """Point resolve_offload at a temp root (cache/hf present iff asked)."""
    root = tmp / "offload"
    (root / "cache" / "hf").mkdir(parents=True, exist_ok=True)
    E.resolve_offload = lambda: root
    return root


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="vs9-"))
    with_fake_cache(tmp)

    # 1. cache gate first: no cache dir -> the fetch_models line, no probe
    (tmp / "offload" / "cache" / "hf").rmdir()
    (tmp / "offload" / "cache").rmdir()
    why = E.ENGINES["whisper"].missing_reason()
    check("missing cache dir reports fetch_models.sh",
          why is not None and "fetch_models.sh" in why)
    with_fake_cache(tmp)  # restore for the import cases

    # 2. THE incident: top-level importable, transitive dep missing —
    # simulate the venv drift by shadowing faster_whisper with a shim that
    # imports a module that does not exist (PYTHONPATH is inherited by the
    # probe subprocess, so the shim lands in the throwaway interpreter).
    shim = tmp / "shim"
    (shim / "faster_whisper").mkdir(parents=True)
    (shim / "faster_whisper" / "__init__.py").write_text(
        "import _vs9_missing_dep  # noqa: F401 — simulate dropped transitive dep\n")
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

    # 3. real environment, cache present: ready here iff the wheel imports;
    #    without the wheel, the pre-existing module-missing line must hold.
    import importlib.util as iu
    why = E.ENGINES["whisper"].missing_reason()
    if iu.find_spec("faster_whisper") is None:
        check("no wheel -> module-missing line",
              why is not None and "faster_whisper" in why)
    else:
        check("intact chain reports ready", why is None)

    # 4. the probe never touches this process: engines.py must not have
    #    imported the whisper stack into the daemon's interpreter.
    check("probe did not import faster_whisper into this process",
          "faster_whisper" not in sys.modules)

    print("ALL CHECKS PASSED" if not FAILS else f"{len(FAILS)} CHECK(S) FAILED")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
