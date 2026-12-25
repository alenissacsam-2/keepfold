"""Every host docs/NETWORK.md names in its call-out table is one Keepfold's code lists: in the
egress registry, a subdomain of a registered host, or a download host a module fixes itself."""

import re
from pathlib import Path

from keepfold import egress
from keepfold.app import wizard
from keepfold.update import _CDN

DOC = Path(__file__).resolve().parents[1] / "docs" / "NETWORK.md"
HOST = re.compile(r"\b(?:[a-z0-9-]+\.)+(?:com|co|org|ai|io|net)\b")


def _doc_hosts() -> set[str]:
    section = (
        DOC.read_text(encoding="utf-8").split("## Features that call out")[1].split("\n## ")[0]
    )
    hosts: set[str] = set()
    for row in section.splitlines():
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        # uv runs the install and upgrade downloads, so no Keepfold module has an entry for them
        if len(cells) >= 3 and not cells[0].startswith(("Installing", "---", "Feature")):
            hosts |= set(HOST.findall(cells[2]))
    return hosts


def _known() -> set[str]:
    text = " ".join(f"{e.dest} {e.what}" for e in egress.REGISTRY)
    known = set(HOST.findall(text)) | set(_CDN)
    return known | {wizard.REGISTRY.removeprefix("https://")}


def test_network_doc_names_the_hosts_and_each_is_in_the_registry():
    doc = _doc_hosts()
    assert {"github.com", "huggingface.co", "api.telegram.org"} <= doc
    known = _known()
    missing = {h for h in doc if not any(h == k or h.endswith("." + k) for k in known)}
    assert not missing, f"NETWORK.md names hosts the egress registry lacks: {sorted(missing)}"
