"""The "How I work" routes (About you): `GET /api/playbooks/how` (per kind of task, the owner's
confirmed procedure and the observed table) and `POST /api/playbooks/how` (confirm the observed
tools, add or remove one `## Tools` line), the owner's own click on one of their own pages."""

import pytest
from conftest import FakeEmbed, note, run

from keepfold import semantic
from keepfold.app import server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

PAGE = "title: {t}\nkind: note\ntags: [playbook]\nsummary: s\n{x}"
DESIGN = "When I ask to design an app for a shop."


@pytest.fixture
def app(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    (root / ".keepfold").mkdir(exist_ok=True)
    a = server.App(root)
    yield a
    a.stop.set()


def book(root, pid, title="Design an app", extra="", tools=""):
    note(
        root,
        f"notes/{pid}.md",
        PAGE.format(t=title, x=extra),
        f"# {title}\n\n## Cue\n{DESIGN}\n\n## Steps\n- Ask who it is for.\n\n## Tools\n{tools}\n",
    )


def runs(root, n, used, task="design an app for a shop", playbook=None):
    payload = {"task": task, "used": used}
    payload |= {"playbook": playbook} if playbook else {}

    async def body(call):
        for _ in range(n):
            assert "error" not in await call(
                "keepfold_log", {"kind": "skill_use", "payload": payload}
            )

    run(root, body)


def rows(app) -> dict:
    return {r["id"]: r for r in app.get["/api/playbooks/how"]()["how"]}


def edit(app, **body) -> dict:
    return app.post["/api/playbooks/how"](body)


def tools_text(root, pid="design-an-app") -> str:
    return Vault(root).read("note", pid).body.split("## Tools", 1)[1]


def test_no_playbook_and_no_runs_is_an_empty_list(app):
    assert app.get["/api/playbooks/how"]() == {"how": []}


def test_a_page_and_an_unfiled_kind_each_get_a_row_with_the_observed_counts(app, root):
    book(root, "design-an-app")
    runs(root, 2, ["skill:brainstorming", "skill:impeccable"], playbook="design-an-app")
    runs(root, 1, ["skill:impeccable"], playbook="design-an-app")
    runs(root, 3, ["skill:tidy"], task="clear my inbox for the week")
    got = rows(app)
    assert len(got) == 2
    page = got["design-an-app"]
    assert page["page"] and page["title"] == "Design an app" and page["runs"] == 3
    assert page["tools"] == []
    assert page["seen"] == [
        {"name": "skill:impeccable", "uses": 3, "runs": 3},
        {"name": "skill:brainstorming", "uses": 2, "runs": 3},
    ]
    assert page["offer"] == ["skill:brainstorming", "skill:impeccable"]  # usual order
    [loose] = [r for r in got.values() if not r["page"]]
    assert loose["task"] == "clear my inbox for the week" and loose["offer"] == []
    assert loose["seen"] == [{"name": "skill:tidy", "uses": 3, "runs": 3}]


def test_confirm_writes_the_observed_tools_as_the_owners_tools_list(app, root):
    book(root, "design-an-app")
    runs(root, 3, ["skill:brainstorming", "skill:impeccable"], playbook="design-an-app")
    out = edit(app, id="design-an-app", op="confirm")
    text = tools_text(root)
    assert "- skill: brainstorming\n" in text and "- skill: impeccable\n" in text
    assert text.index("brainstorming") < text.index("impeccable")
    row = {r["id"]: r for r in out["how"]}["design-an-app"]
    assert row["tools"] == ["skill:brainstorming", "skill:impeccable"] and row["offer"] == []
    assert [t["name"] for t in row["seen"]] == ["skill:brainstorming", "skill:impeccable"]
    with pytest.raises(ValueError, match="nothing new"):
        edit(app, id="design-an-app", op="confirm")


def test_confirm_makes_a_missing_tools_section_and_keeps_the_page_confirmed(app, root):
    note(root, "notes/mine.md", PAGE.format(t="Mine", x=""), "# Mine\n\n## Steps\n- One.\n")
    runs(root, 3, ["skill:humanizer"], task="write a post", playbook="mine")
    edit(app, id="mine", op="confirm")
    assert "## Tools\n" in Vault(root).read("note", "mine").body
    assert rows(app)["mine"]["tools"] == ["skill:humanizer"]  # still listed: still confirmed


def test_add_and_remove_one_tool_line(app, root):
    book(root, "design-an-app", tools="- skill: impeccable - use for: polish\n- mcp: figma\n")
    assert rows(app)["design-an-app"]["tools"] == ["skill:impeccable", "mcp:figma"]
    out = edit(app, id="design-an-app", op="add", name="humanizer")  # a bare word is a skill
    assert out["how"][0]["tools"] == ["skill:impeccable", "mcp:figma", "skill:humanizer"]
    edit(app, id="design-an-app", op="add", name="agent:Explore")
    out = edit(app, id="design-an-app", op="remove", name="skill:impeccable")
    text = tools_text(root)
    assert "impeccable" not in text and "- mcp: figma\n" in text and "- skill: humanizer\n" in text
    assert out["how"][0]["tools"] == ["mcp:figma", "skill:humanizer", "agent:Explore"]
    assert (
        "- Ask who it is for." in Vault(root).read("note", "design-an-app").body
    )  # the rest stays
    with pytest.raises(ValueError, match="already on"):
        edit(app, id="design-an-app", op="add", name="skill:humanizer")
    with pytest.raises(ValueError, match="not on"):
        edit(app, id="design-an-app", op="remove", name="skill:impeccable")


@pytest.mark.parametrize(
    "name",
    [
        "<img src=x onerror=alert(1)>",
        "skill:x\n## Evidence",
        "skill:[[secret-page]]",
        "skill:a b",
        "skill:keepfold",  # plumbing: Keepfold's own tools say nothing about a habit
        "slash:model",
        "http://e.x/a.png",
        "",
        None,
        7,
    ],
)
def test_an_injection_looking_or_bad_name_is_refused_and_nothing_is_written(app, root, name):
    book(root, "design-an-app")
    before = Vault(root).read("note", "design-an-app").path.read_bytes()
    with pytest.raises(ValueError, match="Write one name"):
        edit(app, id="design-an-app", op="add", name=name)
    assert Vault(root).read("note", "design-an-app").path.read_bytes() == before


def test_a_wrong_id_op_or_unlisted_kind_is_refused(app, root):
    book(root, "design-an-app")
    runs(root, 3, ["skill:tidy"], task="clear my inbox for the week")
    unfiled = next(r["id"] for r in rows(app).values() if not r["page"])
    for bad in (None, 3, "nope", "../x", unfiled):  # an unfiled kind has no page to write
        with pytest.raises(ValueError, match="not one of your playbooks"):
            edit(app, id=bad, op="add", name="skill:x")
    with pytest.raises(ValueError, match="op must be"):
        edit(app, id="design-an-app", op="rewrite", name="skill:x")


def test_private_and_unconfirmed_pages_are_never_listed_or_edited(app, root):
    book(root, "diary-playbook", "Diary", "private: true\n", "- skill: secret-diary\n")

    async def agent(call):
        await call(
            "keepfold_add",
            {
                "kind": "note",
                "title": "Agent made",
                "fields": {"tags": ["playbook"], "summary": "x"},
            },
        )

    run(root, agent)
    book(root, "design-an-app")
    got = rows(app)
    assert list(got) == ["design-an-app"]
    for pid in ("diary-playbook", "agent-made"):
        with pytest.raises(ValueError, match="not one of your playbooks"):
            edit(app, id=pid, op="add", name="skill:x")
    assert "secret-diary" not in str(app.get["/api/playbooks/how"]())


def test_titles_and_tasks_come_out_as_plain_text(app, root):
    hostile = "<img src=x onerror=alert(1)> [[secret-page]] ![x](http://e.x/a.png) [l](http://e.x)"
    book(root, "design-an-app", hostile)
    runs(root, 3, ["skill:tidy"], task="see [l](http://e.x) <b>now</b>")
    for r in rows(app).values():
        for text in (r["title"], r["task"]):
            assert not any(bad in text for bad in ("<", "http", "![", "[["))
    assert rows(app)["design-an-app"]["title"] == "secret-page l"


def test_the_about_answer_carries_the_same_rows(app, root):
    book(root, "design-an-app")
    assert app.get["/api/about"]()["how"] == app.get["/api/playbooks/how"]()["how"]
