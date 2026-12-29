"""W1-3: keepfold_prime serves the answer: Related before Lately and Coverage with room of its
own, Lately only when the prompt shares a word, a keyphrase search for the typed pages, dates and
decision status on page lines, the settle ask not repeated for 3 days, a per-client budget."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import note

from keepfold import profiles, semantic, xray
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.prime import PRIME_MAX
from keepfold.tools import prime_blocks
from keepfold.tools.hints import LATELY_HEAD
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def _block(ctx: str, head: str) -> str:
    return ctx.split(f"## {head}\n", 1)[1].split("\n\n## ", 1)[0]


def _prime(root, prompt, monkeypatch, **kw):
    monkeypatch.setattr(semantic, "_embedder", None)  # keyword and graph hits only
    return Keepfold(Vault(root)).keepfold_prime(prompt, **kw)


def test_keyphrase_drops_the_ask_and_keeps_the_topic():
    assert prime_blocks.keyphrase("quiz me on knapsack") == "knapsack"
    assert prime_blocks.keyphrase("Teach me Dijkstra") == "dijkstra"
    assert prime_blocks.keyphrase("I don't get why binary search needs a sorted array") == (
        "binary search needs sorted array"
    )
    assert prime_blocks.keyphrase("two pointers practice") == ""  # nothing to strip: no 2nd search


def test_keyphrase_drops_the_resume_words_and_keeps_the_project():
    project = "exam booking app"
    for prompt in (
        f"where did I leave off on the {project}",
        f"what was I doing on the {project}",
        f"continue with the {project}",
        f"pick up where I left off on the {project}",
    ):
        assert prime_blocks.keyphrase(prompt) == project, prompt
    # a bare "continue" or "back to" is a topic word, not a resume cue
    assert "continue" in prime_blocks.keyphrase("explain the continue statement in python")
    assert "back" in prime_blocks.keyphrase("teach me back to basics recursion")


def test_a_quiz_me_prompt_serves_the_concept_the_chats_bury(root, monkeypatch):
    (root / "concepts" / "knapsack.md").write_text(
        '---\nid: "knapsack"\ntitle: "Packing under a limit"\n---\n# Packing under a limit\n\n'
        + "The knapsack idea: pick items under a weight limit for the most value. "
        + "Filler. " * 80,
        encoding="utf-8",
    )
    for n in range(6):  # pages that repeat the whole prompt
        note(root, f"notes/chat-{n}.md", f"title: Quiz me chat {n}\n", "Quiz me on knapsack. " * 8)
    ctx = _prime(root, "quiz me on knapsack", monkeypatch)["context"]
    assert "[[knapsack]]" in _block(ctx, "Related")


def _full_fixed_blocks(root) -> None:
    """Core, Profile, Goals, the contract and Preferences together fill the budget."""

    def me(page: str, text: str) -> None:
        (root / "me" / f"{page}.md").write_text(text, encoding="utf-8")

    rule = "always keep answers plain and short, no fluff."
    me("core", "# Core\n\n## Core\n" + "".join(f"- Core rule {n}: {rule}\n" for n in range(12)))
    me(
        "goals",
        "# Goals\n\n## Now\n"
        + "".join(
            f"- Goal {n}: land the backend job in March ^c-aaa{chr(97 + n)}\n" for n in range(8)
        ),
    )
    me(
        "profile",
        "# Profile\n\n## Background\n"
        + "".join(f"- Profile fact {n}: a student in Kochi.\n" for n in range(10)),
    )
    me(
        "teaching-contract",
        "# Teaching contract\n\n"
        + "".join(f"- Rule {n}: ask before you teach, {rule}\n" for n in range(12)),
    )
    me(
        "preferences",
        "# Preferences\n\n## Coding\n"
        + "".join(f"- Preference {n} about plain words and short answers.\n" for n in range(30)),
    )


def test_related_keeps_its_room_when_the_fixed_blocks_are_full(root, monkeypatch):
    _full_fixed_blocks(root)
    for n in range(3):
        note(
            root,
            f"notes/motor-{n}.md",
            f"title: Motor {n}\nsummary: {'how the motor works ' * 5}\n",
            f"# Motor\n\nA motor, number {n}.",  # not a copy of its neighbours
        )
    ctx = _prime(root, "how does the motor work", monkeypatch)["context"]
    assert len(ctx) <= PRIME_MAX
    related = _block(ctx, "Related")
    assert all(f"[[motor-{n}]]" in related for n in range(3))


def _motor_pages(root) -> None:
    """Three pages about motors that Related takes before any page that says less."""
    for n in range(3):
        note(
            root,
            f"notes/motor-{n}.md",
            f"title: Motor {n}\nsummary: motor motor motor\n",
            f"motor motor motor {n} " * 9,  # a body of its own: near copies show once
        )


def test_related_comes_before_lately_and_coverage(root, monkeypatch):
    _motor_pages(root)
    note(root, "notes/motor-oil.md", "title: Motor oil log\n", "# Motor oil log\n\nChanged it.")
    v = Vault(root)
    EventLog(v).append(
        session="cli",
        kind="log",
        source="tutor",
        now=datetime.now(UTC),
        fields={"payload": {"kind": "touch", "ids": ["motor-oil"]}},
    )
    ctx = _prime(root, "how does the motor work", monkeypatch)["context"]
    assert ctx.index("## Related\n") < ctx.index(f"## {LATELY_HEAD}\n") < ctx.index("## Coverage\n")


def test_lately_shows_only_pages_that_share_a_word_with_the_prompt(root, monkeypatch):
    note(
        root, "notes/bread.md", "title: Bread loaf\n", "# Bread loaf\n\n" + "Flour and water. " * 80
    )
    for n in range(3):
        note(
            root,
            f"notes/bake-{n}.md",
            f"title: Bake {n}\nsummary: bread bread bread\n",
            f"bread bread bread {n} " * 9,
        )
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="tutor",
        now=datetime.now(UTC),
        fields={"payload": {"kind": "touch", "ids": ["bread"]}},
    )
    assert (
        f"## {LATELY_HEAD}" not in _prime(root, "how does a car motor work", monkeypatch)["context"]
    )
    ctx = _prime(root, "my bread today", monkeypatch)["context"]
    assert "[[bread]]" in _block(ctx, LATELY_HEAD)


def test_coverage_names_the_three_biggest_sources_in_one_line(root, monkeypatch):
    for source, count in (("Alpha", 5), ("Beta", 4), ("Gamma", 3), ("Delta", 2)):
        for n in range(count):
            note(
                root,
                f"notes/{source.lower()}-{n}.md",
                f"title: {source} {n}\n",
                f"# {source} {n}\n\nSource: {source}\n",
            )
    ctx = _prime(root, "hello there", monkeypatch)["context"]
    line = _block(ctx, "Coverage").splitlines()[1]
    assert "Alpha" in line and "Beta" in line and "Gamma" in line and "Delta" not in line


def test_a_page_line_has_its_date_and_a_decision_its_status_and_a_missed_review(root, monkeypatch):
    note(
        root,
        "decisions/ship-nineteenth.md",
        "title: Ship Keepfold on 19 Dec\nkind: decision\nstatus: proposed\n"
        "date: 2026-11-30\nreview_on: 2026-12-16\nsummary: Ship Keepfold on 19 Dec\n",
        "# Ship Keepfold on 19 Dec\n",
    )
    note(
        root,
        "decisions/use-sqlite.md",
        "title: Use sqlite for the index\nkind: decision\nstatus: accepted\n"
        "date: 2026-11-01\nreview_on: 2999-01-01\nsummary: Use sqlite for the index\n",
        "# Use sqlite for the index\n",
    )
    ctx = _prime(root, "what did I decide about shipping keepfold and sqlite index", monkeypatch)[
        "context"
    ]
    related = _block(ctx, "Related")
    ship = next(ln for ln in related.splitlines() if "[[ship-nineteenth]]" in ln)
    assert "2026-11-30" in ship and "proposed" in ship and "review was due 2026-12-16" in ship
    sqlite = next(ln for ln in related.splitlines() if "[[use-sqlite]]" in ln)
    assert "accepted" in sqlite and "review was due" not in sqlite


def _settle_in(out: dict) -> bool:
    return "ask once how [[" in out["next"]


def _ring_row(root, days_ago: int, ids: list[str]) -> None:
    ts = (datetime.now(UTC) - timedelta(days=days_ago)).strftime(xray.TS)
    row = {
        "ts": ts,
        "tool": "keepfold_prime",
        "client": "x",
        "served": {},
        "asked": ids,
        "chars": 1,
    }
    (root / ".keepfold").mkdir(exist_ok=True)
    with (root / xray.RING).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, separators=(",", ":")) + "\n")


def test_a_settle_ask_is_not_repeated_for_three_days(root, monkeypatch):

    first = _prime(root, "hello there", monkeypatch)
    assert _settle_in(first)
    assert not _settle_in(_prime(root, "hello again", monkeypatch))  # asked a moment ago


def test_a_settle_ask_comes_back_after_three_days(root, monkeypatch):

    _ring_row(root, 4, ["acme-oa-2026"])
    assert _settle_in(_prime(root, "hello there", monkeypatch))


def test_a_settle_ask_waits_when_asked_two_days_ago(root, monkeypatch):

    _ring_row(root, 2, ["acme-oa-2026"])
    assert not _settle_in(_prime(root, "hello there", monkeypatch))


def test_prime_chars_is_a_profile_key_with_a_default_of_the_prime_max(root):
    v = Vault(root)
    assert profiles.prime_chars(v, "claude-ai") == PRIME_MAX
    assert profiles.prime_chars(v, "lmstudio") == 1500  # the local-model profile
    data = {"profiles": [{"match": "tiny", "scopes": ["all"], "prime_chars": 900}], "unknown": []}
    assert profiles.check(data)["profiles"][0]["prime_chars"] == 900
    with pytest.raises(ValueError, match="prime_chars"):
        profiles.check(
            {"profiles": [{"match": "x", "scopes": ["all"], "prime_chars": "lots"}], "unknown": []}
        )
    profiles.save(v, data)
    assert profiles.prime_chars(v, "tiny-app") == 900


def test_the_budget_follows_the_client(root, monkeypatch):
    profiles.save(
        Vault(root),
        {"profiles": [{"match": "tiny", "scopes": ["all"], "prime_chars": 900}], "unknown": []},
    )
    _full_fixed_blocks(root)
    monkeypatch.setattr(semantic, "_embedder", None)
    core = Keepfold(Vault(root))
    core.over_mcp, core.sessions.client = True, "tiny-app"
    assert len(core.keepfold_prime("hello there")["context"]) <= 900
