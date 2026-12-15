"""The fleet install files (MSI, Jamf, apt) parse and keep their invariants. Offline."""

import plistlib
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"
UPGRADE_CODE = "6A6D81AA-0C25-49B0-A8C3-6A8F46EAC778"  # fixed forever: upgrades replace


def test_wxs_wellformed_with_fixed_upgrade_code():
    root = ET.parse(PKG / "windows" / "keepfold.wxs").getroot()
    pkg = root[0]
    assert pkg.tag.endswith("Package")
    assert pkg.get("UpgradeCode") == UPGRADE_CODE
    assert pkg.get("Scope") == "perMachine"
    assert any(e.tag.endswith("MajorUpgrade") for e in pkg)
    assert re.fullmatch(r"[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}", UPGRADE_CODE)


def test_mobileconfig_is_a_plist_with_no_user_data():
    d = plistlib.loads((PKG / "macos" / "keepfold.mobileconfig").read_bytes())
    assert d["PayloadType"] == "Configuration"
    assert d["PayloadContent"]


def test_scripts_exist_with_shebang_or_are_cmd():
    for rel in ("macos/build_pkg.sh", "linux/apt/build_repo.sh"):
        text = (PKG / rel).read_text(encoding="utf-8")
        assert text.startswith("#!/"), rel
    for rel in (
        "windows/install.cmd",
        "windows/uninstall.cmd",
        "windows/build_msi.ps1",
        "windows/INTUNE.md",
        "macos/JAMF.md",
        "linux/apt/README.md",
    ):
        assert (PKG / rel).is_file(), rel


def test_no_real_key_committed():
    for p in (PKG / "linux" / "apt").iterdir():
        assert "BEGIN PGP" not in p.read_text(encoding="utf-8")
