"""R82 L1: a playbook's lesson shape. The template gains ## Cue, ## Evidence and ## Confidence;
a write that would confirm an agent's playbook is refused while Cue or Evidence is empty, cites
nothing that resolves, or rests only on web or browse text. Owner-written playbooks stay free."""

import pytest
from conftest import FakeEmbed, events, note, run

from keepfold import lessons, semantic
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

EV = "01JABCDEFGHJKMNPQRSTVWXYZ0"  # a 26-character event id


@pytest.fixture(autouse=True)
def _embed(monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())


def pages(root):
    note(root, "notes/proof.md", "title: Proof\nkind: note\n", "# Proof\n\nA fact.")
    note(root, "notes/secret.md", "title: Secret\nkind: note\nprivate: true\n", "# Secret\n\nx")
    note(
        root,
        "resources/clip.md",
        "title: Clip\nkind: resource\n",
        "# Clip\n\nSource: Web · https://example.org\n\ntext",
    )


def body(cue="", ev=""):
    return f"# T\n\n## Cue\n{cue}\n\n## Steps\n- a\n\n## Evidence\n{ev}\n\n## Confidence\n"


def problems(root, text, evs=()):
    return lessons.shape_problems(Vault(root), text, list(evs))


# ---- the template and the parts ------------------------------------------------------------


def test_the_playbook_template_has_the_lesson_sections(root):
    async def go(call):
        out = await call(
            "keepfold_add",
            {"kind": "note", "title": "Commit style", "fields": {"tags": ["playbook"]}},
        )
        nxt = out["next"]
        assert "Cue" in nxt and "Evidence" in nxt and "confirm" in nxt

    run(root, go)
    text = (root / "notes/commit-style.md").read_text(encoding="utf-8")
    assert text.endswith(
        "# Commit style\n\n## Cue\n\n## Steps\n\n## Pitfalls\n\n## Done when"
        "\n\n## Evidence\n\n## Confidence\n"
    )


def test_sections_maps_each_heading_to_its_text():
    s = lessons.sections(body("When X.", "[[a]]"))
    assert s["Cue"].strip() == "When X." and s["Evidence"].strip() == "[[a]]"
    assert s["Confidence"].strip() == "" and "Steps" in s


# ---- shape_problems ------------------------------------------------------------------------


def test_empty_cue_and_evidence_are_each_a_problem(root):
    pages(root)
    got = problems(root, body("", ""))
    assert any("Cue" in p for p in got) and any("Evidence" in p for p in got)
    got = problems(root, body("When X.", ""))
    assert len(got) == 1 and "Evidence" in got[0]
    got = problems(root, body("", "[[proof]]"))
    assert len(got) == 1 and "Cue" in got[0]


def test_evidence_that_resolves_to_nothing_is_a_problem(root):
    pages(root)
    got = problems(root, body("When X.", "[[no-such-page]] and 01JZZZZZZZZZZZZZZZZZZZZZZZ"))
    assert len(got) == 1 and "resolve" in got[0]


def test_a_private_page_does_not_count(root):
    pages(root)
    got = problems(root, body("When X.", "[[secret]]"))
    assert got and "resolve" in got[0]


def test_a_page_or_an_event_id_resolves(root):
    pages(root)
    assert problems(root, body("When X.", "[[proof]]")) == []
    assert problems(root, body("When X.", f"seen in {EV}"), [{"id": EV}]) == []
    assert problems(root, body("When X.", f"seen in {EV}"), [{"id": "other"}])  # not in evs


def test_evidence_resting_only_on_web_text_is_a_problem(root):
    pages(root)
    note(root, "browse/2026-12-01.md", "title: Day\nkind: browse\n", "# Day\n\nvisited")
    got = problems(root, body("When X.", "[[clip]]"))
    assert len(got) == 1 and "web" in got[0]
    got = problems(root, body("When X.", "[[2026-12-01]]"))
    assert len(got) == 1 and "browse" in got[0]
    assert problems(root, body("When X.", "[[clip]] and [[proof]]")) == []


# ---- the confirm gate ----------------------------------------------------------------------


def add_book(root, extra=None):
    async def go(call):
        await call(
            "keepfold_add",
            {
                "kind": "note",
                "title": "Commit style",
                "fields": {"tags": ["playbook"], "summary": "plain subject"},
            },
        )
        for head, text in extra or []:
            await call(
                "keepfold_patch",
                {"id": "commit-style", "op": "append_to_section", "target": head, "text": text},
            )

    run(root, go)


