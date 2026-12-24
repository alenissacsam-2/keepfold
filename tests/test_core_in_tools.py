"""B2-c: the owner's pinned core (exactly what packs.rule_block writes into a rules file for
that client) rides in keepfold_prime's tool description, so an app with no rules file (Claude
Desktop, Gemini) has the standing rules even when its model skips keepfold_prime."""

import os

import anyio
import pytest
from conftest import note
from mcp import Client
from mcp.types import Implementation

from keepfold import mcp_server, mcp_text, profiles
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home", "all_tools")

CORE = "- Answer in short sentences.\n- Never use semicolons.\n"
HEAD = mcp_text.CORE_RULES_HEAD


@pytest.fixture
def all_tools(home):
    """The student default is the five tools; these tests are about the full set."""
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text("mcp: {tools: all}\n", encoding="utf-8")


@pytest.fixture
def vroot(tmp_path):
    r = tmp_path / "vault"
    (r / ".keepfold").mkdir(parents=True)
    (r / "catalog.yaml").write_text("schema: 1\ndomains: []\n", encoding="utf-8")
    note(r, "me/core.md", "id: core\n", "# Core\n\n## Core\n" + CORE)
    return r


def tools(root, client, **kw):
    server = mcp_server.build_server(Vault(root), **kw)

    async def main():
        async with Client(server, client_info=Implementation(name=client, version="1")) as c:
            return {t.name: t.description for t in (await c.list_tools()).tools}

    return anyio.run(main)


def test_core_in_prime_description_for_desktop_and_gemini(vroot):
    plain = mcp_text.DESCRIPTIONS["keepfold_prime"]
    for client in ("claude-ai", "gemini-cli-mcp-client"):
        got = tools(vroot, client)
        assert got["keepfold_prime"] == (
            f"{plain}\n\n{HEAD}\n- Answer in short sentences.\n- Never use semicolons."
        )
        assert "keepfold_prime(prompt=" not in got["keepfold_prime"]  # no prime line from the block
        for name, desc in mcp_text.DESCRIPTIONS.items():  # no other tool changes
            if name != "keepfold_prime":
                assert got[name] == desc


@pytest.mark.parametrize("kw", [{"role": "reader"}, {"excluded": "D:/x"}])
def test_not_for_reader_or_excluded(vroot, kw):
    assert HEAD not in tools(vroot, "claude-ai", **kw)["keepfold_prime"]


def test_not_for_claude_code(vroot):
    assert tools(vroot, "claude-code")["keepfold_prime"] == mcp_text.DESCRIPTIONS["keepfold_prime"]


def test_nothing_without_pinned_lines_or_private_core(vroot):
    note(vroot, "me/core.md", "id: core\n", "# Core\n\n## Core\n")
    assert HEAD not in tools(vroot, "claude-ai")["keepfold_prime"]
    note(vroot, "me/core.md", "id: core\nprivate: true\n", "# Core\n\n## Core\n" + CORE)
    assert "short sentences" not in tools(vroot, "claude-ai")["keepfold_prime"]


def test_profile_without_core_scope_gets_none(vroot):
    profiles.save(
        Vault(vroot), {"profiles": [{"match": "gemini", "scopes": ["coding"]}], "unknown": ["core"]}
    )
    assert HEAD not in tools(vroot, "gemini-cli-mcp-client")["keepfold_prime"]
    assert "short sentences" in tools(vroot, "some-other-app")["keepfold_prime"]


def test_cap_whole_lines(vroot):
    many = "".join(f"- Rule {i}: " + "x" * 90 + "\n" for i in range(40))
    note(vroot, "me/core.md", "id: core\n", "# Core\n\n## Core\n" + many)
    desc = tools(vroot, "claude-ai")["keepfold_prime"]
    added = desc[len(mcp_text.DESCRIPTIONS["keepfold_prime"]) + 2 :]
    assert added.startswith(HEAD) and len(added) <= mcp_text.CORE_RULES_MAX
    assert all(ln == HEAD or ln.endswith("x" * 90) for ln in added.splitlines())
    assert len(desc) < 1500  # well under the 2,048 some clients allow


def test_changed_core_shows_at_next_list(vroot):
    server = mcp_server.build_server(Vault(vroot))

    async def main():
        async with Client(server, client_info=Implementation(name="claude-ai", version="1")) as c:

            async def prime():
                return next(
                    t.description
                    for t in (await c.list_tools()).tools
                    if t.name == "keepfold_prime"
                )

            before = await prime()
            assert before == await prime()  # cached: same key, same text
            p = vroot / "me" / "core.md"
            note(vroot, "me/core.md", "id: core\n", "# Core\n\n## Core\n- Always cite pages.\n")
            st = p.stat()
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
            return before, await prime()

    before, after = anyio.run(main)
    assert "short sentences" in before and "short sentences" not in after
    assert "- Always cite pages." in after


