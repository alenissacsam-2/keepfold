"""D8 §6.3 and §12.5, D19 §4.1 and §5 (N4): Undo as a fold over events. One item, one event and a
whole night undo to the page's bytes; a hand edit in between is left and its row turns owner;
a second Undo does nothing; guesses, retired copies and touches have their inverses; git is
never needed; and 200 seeded interleavings of night items, MCP writes, hook tags, imports and
hand edits undo random subsets with git on and off."""

import random
from datetime import UTC, datetime, timedelta

import pytest
from conftest import events, git, note
from test_app import app as app  # noqa: F401 (fixture: a served App)
from test_app import call
from test_app import fakes as fakes  # noqa: F401 (fixture: nothing real runs or opens)
from test_app import vault as vault  # noqa: F401 (fixture)
from test_night_record import HUBS, NIGHT, build, snap

from keepfold import tonight, topics, undo
from keepfold.events import EventLog, live
from keepfold.night import ledger, record
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

MORNING = NIGHT + timedelta(hours=9)  # 08:30 local on the 28th: "last night" is the 27th
SID = "s_" + "0" * 26


def night_ids(r) -> list[str]:
    return [e["id"] for e in events(r) if e.get("source") == "night"]


def states(v, pass_) -> dict:
    led = ledger.Ledger(v)
    try:
        return {r["item"]: r["state"] for r in led.items(pass_)}
    finally:
        led.close()


def a_night(v):
    """Three night events: a filing of two chats, a linking, a filing of a resource."""
    record.file(v, "file", [("chat-0", ["hub-a"]), ("chat-1", ["hub-b", "hub-c"])], now=NIGHT)
    record.link(v, "extract", [("chat-0", ["two-pointers"])], now=NIGHT)
    record.file(v, "file", [("res-0", ["hub-a"])], now=NIGHT + timedelta(minutes=5))


def test_one_item_one_event_and_a_whole_night_undo_to_the_bytes(tmp_path):
    v = build(tmp_path)
    s0 = snap(tmp_path)
    a_night(v)
    filed, linked, res = night_ids(tmp_path)
    assert undo.undo_event(v, filed, "chat-1", now=MORNING) == {"undone": 1}
    s1 = snap(tmp_path)
    for f in ("archive/chats/chat-1.md", "notes/hub-b.md", "notes/hub-c.md"):
        assert s1[f] == s0[f], f  # hub-b's conversation list was started by the filing
    assert s1["archive/chats/chat-0.md"] != s0["archive/chats/chat-0.md"]
    assert undo.undo_event(v, linked, now=MORNING) == {"undone": 1}
    assert "covers: []" in (tmp_path / "archive/chats/chat-0.md").read_text("utf-8")
    assert undo.undo_night(v, now=MORNING) == {"undone": 2}  # chat-0 and res-0
    assert snap(tmp_path) == s0  # git off, chats in archive/chats/
    assert {e["ref"] for e in events(tmp_path) if e["kind"] == "void"} == {filed, linked, res}
    assert states(v, "file") == {"chat-0": "owner", "chat-1": "owner", "res-0": "owner"}
    assert states(v, "extract") == {"chat-0": "owner"}
    n = len(events(tmp_path))
    assert undo.undo_night(v, now=MORNING) == {}  # a second Undo is a no-op
    assert undo.undo_event(v, filed, "chat-1", now=MORNING) == {}
    assert len(events(tmp_path)) == n and snap(tmp_path) == s0


def test_a_hand_edit_in_between_is_left_as_made_and_turns_owner(tmp_path):
    v = build(tmp_path)
    s0 = snap(tmp_path)
    record.file(v, "file", [("chat-0", ["hub-a"]), ("chat-1", ["hub-b"])], now=NIGHT)
    p = tmp_path / "archive/chats/chat-1.md"
    p.write_bytes(p.read_bytes() + b"My own line.\n")  # a hand edit, test only
    edited = p.read_bytes()
    [ev] = night_ids(tmp_path)
    assert [r["in_effect"] for r in undo.from_page(v, "chat-1")] == [False]
    assert undo.in_effect(next(e for e in events(tmp_path) if e["id"] == ev), v)  # chat-0 is
    assert undo.undo_night(v, now=MORNING) == {"undone": 1, "kept": 1}
    assert p.read_bytes() == edited
    assert (tmp_path / "archive/chats/chat-0.md").read_bytes() == s0["archive/chats/chat-0.md"]
    assert "[[chat-1|" in (tmp_path / "notes/hub-b.md").read_text("utf-8")  # left as filed
    assert states(v, "file") == {"chat-0": "owner", "chat-1": "owner"}
    assert not undo.in_effect(next(e for e in events(tmp_path) if e["id"] == ev), v)


