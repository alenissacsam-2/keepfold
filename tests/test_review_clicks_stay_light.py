"""A Review click does its own small write and answers `{"ok": true}`. It never rebuilds the whole
view (seconds on a big vault), and a write never waits for a long index sync."""

import threading
import time

from _index_store_helpers import mk as mk
from _index_store_helpers import page
from test_app import call
from test_night_cards import app as app
from test_night_cards import click
from test_night_cards import vault as vault

from keepfold.app import server


def test_a_chats_click_answers_ok_without_building_the_view(app, vault, monkeypatch):
    shown = call(app, "GET", "/api/review")[1]["chats"]
    built = []
    real = server.App.review
    monkeypatch.setattr(server.App, "review", lambda self: built.append(1) or real(self))
    assert click(app, next(c for c in shown if c["type"] == "aside"), answer="yes") == {"ok": True}
    status, js, _, _ = call(app, "POST", "/api/review/chats/file-all", {})
    assert (status, js) == (200, {"ok": True})
    assert built == []  # the page asks GET /api/review itself, when its queue is empty
    assert not any(
        c["type"] in ("aside", "area", "batch") for c in call(app, "GET", "/api/review")[1]["chats"]
    )


def test_a_write_does_not_wait_for_a_sync_that_holds_the_store_lock(mk):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "apples", title="A")
    st.sync(cat)
    marked, held, release = threading.Event(), threading.Event(), threading.Event()

    def long_sync():  # stands in for a full build: `lock` is held the whole time
        with st.lock:
            held.set()
            release.wait(10)

    t = threading.Thread(target=long_sync)
    t.start()
    held.wait(5)
    try:
        w = threading.Thread(
            target=lambda: (st.mark_dirty(v.root / "notes" / "a.md"), marked.set())
        )
        w.start()
        assert marked.wait(2), "mark_dirty waited for the store lock"
        assert st.pending()
    finally:
        release.set()
        t.join()
    time.sleep(0)
    assert st.sync(cat, []) == {"a"}  # the mark was kept for the next sync