def instructions(root, client, **kw):
    server = mcp_server.build_server(Vault(root), **kw)

    async def main():
        async with Client(server, client_info=Implementation(name=client, version="1")) as c:
            return c.instructions

    return anyio.run(main)


def test_core_in_instructions_per_client(vroot, monkeypatch):
    """A29 (PLAN-0.7): the client's core also rides in the server instructions, for apps
    that defer tool definitions (tool search) and so never read keepfold_prime's description.
    The same lines and scopes as tools/list, at most 500 characters; INSTRUCTIONS unchanged
    above it. Relayed, agent, exposed, held and private lines never appear (T6)."""
    from keepfold import claims, review
    from keepfold.events import EventLog

    plain = mcp_text.INSTRUCTIONS
    core = f"{HEAD}\n- Answer in short sentences.\n- Never use semicolons."
    assert instructions(vroot, "claude-ai") == f"{plain}\n\n{core}"  # its profile: every scope
    assert instructions(vroot, "claude-code") == plain  # the prime hook gives it the core
    assert instructions(vroot, "claude-ai", role="reader") == plain
    assert instructions(vroot, "claude-ai", excluded="D:/x") == mcp_text.EXCLUDED_INSTRUCTIONS

    v = Vault(vroot)
    profiles.save(v, {"profiles": [{"match": "gemini", "scopes": ["coding"]}], "unknown": ["core"]})
    assert instructions(vroot, "some-other-app") == f"{plain}\n\n{core}"  # core-only scope
    assert instructions(vroot, "gemini-cli-mcp-client") == plain  # no `core` in its profile
    profiles.save(v, {"profiles": [], "unknown": []})
    assert instructions(vroot, "some-other-app") == plain
    profiles.save(v, profiles.DEFAULT)

    # only the user's own lines are pinned: agent, exposed and late relayed ones never
    monkeypatch.setattr(claims, "RELAYED_FROM", "2000-01-01")
    note(
        vroot,
        "me/core.md",
        "id: core\n",
        "# Core\n\n## Core\n"
        + CORE
        + "- AGENT-LINE ^c-aaaaa\n- EXPOSED-LINE ^c-bbbbb\n- RELAYED-LINE ^c-ccccc\n"
        "- CLICKED-LINE ^c-ddddd\n",
    )
    for cid, tier, how in (
        ("c-aaaaa", "agent", None),
        ("c-bbbbb", "exposed", None),
        ("c-ccccc", "confirmed", "relayed"),
        ("c-ddddd", "confirmed", "clicked"),
    ):
        change = {"id": "core", "kind": "me", "tier": tier, "claim": cid}
        EventLog(v).append(
            session="cli",
            kind="change",
            source="tutor",
            fields={"payload": {"change": change | ({"confirm": how} if how else {})}},
        )
    got = instructions(vroot, "claude-ai")
    assert got == f"{plain}\n\n{core}\n- CLICKED-LINE"
    assert not {"AGENT", "EXPOSED", "RELAYED"} & set(got.replace("-", " ").split())

    many = "".join(f"- Rule {i}: " + "x" * 90 + "\n" for i in range(40))
    note(vroot, "me/core.md", "id: core\n", "# Core\n\n## Core\n" + many)
    got = instructions(vroot, "claude-ai")
    added = got[len(plain) + 2 :]
    assert got.startswith(f"{plain}\n\n{HEAD}\n- Rule 0: ") and len(added) <= 500
    assert all(ln == HEAD or ln.endswith("x" * 90) for ln in added.splitlines())

    note(vroot, "me/core.md", "id: core\nprivate: true\n", "# Core\n\n## Core\n" + CORE)
    assert instructions(vroot, "claude-ai") == plain

    # held: a line written outside Keepfold after the baseline waits for the Review card's Keep
    note(vroot, "me/core.md", "id: core\n", "# Core\n\n## Core\n" + CORE)
    monkeypatch.setenv("KEEPFOLD_VAULT", str(vroot))
    assert review.record_baseline(v)
    p = vroot / "me" / "core.md"
    p.write_text(p.read_text("utf-8") + "- HELD-LINE.\n", encoding="utf-8")
    assert instructions(vroot, "claude-ai") == f"{plain}\n\n{core}"


def test_core_in_instructions_picks_lines_within_500(vroot):
    """A29: whole lines are picked to fit 500 directly: a line that does not fit is skipped and
    a shorter later one still rides along; tools/list's 700 keeps all three."""
    a, b = "- A" + "a" * 297, "- B" + "b" * 147
    note(vroot, "me/core.md", "id: core\n", f"# Core\n\n## Core\n{a}\n{b}\n- Short one.\n")
    got = instructions(vroot, "claude-ai").split("\n\n")[-1]
    assert got == f"{HEAD}\n{a}\n- Short one." and len(got) <= mcp_text.CORE_INSTRUCTIONS_MAX
    assert f"{a}\n{b}\n- Short one." in tools(vroot, "claude-ai")["keepfold_prime"]


