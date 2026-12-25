"""CHAT-SORTING-3DEC steps 0, 1, 3 and 4 (keepfold.night.cards): the night's file pass
proposes Review cards for the chats it cannot file, on test_topics' synthetic tree with chat
pages in archive/chats/. Nothing in the vault changes until a click; each answer files or sets
aside exactly its chats; Not now and None leave them alone for good; Undo puts it all back."""

from datetime import datetime, timedelta

import pytest
from conftest import events, git, note
from test_app import call
from test_app import fakes as fakes
from test_topics import BASE, Dims, build_tree
from typer.testing import CliRunner

from keepfold import dashboard, review, topics, undo
from keepfold.app import server
from keepfold.cli import app as cli_app
from keepfold.events import EventLog
from keepfold.night import cards
from keepfold.night import file as night_file
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

LONG = " lorem" * 60  # over cards.TINY words
KAFKA = "d8 d8 d8 d9"  # 8 chats near no hub: a new topic
BATCH = "d9 d0 d7 d7"  # 8 chats whose centroid is a-x-1's by far: File these
AREA = f"{BASE} d0 d0 d1 d1 d2 d2"  # 0.76 to all of area A's leaves: File all under area-a
CHOOSE = f"{BASE} d0 d0 d3 d3"  # a-x-1 and b-z-1 tie: the top 3 span two areas


def chat(r, id, words, title=None, long=True, source="Gemini"):
    note(
        r,
        f"archive/chats/{id}.md",
        f'title: "{title or "Chat " + id}"\nkind: resource\nrelated: []\n',
        f"# {title or id}\n\nTimeline: [[2026-03-01]] · Source: {source} · Date: 2026-03-04\n\n"
        f"**Me:** {words}{LONG if long else ''}\n",
    )


@pytest.fixture
def vault(root):
    build_tree(root)
    for k in (1, 2):
        chat(root, f"code-{k}", "d6", source="Claude Code")
        chat(root, f"area-{k}", AREA)
        chat(root, f"choose-{k}", CHOOSE)
    chat(root, "tiny-1", "d6 d9 hi", long=False)
    chat(root, "dup-a", "d6 d6 d6 d9", "Same question")
    chat(root, "dup-b", "d6 d6 d6 d9", "Same question")
    for k in range(8):
        chat(root, f"kafka-{k}", KAFKA, f"Kafka streams part {k}")
        chat(root, f"batch-{k}", BATCH, f"Batch {k} {'abcdefgh'[k]}x")
    (root / ".gitignore").write_text(".keepfold/*\narchive/chats/\n")
    (root / ".keepfold").mkdir(exist_ok=True)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "chats")
    return root


def snap(r) -> dict:
    """The chats and topic hubs as bytes (a click's session close also stamps concept props and
    Today.md, as every Review click does)."""
    return {
        p.relative_to(r).as_posix(): p.read_bytes()
        for d in ("archive", "notes", "resources")
        for p in (r / d).rglob("*.md")
    }


def run(r):
    return night_file.file_chats(Vault(r), Dims())


def waiting(r) -> dict:
    return {
        (c["type"], c.get("area") or c.get("hub") or ""): c
        for c in cards.pending(EventLog(Vault(r)).iter_events())
    }


def hubs(r, id):
    v = Vault(r)
    return [
        h
        for h in topics._edge_targets(v.read("resource", id).fields.get("related") or [])
        if topics._hub_page(v, h)
    ]


KAFKAS = [f"kafka-{k}" for k in range(8)]
BATCHES = [f"batch-{k}" for k in range(8)]


def test_each_card_kind_is_proposed_and_nothing_in_the_vault_changes(vault):
    files = snap(vault)
    assert run(vault)["coding"] == 2
    assert snap(vault) == files
    w = waiting(vault)
    assert set(w) == {
        ("projects", ""),
        ("aside", ""),
        ("area", "area-a"),
        ("batch", "a-x-1"),
        ("new_topic", "area-a"),
        ("choose", "area-a"),
    }
    assert w[("projects", "")]["pages"] == ["code-1", "code-2"]
    assert w[("aside", "")]["pages"] == ["dup-a", "tiny-1"]  # dup-b is the kept copy
    assert w[("area", "area-a")]["pages"] == ["area-1", "area-2"]
    assert w[("batch", "a-x-1")]["pages"] == BATCHES
    t = w[("new_topic", "area-a")]
    assert (t["pages"], t["name"], t["provisional"]) == (KAFKAS, "Kafka", False)
    c = w[("choose", "area-a")]
    assert c["pages"] == ["choose-1", "choose-2"]
    assert c["rows"]["choose-1"][:2] == ["a-x-1", "b-z-1"] and len(c["rows"]["choose-1"]) == 3
    # a second run logs nothing new
    n = len(events(vault))
    run(vault)
    assert len(events(vault)) == n


