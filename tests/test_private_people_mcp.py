"""A private people page never reaches an AI app over MCP, whatever the app's profile scopes;
the local model's `--private` server, the CLI and the app's own in-process calls still read it
(owner decision, 28 Dec)."""

import json

import pytest
from conftest import run
from mcp import Client

from keepfold import people
from keepfold.mcp_server import build_server
from keepfold.tools.keepfold import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

TITLE = "Quillfeather Okonkwo"
BODY = "Zorblax hidden-body-marker-7731"
PID = "people/quillfeather-okonkwo"
OPEN_TITLE = "Marigold Pennyworth"
OPEN_BODY = "Plainsight open-body-marker-5520"
SECRETS = (TITLE, BODY, "quillfeather", "Okonkwo", "hidden-body-marker", "Zorblax")

# One probe list per tool; the registry check below fails the day a tool has none, so a new
# tool must be added here (and show that it never serves the private page).
PROBES = {
    "keepfold_start": [{"mode": "learn"}],
    "keepfold_context": [{"topic": TITLE}, {"topic": BODY}, {"topic": "quillfeather"}],
    "keepfold_prime": [{"prompt": f"{TITLE} {BODY}"}, {"prompt": "email Quillfeather Okonkwo"}],
    "keepfold_find": [{"query": TITLE}, {"query": BODY}, {"query": "Zorblax"}],
    "keepfold_recall": [
        {"query": TITLE},
        {"query": BODY, "check": True},
        {"query": "Zorblax", "chats": True},
    ],
    "keepfold_reflect": [{"action": a} for a in ("pack", "lint", "split", "lessons")],
    "keepfold_chats": [{"action": "list"}, {"action": "harvest"}],
    "keepfold_read": [{"id": PID}, {"id": "quillfeather-okonkwo"}],
    "keepfold_ask": [{"question": f"{TITLE}?", "concept": "nothing", "item_type": "recall"}],
    "keepfold_grade": [
        {
            "question": f"{BODY}?",
            "concept": "nothing",
            "item_type": "recall",
            "verdict": "correct",
            "learner_answer": TITLE,
        }
    ],
    "keepfold_log": [{"kind": "touch", "payload": {"topic": TITLE}}],
    "keepfold_patch": [
        {
            "id": PID,
            "op": "append_to_section",
            "target": "Who they are to me",
            "text": "- also likes tea",
        }
    ],
    "keepfold_add": [{"kind": "person", "title": TITLE, "fields": {"relation": "friend"}}],
    "keepfold_end": [{}],
    "keepfold_write": [  # the "five" profile's one write tool: create, patch ops and forget
        {"op": "forget", "ids": [PID]},
        {"op": "forget", "text": "Zorblax"},
        {"op": "append_to_section", "id": PID, "target": "Who they are to me", "text": "- tea"},
    ],
    "keepfold_as_me": [
        {"task": "email", "audience": PID},
        {"task": "email", "audience": "friend"},
        {"task": "email", "audience": "everyone"},
    ],
}


def _vault_with_people(root):
    """A private and an open (`private: false`) person page, with a body each."""
    v = Vault(root)
    for title, body, private in ((TITLE, BODY, True), (OPEN_TITLE, OPEN_BODY, False)):
        pid = people.add(v, title, {"relation": "friend", "private": private})
        path = root / f"{pid}.md"
        text = path.read_text(encoding="utf-8")
        fixed = text.replace("## Who they are to me\n", f"## Who they are to me\n\n{body}\n")
        path.write_text(fixed, encoding="utf-8", newline="\n")
    return v


def _leaks(out, args=None) -> list[str]:
    """The secrets `out` holds that the call itself did not send (a topic or id is echoed back)."""
    text, sent = json.dumps(out).lower(), json.dumps(args).lower()
    return [s for s in SECRETS if s.lower() in text and s.lower() not in sent]


def test_every_tool_is_probed(root):
    """The registry is the list: every tool the server serves has a probe here."""

    async def listed():
        async with Client(build_server(Vault(root))) as c:
            return {t.name for t in (await c.list_tools()).tools}

    import anyio

    assert set(PROBES) >= anyio.run(listed)


def test_no_tool_returns_the_private_page(root):
    _vault_with_people(root)

    async def body(call):
        for name, probes in PROBES.items():
            for args in probes:
                if name == "keepfold_add":
                    continue  # it only echoes the title the app itself sent
                out = await call(name, args)
                assert not _leaks(out, args), (name, args, out)
        # the open page and a tag audience still work
        r = await call("keepfold_read", {"id": "people/marigold-pennyworth"})
        assert OPEN_BODY in r["text"] and OPEN_TITLE in r["title"]
        assert "self" in await call("keepfold_as_me", {"task": "email", "audience": "friend"})
        assert "person" in await call(
            "keepfold_as_me", {"task": "email", "audience": "people/marigold-pennyworth"}
        )

    run(root, body)


def test_private_answers_like_a_page_that_is_not_there(root):
    """No existence oracle: the refusal is word for word the unknown-page answer."""
    _vault_with_people(root)

    async def body(call):
        for name, arg in (("keepfold_read", "id"), ("keepfold_as_me", "audience")):
            base = {"task": "email"} if name == "keepfold_as_me" else {}
            hidden = await call(name, {**base, arg: PID})
            gone = await call(name, {**base, arg: "people/nobody-here"})
            assert hidden["error"] == "unknown_id"
            assert json.dumps(hidden).replace(PID, "X") == json.dumps(gone).replace(
                "people/nobody-here", "X"
            )

    run(root, body)


def test_the_local_model_server_the_cli_and_the_app_still_read_it(root):
    v = _vault_with_people(root)
    assert BODY in people.get(v, PID)["body"]  # what the app and the CLI use

    k = Keepfold(v)  # in process, no MCP client: the app's own calls
    assert BODY in k.keepfold_read(id=PID)["text"]

    async def main():  # `keepfold mcp --private`: local models only
        async with Client(build_server(v, private=True)) as c:
            r = (await c.call_tool("keepfold_read", {"id": PID})).structured_content
            assert BODY in r["text"]

    import anyio

    anyio.run(main)
