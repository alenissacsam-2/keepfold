"""Personal spaces. An app narrowed to some spaces never gets another space's
page, nor a page in no space, from any read tool: not its id, title, text, count or the
neighbour a link would show. The owner's own clicks and an app no rule names read everything."""

import json

import pytest
from test_app import _serve
from test_app import call as http

from keepfold import spaces
from keepfold.mcp_server import Keepfold
from keepfold.tools.write import route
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


def write(c, **args):
    """A keepfold_write call as the server's middleware runs it: routed to keepfold_add or
    keepfold_patch (a forget stays keepfold_write's own)."""
    tool, args = route("keepfold_write", args, lambda: True)
    return run(c, tool if args.get("op") != "forget" else "keepfold_write", **args)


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


# ---- writes by id: a page outside the spaces reads as a missing one -------------------------

PATCH_OPS = {
    "append_to_section": {"target": "Notes", "text": "hello"},
    "set_field": {"target": "summary", "text": "hello"},
    "check_item": {"target": "Notes", "text": "hello"},
    "revise": {"target": "Notes", "text": "hello"},
    "retire": {"text": "hello"},
    "reject": {"text": "hello"},
    "set_topics": {"text": "hello"},
}
HIDDEN = (
    "quokka-loose-scribble",  # a note in no space
    "quokka-family-trip",  # a note in another space
    "notes/quokka-family-trip",  # the folder form
    "resources/quokka-school-essay",  # a page the folder rule puts in School
    "quokka-school-essay",
)


def alike(c, tool, hidden, **args):
    """What `tool` says for the page `hidden`, with that ref blanked, must equal what it says for
    a page that is not there: the same text and shape, and neither names the page."""
    missing = hidden.replace("quokka-", "nothing-")
    got = {}
    for ref in (hidden, missing):
        out = run(c, tool, id=ref, **args)
        got[ref] = (
            json.dumps(out, sort_keys=True)
            .replace(ref.rpartition("/")[2], "REF")
            .replace(ref, "REF")
        )
    assert got[hidden] == got[missing], got
    assert '"error": "unknown_id"' in got[hidden]
    return got[hidden]


def disk(v):
    return {p: p.read_bytes() for p in v.root.rglob("*.md")}


@pytest.mark.parametrize("op", PATCH_OPS)
@pytest.mark.parametrize("ref", HIDDEN)
def test_keepfold_patch_refuses_a_page_outside_the_spaces_like_a_missing_one(v, op, ref):
    before = disk(v)
    out = alike(app(v, CLAUDE), "keepfold_patch", ref, op=op, **PATCH_OPS[op])
    assert "glockenspiel" not in out and "Quokka" not in out  # no text or title of the page
    assert disk(v) == before  # nothing written anywhere


def test_keepfold_patch_still_writes_a_page_in_the_spaces_and_the_owner_writes_any(v):
    c = app(v, CLAUDE)
    assert run(c, "keepfold_patch", id=WORK[0], op="append_to_section", target="Notes", text="a")[
        "changed"
    ]
    assert "a" in (v.root / "notes" / f"{WORK[0]}.md").read_text(encoding="utf-8")
    owner = app(v, CLAUDE, owner=True)
    assert run(
        owner, "keepfold_patch", id=LOOSE[0], op="append_to_section", target="Notes", text="b"
    )["changed"]
    assert run(
        app(v, FREE),
        "keepfold_patch",
        id=LOOSE[0],
        op="append_to_section",
        target="Notes",
        text="c",
    )["changed"]


@pytest.mark.parametrize("ref", HIDDEN)
def test_keepfold_write_patch_and_forget_refuse_a_page_outside_the_spaces_like_a_missing_one(
    v, ref
):
    c = app(v, CLAUDE)
    missing = ref.replace("quokka-", "nothing-")
    got = [
        json.dumps(write(c, op="append_to_section", id=r, target="Notes", text="hi")).replace(
            r, "REF"
        )
        for r in (ref, missing)
    ]
    assert got[0] == got[1] and "unknown_id" in got[0]
    out = write(c, op="forget", ids=[ref])
    gone = write(c, op="forget", ids=[missing])
    assert out["error"] == "unknown_id" and out["error"] == gone["error"]
    assert out["message"].replace(ref, "REF") == gone["message"].replace(missing, "REF")
    assert not (v.root / ".keepfold" / "forget.json").exists()  # nothing proposed


