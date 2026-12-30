"""RCFIXA #4 (read side): a session receipt (`<day>-ambient-<8>`: "Session s_<ulid>", the pages the
chat changed) is a view of the log, not a memory. find, recall and prime's Related never offer it;
the note the chat saved stays findable, and the receipt page itself stays on disk."""

import pytest
from prime_golden import Core

from keepfold import cli
from keepfold.session import session_model
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def core(tmp_path):
    cli._init(tmp_path, layout="legacy")
    c = Core(Vault(tmp_path)).at("2026-12-27", 9)
    c.do(
        "keepfold_add", kind="note", title="Quokka tax habits", fields={"summary": "Marsupial tax"}
    )
    c.k.sessions.close(summary="done")  # the receipt page is written here
    return c


def _ids(out) -> list[str]:
    return [h["id"] for h in out.get("hits", out.get("results", []))]


def test_the_receipt_exists_but_find_never_returns_it(core, tmp_path):
    receipts = [n.id for n in Vault(tmp_path).iter_notes("session")]
    assert receipts, "the MCP close still writes its receipt"
    got = _ids(core.do("keepfold_find", query="quokka tax"))
    assert got and not set(got) & set(receipts)
    assert any("quokka" in i for i in got)  # the saved note stays findable


def test_prime_related_never_offers_the_receipt(core):
    text = core.do("keepfold_prime", prompt="quokka tax")["context"]
    assert "-ambient-" not in text and "Session s_" not in text
    assert "quokka-tax-habits" in text


def test_receipt_kinds_agree_with_the_dashboard():
    from keepfold.dashboard import rows

    assert set(session_model.RECEIPT_KINDS) == set(rows._RECEIPT_KINDS)
