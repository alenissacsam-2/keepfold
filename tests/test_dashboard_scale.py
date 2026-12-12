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
HTML_SHA256 = "13be2ec6132b48dfec1c248c57953bcc3bb63f3589114f23631393e3b3e14281"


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
