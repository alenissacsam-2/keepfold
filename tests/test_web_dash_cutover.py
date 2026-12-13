# ruff: noqa: E501, F811
"""C3 (S-13): what the dashboard cut-over has to keep that no screen test pinned. The real `snapshot()` of
a fixture vault opened in the new page (G1), the URLs and the owner data in the snapshot (G3, G4), every
copy site (G5, G10), the old words in each tab's text (G7), the controls and the focus ring (G8, G9), and the
dates the page trusts (G11, G12, G13). Skipped without node 22+ or a Chromium browser."""

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_home import _note, _sites
from test_web_dash import STUB, E, U, clean, run
from test_web_shell import click, until

from keepfold import dashboard, flags, intent
from keepfold.app import desktop
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "vault_mini"
DASH_SRC = ROOT / "web" / "src" / "dash"
READY = until("!!document.querySelector('#view-home h1')")
TABS = "[...document.querySelectorAll('[role=tab]')].map((t) => t.textContent)"
BOARDS = "[...document.querySelectorAll('#view-home .board h2')].map((h) => h.textContent)"
STEM_SITE = "stem-marker.example"


@pytest.fixture
def root(tmp_path):
    """The fixture vault (one private concept, `secret-diary`), plus a website in the browsing store."""
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    (r / ".keepfold").mkdir()
    _sites(r, {"site": STEM_SITE, "visits": 30, "days": ["2026-12-01", "2026-12-09"]})
    return r


def blob(page: str) -> dict:
    m = re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S)
    return json.loads(m.group(1))


def snapshot_file(tmp_path, root, name) -> str:
    f = tmp_path / name
    f.write_text(dashboard.snapshot(Vault(root), now=datetime.now(UTC)), encoding="utf-8")
    return f.as_uri()


# ---- G1: the real snapshot() in the new page ----

def test_the_real_snapshot_holds_the_public_home_with_its_prefs_and_no_private_page_no_stem_and_no_live_key(root):
    desktop._merge_app(lambda a: {**a, "home_layout": ["research", "build", "study"]})
    intent.save(Vault(root), ["student"])
    page = dashboard.snapshot(Vault(root), now=datetime.now(UTC))
    d = blob(page)
    # what the new shell reads, none of it from build() alone
    for k in ("v", "edition", "pick_order", "home_layout", "first_run_hidden", "studies", "next_up", "feed", "exams", "cold_check", "brain", "help", "pages"):
        assert k in d, k
    assert d["edition"] == "student" and d["studies"] is True and d["pick_order"] == ["study"]
    assert d["home_layout"] == ["research", "build", "study"]
    assert "connected" not in d and "relock" not in d  # the live side has no part in a file
    assert "stem" not in d["brain"]
    for secret in ("secret-diary", "Private concept", STEM_SITE):
        assert secret not in page, secret
    assert "default-src 'none'" in page and not re.search(r"<script[^>]*\bsrc=", page)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("edition, picks, pin", [("personal", [], None), ("student", ["student"], ["build", "research", "study"]), ("student", ["student"], None)])
def test_the_real_snapshot_opens_in_the_new_page_with_its_home_rows_study_by_edition_and_the_pinned_order(tmp_path, root, edition, picks, pin):
    flags.set_edition(edition)
    intent.save(Vault(root), picks)
    _note(root, "loops", "ship-it", {"kind": "loop", "title": "Ship the parser", "loop_type": "commitment", "status": "open"})
    desktop._merge_app(lambda a: {**a, **({"home_layout": pin} if pin else {})})
    out = run(tmp_path, snapshot_file(tmp_path, root, f"{edition}-{bool(pin)}.html"), [
        READY, E("tabs", TABS), E("boards", BOARDS), E("rows", "[...document.querySelectorAll('#view-home .brow-ttl, #view-home .nu-ttl')].map((t) => t.textContent)"),
        E("text", "document.body.innerText"), E("calls", "window.__calls"), E("pin", "document.querySelectorAll('.home-pin').length"),
    ], init=[STUB])
    v = out["by"]
    assert v["tabs"][0] == "Home" and ("Study" in v["tabs"]) is (edition == "student"), v["tabs"]
    assert {"Next up", "Your brain", "Open loops"} <= set(v["boards"]), v["boards"]  # the rows of the vault
    assert "Two Sum II" in v["rows"] and "Ship the parser" in v["text"]
    assert ("Exams and deadlines" in v["boards"] and "Acme OA" in v["rows"]) is (edition == "student")  # a personal Home has no study board
    assert v["calls"] == [] and v["pin"] == 0  # no request, no Pin layout link
    for secret in ("Private concept", STEM_SITE):
        assert secret not in v["text"]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 1  # the one inlined style is the snapshot's own
    if edition == "student":  # the pinned order is the board order; unpinned, the signals put study first
        assert (v["boards"].index("Open loops") < v["boards"].index("Exams and deadlines")) is bool(pin), v["boards"]
