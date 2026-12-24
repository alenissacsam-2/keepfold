"""The Brain's "Link it": POST /api/brain/link {from, to} appends `- [[to]]` under `## Links` of
the page `from` through keepfold_patch, once, for shown pages of the owner's own kinds only.
Made-up vaults (tests/fixtures/vault_mini copies) and a temp home only."""

import pytest
from test_app import _serve, call

NOTE = '---\ntitle: "{title}"\n---\n# {title}\n\n{body}\n'


@pytest.fixture
def app(root_committed, home):
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    (root_committed / "notes").mkdir(exist_ok=True)
    for pid, body, extra in (
        ("alpha", "Plain text.\n\n## Links\n- [[beta]]\n", ""),
        ("beta", "Plain text.", ""),
        ("gamma", "No links section here.", ""),
        ("secret", "Hidden.", "private: true\n"),
    ):
        text = NOTE.format(title=pid.title(), body=body).replace("---\n#", f"{extra}---\n#", 1)
        (root_committed / "notes" / f"{pid}.md").write_text(text, encoding="utf-8")
    srv, a = _serve(root_committed)
    yield a
    srv.shutdown()
    srv.server_close()


def link(app, src, dst, **kw):
    return call(app, "POST", "/api/brain/link", {"from": src, "to": dst}, **kw)


def text(app, pid):
    return (app.root / "notes" / f"{pid}.md").read_text(encoding="utf-8")


def test_the_route_needs_the_key(app):
    assert link(app, "beta", "gamma", token=False)[0] == 401


def test_link_it_writes_one_link_under_links_and_nothing_else(app):
    before = text(app, "gamma")
    code, out, _, _ = link(app, "gamma", "beta")
    assert code == 200 and out == {"ok": True, "said": "Linked"}, out
    after = text(app, "gamma")
    assert after.count("[[beta]]") == 1 and "## Links" in after
    assert after.startswith(before.rstrip("\n")) and text(app, "beta").count("[[") == 0


def test_link_it_appends_to_an_existing_links_section(app):
    assert link(app, "alpha", "gamma")[0] == 200
    body = text(app, "alpha")
    assert body.index("[[beta]]") < body.index("[[gamma]]") and body.count("## Links") == 1


def test_a_second_click_is_refused_and_writes_nothing(app):
    assert link(app, "gamma", "beta")[0] == 200
    once = text(app, "gamma")
    code, out, _, _ = link(app, "gamma", "beta")
    assert code == 400 and "already" in out["error"] and text(app, "gamma") == once


@pytest.mark.parametrize(
    ("src", "dst"),
    [
        ("gamma", "gamma"),
        ("gamma", "secret"),
        ("secret", "gamma"),
        ("gamma", "nowhere"),
        ("../x", "beta"),
        ("gamma", ""),
    ],
)
def test_bad_pairs_are_refused_and_private_pages_never_named(app, src, dst):
    before = text(app, "gamma")
    code, out, _, _ = link(app, src, dst)
    assert code == 400 and "secret" not in out["error"].lower()
    assert text(app, "gamma") == before and "[[" not in text(app, "secret")


def test_a_me_page_is_never_written(app):
    code, _, _, _ = link(app, "profile", "beta")
    assert code == 400
