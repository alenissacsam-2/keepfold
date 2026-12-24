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
# The learning paths added `paths` (empty for this vault); st5's `subjects` came and went (21 Dec).
# 24 Dec: `practiced` (kept apart from checked Solid) and `honesty` (forecast tile, offload mirror)
# are new keys; a diff against fb283c1e shows only those two additions.
# 25 Dec: `rails` (the Brain's five action lists, empty here) is the one new key; without it
# the hash is the old one.
BLOB_SHA256 = "68abf486831674648a02cf2f714dd5d5ce64d47ee85ea45cd6e7e99229680197"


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
