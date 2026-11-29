"""tests/e2e/lib — harness library (guest access, fixture, probes, injector).

Stdlib only on the host side; the injector imports voicectl modules because
it runs inside the guest from the synced repo. Contract:
local://vm-harness-contract.md — the lib API is frozen once this lands.
"""
