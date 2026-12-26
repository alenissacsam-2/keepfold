"""Personal spaces. An app narrowed to some spaces never gets another space's
page, nor a page in no space, from any read tool: not its id, title, text, count or the
neighbour a link would show. The owner's own clicks and an app no rule names read everything."""

import json

import pytest
from test_app import _serve
from test_app import call as http

from keepfold import spaces
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

# slug, the word only its page has
WORK, SCHOOL, FAMILY, LOOSE = (
    ("quokka-work-memo", "xylophone"),
    ("quokka-school-essay", "glockenspiel"),
    ("quokka-family-trip", "ocarina"),
    ("quokka-loose-scribble", "theremin"),
)
RULES = {
    "folders": [{"folder": "resources", "space": "School"}],
    "apps": [
        {"match": "workcopilot", "spaces": ["Work"]},  # a coding app: its profile has no people
        {"match": "claude-work", "spaces": ["Work"]},  # a Claude: its profile reads everything
    ],
}
NARROWED, FREE, CLAUDE = "workcopilot", "claude-x", "claude-work"  # two a rule names, one not


def app(v, client, owner=False):
    c = Keepfold(v)
    c.over_mcp, c.sessions.client, c.app_clicks = True, client, owner
    return c


def run(c, tool, **args):
    return c._call(tool, getattr(c, tool), args)


def title_of(slug):
    return slug.replace("-", " ").capitalize()


@pytest.fixture
def v(root, monkeypatch):
    """Four pages about quokkas, each naming the next in a link: a note in Work (its own
    field), a resource in School (the folder rule), a note in Family (its field) and a note in
    no space."""
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    v, o = Vault(root), app(Vault(root), "setup", owner=True)
    (root / "raw").mkdir()
    (root / "raw" / "essay.md").write_text("an essay", encoding="utf-8")
    for slug, _ in (WORK, FAMILY, LOOSE):
        run(o, "keepfold_add", kind="note", title=title_of(slug))
    run(
        o,
        "keepfold_add",
        kind="resource",
        title=title_of(SCHOOL[0]),
        fields={"source": "raw/essay.md"},
    )
    pages = {
        slug: root / ("resources" if slug == SCHOOL[0] else "notes") / f"{slug}.md"
        for slug, _ in (WORK, SCHOOL, FAMILY, LOOSE)
    }
    order = list(pages)
    for i, (slug, path) in enumerate(pages.items()):
        word = dict((WORK, SCHOOL, FAMILY, LOOSE))[slug]
        link = f"{word} quokka. See [[{order[(i + 1) % 4]}]].\n"
        path.write_bytes((path.read_text(encoding="utf-8") + "\n" + link).encode())
    v._edit_fields("note", WORK[0], {"space": "Work"})
    v._edit_fields("note", FAMILY[0], {"space": "Family"})
    spaces.save(v, RULES)
    return v


def everything(c):
    """What every read tool tells `c` about quokkas, as one lowercase text."""
    out = [
        run(c, "keepfold_find", query="quokka"),
        run(c, "keepfold_find", query="quokka", kind="note"),
        run(c, "keepfold_find", kind="resource"),
        run(c, "keepfold_recall", query="quokka", hops=2, chats=True),
        run(c, "keepfold_context", topic="quokka"),
        c.keepfold_prime("tell me about quokka"),
        run(c, "keepfold_reflect"),
        run(c, "keepfold_reflect", action="lint"),
        run(c, "keepfold_start", mode="home"),
        run(c, "keepfold_chats"),
    ]
    for slug, _ in (WORK, SCHOOL, FAMILY, LOOSE):  # a refusal's message repeats the asked id
        out.append({k: x for k, x in run(c, "keepfold_read", id=slug).items() if k != "message"})
    return json.dumps(out, default=str).lower()


def test_a_narrowed_app_gets_nothing_outside_its_spaces_from_any_read_tool(v):
    text = everything(app(v, NARROWED)).replace(f"[[{SCHOOL[0]}]]", "")  # the Work page's own link
    assert WORK[1] in text  # a control: the page it may read is served
    for slug, word in (SCHOOL, FAMILY, LOOSE):
        assert slug not in text and word not in text and title_of(slug).lower() not in text


def test_the_owner_and_an_app_no_rule_names_read_every_page(v):
    for c in (app(v, FREE), app(v, NARROWED, owner=True)):
        text = everything(c)
        for slug, word in (WORK, SCHOOL, FAMILY, LOOSE):
            assert slug in text and word in text
    assert '"neighbours"' in text