def test_a_page_moved_by_hand_stays_where_its_owner_put_it(tmp_path):
    v = build(tmp_path)
    record.file(v, "file", [("chat-0", ["hub-a"])], now=NIGHT)
    topics.place(v, "chat-0", ["hub-b"])  # the owner moves it
    moved = snap(tmp_path)
    assert undo.undo_night(v, now=MORNING) == {"kept": 1}
    assert snap(tmp_path) == moved


def test_proposals_and_approved_filings_stay_out_of_undo_last_night(tmp_path):
    v = build(tmp_path)
    record.propose(
        v,
        "extract",
        {
            "pid": "ab12cd34ef56ab78",
            "type": "topic",
            "title": "T",
            "sources": ["chat-0"],
            "why": "w",
        },
        now=NIGHT,
    )
    record.file(v, "file", [("chat-0", ["hub-a"])], how="proposal", now=NIGHT)
    s1, n = snap(tmp_path), len(events(tmp_path))
    assert undo.undo_night(v, now=MORNING) == {}
    assert snap(tmp_path) == s1 and len(events(tmp_path)) == n


def me(r, body):
    note(r, "me/preferences.md", 'title: "Preferences"\n', f"# Preferences\n\n{body}")


def change(v, **c):
    return EventLog(v).append(
        session=SID,
        kind="change",
        source="self",
        fields={
            "payload": {
                "note": "patched",
                "change": {"tool": "patch", "id": "preferences", "kind": "me", **c},
            }
        },
    )


def test_a_guess_goes_to_not_me_unless_the_owner_confirmed_it(tmp_path):
    v = build(tmp_path)
    me(tmp_path, "## Style\n- Likes dark mode ^c-aaaaa\n- Uses tabs ^c-bbbbb\n")
    a = change(v, op="append_to_section", target="Style", claim="c-aaaaa", tier="agent")
    b = change(v, op="append_to_section", target="Style", claim="c-bbbbb", tier="agent")
    EventLog(v).append(
        session=SID,
        kind="log",
        source="self",
        fields={
            "payload": {
                "kind": "reconfirm",
                "claim": "c-bbbbb",
                "verdict": "yes",
                "confirm": "clicked",
            }
        },
    )
    assert undo.in_effect(a, v) and not undo.in_effect(b, v)
    assert undo.undo_event(v, a["id"], now=MORNING) == {"undone": 1}
    text = (tmp_path / "me/preferences.md").read_text("utf-8")
    assert (
        "^c-aaaaa" not in text
        and "## Not me\n- Likes dark mode (rejected 2026-11-28)" in text.replace("\r\n", "\n")
    )
    assert undo.undo_event(v, b["id"], now=MORNING) == {"kept": 1}
    assert "- Uses tabs ^c-bbbbb" in text
    voids = {e["ref"] for e in events(tmp_path) if e["kind"] == "void"}
    assert voids == {a["id"]}
    assert undo.undo_event(v, a["id"], now=MORNING) == {}  # a second Undo


def test_a_retired_copy_comes_back_and_a_re_added_one_stays(tmp_path):
    v = build(tmp_path)
    me(
        tmp_path,
        "## Style\n- Uses tabs ^c-bbbbb\n\n## Past\n"
        "- Likes dark mode (until 2026-11-20) ^c-aaaaa\n- Old line (until 2026-11-20) ^c-ccccc\n",
    )
    a = change(v, op="retire", target="c-aaaaa", claim="c-aaaaa")
    c = change(v, op="retire", target="c-ccccc", claim="c-ccccc")
    assert undo.undo_event(v, a["id"], now=MORNING) == {"undone": 1}
    text = (tmp_path / "me/preferences.md").read_text("utf-8").replace("\r\n", "\n")
    assert "- Uses tabs ^c-bbbbb\n- Likes dark mode ^c-aaaaa\n" in text
    assert "(until 2026-11-20) ^c-aaaaa" not in text
    # the owner re-added c-ccccc's words as a new live line: the retirement is no longer in effect
    me(
        tmp_path,
        "## Style\n- Old line ^c-eeeee\n\n## Past\n- Old line (until 2026-11-20) ^c-ccccc\n",
    )
    assert undo.undo_event(v, c["id"], now=MORNING) == {"kept": 1}


