#!/usr/bin/env python
"""Engine readiness: whisper's missing_reason() probes the real import chain
(temp dirs only; no wheel needed). Runs under pytest.
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from linux_voice_access.stt import engines


def with_fake_cache(tmp: pathlib.Path):
    """Point resolve_offload at a temp root that has a cache/hf directory."""
    root = tmp / "offload"
    (root / "cache" / "hf").mkdir(parents=True, exist_ok=True)
    engines.resolve_offload = lambda: root
    return root


def test_engine_readiness_probes_the_real_import_chain():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="vs9-"))
    with_fake_cache(tmp)

    (tmp / "offload" / "cache" / "hf").rmdir()
    (tmp / "offload" / "cache").rmdir()
    why = engines.ENGINES["whisper"].missing_reason()
    assert why is not None and "fetch_models.sh" in why, "missing cache dir reports fetch_models.sh"
    with_fake_cache(tmp)  # restore the cache for the import cases

    shim = tmp / "shim"
    (shim / "faster_whisper").mkdir(parents=True)
    (shim / "faster_whisper" / "__init__.py").write_text(
        "import _vs9_missing_dep  # noqa: F401 — simulate dropped transitive dep\n"
    )
    # The probe subprocess inherits PYTHONPATH, so the shim lands in it.
    old_pp = os.environ.get("PYTHONPATH", "")
    os.environ["PYTHONPATH"] = str(shim) + (os.pathsep + old_pp if old_pp else "")
    try:
        why = engines.ENGINES["whisper"].missing_reason()
        assert why is not None, "broken transitive chain is NOT reported ready"
        assert why is not None and "_vs9_missing_dep" in why, "the reason names the missing module"
        assert why is not None and "setup_env.sh" in why, "the reason names the fix"
    finally:
        os.environ["PYTHONPATH"] = old_pp

    import importlib.util as iu

    why = engines.ENGINES["whisper"].missing_reason()
    if iu.find_spec("faster_whisper") is None:
        assert why is not None and "faster_whisper" in why, "no wheel -> module-missing line"
    else:
        assert why is None, "intact chain reports ready"

    assert "faster_whisper" not in sys.modules, (
        "probe did not import faster_whisper into this process"
    )
