#!/usr/bin/env python
"""The plasmoid package and its installer, headless.

Run: pytest tests/test_plasmoid_package.py (no display, no session bus,
no plasmashell). Pins what the guest pilot depends on: one widget id across
metadata and script, the files plasmashell loads, the config keys the QML
reads, and a runnable installer.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLASMOID_ID = "org.linuxvoiceaccess.status"
PACKAGE = REPO / "plasmoid"
INSTALL_SCRIPT = REPO / "scripts" / "install-plasmoid.sh"


def test_metadata_json_declares_the_id_the_install_script_installs() -> None:
    """The Add Widgets entry and the install target dir name stay one id."""
    metadata = json.loads((PACKAGE / "metadata.json").read_text())
    declared_id = metadata["KPlugin"]["Id"]
    script = INSTALL_SCRIPT.read_text()
    target = re.search(r'^PLASMOID_ID="([^"]+)"', script, re.MULTILINE)
    assert declared_id == PLASMOID_ID
    assert target is not None
    assert target.group(1) == PLASMOID_ID


def test_package_contains_the_files_plasmashell_loads() -> None:
    """KPackageStructure Plasma/Applet resolves these three entry points."""
    for relpath in ("metadata.json", "contents/ui/main.qml", "contents/config/main.xml"):
        assert (PACKAGE / relpath).is_file()


def test_configuration_keys_used_in_main_qml_exist_in_config_main_xml() -> None:
    """A plasmoid.configuration read with no kcfg entry resolves to nothing."""
    main_qml = (PACKAGE / "contents/ui/main.qml").read_text()
    used = set(re.findall(r"plasmoid\.configuration\.(\w+)", main_qml))
    config_qml = (PACKAGE / "contents/ui/configGeneral.qml").read_text()
    aliases = set(re.findall(r"cfg_(\w+)", config_qml))
    entries = set(
        re.findall(r'<entry name="(\w+)"', (PACKAGE / "contents/config/main.xml").read_text())
    )
    assert used == {"segmentWidth"}
    assert used <= entries
    assert aliases == entries


def test_install_script_is_valid_bash_without_root_access() -> None:
    """bash -n parses the installer and the user-level promise holds."""
    subprocess.run(["bash", "-n", str(INSTALL_SCRIPT)], check=True)
    assert "sudo" not in INSTALL_SCRIPT.read_text()