def test_clusters_wait_for_regrowth_and_old_cards_leave_the_view(vault, monkeypatch):
    run(vault)
    for k in range(8, 12):
        chat(vault, f"kafka-{k}", KAFKA, f"Kafka streams part {k}")
    run(vault)  # what is left grew by 4, under REGROW: the round stands
    assert waiting(vault)[("new_topic", "area-a")]["pages"] == KAFKAS
    monkeypatch.setattr(cards, "REGROW", 4)
    run(vault)
    w = waiting(vault)
    assert len(w[("new_topic", "area-a")]["pages"]) == 12
    assert w[("batch", "a-x-1")]["pages"] == BATCHES  # the same cluster, in the new round
    later = datetime.now().astimezone() + timedelta(days=31)
    assert cards.pending(EventLog(Vault(vault)).iter_events(), later) == []


def test_names_and_linkage():
    assert cards._name(["Kafka one", "kafka two", "Other"], ["kafka", "one"]) == ("Kafka", False)
    assert cards._name(["Aa bb", "Cc dd", "Ee"], ["bb", "dd", "ee"]) == ("Bb Dd", True)
    # TINY counts script words whole (\w+ counted प्रोजेक्ट as 5)
    assert len(cards.WORD.findall("मेरा प्रोजेक्ट " * 20)) == 40
    import numpy as np

    X = np.array([[1, 0], [1, 0], [0, 1]], dtype=np.float32)
    assert sorted(map(sorted, cards.average_linkage(X, 0.719))) == [[0, 1], [2]]


def test_a_new_topic_without_a_clear_name_is_provisional(root):
    build_tree(root)
    for k in range(8):
        chat(root, f"mix-{k}", KAFKA, " ".join("ab cd ef gh ij kl mn op qr".split()[k : k + 2]))
    run(root)
    (t,) = [c for c in waiting(root).values() if c["type"] == "new_topic"]
    assert t["provisional"] is True


# ---- the owner's click --------------------------------------------------------------------


@pytest.fixture
def app(vault):
    run(vault)
    srv, a = server.make_server(vault)
    import threading

    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield a
    srv.shutdown()
    srv.server_close()


def click(app, card, **body):
    status, js, _, _ = call(app, "POST", "/api/review/chats", {"pid": card["pid"], **body})
    assert status == 200, js
    return js


def answer_change(r) -> dict:
    return [
        e
        for e in events(r)
        if e["kind"] == "change" and e["payload"]["change"].get("id") == cards.CHANGE_ID
    ][-1]


def test_the_review_shows_the_cards_one_choose_batch_at_a_time(app, vault):
    _, js, _, _ = call(app, "GET", "/api/review")
    shown = js["chats"]
    assert [c["type"] for c in shown] == [
        "projects",
        "aside",
        "area",
        "batch",
        "new_topic",
        "choose",
    ]
    choose = shown[-1]
    assert [r["title"] for r in choose["rows"]] == ["Chat choose-1", "Chat choose-2"]
    assert [h["title"] for h in choose["rows"][0]["hubs"]][:2] == ["A X one", "B Z one"]
    assert shown[2]["area"] == {"id": "area-a", "title": "Area A"}
    assert js["more"] >= len(shown)
    assert call(app, "POST", "/api/review/chats", {"pid": "0" * 16, "answer": "yes"})[0] == 404
    assert call(app, "POST", "/api/review/chats", {"pid": choose["pid"], "answer": "x"})[0] == 400


