"""A private page never reaches the shell's screen, locally or from a hub: the hub's `recall` and
`home` answers, the Search page's worker and its list of recent pages all leave it out."""

from datetime import UTC, datetime

from conftest import note

from keepfold import index_store
from keepfold.catalog import Catalog
from keepfold.cli.search import recall_json
from keepfold.index import Index
from keepfold.tui import data
from keepfold.tui.pages import search
from keepfold.vault import Vault

SECRET = "secret"


def test_a_private_page_is_in_no_list_the_shell_or_a_hub_shows(root_committed):
    root = root_committed
    secret = "title: Secret garage zebra\nkind: project\nprivate: true\n"
    note(root, "projects/secret.md", f"id: {SECRET}\n{secret}", "# Secret\n\nzebra garage body")
    openly = "id: zebra-open\ntitle: Open garage zebra\nkind: project\n"
    note(root, "projects/open.md", openly, "# Open\n\nzebra garage body")
    vault = Vault(root)
    Index(vault, Catalog.load(vault))
    index_store.release_root(root)
    recalled = [h["id"] for h in recall_json(vault, "zebra garage", limit=10)]
    home = data.home(root, datetime.now(UTC))
    found = [h.id for h in search.find(root, "zebra garage").hits]
    recent = [h.id for h in search.find(root, "").hits]
    assert "open" in recalled and "open" in found
    for ids in (recalled, [r["id"] for r in home["recent"]], found, recent):
        assert SECRET not in ids and "Secret garage zebra" not in str(ids)
    assert "project" in home["counts"] and sum(home["counts"].values()) == home["pages"]
