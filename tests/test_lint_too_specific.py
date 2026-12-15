"""R82 L6: the `too_specific` lint on playbook pages (deterministic, no model)."""

import pytest

from keepfold.app.routes.playbooks import templates
from keepfold.lint import KIND_CAP, SEVERITY, lint_report
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

ULID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
LONG_QUOTE = "x" * 45


def put(root, folder, id, front, body):
    p = root / folder / f"{id}.md"
    p.parent.mkdir(exist_ok=True)
    p.write_text(f'---\nid: "{id}"\n{front}---\n{body}\n', encoding="utf-8")


def playbook(root, body, id="pb", front='tags: ["playbook"]\n'):
    put(root, "notes", id, f'title: "PB"\n{front}', body)


def found(root):
    return [f for f in lint_report(Vault(root))[0] if f["kind"] == "too_specific"]


def steps(text):
    return f"# PB\n\n## Cue\n\nWhen asked.\n\n## Steps\n\n{text}\n\n## Evidence\n\nnone\n"


@pytest.mark.parametrize(
    "text",
    [
        r"Open C:\Users\me\notes.txt first",
        "Open src/app/main.py first",
        "Mail bob@example.com",
        f"See event {ULID}",
        "See [[some-page]]",
        f'The answer was "{LONG_QUOTE}" exactly',
        f"The answer was \u201c{LONG_QUOTE}\u201d exactly",
    ],
)
def test_each_trigger_flags(root_plain, text):
    playbook(root_plain, steps(text))
    f = found(root_plain)
    assert len(f) == 1 and f[0]["id"] == "pb"
    assert len(f[0]["detail"]) < 120


def test_person_title_flags(root_plain):
    put(
        root_plain,
        "people",
        "dana",
        'title: "Dana Whitfield"\nkind: "person"\nprivate: false\n',
        "x",
    )
    playbook(root_plain, steps("Ask Dana Whitfield for the draft"))
    assert [f["id"] for f in found(root_plain)] == ["pb"]


def test_same_text_in_evidence_is_exempt(root_plain):
    playbook(
        root_plain,
        "# PB\n\n## Cue\n\nWhen asked.\n\n## Steps\n\nDo it.\n\n## Evidence\n\n"
        f"[[some-page]] {ULID} src/a.py bob@example.com\n\n## Confidence\n\nsee C:/a/b.txt\n",
    )
    assert found(root_plain) == []


def test_code_and_urls_do_not_flag(root_plain):
    playbook(
        root_plain,
        steps(
            "Run `cat src/a/b.py` and see https://docs.example.com/a/b.html\n\n"
            f"```\nopen src/a.py {ULID}\n```"
        ),
    )
    assert found(root_plain) == []


def test_short_quote_and_plain_prose_do_not_flag(root_plain):
    playbook(root_plain, steps('Say "ok" and/or ask about 1/2.5 steps'))
    assert found(root_plain) == []


def test_no_headings_checks_whole_body(root_plain):
    playbook(root_plain, "Always open src/a.py first.")
    assert len(found(root_plain)) == 1


def test_private_and_non_playbook_skipped(root_plain):
    playbook(root_plain, steps("Open src/a.py"), front='tags: ["playbook"]\nprivate: true\n')
    put(root_plain, "notes", "plain", 'title: "P"\n', "Open src/a.py")
    assert found(root_plain) == []


def test_severity_and_cap():
    assert SEVERITY.index("too_specific") == SEVERITY.index("resource_no_covers") + 1
    assert KIND_CAP["too_specific"] == 10


@pytest.mark.parametrize("tid", sorted(templates()))
def test_starter_playbooks_clean(root_plain, tid):
    playbook(root_plain, templates()[tid][2])
    assert found(root_plain) == []


@pytest.mark.parametrize("flag", ["", "private: true\n"])
def test_a_private_person_title_never_flags(root_plain, flag):
    # people pages are private unless they say `private: false`; a finding would
    # tell an AI app that the name has a private person page
    put(root_plain, "people", "dana", f'title: "Dana Whitfield"\nkind: "person"\n{flag}', "x")
    playbook(root_plain, steps("Ask Dana Whitfield for the draft"))
    assert found(root_plain) == []