def test_yes_files_exactly_the_listed_chats(app, vault):
    w = waiting(vault)
    files = snap(vault)
    click(app, w[("area", "area-a")], answer="yes")
    assert hubs(vault, "area-1") == hubs(vault, "area-2") == ["area-a"]
    click(app, w[("batch", "a-x-1")], answer="yes")
    assert all(hubs(vault, p) == ["a-x-1"] for p in BATCHES)
    click(app, w[("new_topic", "area-a")], answer="yes")
    t = Vault(vault).read("note", "kafka")
    assert t.fields["tags"] == ["topic"] and t.fields["related"] == ["[[area-a]]"]
    assert all(hubs(vault, p) == ["kafka"] for p in KAFKAS)
    click(
        app, w[("choose", "area-a")], answer="yes", picks={"choose-1": "b-z-1", "choose-2": "none"}
    )
    assert hubs(vault, "choose-1") == ["b-z-1"] and hubs(vault, "choose-2") == []
    filed = {*BATCHES, *KAFKAS, "area-1", "area-2", "choose-1"}
    changed = {k for k in set(files) | set(snap(vault)) if files.get(k) != snap(vault).get(k)}
    assert {k.rsplit("/", 1)[-1][:-3] for k in changed if k.startswith("archive/")} == filed
    e = [x for x in events(vault) if (x.get("payload") or {}).get("kind") == "filed"]
    assert {it["how"] for x in e for it in x["payload"]["items"]} == {"proposal"}
    assert all(undo._approved(x) for x in e)  # Undo last night never takes them
    assert review.ledger(events(vault))[cards.PRODUCER]["accept"] == 4
    left = set(waiting(vault))
    assert ("choose", "area-a") not in left and ("area", "area-a") not in left
    run(vault)  # the pass leaves choose-2 alone and offers none of them again
    assert hubs(vault, "choose-2") == []
    assert not {p for c in waiting(vault).values() for p in c["pages"]} & (filed | {"choose-2"})


def test_projects_create_and_rename_then_the_pass_files_new_sessions(app, vault):
    w = waiting(vault)
    click(app, w[("projects", "")], answer="yes", name="Code work")
    assert hubs(vault, "code-1") == hubs(vault, "code-2") == ["code-work"]
    assert Vault(vault).read("note", "code-work").fields["title"] == "Code work"
    chat(vault, "code-3", "d6", source="Gemini CLI")
    run(vault)
    assert hubs(vault, "code-3") == ["code-work"]
    assert ("projects", "") not in waiting(vault)


def test_set_aside_leaves_the_ring_and_the_pass(app, vault):
    w = waiting(vault)
    files = snap(vault)
    click(app, w[("aside", "")], answer="yes")
    assert snap(vault) == files  # nothing moved or deleted
    assert answer_change(vault)["payload"]["change"]["aside"] == ["dup-a", "tiny-1"]
    run(vault)
    assert ("aside", "") not in waiting(vault) and hubs(vault, "tiny-1") == []
    assert {"dup-a", "tiny-1"} <= night_file.left_alone(events(vault), _NoLedger(), set())
    data = dashboard.build_data(Vault(vault), now=datetime.now())
    lobe = {p["id"]: p["cluster"] for p in data["pages"]}
    assert lobe["tiny-1"] == dashboard.UNFILED and lobe["dup-b"] == "chats"


class _NoLedger:
    def items(self, p):
        return []


def test_not_now_leaves_the_chats_alone_for_good(app, vault):
    w = waiting(vault)
    files = snap(vault)
    click(app, w[("new_topic", "area-a")], answer="no")
    click(app, w[("area", "area-a")], answer="no")
    assert snap(vault) == files
    assert review.ledger(events(vault))[cards.PRODUCER]["reject"] == 2
    run(vault)
    pages = {p for c in waiting(vault).values() for p in c["pages"]}
    assert not pages & {*KAFKAS, "area-1", "area-2"}
    assert hubs(vault, "area-1") == []


def test_undo_restores_the_vault_and_the_card(app, vault, monkeypatch):
    w = waiting(vault)
    files = snap(vault)
    click(app, w[("new_topic", "area-a")], answer="yes")
    assert (vault / "notes/kafka.md").read_text(encoding="utf-8") != ""
    sid = answer_change(vault)["session"]
    monkeypatch.chdir(vault)
    r = CliRunner().invoke(cli_app, ["undo", sid, "--vault", str(vault)])
    assert r.exit_code == 0, r.output
    assert snap(vault) == files  # the hub gone, the archive chats back byte for byte
    assert ("new_topic", "area-a") in waiting(vault)