def confirm(root, **args):
    out = {}

    async def go(call):
        out.update(
            await call(
                "keepfold_patch",
                {
                    "id": "commit-style",
                    "user_confirmed": True,
                    "op": "set_field",
                    "target": "summary",
                    "text": "plain subject, user-facing",
                    **args,
                },
            )
        )

    run(root, go)
    return out


def snap(root):
    n = sum(e["kind"] == "change" for e in events(root))
    return (root / "notes/commit-style.md").read_bytes(), n


@pytest.mark.parametrize(
    "fill,word",
    [
        ([], "Cue"),
        ([("Cue", "When asked for a commit message.")], "Evidence"),
        ([("Cue", "When asked."), ("Evidence", "[[no-such-page]]")], "resolve"),
        ([("Cue", "When asked."), ("Evidence", "[[secret]]")], "resolve"),
        ([("Cue", "When asked."), ("Evidence", "[[clip]]")], "web"),
    ],
)
def test_confirming_an_agent_playbook_is_refused_and_writes_nothing(root, fill, word):
    pages(root)
    add_book(root, fill)
    before = snap(root)
    out = confirm(root)
    assert out["error"] == "invalid_argument" and word in out["message"]
    assert "Fill ## Cue and ## Evidence first" in out["message"]
    assert snap(root) == before


def test_confirm_passes_once_cue_and_evidence_are_filled(root):
    pages(root)
    add_book(root, [("Cue", "When asked for a commit message."), ("Evidence", "[[proof]]")])
    assert confirm(root)["changed"] is True


def test_the_confirming_patch_may_fill_the_last_section(root):
    pages(root)
    add_book(root, [("Cue", "When asked for a commit message.")])
    before = snap(root)
    assert (
        confirm(
            root,
            op="append_to_section",
            target="Evidence",
            text="[[proof]]",
        )["changed"]
        is True
    )
    assert snap(root) != before
    assert "[[proof]]" in (root / "notes/commit-style.md").read_text(encoding="utf-8")


def test_an_unconfirmed_patch_is_never_gated(root):
    pages(root)
    add_book(root)

    async def go(call):  # filling the sections is how you get past the gate
        out = await call(
            "keepfold_patch",
            {
                "id": "commit-style",
                "op": "append_to_section",
                "target": "Cue",
                "text": "When asked.",
            },
        )
        assert out["changed"] is True

    run(root, go)


def test_an_owner_written_playbook_confirms_free_form(root):
    note(
        root,
        "notes/mine.md",
        "title: Mine\nkind: note\ntags: [playbook]\nsummary: s\n",
        "# Mine\n\n## Steps\n- one",
    )

    async def go(call):
        out = await call(
            "keepfold_patch",
            {
                "id": "mine",
                "op": "set_field",
                "target": "summary",
                "text": "t",
                "user_confirmed": True,
            },
        )
        assert out["changed"] is True

    run(root, go)


def test_a_non_playbook_note_is_not_gated(root):
    async def go(call):
        await call("keepfold_add", {"kind": "note", "title": "Plain"})
        out = await call(
            "keepfold_patch",
            {
                "id": "plain",
                "op": "set_field",
                "target": "summary",
                "text": "t",
                "user_confirmed": True,
            },
        )
        assert out["changed"] is True

    run(root, go)


def test_a_playbook_confirmed_before_the_gate_is_still_served(root):
    add_book(root, [("Steps", "- Lead with the result.")])
    EventLog(Vault(root)).append(
        session="cli",
        kind="change",
        source="tutor",
        fields={
            "payload": {
                "change": {
                    "tool": "patch",
                    "id": "commit-style",
                    "kind": "note",
                    "op": "set_field",
                    "target": "summary",
                    "tier": "confirmed",
                }
            }
        },
    )
    c = Keepfold(Vault(root))
    ctx = c.keepfold_prime("Write the commit style for this change")["context"]
    assert "[[commit-style]]" in ctx


def test_starter_playbooks_are_unaffected(root):
    from keepfold.app import server

    (root / ".keepfold").mkdir(exist_ok=True)
    app = server.App(root)
    try:
        app.post["/api/playbooks/copy"]({"id": "weekly-review"})
    finally:
        app.stop.set()

    async def go(call):
        out = await call(
            "keepfold_patch",
            {
                "id": "weekly-review",
                "op": "set_field",
                "target": "summary",
                "text": "t",
                "user_confirmed": True,
            },
        )
        assert out["changed"] is True

    run(root, go)