@pytest.mark.parametrize("op", ["guess", "retire"])
def test_a_crash_between_the_page_edit_and_the_void_is_finished_on_redo(tmp_path, monkeypatch, op):
    v = build(tmp_path)
    if op == "guess":
        me(tmp_path, "## Style\n- Likes dark mode ^c-aaaaa\n")
        a = change(v, op="append_to_section", target="Style", claim="c-aaaaa", tier="agent")
    else:
        me(
            tmp_path,
            "## Style\n- Uses tabs ^c-bbbbb\n\n## Past\n"
            "- Likes dark mode (until 2026-11-20) ^c-aaaaa\n",
        )
        a = change(v, op="retire", target="c-aaaaa", claim="c-aaaaa")
    real = undo.void_event

    def crash(*args, **kw):
        raise KeyboardInterrupt  # the process dies after the page edit, before the void

    monkeypatch.setattr(undo, "void_event", crash)
    with pytest.raises(KeyboardInterrupt):
        undo.undo_event(v, a["id"], now=MORNING)
    p = tmp_path / "me/preferences.md"
    edited = p.read_bytes()
    assert b"^c-aaaaa" not in edited if op == "guess" else b"(until" not in edited
    assert not undo.in_effect(a, v)  # the page shows the inverse; the event is still live
    monkeypatch.setattr(undo, "void_event", real)
    assert undo.undo_event(v, a["id"], now=MORNING + timedelta(days=1)) == {"undone": 1}
    assert p.read_bytes() == edited  # no second edit (nor a second Not me line)
    assert [e["ref"] for e in events(tmp_path) if e["kind"] == "void"] == [a["id"]]
    n = len(events(tmp_path))
    assert undo.undo_event(v, a["id"], now=MORNING) == {} and len(events(tmp_path)) == n


def test_pages_without_related_covers_or_a_timeline_come_back_to_their_bytes(tmp_path):
    v = build(tmp_path)
    note(tmp_path, "notes/loose.md", 'title: "Loose"\nkind: note\n', "# Loose\n\nSome text.")
    note(
        tmp_path,
        "resources/bare.md",
        'title: "Bare"\nkind: resource\n',
        "# Bare\nTimeline: [[2026-03-01]] · Date: 2026-03-03\n\nWords.",
    )
    note(tmp_path, "notes/top.md", 'title: "Top"\nkind: note\n', "No heading here.")
    s0 = snap(tmp_path)
    record.file(
        v,
        "file",
        [("loose", ["hub-a"]), ("bare", ["hub-b", "hub-c"]), ("top", ["hub-a"])],
        now=NIGHT,
    )
    record.link(v, "extract", [("loose", ["two-pointers"]), ("bare", ["arrays"])], now=NIGHT)
    record.link(v, "extract", [("loose", ["graphs"])], now=NIGHT + timedelta(minutes=1))
    filed, link1, link2 = night_ids(tmp_path)
    assert "related:" in (tmp_path / "notes/loose.md").read_text("utf-8")
    for eid in (filed, link1, link2):  # oldest first, against the usual order
        undo.undo_event(v, eid, now=MORNING)
    assert snap(tmp_path) == s0


def test_a_touch_is_voided(tmp_path):
    v = build(tmp_path)
    t = EventLog(v).append(
        session="import",
        kind="log",
        source="night",
        fields={"payload": {"kind": "touch", "ids": ["two-pointers"]}},
        now=NIGHT,
    )
    assert undo.undo_night(v, now=MORNING) == {"undone": 1}
    assert [e["ref"] for e in events(tmp_path) if e["kind"] == "void"] == [t["id"]]


def test_tonight_has_the_night_shift_row(tmp_path):
    v = build(tmp_path)
    a_night(v)
    row = tonight.night(v, list(EventLog(v).iter_events()), MORNING)
    assert (row["title"], row["undo"], row["day"]) == (
        "Night shift",
        "Undo last night",
        "2026-11-27",
    )
    assert [(e["kind"], e["n"], e["in_effect"]) for e in row["events"]] == [
        ("filed", 1, 1),
        ("linked", 1, 1),
        ("filed", 2, 2),
    ]  # newest first
    undo.undo_night(v, now=MORNING)
    row = tonight.night(v, list(EventLog(v).iter_events()), MORNING)
    assert row["events"] == []  # voided: gone from the fold
    assert tonight.view(v, list(EventLog(v).iter_events()), MORNING)["night"] == row