def test_the_fold_undo_restores_one_filing(app, vault):
    w = waiting(vault)
    files = snap(vault)
    click(app, w[("batch", "a-x-1")], answer="yes")
    [e] = [x for x in events(vault) if (x.get("payload") or {}).get("kind") == "filed"]
    assert undo.undo_event(Vault(vault), e["id"])["undone"] == 8
    assert snap(vault) == files


def test_a_paused_producer_shows_no_cards(app, vault, monkeypatch):
    real = review.ledger

    def paused(*a, **k):
        out = real(*a, **k)
        out[cards.PRODUCER] = {**out[cards.PRODUCER], "paused": True}
        return out

    monkeypatch.setattr(review, "ledger", paused)
    _, js, _, _ = call(app, "GET", "/api/review")
    assert js["chats"] == []
    card = waiting(vault)[("aside", "")]
    assert call(app, "POST", "/api/review/chats", {"pid": card["pid"], "answer": "yes"})[0] == 404


def test_a_hub_on_a_page_keeps_it_out_of_a_click(app, vault):
    """A chat filed by hand after the card was made is not moved by the click."""
    topics.place(Vault(vault), "area-1", ["a-y-1"])
    click(app, waiting(vault)[("area", "area-a")], answer="yes")
    assert hubs(vault, "area-1") == ["a-y-1"] and hubs(vault, "area-2") == ["area-a"]


def test_a_rename_needs_a_letter(app, vault):
    card = waiting(vault)[("projects", "")]
    assert (
        call(
            app, "POST", "/api/review/chats", {"pid": card["pid"], "answer": "yes", "name": "  !! "}
        )[0]
        == 400
    )


# ---- "File all suggested" ------------------------------------------------------------------


def test_file_all_files_the_topic_cards_like_single_clicks_and_one_undo_takes_them_back(app, vault):
    files = snap(vault)
    _, js, _, _ = call(app, "GET", "/api/review")
    assert {c["group"] for c in js["chats"]} == {
        "tidy"
    }  # the filing suggestions are the tidy group
    # the interview question is an about-you card but no chore, so `more` leaves it out
    assert js["groups"]["tidy"] == len(js["chats"])
    assert js["groups"]["about_you"] - len(js["interview"]) == js["more"] - len(js["chats"])
    status, js, _, _ = call(app, "POST", "/api/review/chats/file-all", {})
    assert js == {"ok": True}
    _, js, _, _ = call(app, "GET", "/api/review")
    assert status == 200, js
    # area and batch (a topic that exists) are filed; the cards that need a name, a choice or a
    # set-aside stay for their own click
    assert hubs(vault, "area-1") == hubs(vault, "area-2") == ["area-a"]
    assert all(hubs(vault, p) == ["a-x-1"] for p in BATCHES)
    assert all(hubs(vault, p) == [] for p in (*KAFKAS, "choose-1", "tiny-1", "code-1"))
    assert {c["type"] for c in js["chats"]} == {"projects", "aside", "new_topic", "choose"}
    e = [x for x in events(vault) if (x.get("payload") or {}).get("kind") == "filed"]
    assert {it["how"] for x in e for it in x["payload"]["items"]} == {"proposal"}  # as a single Yes
    assert all(undo._approved(x) for x in e)
    assert review.ledger(events(vault))[cards.PRODUCER]["accept"] == 1  # one click, one verdict
    assert call(app, "POST", "/api/review/chats/file-all", {})[0] == 404  # nothing left to batch
    # one Undo (the toast's, the Saves list's) takes the whole batch back, cards included
    d = app.receipts()
    (r,) = [x for x in d["receipts"] if x["toast"]]
    assert call(app, "POST", "/api/receipts/undo", {"events": r["events"]})[0] == 200
    assert snap(vault) == files
    assert {("area", "area-a"), ("batch", "a-x-1")} <= set(waiting(vault))


def test_file_all_files_nothing_while_the_producer_is_paused(app, vault, monkeypatch):
    real = review.ledger

    def paused(*a, **k):
        out = real(*a, **k)
        out[cards.PRODUCER] = {**out[cards.PRODUCER], "paused": True}
        return out

    monkeypatch.setattr(review, "ledger", paused)
    files = snap(vault)
    assert call(app, "POST", "/api/review/chats/file-all", {})[0] == 404
    assert snap(vault) == files