def test_core_in_instructions_and_tools_masks_ids(vroot):
    """idmask: an ID number in a core line is hidden in the instructions as in tools/list;
    `keepfold mcp --private` (local models only) shows it in both."""
    note(vroot, "me/core.md", "id: core\n", "# Core\n\n## Core\n- My PAN is ABCPE1234F.\n")
    hidden = "[PAN hidden from cloud apps]"
    for kw, shown in (({}, hidden), ({"private": True}, "ABCPE1234F")):
        got = (
            instructions(vroot, "claude-ai", **kw),
            tools(vroot, "claude-ai", **kw)["keepfold_prime"],
        )
        for text in got:
            assert f"- My PAN is {shown}." in text
            assert ("ABCPE1234F" in text) == (shown != hidden)


def test_core_in_five_profile_instructions(vroot):
    """TOOLS5: a "five" client gets INSTRUCTIONS_FIVE, then its core."""
    profiles.save(
        Vault(vroot),
        {
            "profiles": [{"match": "claude-ai", "scopes": ["all"], "tools": "five"}],
            "unknown": ["core"],
        },
    )
    assert instructions(vroot, "claude-ai") == (
        f"{mcp_text.INSTRUCTIONS_FIVE}\n\n{HEAD}\n"
        "- Answer in short sentences.\n"
        "- Never use semicolons."
    )


def _prefix(root, client, monkeypatch, now):
    """Everything a client caches in its prompt prefix from the server: the instructions and
    each tool's name, description and annotations, at server time `now`."""
    monkeypatch.setattr(mcp_server.Keepfold, "_now", lambda self: now)
    server = mcp_server.build_server(Vault(root))

    async def main():
        async with Client(server, client_info=Implementation(name=client, version="1")) as c:
            return c.instructions, [
                (t.name, t.description, t.annotations.model_dump())
                for t in (await c.list_tools()).tools
            ]

    return anyio.run(main)


def test_prefix_text_is_the_same_bytes_across_a_day_with_no_edits(vroot, monkeypatch):
    """P1: the server instructions, the tool list (core lines included) and the rules-file
    block hold no date, count or recent item: the next day, with no edit, they are identical,
    so a client's prompt cache keeps working. Only a line's own (until …) day ends it."""
    from datetime import UTC, datetime, timedelta

    from keepfold import packs
    from keepfold.events import local_day

    day1 = datetime(2026, 11, 23, 12, tzinfo=UTC)
    day2 = day1 + timedelta(days=1)
    v = Vault(vroot)
    a, b = (
        _prefix(vroot, "claude-ai", monkeypatch, day1),
        _prefix(vroot, "claude-ai", monkeypatch, day2),
    )
    assert a == b and "short sentences" in {n: d for n, d, _ in a[1]}["keepfold_prime"]
    assert packs.rule_block(v, day1).encode() == packs.rule_block(v, day2).encode()
    assert packs.rule_block(v, day1) == packs.rule_block(v, day1 + timedelta(days=30))

    until = f"- Exam week focus (until {local_day(day1)})."
    note(vroot, "me/core.md", "id: core\n", "# Core\n\n## Core\n" + CORE + until + "\n")
    a, b = (
        _prefix(vroot, "claude-ai", monkeypatch, day1),
        _prefix(vroot, "claude-ai", monkeypatch, day2),
    )
    assert [t for t in a[1] if t[0] != "keepfold_prime"] == [
        t for t in b[1] if t[0] != "keepfold_prime"
    ]
    prime_a, prime_b = ({n: d for n, d, _ in x[1]}["keepfold_prime"] for x in (a, b))
    assert "Exam week" in prime_a and prime_b == prime_a.replace("\n" + until, "")
    assert "Exam week" in a[0] and b[0] == a[0].replace("\n" + until, "")  # A29: core in both
    assert "Exam week" in packs.rule_block(v, day1)
    assert "Exam week" not in packs.rule_block(v, day2)


def test_tool_annotations(vroot):
    server = mcp_server.build_server(Vault(vroot))

    async def main():
        async with Client(server) as c:
            return {t.name: t.annotations for t in (await c.list_tools()).tools}

    got = anyio.run(main)
    assert {n for n, a in got.items() if a.read_only_hint} == set(mcp_text.READ_ONLY_TOOLS)
    assert all(a.open_world_hint is False for a in got.values())
    assert got["keepfold_patch"].read_only_hint is False
