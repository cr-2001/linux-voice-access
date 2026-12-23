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
IMAGES = PACKAGE / "contents" / "images"
INSTALL_SCRIPT = REPO / "scripts" / "install-plasmoid.sh"
TRAY_PY = REPO / "src" / "linux_voice_access" / "tray.py"
HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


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


def test_icon_switch_names_equal_the_shipped_images() -> None:
    """Every SVG source string in main.qml resolves to a file that ships in
    contents/images/, and every shipped image is referenced — a misspelled
    source paints nothing, and an unreferenced file is dead weight."""
    main_qml = (PACKAGE / "contents/ui/main.qml").read_text()
    used = {match.split("/")[-1] for match in re.findall(r'"(\.\./images/[\w.-]+\.svg)"', main_qml)}
    shipped = {image.name for image in IMAGES.glob("*.svg")}
    assert used == shipped
    assert {
        "megaphone-idle.svg",
        "megaphone-rec.svg",
        "megaphone-think.svg",
        "megaphone-asleep.svg",
    } == shipped


def test_megaphone_images_carry_only_the_tray_state_colors() -> None:
    """The widget paints the tray's megaphone, so a shipped color must be
    one the tray itself uses. tray.py bakes the colors into PNGs generated
    from docs/assets/tray-megaphone.svg — that art is the palette record,
    so the allowed colors come from there, never hardcoded here."""
    tray_src = TRAY_PY.read_text()
    art = re.search(r"(docs/\S+\.svg)", tray_src)
    assert art is not None, "tray.py must name the SVG art the state PNGs come from"
    palette = {color.lower() for color in HEX_COLOR.findall((REPO / art.group(1)).read_text())}
    assert len(palette) == 4, "the tray palette is four state colors"
    for svg in sorted(IMAGES.glob("megaphone-*.svg")):
        colors = {color.lower() for color in HEX_COLOR.findall(svg.read_text())}
        assert colors and colors <= palette, f"{svg.name} colors {colors} outside {palette}"
        assert len(colors) == 1, f"{svg.name} carries exactly one state color"


def test_mode_chip_labels_and_caption_quoting() -> None:
    """The chip maps exactly the three bus modes to the approved
    abbreviations, and the caption quotes dictation with U+201C/U+201D
    while commands stay bare — the owner-approved mockup row A."""
    main_qml = (PACKAGE / "contents/ui/main.qml").read_text()
    chip_labels = dict(re.findall(r'(\w+): "(cmd|dict|def)"', main_qml))
    assert chip_labels == {"command": "cmd", "dictation": "dict", "default": "def"}
    quoted_dictation_bare_command = re.search(
        r'lastKind === "dictation"\s*\?\s*"\\u201C" \+ root\.lastText \+ "\\u201D"'
        r'\s*:\s*root\.lastText',
        main_qml,
    )
    assert quoted_dictation_bare_command is not None, (
        "dictation must be curly-quoted, command bare"
    )
    assert 'root.lastKind + ": "' not in main_qml, "the kind prefix must be gone"