def test_a_forget_by_a_narrowed_app_still_proposes_its_own_page(v):
    out = write(app(v, CLAUDE), op="forget", ids=[WORK[0]])
    assert out["queued"] is True and out["candidates"][0]["id"] == WORK[0]


def test_keepfold_log_touch_names_no_page_outside_the_spaces(v):
    c = app(v, CLAUDE)
    out = run(c, "keepfold_log", kind="touch", payload={"ids": [LOOSE[0]]})
    gone = run(c, "keepfold_log", kind="touch", payload={"ids": ["quokka-nothing"]})
    assert out["error"] == gone["error"] == "unknown_id"
    assert run(c, "keepfold_log", kind="touch", payload={"ids": [WORK[0]]})["recorded"] == 1


def test_keepfold_log_resurfaced_capture_problem_and_assessment_refuse_the_same_way(v):
    c = app(v, CLAUDE)
    for kind, payload in (
        ("resurfaced", {"ids": [LOOSE[0]]}),
        ("capture", {"pages": [WORK[0]], "resource": SCHOOL[0]}),
        ("capture", {"pages": [FAMILY[0]], "resource": SCHOOL[0]}),
        ("problem_status", {"problem": "lc-1", "status": "solved"}),
        ("assessment_result", {"assessment": "acme-oa-2026", "outcome": "pass"}),
    ):
        hidden = run(c, "keepfold_log", kind=kind, payload=payload)
        assert hidden["error"] == "unknown_id", (kind, hidden)
        assert "Quokka" not in json.dumps(hidden) and "glockenspiel" not in json.dumps(hidden)
    for kind, payload in (
        ("resurfaced", {"ids": ["nothing-here"]}),
        ("problem_status", {"problem": "no-such-problem", "status": "solved"}),
        ("assessment_result", {"assessment": "no-such-test", "outcome": "pass"}),
    ):
        assert run(c, "keepfold_log", kind=kind, payload=payload)["error"] == "unknown_id"
    assert (
        run(
            app(v, FREE),
            "keepfold_log",
            kind="problem_status",
            payload={"problem": "lc-1", "status": "solved"},
        )["recorded"]
        == 1
    )
    assert run(c, "keepfold_log", kind="resurfaced", payload={"ids": [WORK[0]]})["recorded"] == 1


def test_keepfold_add_does_not_suggest_a_page_outside_the_spaces(v):
    out = run(app(v, CLAUDE), "keepfold_add", kind="note", title=title_of(LOOSE[0]))
    assert "did_you_mean" not in out and LOOSE[0] not in json.dumps(out).replace(
        f"{LOOSE[0]}-2", ""
    )


def test_a_hidden_concept_is_graded_and_asked_like_an_unknown_one(v):
    c = app(v, CLAUDE)
    for tool, args in (
        ("keepfold_ask", {"concept": "two-pointers", "question": "q?", "item_type": "recall"}),
        (
            "keepfold_grade",
            {
                "concept": "two-pointers",
                "question": "q?",
                "verdict": "correct",
                "item_type": "recall",
            },
        ),
    ):
        hidden = json.dumps(run(c, tool, **args), sort_keys=True)
        missing = json.dumps(run(c, tool, **{**args, "concept": "no-such-concept"}), sort_keys=True)
        assert hidden.replace("two-pointers", "X") == missing.replace("no-such-concept", "X"), (
            tool,
            hidden,
            missing,
        )


# ---- a page an app creates is in its space ---------------------------------------------------


def stamped(v, slug, kind="notes"):
    text = (v.root / kind / f"{slug}.md").read_text(encoding="utf-8")
    got = next(
        (ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.startswith("space:")), None
    )
    return got and got.strip("\"'")


