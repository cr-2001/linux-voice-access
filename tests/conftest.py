"""Per-test isolation for the merged single-process `pytest` run.

The unit suite was written to run one file per interpreter (`python
tests/test_X.py`), so several tests assume cross-cutting module caches start
empty. Under pytest every file shares one process, so those caches leak across
test boundaries. The autouse fixture below restores them to a pristine state
around each test, which is exactly the fresh-interpreter guarantee the suite
was relying on. It touches only caches that have a documented reset:
`identity.clear()` and the engine-registry `resolve_offload` hook.
"""

from __future__ import annotations

import pytest

from linux_voice_access import identity
from linux_voice_access.stt import engines as _engines

_ORIGINAL_RESOLVE_OFFLOAD = _engines.resolve_offload


@pytest.fixture(autouse=True)
def _pristine_process_caches():
    identity.clear()
    _engines.resolve_offload = _ORIGINAL_RESOLVE_OFFLOAD
    yield
    identity.clear()
    _engines.resolve_offload = _ORIGINAL_RESOLVE_OFFLOAD
