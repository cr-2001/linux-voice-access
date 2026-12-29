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
    """Point models_dir at a temp root that has a cache/hf directory."""
    root = tmp / "models"
    (root / "cache" / "hf").mkdir(parents=True, exist_ok=True)
    engines.models_dir = lambda: root
    return root


def test_models_dir_precedence(monkeypatch, tmp_path):
    """VS-114 rule: env override (automation) > [stt].models_dir (config) >
    <repo>/models; a relative config path is an error."""
    cfg = tmp_path / "linux-voice-access.toml"
    monkeypatch.setenv("LINUX_VOICE_ACCESS_CONFIG", str(cfg))
    monkeypatch.delenv("LINUX_VOICE_ACCESS_MODELS", raising=False)
    monkeypatch.setattr(engines, "CONTAINER_MODELS_DIR", tmp_path / "no-container-copy")
    real_repo_models = engines.REPO_MODELS_DIR
    monkeypatch.setattr(engines, "REPO_MODELS_DIR", tmp_path / "no-repo-models")

    cfg.write_text('[stt]\nmodels_dir = "/vol/asr-models"\n')
    assert engines.models_dir() == pathlib.Path("/vol/asr-models")

    container = tmp_path / "container-models"
    container.mkdir()
    monkeypatch.setattr(engines, "CONTAINER_MODELS_DIR", container)
    assert engines.models_dir() == container, (
        "a config root that is not a directory here falls back to the container copy"
    )
    repo = tmp_path / "repo-models"
    repo.mkdir()
    monkeypatch.setattr(engines, "REPO_MODELS_DIR", repo)
    assert engines.models_dir() == repo, (
        "a checkout's models/ comes before the container copy: the container "
        "copy can be partial (gate assets only)"
    )
    monkeypatch.setattr(engines, "REPO_MODELS_DIR", tmp_path / "no-repo-models")
    monkeypatch.setattr(engines, "CONTAINER_MODELS_DIR", tmp_path / "no-container-copy")

    cfg.write_text('[stt]\nmodels_dir = "~/weights"\n')
    assert engines.models_dir() == pathlib.Path.home() / "weights"

    monkeypatch.setenv("LINUX_VOICE_ACCESS_MODELS", "/automation/override")
    assert engines.models_dir() == pathlib.Path("/automation/override")
    monkeypatch.delenv("LINUX_VOICE_ACCESS_MODELS")

    cfg.write_text('[stt]\nmodels_dir = "relative/nope"\n')
    try:
        engines.models_dir()
        raise AssertionError("relative [stt].models_dir must raise, not resolve")
    except ValueError as error:
        assert "absolute" in str(error)

    monkeypatch.setattr(engines, "REPO_MODELS_DIR", real_repo_models)
    cfg.write_text("[stt]\n")
    repo_models = engines.models_dir()
    assert repo_models.name == "models"
    assert (repo_models.parent / "pyproject.toml").is_file()


def test_engine_readiness_probes_the_real_import_chain():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="vs9-"))
    with_fake_cache(tmp)

    (tmp / "models" / "cache" / "hf").rmdir()
    (tmp / "models" / "cache").rmdir()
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
        assert why is not None and "requirements-bench.txt" in why, "the reason names the fix"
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