def test_the_routes_undo_last_night_and_fold_by_page(app, vault):  # noqa: F811
    v = build(vault)
    yesterday = datetime.now(UTC) - timedelta(days=1)
    record.file(v, "file", [("chat-0", ["hub-a"])], now=yesterday)
    st, js, _, _ = call(app, "GET", "/api/page/from?id=chat-0")
    assert st == 200 and js["id"] == "chat-0"
    assert [(r["kind"], r["hubs"], r["in_effect"]) for r in js["rows"]] == [
        ("filed", ["hub-a"], True)
    ]
    assert call(app, "GET", "/api/page/from")[1] == {"id": None, "rows": []}
    st, js, _, _ = call(app, "POST", "/api/night/undo", {})
    assert st == 200 and js == {"ok": True, "undone": 1, "kept": 0}
    st, js, _, _ = call(app, "POST", "/api/night/undo", {})
    assert js == {"ok": True, "undone": 0, "kept": 0}
    assert call(app, "GET", "/api/page/from?id=chat-0")[1]["rows"] == []  # voided
    st, _, _, _ = call(app, "POST", "/api/night/undo", {"page": "chat-0"})
    assert st == 400


# ---- 200 seeds ----------------------------------------------------------------------------

CONCEPTS = ("two-pointers", "arrays", "graphs")


def _mcp(v, rnd, rel):
    v._mutate(v.root / rel, lambda t: t + f"MCP line {rnd.randrange(999)}.\n")
    EventLog(v).append(
        session="cli",
        kind="change",
        source="self",
        fields={
            "payload": {"note": "patched", "change": {"tool": "patch", "id": rel, "kind": "note"}}
        },
    )


def _import(v, rnd, k):
    v.create_note(
        "resource",
        f"chat-new-{k}",
        {"title": f"New {k}", "kind": "resource", "covers": [], "related": []},
        f"# New {k}\n\n**Me:** hi\n",
        folder="archive/chats",
    )
    EventLog(v).append(
        session="import",
        kind="log",
        source="imported",
        fields={
            "payload": {
                "kind": "chat_saved",
                "source": "gemini",
                "chat_id": f"c{k}",
                "pages": [f"chat-new-{k}"],
            }
        },
    )


def _tag(v, rnd):
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "touch", "ids": [rnd.choice(CONCEPTS)]}},
    )


def _items_of(r):
    return [
        (e, it)
        for e in events(r)
        if e.get("source") == "night"
        for it in e["payload"].get("items", [])
    ]


