"""Per-test isolation for the merged single-process `pytest` run.

The unit suite was written to run one file per interpreter (`python
tests/test_X.py`), so several tests assume cross-cutting module caches start
empty. Under pytest every file shares one process, so those caches leak across
test boundaries. The autouse fixture below restores them to a pristine state
around each test, which is exactly the fresh-interpreter guarantee the suite
was relying on. It touches only caches that have a documented reset:
`identity.clear()` and the engine-registry `models_dir` hook. The two
daemon state streams (router mode, activation) are module globals: a test
that drives a toggle or a mode switch must not leave the next test a daemon
mid-state, so the fixture restores their startup values around every test.
"""

from __future__ import annotations

import pytest

from linux_voice_access import events, identity
from linux_voice_access.stt import engines as _engines

_ORIGINAL_MODELS_DIR = _engines.models_dir


def _state_streams_at_startup() -> None:
    events.seed(events.RouterModeChanged())
    events.seed(events.ActivationChanged(value="off"))


@pytest.fixture(autouse=True)
def _pristine_process_caches():
    identity.clear()
    _engines.models_dir = _ORIGINAL_MODELS_DIR
    _state_streams_at_startup()
    yield
    identity.clear()
    _engines.models_dir = _ORIGINAL_MODELS_DIR
    _state_streams_at_startup()
