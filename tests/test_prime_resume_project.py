"""A resume-style prompt ("where did I leave off on X") names a project; the project's own page
is in Related, as `keepfold_find` returns it for the name alone."""

import pytest
from conftest import FakeEmbed
from prime_golden import Core

from keepfold import cli, semantic
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

PROMPTS = [
    "where did I leave off on the exam booking app?",
    "what was I doing on the exam booking app",
    "continue the exam booking app",
]


def _world(root):
    cli._init(root, layout="legacy")
    c = Core(Vault(root))
    c.at("2026-12-20", 9).do(
        "keepfold_add",
        kind="project",
        title="Exam booking app",
        fields={"summary": "Slots and seats", "status": "active"},
    )
    for day, title, text in [
        (
            "2026-12-26",
            "Resume exam booking app work",
            "Next: finish the booking form and seat limits.",
        ),
        ("2026-12-27", "Session on the exam booking app", "Worked on the booking form validation."),
        (
            "2026-12-27",
            "Journal 27 Dec",
            "Spent the day on the exam booking app and the seat limits.",
        ),
        ("2026-12-28", "Handoff booking form", "Left off at the exam booking app seat limits."),
    ]:
        c.at(day, 9).do("keepfold_add", kind="note", title=title, fields={"summary": text})
    for n in range(6):  # more pages that name the project than Related has lines
        c.at(f"2026-12-2{n + 1}", 9).do(
            "keepfold_add",
            kind="note",
            title=f"Where I left off on the exam booking app, step {n}",
            fields={
                "summary": f"Did leave off, doing and continue the exam booking app at step {n}."
            },
        )
    return c.at("2026-12-28", 12)


@pytest.mark.parametrize("prompt", PROMPTS)
def test_resume_prompt_carries_the_project_page(tmp_path, monkeypatch, prompt):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    c = _world(tmp_path / "v")
    ctx = c("p", "keepfold_prime", prompt=prompt)["context"]
    related = ctx.split("## Related", 1)[1].split("\n## ", 1)[0]
    assert "[[exam-booking-app]]" in related
