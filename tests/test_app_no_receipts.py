"""RCFIXA #4: the app's own direct actions (a keep from the Home dock, a new study path) are the
owner's clicks, not a chat with an AI app, so they leave no session receipt page and no
"session ambient: N changes" journal line. The events (the source of truth, and what `keepfold
undo` reads) are still written and still carry the close."""

import pytest
from test_app import _serve, call

from keepfold.events import EventLog
from keepfold.vault import Vault


@pytest.fixture
def app(root_committed, home):
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    srv, a = _serve(root_committed)
    yield a
    srv.shutdown()
    srv.server_close()


def _receipts(root) -> list:
    return [n.id for n in Vault(root).iter_notes("session")]


def _journal_noise(root) -> list[str]:
    return [
        ln
        for p in (root / "journal").glob("*.md")
        for ln in p.read_text(encoding="utf-8").splitlines()
        if "session ambient" in ln
    ]


def test_app_keeps_write_no_receipt_page_or_journal_line(app, root_committed):
    before = _receipts(root_committed)
    ev = {e["id"] for e in EventLog(Vault(root_committed)).iter_events()}
    assert call(app, "POST", "/api/capture", {"text": "CO2 is carbon dioxide"})[0] == 200
    code, js, raw, _ = call(
        app, "POST", "/api/study/path", {"title": "Photosynthesis basics", "kind": "coursework"}
    )
    assert code == 200, raw
    assert _receipts(root_committed) == before
    assert _journal_noise(root_committed) == []
    new = [e for e in EventLog(Vault(root_committed)).iter_events() if e["id"] not in ev]
    assert [e for e in new if e["kind"] == "close"], "the close event is the undo handle"