def test_the_counts_it_is_told_leave_out_the_pages_it_may_not_read(v):
    seen = {
        c: run(app(v, c), "keepfold_find", kind="resource")["searched"]["pages"]
        for c in (FREE, NARROWED)
    }
    assert seen[FREE] > 0 and seen[NARROWED] == 0  # the one resource is in School


def test_what_a_narrowed_app_reads_is_found_by_every_tool_it_may_use(v):
    c = app(v, NARROWED)
    assert [h["id"] for h in run(c, "keepfold_find", query="xylophone")["hits"]] == [WORK[0]]
    assert [h["id"] for h in run(c, "keepfold_recall", query="xylophone")["hits"]] == [WORK[0]]
    assert run(c, "keepfold_read", id=WORK[0])["id"] == WORK[0]
    assert WORK[0] in run(c, "keepfold_context", topic="quokka")["context"].lower()
    assert title_of(WORK[0]) in c.keepfold_prime("tell me about quokka")["context"]


def test_a_page_read_by_id_outside_the_spaces_is_as_good_as_missing(v):
    c = app(v, NARROWED)
    gone = run(c, "keepfold_read", id="quokka-no-such-page")
    for slug, _ in (SCHOOL, FAMILY, LOOSE):
        got = run(c, "keepfold_read", id=slug)
        assert set(got) == set(gone) and got["error"] == gone["error"]


def test_a_rule_is_read_at_the_next_call_and_clearing_it_brings_every_page_back(v):
    c = app(v, NARROWED)
    assert SCHOOL[1] not in everything(c)
    spaces.save(v, {**RULES, "apps": [{"match": "workcopilot", "spaces": ["Work", "school"]}]})
    text = everything(c)
    assert SCHOOL[1] in text and FAMILY[1] not in text and LOOSE[1] not in text
    spaces.save(v, {"folders": [], "apps": []})
    assert all(w in everything(c) for _, w in (WORK, SCHOOL, FAMILY, LOOSE))
    assert (v.root / spaces.PATH).is_file()  # undone by the owner's click, nothing in a note


def test_a_page_given_a_space_later_is_seen_at_once(v):
    c = app(v, NARROWED)
    assert LOOSE[1] not in everything(c)
    v._edit_fields("note", LOOSE[0], {"space": "work"})  # case does not matter
    assert LOOSE[1] in everything(c)


def test_a_malformed_space_field_hides_the_page_and_never_shows_it(v):
    v._edit_fields("note", WORK[0], {"space": ["Work", "Family"]})
    assert WORK[1] not in everything(app(v, NARROWED))


def test_the_pages_own_field_beats_the_folder_rule(v):
    v._edit_fields("resource", SCHOOL[0], {"space": "Work"})
    assert SCHOOL[1] in everything(app(v, NARROWED))


def test_me_pages_are_in_no_space_and_stay_with_the_profile(v):
    marks = {"core": ("me/core.md", "Family"), "x": ("me/x.md", None), "n": ("notes/n.md", None)}
    assert spaces.withheld(v, marks, NARROWED) == {"n"}


def test_a_people_page_outside_the_spaces_is_not_read_nor_written_as(v):
    o = app(v, "setup", owner=True)
    fields = {"relation": "family", "private": False}
    pid = run(o, "keepfold_add", kind="person", title="Aunt Mira", fields=fields)["id"]
    c = app(v, CLAUDE)
    for out in (
        run(c, "keepfold_read", id=pid),
        run(c, "keepfold_as_me", task="thank her", audience=pid),
    ):
        assert out["error"] == "unknown_id" and "Mira" not in json.dumps(out)
    assert run(app(v, FREE), "keepfold_read", id=pid)["title"] == "Aunt Mira"
    v._edit_fields("person", "aunt-mira", {"space": "Work"})
    assert run(c, "keepfold_read", id=pid)["title"] == "Aunt Mira"


def test_a_raw_source_follows_the_resource_page_that_names_it(v):
    c = app(v, CLAUDE)
    assert run(c, "keepfold_read", id="raw/essay.md")["error"] == "unknown_id"  # it is in School
    assert run(app(v, FREE), "keepfold_read", id="raw/essay.md")["kind"] == "raw"
    spaces.save(v, {**RULES, "apps": [{"match": "claude-work", "spaces": ["School"]}]})
    assert run(c, "keepfold_read", id="raw/essay.md")["kind"] == "raw"


def test_a_narrowed_app_gets_no_past_chats(v):
    out = run(app(v, CLAUDE), "keepfold_chats")
    assert out["error"] == "not_in_space" and "chats" not in out
    assert "chats" in run(app(v, FREE), "keepfold_chats")
    assert "chats" in run(app(v, CLAUDE, owner=True), "keepfold_chats")


