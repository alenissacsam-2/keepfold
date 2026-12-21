"""Starter playbooks: the gallery, the copy route (one tagged page, never an overwrite) and that
keepfold_prime serves a copied page. The templates hold no link or image."""

import re

import pytest
from conftest import FakeEmbed

from keepfold import semantic
from keepfold.app import server
from keepfold.app.routes.playbooks import templates
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def app(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    (root / ".keepfold").mkdir(exist_ok=True)
    a = server.App(root)
    yield a
    a.stop.set()


def test_gallery_lists_every_template(app):
    rows = app.get["/api/playbooks/gallery"]()["rows"]
    assert len(rows) == 11
    assert {r["id"] for r in rows} == set(templates())
    assert all(r["title"] and r["summary"] and "\n" not in r["summary"] for r in rows)


def test_templates_have_sections_and_no_links_or_images():
    for i, (_, summary, body) in templates().items():
        for head in ("## Steps", "## Pitfalls", "## Done when"):
            assert head in body, (i, head)
        assert not re.search(r"https?:|www\.|\]\(|!\[|\[\[|<", f"{summary}\n{body}"), i


def test_copy_writes_one_tagged_page_and_never_overwrites(app, root):
    first = app.post["/api/playbooks/copy"]({"id": "weekly-review"})
    assert first["id"] == "weekly-review"
    v = Vault(root)
    n = v.read("note", "weekly-review")
    assert n.fields["tags"] == ["playbook"] and n.fields["title"] == "Weekly review"
    assert "## Steps" in n.body and "## Done when" in n.body
    n.path.write_text(n.path.read_text(encoding="utf-8") + "\nmy own line\n", encoding="utf-8")
    second = app.post["/api/playbooks/copy"]({"id": "weekly-review"})
    assert second["id"] == "weekly-review-2" and second["title"] == "Weekly review 2"
    assert "my own line" in v.read("note", "weekly-review").body
    assert v.read("note", "weekly-review-2").body.startswith("# Weekly review 2\n")
    assert app.post["/api/playbooks/copy"]({"id": "weekly-review"})["id"] == "weekly-review-3"


def test_copy_refuses_an_unknown_id(app):
    for bad in ("nope", "../x", None, 3):
        with pytest.raises(ValueError):
            app.post["/api/playbooks/copy"]({"id": bad})


def test_prime_serves_the_copied_page(app, root):
    app.post["/api/playbooks/copy"]({"id": "write-in-my-voice"})
    ctx = Keepfold(Vault(root)).keepfold_prime("Draft an email in my voice")["context"]
    assert "- [[write-in-my-voice]] [you] Write in my voice" in ctx


def test_new_starters_exist_and_name_no_product():
    ids = set(templates())
    assert {"design-an-app", "build-an-app", "make-slides", "analyse-data"} <= ids
    deny = ("figma", "canva", "powerpoint", "pandas", "claude", "impeccable", "excel", "github")
    for i, (_, summary, body) in templates().items():
        text = f"{summary}\n{body}".lower()
        assert not [n for n in deny if n in text], i
