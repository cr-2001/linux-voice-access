"""s3_helpers — helpers for the S3 VS-62 scenarios (b8 paste matrix, b9
overview, b12 media).

Two kinds of file live here on purpose:

* `kit.py` runs on the HOST, imported by the scenarios (it only talks to the
  guest through the harness's own `ctx.g` handle).
* `field_text.py`, `mpris_watch.py` and `mpris_inventory.py` run IN THE GUEST
  as plain scripts with SYSTEM python3 — pyatspi and the qdbus/busctl session
  tools live in the system interpreter, and the repo sync ships everything
  under tests/, so no scp is needed to put them there.
"""
