"""T8b: the dashboard's data blob over a synthetic vault is byte for byte what the code before
the 50k speed-up (brainmap's snap to the nearest sample) built. Change BLOB_SHA256 only for a
change of the blob itself. (Until the dashboard cut-over it pinned the whole old page; the page is
now a built bundle with its own tests, so the blob, which the scale work cares about, is pinned.
The help block, which copies skills/keepfold/modes/help.md and the GUIDE glossary, is left out:
every new CLI command changed the hash.)"""

import hashlib
import importlib.util
import json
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
# st5 (21 Dec) added `subjects` and the learning paths added `paths` (both empty for this vault);
# without them the blob hashes as before.
BLOB_SHA256 = "31e229e57efc06c0aa2b1c60cbadd5c22c145e8539b89553f0c88de606343bb2"


def test_dashboard_blob_unchanged(tmp_path):
    script = HERE.parent / "scripts" / "gen_vault.py"
    spec = importlib.util.spec_from_file_location("gen_vault", script)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    root = tmp_path / "v"
    gen.generate(root, 300, seed=3)
    for p in root.rglob("*.md"):
        os.utime(p, (NOON, NOON))
    data = dashboard.build(Vault(root), now=NOW)
    data.pop("help")  # the shipped help and glossary text, pinned by their own tests, not by scale
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    assert hashlib.sha256(blob.encode()).hexdigest() == BLOB_SHA256
