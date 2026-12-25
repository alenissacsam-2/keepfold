# ruff: noqa: E501
"""the quick-capture box's `?` line. POST /api/capture/recall {q} returns up to five pages
in keepfold_find's own order, as plain text; private pages never; the box's size and open-page
routes. Made-up vaults (tests/fixtures/vault_mini copies) and a temp home only."""

import pytest
from test_app import _serve, call

from keepfold.app import desktop, server
from keepfold.vault import Vault

NOTE = '---\ntitle: "{title}"\n---\n# {title}\n\n{body}\n'


@pytest.fixture
def app(root_committed, home):
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    (root_committed / "notes").mkdir(exist_ok=True)
    for k in range(7):  # more than five pages that all name the same word
        (root_committed / "notes" / f"zebra-{k}.md").write_text(
            NOTE.format(
                title=f"Zebra page {k}", body=f"The quokkaword number {k} is a thing to remember."
            ),
            encoding="utf-8",
        )
    (root_committed / "notes" / "zebra-md.md").write_text(
        NOTE.format(
            title="Zebra [[wiki]] <b>bold</b>",
            body="See [the site](https://evil.example/x) and ![pic](https://evil.example/p.png) and "
            "<img src=x onerror=alert(1)> about the quokkaword. " + "long " * 80,
        ),
        encoding="utf-8",
    )
    (root_committed / "notes" / "zebra-private.md").write_text(
        "---\ntitle: Zebra hidden\nprivate: true\n---\n# Zebra hidden\n\nThe quokkaword secret.\n",
        encoding="utf-8",
    )
    srv, a = _serve(root_committed)
    yield a
    srv.shutdown()
    srv.server_close()


def recall(app, q, **kw):
    return call(app, "POST", "/api/capture/recall", {"q": q}, **kw)


def test_the_route_needs_the_key(app):
    assert recall(app, "quokkaword", token=False)[0] == 401
    assert recall(app, "quokkaword", token="wrong")[0] == 401


def test_it_returns_at_most_five_hits_in_finds_order(app):
    code, out, _, _ = recall(app, "quokkaword")
    assert code == 200 and len(out["hits"]) == 5
    assert all(set(h) == {"id", "title", "excerpt", "day", "origin"} for h in out["hits"])
    from keepfold.mcp_server import Keepfold

    core = Keepfold(Vault(app.root))
    want = [h["id"] for h in core._find("quokkaword", None, 5, None, None, None)["hits"]]
    assert [h["id"] for h in out["hits"]] == want  # the same ranking as keepfold_find
    assert all(h["origin"] == "you wrote" for h in out["hits"])


def test_private_pages_never_come_back(app):
    code, out, _, _ = recall(app, "quokkaword secret hidden diary")
    ids = [h["id"] for h in out["hits"]]
    assert code == 200 and "zebra-private" not in ids and "secret-diary" not in ids
    assert "Zebra hidden" not in str(out) and recall(app, "Private concept")[1]["hits"] == []


def test_the_excerpt_is_text_without_links_or_images_and_cut(app):
    out = recall(app, "quokkaword")[1]
    by = {h["id"]: h for h in recall(app, "Zebra quokkaword long")[1]["hits"]}
    h = by["zebra-md"]
    assert len(h["excerpt"]) <= 140 and h["excerpt"].endswith("…")
    assert (
        "the site" in h["excerpt"]
        and "evil.example" not in h["excerpt"]
        and "pic" not in h["excerpt"]
    )
    assert "<" not in h["excerpt"] + h["title"] and "http" not in h["excerpt"]
    assert h["title"] == "Zebra wiki bold"  # a link keeps its label, a tag goes
    assert out["hits"]


def test_nothing_or_junk_is_an_empty_list_or_a_refusal(app):
    assert recall(app, "   ")[1] == {"hits": []}
    assert recall(app, "qqqzzzxxx")[1] == {"hits": []}
    assert recall(app, 5)[0] == 400
    assert recall(app, "x" * 1001)[0] == 400


def test_the_size_route_asks_the_box_and_the_browser_app_says_no(app):
    assert call(app, "POST", "/api/capture/size", {"h": 300})[1] == {"sized": False}
    assert call(app, "POST", "/api/capture/size", {"h": "tall"})[0] == 400
    assert call(app, "POST", "/api/capture/size", {"h": 300}, token=False)[0] == 401

    class Win:
        def __init__(self):
            self.calls = []

        def resize(self, w, h):
            self.calls.append((w, h))

        def hide(self):
            self.calls.append("hide")

    d = desktop.Desktop(app, "http://x")
    d.box, d.box_up = Win(), True
    app.desktop = d
    assert call(app, "POST", "/api/capture/size", {"h": 9999})[1] == {"sized": True}
    assert call(app, "POST", "/api/capture/size", {"h": 1})[1] == {"sized": True}
    assert d.box.calls == [(desktop.BOX[0], desktop.BOX_MAX), (desktop.BOX[0], desktop.BOX[1])]
    d.box_up = False  # a hidden box is never resized (SetWindowPos would show it)
    assert call(app, "POST", "/api/capture/size", {"h": 300})[1] == {"sized": False}


def test_a_hit_opens_the_dashboard_on_its_reader_and_hides_a_grown_box(app, monkeypatch):
    assert call(app, "POST", "/api/capture/open", {"id": "a"})[1] == {"opened": False}
    assert call(app, "POST", "/api/capture/open", {})[0] == 400
    opened = []
    monkeypatch.setattr(server, "_open", opened.append)

    class Win:
        def __init__(self):
            self.calls = []

        def resize(self, w, h):
            self.calls.append((w, h))

        def hide(self):
            self.calls.append("hide")

        def load_url(self, u):
            self.calls.append(u)

        def evaluate_js(self, js):
            self.calls.append(js)

        def show(self):
            self.calls.append("show")

    d = desktop.Desktop(app, "http://x")
    d.box, d.win, d.box_up, d.box_h = Win(), Win(), True, 300
    app.desktop = d
    assert call(app, "POST", "/api/capture/open", {"id": "zebra 1/x"})[1] == {"opened": True}
    assert d.box.calls[-2:] == [(desktop.BOX[0], desktop.BOX[1]), "hide"]  # shrunk, then hidden
    assert d.win.calls[0] == 'location.hash = "#read=zebra%201%2Fx"'  # the hash only: no reload
