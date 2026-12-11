"""R58 T8b: the dashboard page over a synthetic vault is byte for byte what the code before the
50k speed-up (brainmap's snap to the nearest sample) built. Change HTML_SHA256 only for a change
of the dashboard itself."""

import hashlib
import importlib.util
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from keepfold import dashboard
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
HERE = Path(__file__).resolve().parent
NOW = datetime(2026, 12, 11, 6, 0, tzinfo=UTC)
NOON = datetime(2026, 10, 1, 12, 0, tzinfo=UTC).timestamp()  # the same local day in every zone
HTML_SHA256 = "a710eb3a57a58544e0927d4f0d88615b290265f5036e15b9e5e6e3f089fe1403"


def test_dashboard_html_unchanged(tmp_path):
    script = HERE.parent / "scripts" / "gen_vault.py"
    spec = importlib.util.spec_from_file_location("gen_vault", script)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    root = tmp_path / "v"
    gen.generate(root, 300, seed=3)
    for p in root.rglob("*.md"):
        os.utime(p, (NOON, NOON))
    html = dashboard.render_html(dashboard.build(Vault(root), now=NOW))
    assert hashlib.sha256(html.encode()).hexdigest() == HTML_SHA256
