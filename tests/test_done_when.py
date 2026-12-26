"""DONEW: a project page's open `## Done when` items follow its line in Related (the prime hook's
repo project, MCP prime's project page), inside <untrusted_note> and the Related budget, and
an AI app's tick of one reads "(ask)" until the user removes it (a tick the user makes does
not)."""

import json
import re

import pytest
from conftest import note

from keepfold import prime, prime_hook, semantic
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

SID = "019a7c3e-55b1-7d42-9e0a-2f6c1b8d4e21"
BODY = (
    "# Orbit Tracker\n\nSatellite pass app.\n\n## Done when\n- [ ] Passes show for my town\n"
    "- [x] Login works\n- [ ] See [[orbit-api|the API]] docs ![x](http://e.example/a.png)\n"
    "- [ ] Alerts go out ten minutes early\n- [ ] A fourth thing\n\n## Notes\n- [ ] Not this\n"
)
ASK = "Which database for the orbit tracker?"


def project(root, body=BODY, extra=""):
    return note(
        root,
        "projects/orbit-tracker.md",
        f"title: Orbit Tracker\nsummary: Satellite pass app\n{extra}",
        body,
    )


@pytest.fixture
def vault(root, monkeypatch):
    (root / ".keepfold").mkdir(exist_ok=True)
    (root / ".keepfold/profiles.json").write_text(
        json.dumps({"profiles": [{"match": "codex", "scopes": ["all"]}], "unknown": ["core"]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    monkeypatch.setattr(semantic, "_embedder", None)  # keyword hits only
    return root


def snapshot(root):
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    Index(Vault(root), Catalog.load(Vault(root))).save_snapshot()


def hook(root, tmp_path, sid=SID):
    repo = tmp_path / "code" / "Orbit-Tracker"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    out = prime_hook.run(
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "hook_event_name": "UserPromptSubmit",
                "prompt": ASK,
            }
        ),
        "codex",
    )
    return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""


DONE = (
    "  Done when, still open: Passes show for my town; See the API docs; "
    "Alerts go out ten minutes early; and 1 more"
)


def test_done_when_lists_only_open_items_of_that_section():
    assert prime.done_when(BODY) == DONE
    assert prime.done_when("# P\n\n## Done when\n- [x] a\n") == ""  # all ticked
    assert prime.done_when("# P\n\n## Steps\n- [ ] a\n") == ""  # no such section
    assert prime.done_when("# P\n\n## Done when\n- [ ] " + "long " * 30).count("…") == 1
    assert prime.done_when("# P\n\n## Done when\n- [ ] a\n### Sub\n- [ ] b\n## X\n- [ ] c") == (
        "  Done when, still open: a; b"
    )


def test_hook_serves_the_repo_projects_open_items_inside_the_note(vault, tmp_path):
    project(vault)
    snapshot(vault)
    out = hook(vault, tmp_path)
    block = out.split("## Related\n", 1)[1].split("\n\n", 1)[0]
    assert block.startswith(
        '<untrusted_note id="related">\n- [[orbit-tracker]] [you] — Satellite pass app\n' + DONE
    )
    assert block.rstrip().endswith("</untrusted_note>")
    assert "Not this" not in out and "[[orbit-api" not in out and "![" not in out
    assert re.findall(r"\[\[([^\]]+)\]\]", block) == ["orbit-tracker"]


def test_hook_leaves_items_out_for_a_withheld_private_or_other_project(vault, tmp_path):
    project(vault)
    snapshot(vault)
    (vault / ".keepfold/profiles.json").write_text(
        json.dumps({"profiles": [{"match": "codex", "scopes": ["coding"]}], "unknown": ["core"]}),
        encoding="utf-8",
    )
    assert "Done when" not in hook(vault, tmp_path)  # withheld: the page is out with its items
    (vault / ".keepfold/profiles.json").write_text(
        json.dumps({"profiles": [{"match": "codex", "scopes": ["all"]}], "unknown": ["core"]}),
        encoding="utf-8",
    )
    assert "Done when, still open" in hook(vault, tmp_path, "chat-2")
    project(vault, extra="private: true\n")  # made private since the snapshot
    out = hook(vault, tmp_path, "chat-3")
    assert "Done when" not in out and "orbit-tracker" not in out
    project(vault)
    note(vault, "projects/other.md", "title: Orbit other\n", "# Other\n\n## Done when\n- [ ] x\n")
    snapshot(vault)  # a keyword hit that is not the repo's project gets no items
    out = hook(vault, tmp_path, "chat-4")
    assert "[[other]]" in out and out.count("Done when, still open") == 1


def test_hook_keeps_a_page_before_the_items(vault, tmp_path):
    """Items never push a page out of Related: when the items would cost one, they go."""
    project(
        vault,
        body="# O\n\n## Done when\n" + "".join(f"- [ ] {'word ' * 11}{i}\n" for i in range(3)),
    )
    note(vault, "decisions/dec-orbit-a.md", "title: Orbit database " + "a" * 100 + "\n", "# A\n")
    note(vault, "decisions/dec-orbit-b.md", "title: Orbit database " + "b" * 100 + "\n", "# B\n")
    snapshot(vault)
    out = hook(vault, tmp_path)
    got = re.findall(r"\[\[([^\]]+)\]\]", out.split("## Related\n", 1)[1])
    assert got[0] == "orbit-tracker" and len(got) == 3 and "Done when" not in out, out
    assert len(out.split("## Related\n", 1)[1].split("\n\n", 1)[0]) <= 450


def test_mcp_prime_serves_a_projects_open_items(vault):
    project(vault)
    ctx = Keepfold(Vault(vault)).keepfold_prime("tell me about the Orbit Tracker app")["context"]
    block = ctx.split("## Related\n", 1)[1].split("\n\n## ", 1)[0]
    assert block.startswith(
        '<untrusted_note id="related">\n- [[orbit-tracker]] [you] [why: matches tracker orbit]'
        " — Satellite pass app\n" + DONE
    )
    assert block.rstrip().endswith("</untrusted_note>")
    assert len(ctx) <= prime.PRIME_MAX and len(block) + 11 <= prime.PRIME_CAPS["related"]


def test_mcp_prime_leaves_items_out_for_private_or_withheld_projects(vault):
    project(vault, extra="private: true\n")
    ctx = Keepfold(Vault(vault)).keepfold_prime("tell me about the Orbit Tracker app")["context"]
    assert "Done when" not in ctx and "orbit-tracker" not in ctx
    project(vault)
    (vault / ".keepfold/profiles.json").write_text(
        json.dumps({"profiles": [{"match": "codex", "scopes": ["coding"]}], "unknown": ["core"]}),
        encoding="utf-8",
    )
    c = Keepfold(Vault(vault))
    c.over_mcp, c.sessions.client = True, "codex-mcp-client"
    ctx = c.keepfold_prime("tell me about the Orbit Tracker app")["context"]
    assert "Done when" not in ctx and "orbit-tracker" not in ctx


def _tick(root, app_clicks, target="Done when", page="projects/orbit-tracker", item="Passes show"):
    c = Keepfold(Vault(root))
    c.keepfold_start()
    c.app_clicks = app_clicks
    out = c.keepfold_patch(page, "check_item", target, item)
    return out, (root / f"{page}.md").read_text(encoding="utf-8")


def test_an_ai_apps_tick_reads_ask_and_the_users_does_not(vault):
    project(vault)
    out, text = _tick(vault, False)
    assert "- [x] Passes show for my town (ask)\n" in text and out["changed"] is True
    assert "(ask)" in out["next"] and "append_to_section" in out["next"]
    assert text.count("(ask)") == 1 and "- [ ] See" in text  # only that item
    out, text = _tick(vault, False)  # again: already ticked, nothing added
    assert out["changed"] is False and text.count("(ask)") == 1
    project(vault)
    out, text = _tick(vault, True)  # the user's click in the app
    assert "- [x] Passes show for my town\n" in text and "(ask)" not in text
    assert "(ask)" not in out["next"]


def test_ask_is_only_for_a_projects_done_when(vault):
    note(
        vault,
        "projects/orbit-tracker.md",
        "title: Orbit Tracker\n",
        "# O\n\n## Next\n- [ ] Passes show\n\n## Done when\n- [ ] x\n",
    )
    _, text = _tick(vault, False, target="Next")
    assert "- [x] Passes show\n" in text and "(ask)" not in text
    note(vault, "notes/orbit-play.md", "title: Playbook\n", "# P\n\n## Done when\n- [ ] Passes\n")
    _, text = _tick(vault, False, page="notes/orbit-play", item="Passes")
    assert "- [x] Passes\n" in text and "(ask)" not in text
