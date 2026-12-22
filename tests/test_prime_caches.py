"""The caches that keep a prime's search cheap on a big vault: the typed-kind id set (kept while
no page changes) and the keyword arm's scores (kept per terms, so a prime's second search, on the
same terms as its first, does not score the vault again)."""

import pytest
from conftest import note

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.mcp_server import Keepfold
from keepfold.tools import prime_blocks
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def idx(root):
    v = Vault(root)
    return Index(v, Catalog.load(v))


def _typed(core, p) -> set[str]:
    keep = prime_blocks._typed_ids(core, p)
    return {i for i in core.index._notes if keep(i)}


def test_the_typed_ids_follow_the_pages_kinds_and_a_new_page(root):
    core = Keepfold(Vault(root))
    p = prime_blocks.start(core, "anything", False, False, None)
    p.notes = core.index._notes
    first = _typed(core, p)
    kinds = {p.notes[i]["kind"] for i in first}
    assert first and kinds <= set(prime_blocks.TYPED_KINDS)
    assert first == {i for i, n in p.notes.items() if n["kind"] in prime_blocks.TYPED_KINDS}

    note(root, "projects/p-new.md", "title: Brand new\nstatus: active\n", "A project body.")
    core._refresh_index()
    p.notes = core.index._notes
    assert _typed(core, p) == first | {"p-new"}  # the set is rebuilt after a page appeared


def test_the_keyword_arm_is_kept_per_terms_not_per_query_text(root, idx):
    note(root, "notes/vehicle.md", "title: Vehicle\n", "a vehicle page")
    idx.refresh()
    one = semantic._keyword(idx, "what do I know about vehicle?")
    two = semantic._keyword(idx, "know about vehicle")  # the same terms: the same scores
    assert one and two is one


def test_the_keyword_arm_scores_again_after_a_page_changes(root, idx):
    before = semantic._keyword(idx, "vehicle")
    note(root, "notes/vehicle-extra.md", "title: Vehicle extra\n", "vehicle vehicle vehicle")
    idx.refresh()
    after = semantic._keyword(idx, "vehicle")
    assert after is not before and "vehicle-extra" in after and "vehicle-extra" not in before