def test_a_narrowed_app_reads_back_a_note_it_made_and_another_narrowed_app_does_not(v):
    spaces.save(
        v, {**RULES, "apps": [*RULES["apps"], {"match": "claude-school", "spaces": ["School"]}]}
    )
    c = app(v, CLAUDE)
    nid = run(c, "keepfold_add", kind="note", title="Quokka fresh idea")["id"]
    assert stamped(v, nid) == "Work"  # the server stamped it
    assert run(c, "keepfold_read", id=nid)["id"] == nid
    assert nid in [h["id"] for h in run(c, "keepfold_find", query="fresh idea")["hits"]]
    other = app(v, "claude-school")
    assert run(other, "keepfold_read", id=nid)["error"] == "unknown_id"
    assert nid not in json.dumps(run(other, "keepfold_find", query="fresh idea"))
    assert nid in json.dumps(
        run(app(v, FREE), "keepfold_find", query="fresh idea")
    )  # nobody else is narrowed


def test_with_several_spaces_the_page_goes_to_the_first_in_the_list(v):
    spaces.save(v, {**RULES, "apps": [{"match": "claude-work", "spaces": ["Family", "Work"]}]})
    c = app(v, CLAUDE)
    nid = run(c, "keepfold_add", kind="note", title="Quokka second idea")["id"]
    assert stamped(v, nid) == "Family" and run(c, "keepfold_read", id=nid)["id"] == nid


def test_keepfold_write_create_stamps_too_and_other_kinds_follow(v):
    c = app(v, CLAUDE)
    nid = write(c, op="create", kind="note", title="Quokka third idea")["id"]
    assert stamped(v, nid) == "Work"
    pid = run(
        c,
        "keepfold_add",
        kind="person",
        title="Aunt Mira",
        fields={"relation": "family", "private": False},
    )["id"]
    assert (
        stamped(v, pid.removeprefix("people/"), "people") == "Work"
        and run(c, "keepfold_read", id=pid)["title"] == "Aunt Mira"
    )


def test_a_page_made_by_an_app_no_rule_names_or_the_owner_gets_no_space(v):
    for c in (app(v, FREE), app(v, CLAUDE, owner=True)):
        nid = run(
            c, "keepfold_add", kind="note", title=f"Quokka plain {c.sessions.client} {c.app_clicks}"
        )["id"]
        assert stamped(v, nid) is None


def test_no_tool_input_sets_a_space(v):
    c = app(v, FREE)
    out = run(c, "keepfold_add", kind="note", title="Quokka sneaky", fields={"space": "Work"})
    assert "error" in out or stamped(v, out["id"]) is None
    assert (
        run(c, "keepfold_patch", id=LOOSE[0], op="set_field", target="space", text="Work")["error"]
        == "invalid_argument"
    )
    assert stamped(v, LOOSE[0]) is None


# ---- the catalog and a log that makes a concept ----------------------------------------------


def with_visible_area(v):
    """The area dsa.arrays is in Work, so a Work app may add a concept under it; the concept
    two-pointers (and the rest of the fixture's study pages) are in no space, so hidden."""
    v._edit_fields("area", "dsa.arrays", {"space": "Work"})


def test_a_concept_add_never_suggests_a_hidden_concept_but_still_suggests_a_visible_one(v):
    with_visible_area(v)
    c, free = app(v, CLAUDE), app(v, FREE)
    asked = {"kind": "concept", "title": "Two pointers", "parent": "dsa.arrays"}
    known = run(free, "keepfold_add", **asked)  # an app no rule names sees the whole catalog
    assert known["error"] == "duplicate_suggested" and "two-pointers" in known["did_you_mean"]
    mine = run(c, "keepfold_add", **asked)
    assert "did_you_mean" not in mine and "duplicate" not in json.dumps(mine)
    assert "two-pointers" not in json.dumps(mine).replace(
        mine["id"], ""
    )  # the title never comes back
    first = run(c, "keepfold_add", kind="concept", title="Sliding window", parent="dsa.arrays")
    again = run(c, "keepfold_add", kind="concept", title="Sliding windows", parent="dsa.arrays")
    assert again["error"] == "duplicate_suggested" and first["id"] in again["did_you_mean"]