def test_the_prime_hook_leaves_out_the_same_pages(v):
    app(v, FREE).keepfold_prime("x")  # builds the store the hook reads
    held = spaces.withheld_stored(v, NARROWED)
    assert {SCHOOL[0], FAMILY[0], LOOSE[0]} <= held and WORK[0] not in held
    assert not {
        i for i in held if i in ("profile", "teaching-contract")
    }  # me/ pages: the profile's
    assert spaces.withheld_stored(v, FREE) == frozenset()
    assert spaces.withheld_stored(Vault(v.root / "nowhere"), NARROWED) == frozenset()


# ---- the stored rules ---------------------------------------------------------------------


def test_the_rules_are_checked_trimmed_and_stored(v):
    got = spaces.save(
        v,
        {
            "folders": [
                {"folder": " \\Notes/School/ ", "space": " School  year "},
                {"folder": "notes/school", "space": "again"},  # the same folder: the first stays
            ],
            "apps": [{"match": "Copilot", "spaces": ["Work", " work ", "Family"]}],
        },
    )
    assert got == {
        "folders": [{"folder": "Notes/School", "space": "School year"}],
        "apps": [{"match": "Copilot", "spaces": ["Work", "Family"]}],
    }
    assert spaces.load(v) == got and spaces.names(got) == ["Family", "School year", "Work"]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"folders": [], "apps": "x"},
        {"folders": [{"folder": "../x", "space": "A"}], "apps": []},
        {"folders": [{"folder": ".keepfold/x", "space": "A"}], "apps": []},
        {"folders": [{"folder": "", "space": "A"}], "apps": []},
        {"folders": [{"folder": "n", "space": ""}], "apps": []},
        {"folders": [{"folder": "n", "space": "x" * 41}], "apps": []},
        {"folders": [{"folder": "n", "space": "a\nb"}], "apps": []},
        {"folders": [], "apps": [{"match": "***", "spaces": ["A"]}]},
        {"folders": [], "apps": [{"match": "a", "spaces": []}]},
        {"folders": [], "apps": [{"match": "a", "spaces": "A"}]},
        {"folders": [{"folder": "n", "space": "A"}] * 51, "apps": []},
    ],
)
def test_a_bad_rule_is_refused_and_the_stored_rules_stay(v, bad):
    before = (v.root / spaces.PATH).read_bytes()
    with pytest.raises(VaultError):
        spaces.save(v, bad)
    assert (v.root / spaces.PATH).read_bytes() == before


def test_a_file_that_cannot_be_read_narrows_nobody(v):
    (v.root / spaces.PATH).write_text("{not json", encoding="utf-8")
    assert spaces.load(v) == spaces.EMPTY and not spaces.narrowed(v, NARROWED)
    assert LOOSE[1] in everything(app(v, NARROWED))


def test_the_longest_folder_rule_wins_and_a_folder_is_matched_whole():
    rules = [("notes", "work"), ("notes/school", "school")]
    assert spaces.space_of("notes/school/a.md", None, rules) == "school"
    assert spaces.space_of("Notes/a.md", None, rules) == "work"
    assert spaces.space_of("notes2/a.md", None, rules) is None  # not under "notes"
    assert spaces.space_of("notes/a.md", "Family", rules) == "family"


def test_the_names_are_every_space_the_owner_made(v):
    marks = {"a": ("notes/a.md", "Hobby"), "b": ("notes/b.md", None), "c": ("notes/c.md", "")}
    assert spaces.names(spaces.load(v), marks) == ["Hobby", "School", "Work"]


# ---- the app's own click ------------------------------------------------------------------


def test_the_app_lists_and_saves_the_spaces(v):
    srv, a = _serve(v.root)
    try:
        got = http(a, "GET", "/api/connect")[1]
        assert got["spaces"]["apps"] == RULES["apps"] and got["spaces"]["names"] == [
            "School",
            "Work",
        ]
        body = {"folders": [], "apps": [{"match": "x", "spaces": ["Work"]}]}
        status, out, _, _ = http(a, "POST", "/api/spaces", body)
        assert status == 200 and out["spaces"]["apps"] == body["apps"]
        assert spaces.load(v)["folders"] == []
        for bad in ({"folders": []}, {"folders": [], "apps": [{"match": "x", "spaces": []}]}, []):
            assert http(a, "POST", "/api/spaces", bad)[0] == 400
        assert http(a, "POST", "/api/spaces", {"folders": [], "apps": [], "x": 1})[0] == 400
    finally:
        srv.shutdown()
        srv.server_close()
