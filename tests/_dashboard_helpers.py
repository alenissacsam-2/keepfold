"""What the test_dashboard_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from keepfold import dashboard
from keepfold.events import EventLog
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"


NOW = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)


ASSETS = dashboard.ASSETS


# its header comment names the sinks it avoids; comments are not code
BRAIN_JS = re.sub(
    r"/\*.*?\*/", "", (ASSETS / "brain3d.js").read_text(encoding="utf-8"), flags=re.DOTALL
)


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    log = EventLog(Vault(r))
    for i, (concept, verdict) in enumerate(
        [
            ("two-pointers", "wrong"),
            ("two-pointers", "correct"),
            ("arrays-basics", "correct"),
            ("secret-diary", "correct"),
        ]
    ):
        log.append(
            session="cli",
            kind="grade",
            source="external",
            now=NOW - timedelta(days=3 - i),
            fields={
                "object": f"concept:{concept}",
                "verdict": verdict,
                "item_type": "recall",
                "mistakes": ["dsa.off-by-one"],
            },
        )
    return r


def _note(root, folder, id, fields, body):
    (root / folder).mkdir(exist_ok=True)
    fm = "".join(f"{k}: {v}\n" for k, v in fields.items())
    (root / folder / f"{id}.md").write_text(f"---\n{fm}---\n{body}", encoding="utf-8")


# ---- the next dashboard's snapshot (render_dash_snapshot), under a hash-only CSP ----


def _dash_parts(html: str) -> tuple[str, str, str]:
    csp = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', html)[1]
    js = re.search(r'<script type="module">(.*?)</script>', html, re.DOTALL)[1]
    css = re.search(r"<style>(.*?)</style>", html, re.DOTALL)[1]
    return csp, js, css


def _fonts_in(css: str) -> list[str]:
    """The families whose @font-face is in `css`, with how each file is referenced."""
    out = []
    for face in re.findall(r"@font-face\{[^}]*\}", css):
        out.append(
            re.search(r"font-family:([^;]+)", face)[1]
            + ("|data" if "url(data:font/woff2;base64," in face else "|url")
        )
    return out