def test_a_concept_add_does_not_resolve_a_hidden_parent_or_area(v):
    c = app(v, CLAUDE)  # dsa.arrays and arrays-basics are in no space here
    for args in ({"parent": "dsa.arrays"}, {"parent": "dsa.arrays", "areas": ["dsa.arrays"]}):
        out = run(c, "keepfold_add", kind="concept", title="Fresh concept", **args)
        gone = run(
            c,
            "keepfold_add",
            kind="concept",
            title="Fresh concept",
            parent="no.such-area",
            **{k: v for k, v in args.items() if k != "parent"},
        )
        assert out["error"] == gone["error"] and out["message"].replace("dsa.arrays", "X") == gone[
            "message"
        ].replace("no.such-area", "X")


def test_a_concept_a_log_makes_is_in_the_apps_space(v):
    with_visible_area(v)
    spaces.save(
        v, {**RULES, "apps": [*RULES["apps"], {"match": "claude-school", "spaces": ["School"]}]}
    )
    c = app(v, CLAUDE)
    out = run(
        c,
        "keepfold_log",
        kind="taught",
        payload={"concept": "Brand new idea", "parent": "dsa.arrays", "summary": "s"},
    )
    assert "error" not in out, out
    nid = "brand-new-idea"
    assert (v.root / "concepts" / f"{nid}.md").is_file() and stamped(v, nid, "concepts") == "Work"
    assert nid in json.dumps(run(c, "keepfold_find", query="brand new idea"))
    assert nid not in json.dumps(
        run(app(v, "claude-school"), "keepfold_find", query="brand new idea")
    )
    for client, owner in ((FREE, False), (CLAUDE, True)):
        other = app(v, client, owner)
        run(
            other,
            "keepfold_log",
            kind="taught",
            payload={"concept": f"Another idea {client}{owner}", "parent": "dsa.arrays"},
        )
    assert not [
        p
        for p in (v.root / "concepts").glob("another-idea-*.md")
        if "space:" in p.read_text(encoding="utf-8")
    ]


def test_a_narrowed_app_cannot_make_a_problem_through_a_log_and_a_missing_one_reads_the_same(v):
    c = app(v, CLAUDE)
    out = run(
        c,
        "keepfold_log",
        kind="problem_status",
        payload={"problem": "A brand new problem", "status": "todo"},
    )
    assert (
        out["error"] == "unknown_id"
        and not (v.root / "problems" / "a-brand-new-problem.md").exists()
    )


def test_rooms_layout_paths_read_as_their_legacy_folders():
    """A rooms vault keeps me/ and notes in room folders (`1-me/`, `8-episodes/notes/`): the me/
    exemption and a rule written as `notes` must hold for those paths too."""
    from keepfold import spaces
    from keepfold.vault import Vault

    note, me, concept = (Vault.ROOM_DIRS[k] for k in ("note", "me", "concept"))
    rules = [(spaces.key("notes"), spaces.key("School"))]
    school = frozenset({spaces.key("School")})
    assert spaces.space_of(f"{note}/a.md", None, rules) == spaces.key("School")
    assert not spaces._hidden(f"{note}/a.md", None, rules, school)
    assert not spaces._hidden(f"{me}/core.md", None, rules, school)  # me/ is never in a space
    assert spaces._hidden(f"{concept}/x.md", None, rules, school)


def test_a_raw_file_no_page_names_follows_its_folder_rules(v):
    """No owner page and no space of its own: only the folder rules say whom the file is for."""
    (v.root / "raw" / "loose.md").write_text("a loose clipping", encoding="utf-8")
    c, free = app(v, CLAUDE), app(v, FREE)
    assert run(c, "keepfold_read", id="raw/loose.md")["error"] == "unknown_id"  # in no space
    assert run(free, "keepfold_read", id="raw/loose.md")["origin"] == "you"
    spaces.save(v, {**RULES, "folders": [*RULES["folders"], {"folder": "raw", "space": "Work"}]})
    served = run(c, "keepfold_read", id="raw/loose.md")
    assert served["kind"] == "raw" and served["origin"] == "you"  # Work's rule lets it in
    other = {"match": "claude-work", "spaces": ["Family"]}
    spaces.save(v, {"folders": [{"folder": "raw", "space": "Work"}], "apps": [other]})
    assert run(c, "keepfold_read", id="raw/loose.md")["error"] == "unknown_id"