@pytest.mark.slow
@pytest.mark.parametrize("seed", range(200))
def test_seeded_interleavings_undo_to_the_bytes(tmp_path, seed):
    rnd = random.Random(seed)
    v = build(tmp_path, n=3)
    # with no related or covers key: a note with no Timeline, a resource with one
    note(tmp_path, "notes/loose.md", 'title: "Loose"\nkind: note\n', "# Loose\n\nSome text.")
    note(
        tmp_path,
        "resources/bare.md",
        'title: "Bare"\nkind: resource\n',
        "# Bare\nTimeline: [[2026-03-01]] · Date: 2026-03-03\n\nWords.",
    )
    pages = {
        "chat-0": "archive/chats/chat-0.md",
        "chat-1": "archive/chats/chat-1.md",
        "chat-2": "archive/chats/chat-2.md",
        "res-0": "resources/res-0.md",
        "loose": "notes/loose.md",
        "bare": "resources/bare.md",
    }
    git_on = seed % 2 == 0
    if git_on:
        (tmp_path / ".gitignore").write_text(".keepfold/*\n")
        git(tmp_path, "init", "-q")
    k = 0
    for _ in range(rnd.randint(0, 2)):  # before the night: imports, MCP writes, hook tags
        op = rnd.choice(("import", "mcp", "tag"))
        if op == "import":
            _import(v, rnd, k := k + 1)
        elif op == "mcp":
            _mcp(v, rnd, rnd.choice(list(pages.values())))
        else:
            _tag(v, rnd)
    if git_on:
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-q", "-m", "s0")
    s0 = snap(tmp_path)

    unfiled = list(pages)  # the file pass files a page once (an owner's page never again)
    for m in range(rnd.randint(1, 3)):  # the night
        when = NIGHT + timedelta(minutes=m)
        if unfiled and rnd.random() < 0.6:
            chosen = rnd.sample(unfiled, min(len(unfiled), rnd.randint(1, 2)))
            record.file(
                v, "file", [(p, rnd.sample(HUBS, rnd.randint(1, 2))) for p in chosen], now=when
            )
            unfiled = [p for p in unfiled if p not in chosen]
        else:
            record.link(
                v,
                "extract",
                [
                    (p, rnd.sample(CONCEPTS, rnd.randint(1, 2)))
                    for p in rnd.sample(list(pages), rnd.randint(1, 2))
                ],
                now=when,
            )

    edited: set[str] = set()  # after the night: hand edits, MCP writes, tags, imports
    for _ in range(rnd.randint(0, 3)):
        op = rnd.choice(("hand", "mcp", "tag", "import"))
        rel = rnd.choice([*pages.values(), *(f"notes/{h}.md" for h in HUBS)])
        if op == "hand":
            p = tmp_path / rel
            p.write_bytes(p.read_bytes() + b"Hand line.\n")  # a plain file write, test only
            edited.add(rel)
        elif op == "mcp":
            _mcp(v, rnd, rel)
            edited.add(rel)
        elif op == "tag":
            _tag(v, rnd)
        else:
            _import(v, rnd, k := k + 1)
    s1 = snap(tmp_path)

    night = night_ids(tmp_path)
    if rnd.random() < 0.3:
        calls = [("night", None, None)]
        whole = set(night)
    else:
        whole = set(rnd.sample(night, rnd.randint(0, len(night))))
        calls = [("event", e, None) for e in whole]
        for e, it in _items_of(tmp_path):  # and some single items of the others
            if e["id"] not in whole and rnd.random() < 0.4:
                calls.append(("event", e["id"], it["page"]))
        rnd.shuffle(calls)

    def run():
        for what, eid, page in calls:
            if what == "night":
                undo.undo_night(v, now=MORNING)
            else:
                undo.undo_event(v, eid, page, now=MORNING)

    run()
    after, log = snap(tmp_path), events(tmp_path)
    run()  # a second Undo is a no-op
    assert snap(tmp_path) == after and events(tmp_path) == log

    undone = {
        (e["id"], it["page"])
        for e, it in _items_of(tmp_path)  # kept ones are not
        if (e["id"] in whole or ("event", e["id"], it["page"]) in calls)
        and pages.get(it["page"]) not in edited
    }
    items = _items_of(tmp_path)
    for name, rel in pages.items():
        mine = [(e["id"], it["page"]) for e, it in items if it["page"] == name]
        if rel in edited:
            assert after[rel] == s1[rel], rel  # hand edits win: Undo never touched it
            assert b"Hand line." in after[rel] or b"MCP line" in after[rel]
        elif all(x in undone for x in mine):
            assert after[rel] == s0[rel], rel  # untouched: back to its exact bytes
    for h in HUBS:
        rel = f"notes/{h}.md"
        mine = [
            (e["id"], it["page"])
            for e, it in items
            if e["payload"]["kind"] == "filed" and h in it["hubs"] + it["prev"]
        ]
        if rel in edited:
            assert after[rel].count(b"Hand line.") + after[rel].count(b"MCP line") >= 1
        elif all(x in undone for x in mine):
            assert after[rel] == s0[rel], rel
    for rel in set(s1) - set(s0):
        assert after[rel] == s1[rel]  # pages imported after the night are not Undo's

    for e, it in items:  # every item of an undone event is the owner's now
        if e["id"] in whole:
            assert states(v, e["key"].split(":")[1])[it["page"]] == "owner"

    # the fold equals a fold of the log minus the voided events
    full = list(EventLog(v).iter_events())
    minus = live(full)
    a, b = undo.Fold(v, full), undo.Fold(v, minus)
    for e in minus:
        if e.get("source") == "night":
            assert a.live_items(e) == b.live_items(e) and a.in_effect(e) == b.in_effect(e)
    assert tonight.night(v, full, MORNING) == tonight.night(v, minus, MORNING)

    if git_on and not edited and whole == set(night):  # all undone: git sees no page change
        changed = git(tmp_path, "status", "--porcelain").splitlines()
        assert all(
            " events/" in ln or "chat-new-" in ln or ln.endswith(" events/") for ln in changed
        ), changed


def test_a_vault_for_the_seeds_needs_no_git(tmp_path):
    assert not (tmp_path / ".git").exists()
    v = build(tmp_path)
    record.file(v, "file", [("chat-0", ["hub-a"])], now=NIGHT)
    assert undo.undo_night(Vault(tmp_path), now=MORNING) == {"undone": 1}
