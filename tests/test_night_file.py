"""D8 §5.2 / §12.3 (N5): the night's file pass, sure band only, on test_topics' synthetic tree.
A sure chat is filed under one hub through a keyed `filed` event holding `prev`; unsure and
below-floor chats only count; a chat the owner unfiled or undid is never filed again; private
pages are refused; coding sessions go under the Projects hub; no embedder in memory, no work."""

import types
from datetime import datetime

import numpy as np
import pytest
from conftest import events
from test_brainmap import _arr, _nn, _spacings
from test_topics import BASE, Dims, hub, index, page
from test_topics import vault as vault  # noqa: F401 (fixture: 12 hubs, loose-0, loose-mix)

from keepfold import chat_import, dashboard, semantic, topics, undo
from keepfold.night import file as night_file
from keepfold.night import ledger
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

NIGHT = datetime(2026, 11, 27, 23, 30).astimezone()


def snap(r) -> dict:
    """Every file outside events/, .keepfold/ and .git, as bytes."""
    return {
        p.relative_to(r).as_posix(): p.read_bytes()
        for p in r.rglob("*")
        if p.is_file() and p.relative_to(r).parts[0] not in ("events", ".keepfold", ".git")
    }


def filed(r) -> list[dict]:
    return [e for e in events(r) if (e.get("payload") or {}).get("kind") == "filed"]


def run(r, **kw):
    return night_file.file_chats(Vault(r), Dims(), now=NIGHT, **kw)


def hubs(r, id):
    v = Vault(r)
    return [
        h
        for h in topics._edge_targets(v.read("resource", id).fields.get("related") or [])
        if topics._hub_page(v, h)
    ]


def coding(r, id, title="proj: fix the build"):
    """A chat_import coding-session summary."""
    from conftest import note

    note(
        r,
        f"resources/{id}.md",
        f'title: "{title}"\nkind: resource\nrelated: []\n',
        f"# {title}\n\nTimeline: [[2026-03-01]] · Source: Claude Code · Date: 2026-03-04\n\n"
        "Coding session in proj on 2026-03-04: 2 requests, 1 file changed, no commits.\n",
    )


@pytest.fixture
def chats(vault):  # noqa: F811
    """Beside loose-0 (sure under a-x-1) and loose-mix (two leaves tie: unsure): an unsure
    chat (0.79), one below the floor and a private chat that would be sure."""
    page(vault, "loose-unsure", "d0 d0 d0 d9 d9")
    page(vault, "loose-below", "d8")
    page(vault, "loose-private", f"{BASE} d0", private=True)
    return vault


# ---- the bands ----------------------------------------------------------------------------


def test_sure_is_filed_with_prev_and_the_rest_only_counts(chats):
    r = chats
    before = (r / "resources/loose-0.md").read_text(encoding="utf-8")
    n = run(r)
    assert n == {"done": 1, "unsure": 2, "below": 1, "left": 2}
    [e] = filed(r)
    assert (e["source"], e["session"], e["kind"]) == ("night", "import", "log")
    assert e["key"].startswith("night:file:")
    [it] = e["payload"]["items"]
    assert {k: it[k] for k in ("page", "hubs", "prev", "how")} == {
        "page": "loose-0",
        "hubs": ["a-x-1"],
        "prev": [],
        "how": "sure",
    }
    assert hubs(r, "loose-0") == ["a-x-1"]
    assert "[[loose-0|" in (r / "notes/a-x-1.md").read_text(encoding="utf-8")
    for p in ("loose-mix", "loose-unsure", "loose-below"):
        assert hubs(r, p) == []
    after = (r / "resources/loose-0.md").read_text(encoding="utf-8")
    assert "Topics: [[a-x-1]]" in after
    # a re-import still updates: the import's hash leaves the Topics line out
    assert chat_import._hash(Vault(r).read("resource", "loose-0").body) == chat_import._hash(
        before.split("---\n", 2)[2]
    )
    led = ledger.Ledger(Vault(r))
    try:
        assert led.get("file", "loose-0")["state"] == "done"
    finally:
        led.close()


def test_the_band_rule():
    att = topics.Attach
    assert night_file.band(att("x", 0.85, [], [("x", 0.85), ("y", 0.83)])) == ("sure", "x")
    assert night_file.band(att(None, 0.85, [], [("x", 0.85), ("y", 0.84)]))[0] == "unsure"
    assert night_file.band(att(None, 0.79, [], [("x", 0.79)])) == ("unsure", None)
    assert night_file.band(att(None, 0.70, [], [("x", 0.70)])) == ("below", None)
    assert night_file.band(att(None, 0.95, [], [(topics.ROOT, 0.95)]))[0] == "unsure"
    assert night_file.band(att(None, 0.0, [], [])) == ("below", None)


def test_a_private_chat_is_refused(chats):
    run(chats)
    assert "loose-private" not in {it["page"] for e in filed(chats) for it in e["payload"]["items"]}
    assert "loose-private" not in (chats / "notes/a-x-1.md").read_text(encoding="utf-8")
    assert "Topics:" not in (chats / "resources/loose-private.md").read_text(encoding="utf-8")


# ---- idempotency --------------------------------------------------------------------------


def test_a_second_run_adds_no_event_and_no_byte(chats):
    run(chats)
    n_ev, files = len(events(chats)), snap(chats)
    led = (chats / ledger.PATH).read_bytes()
    assert run(chats) == {"unsure": 2, "below": 1, "left": 2}
    assert len(events(chats)) == n_ev and snap(chats) == files
    assert (chats / ledger.PATH).read_bytes() == led


# ---- the owner's choices stand ------------------------------------------------------------


def test_undo_restores_prev_and_the_chat_is_never_filed_again(chats):
    r = chats
    files = snap(r)
    run(r)
    [e] = filed(r)
    assert undo.undo_event(Vault(r), e["id"], "loose-0", now=NIGHT) == {"undone": 1}
    assert snap(r) == files  # the page and the hub as before, byte for byte
    n_ev = len(events(r))
    assert "done" not in run(r)
    assert len(events(r)) == n_ev and snap(r) == files
    # a fresh ledger (rebuilt from the events) still leaves it alone
    (r / ledger.PATH).unlink()
    assert "done" not in run(r) and snap(r) == files


def test_a_chat_unfiled_by_hand_is_never_filed_again(chats):
    r = chats
    run(r)
    topics.place(Vault(r), "loose-0", [])
    files, n_ev = snap(r), len(events(r))
    assert "done" not in run(r)
    assert hubs(r, "loose-0") == [] and snap(r) == files and len(events(r)) == n_ev


def test_a_latest_hand_entry_leaves_the_chat_alone(chats):
    """The fold: the page's latest live `filed` entry is by hand (or Undo), or one was voided."""
    one = {
        "kind": "log",
        "id": "e1",
        "payload": {
            "kind": "filed",
            "items": [
                {"page": "a", "hubs": ["h"], "prev": [], "how": "sure"},
                {"page": "b", "hubs": ["h"], "prev": [], "how": "sure"},
                {"page": "c", "hubs": ["h"], "prev": [], "how": "sure"},
            ],
        },
    }
    hand = {
        "kind": "log",
        "id": "e2",
        "payload": {
            "kind": "filed",
            "items": [{"page": "a", "hubs": [], "prev": ["h"], "how": "hand"}],
        },
    }
    void = {"kind": "void", "id": "e3", "ref": "e4"}
    gone = {
        "kind": "log",
        "id": "e4",
        "payload": {
            "kind": "filed",
            "items": [{"page": "d", "hubs": ["h"], "prev": [], "how": "sure"}],
        },
    }
    day = night_file.RETRY_S
    led = types.SimpleNamespace(
        items=lambda p, s=None: [
            {"item": "c", "state": "owner"},
            {"item": "f", "state": "todo"},
            {"item": "b", "state": "failed", "why": "VaultError", "at": 0.0},  # retried
            {"item": "e", "state": "failed", "why": "VaultError", "at": day},  # within a day
            {"item": "g", "state": "failed", "why": "KeyError", "at": 0.0},
        ]
    )  # not passing
    evs = [one, hand, void, gone]
    assert night_file.left_alone(evs, led, {"h"}, now=day + 1) == {"a", "c", "d", "e", "g"}
    assert night_file.left_alone(evs, led, set(), now=day + 1) == {"a", "b", "c", "d", "e", "g"}


def _age(r, id):
    """The page's failed row, as if it failed more than a day ago."""
    led = ledger.Ledger(Vault(r))
    try:
        row = led.get("file", id)
        assert row["state"] == "failed" and row["why"] == "VaultError"
        led.put(
            "file",
            id,
            "failed",
            hash=row["hash"],
            why=row["why"],
            at=row["at"] - night_file.RETRY_S - 1,
        )
    finally:
        led.close()


def test_a_lock_error_is_filed_on_a_later_tick_at_most_once_a_day(chats, monkeypatch):
    from keepfold.night import record
    from keepfold.vault import VaultError

    apply, tries = record.APPLY["filed"], []

    def locked(v, it):
        tries.append(it["page"])
        raise VaultError("vault_locked", "The vault is busy; try again in a moment.")

    monkeypatch.setitem(record.APPLY, "filed", locked)
    assert run(chats)["failed"] == 1 and tries == ["loose-0"]
    monkeypatch.setitem(
        record.APPLY, "filed", lambda v, it: tries.append(it["page"]) or apply(v, it)
    )
    assert "done" not in run(chats) and tries == ["loose-0"]  # not again within the day
    _age(chats, "loose-0")
    assert run(chats)["done"] == 1 and tries == ["loose-0", "loose-0"]
    assert hubs(chats, "loose-0") == ["a-x-1"]
    assert len(filed(chats)) == 1  # the logged item, written: no second event


def test_a_hub_deleted_mid_filing_is_settled_once(chats, monkeypatch):
    """The hub goes between the `filed` event and its write: the item is failed once and no
    later tick redoes it, a day later neither (record would re-settle the logged item, failing,
    every time)."""
    from keepfold.night import record

    log_items = record.log_items

    def then_delete(*a, **k):
        out = log_items(*a, **k)
        (chats / "notes/a-x-1.md").unlink()
        return out

    monkeypatch.setattr(record, "log_items", then_delete)
    assert run(chats)["failed"] == 1
    monkeypatch.setattr(record, "log_items", log_items)
    _age(chats, "loose-0")
    hub(chats, "x-new", "X new", "my-topic-map")  # loose-0 is sure again, under another hub
    for k in range(3):
        page(chats, f"p-new-{k}", f"{BASE} d0", ["x-new"])
    tries = []
    apply = record.APPLY["filed"]
    monkeypatch.setitem(
        record.APPLY, "filed", lambda v, it: tries.append(it["page"]) or apply(v, it)
    )
    page0 = (chats / "resources/loose-0.md").read_bytes()
    for _ in range(2):  # (a-x-1's old pages now file under x-new: not this test's)
        assert "failed" not in run(chats)
    assert "loose-0" not in tries and (chats / "resources/loose-0.md").read_bytes() == page0
    assert [it["page"] for e in filed(chats) for it in e["payload"]["items"]].count("loose-0") == 1


# ---- coding sessions ----------------------------------------------------------------------


def test_coding_sessions_go_under_the_projects_hub_only(vault):  # noqa: F811
    coding(vault, "code-1")
    assert run(vault)["coding"] == 1 and hubs(vault, "code-1") == []
    hub(vault, "projects", "Projects", "my-topic-map")
    n = run(vault)
    assert "coding" not in n and hubs(vault, "code-1") == ["projects"]
    [it] = [it for e in filed(vault) for it in e["payload"]["items"] if it["page"] == "code-1"]
    assert it["hubs"] == ["projects"] and it["prev"] == []


# ---- the gate and the cap -----------------------------------------------------------------


def test_without_an_embedder_in_memory_the_pass_waits(chats, monkeypatch):
    from keepfold.browse import titles

    monkeypatch.setattr(semantic, "_embedder", None)
    monkeypatch.setattr(
        semantic, "load_embedder", lambda *a, **k: pytest.fail("the pass loaded a model")
    )
    monkeypatch.setattr(titles, "idle", lambda *a: False)  # the owner at the PC
    monkeypatch.setattr(titles, "plugged_in", lambda: True)
    app = types.SimpleNamespace(root=chats)
    files = snap(chats)
    assert night_file.run(app, 0.0) == {"waiting": 1, "wait_idle": 1}
    assert filed(chats) == [] and snap(chats) == files
    monkeypatch.setattr(semantic, "_embedder", Dims())  # a model in memory (a test's)
    assert night_file.run(app, float("inf"))["done"] == 1


def test_idle_and_plugged_in_the_pass_loads_the_model_itself(chats, monkeypatch):
    """CHAT-SORTING-3DEC §8.2 / D8 §5.2's gate: with no model in memory, an idle PC on mains
    power lets the pass load one as background work (never a download); on battery it waits."""
    from keepfold.browse import titles

    loads = []

    def load(*a, **k):
        loads.append(getattr(semantic._bg, "on", False))
        return Dims()

    monkeypatch.setattr(semantic, "_embedder", None)
    monkeypatch.setattr(semantic, "loaded_embedder", lambda: None)
    monkeypatch.setattr(semantic, "load_embedder", load)
    monkeypatch.setattr(titles, "idle", lambda *a: True)
    monkeypatch.setattr(titles, "plugged_in", lambda: False)
    app = types.SimpleNamespace(root=chats)
    assert night_file.run(app, float("inf")) == {"waiting": 1, "wait_idle": 1} and loads == []
    monkeypatch.setattr(titles, "plugged_in", lambda: True)
    assert night_file.run(app, float("inf"))["done"] == 1 and loads == [True]
    monkeypatch.setattr(semantic, "load_embedder", lambda *a, **k: None)  # not downloaded
    assert night_file.run(app, float("inf")) == {"waiting": 1, "wait_model": 1}


def test_each_tick_is_capped(chats, monkeypatch):
    import time

    page(chats, "loose-1", f"{BASE} d3")  # sure under b-z-1
    topics.head_stack(index(chats), Dims())  # the vectors cached: a late tick embeds nothing
    assert run(chats, until=time.monotonic() - 1) == {"unsure": 2, "below": 1, "left": 4}
    assert filed(chats) == []
    monkeypatch.setattr(night_file, "CAP", 1)
    assert run(chats)["done"] == 1 and len(filed(chats)) == 1
    assert run(chats)["done"] == 1 and len(filed(chats)) == 2
    assert hubs(chats, "loose-0") == ["a-x-1"] and hubs(chats, "loose-1") == ["b-z-1"]


# ---- calibration --------------------------------------------------------------------------


def test_precision_at_the_floor_stays_at_least_093(vault):  # noqa: F811
    """topics.evaluate's leave-one-out at the floor and margin, and the pass's own sure rule
    over the same pages."""
    idx = index(vault)
    t = topics.tree(idx)
    stack = topics.head_stack(idx, Dims())
    (row,) = topics.evaluate(idx, t, stack, (topics.MARGIN,), topics.FLOOR)
    assert row["precision"] >= 0.93 and row["attached"] > 0
    hv, cents = topics.heads(stack), topics.centroids(idx, t, stack)
    sure = ok = 0
    for i, n in topics._pages(idx):
        hs = topics.page_hubs(n, t.parent)
        if i not in hv or not hs:
            continue
        what, h = night_file.band(topics.attach(hv[i], t, cents, set(hs)))
        if what == "sure":
            sure += 1
            ok += any(h in t.path(x) for x in hs)
    assert sure and ok / sure >= 0.93


# ---- A27: filed chats never stack in the brain map ----------------------------------------


def test_mass_filed_chats_never_stack_in_the_brain(vault):  # noqa: F811
    for k in range(12):  # twelve chats with one and the same vector
        page(vault, f"twin-{k:02d}", f"{BASE} d1")
    v = Vault(vault)
    run(vault)  # the vector cache, and the twins under a-x-2
    dashboard.build_data(v, now=NIGHT)
    assert all(hubs(vault, f"twin-{k:02d}") == ["a-x-2"] for k in range(12))
    for k in range(12):  # twelve more, filed after the layout was saved
        page(vault, f"late-{k:02d}", f"{BASE} d1")
    assert run(vault)["done"] == 12
    b = dashboard.build_data(v, now=NIGHT, auto_relayout=False)["brain"]
    ring = np.array([b["lobes"][x]["archive"] for x in _arr(b["nodes"]["lobe"], "<u2")])
    xyz = _arr(b["nodes"]["xyz"], "<f4").reshape(-1, 3).astype(float)
    ids = b["nodes"]["ids"]
    mine = np.array([i.startswith(("twin-", "late-")) for i in ids])
    assert mine.sum() == 24 and not ring[mine].any()
    # the filed chats against every lobe point (vault_mini's own pages are not this test's)
    sp, nn = _spacings(b, vault)[~ring], _nn(xyz[~ring])
    near = mine[~ring]
    assert (nn[near] >= 0.3 * sp[near]).all(), (nn[near] / sp[near]).min()


# ---- CHAT-SORTING-3DEC §8.4-7 ---------------------------------------------------------------


def _from(r, id, source, words=f"{BASE} d0"):
    page(r, id, words)
    p = r / "resources" / f"{id}.md"
    p.write_text(
        p.read_text(encoding="utf-8").replace("Source: Gemini", f"Source: {source}"),
        encoding="utf-8",
    )


def test_a_coding_agent_session_is_known_by_its_source_not_its_text(vault):  # noqa: F811
    """§8.4: a Gemini CLI or Codex session whose body has no coding summary is never filed
    under a topic; it waits for the Projects hub like a Claude Code one."""
    _from(vault, "cli-1", "Gemini CLI")
    _from(vault, "cli-2", "Codex")
    assert run(vault)["coding"] == 2 and hubs(vault, "cli-1") == hubs(vault, "cli-2") == []
    hub(vault, "projects", "Projects", "my-topic-map")
    run(vault)
    assert hubs(vault, "cli-1") == hubs(vault, "cli-2") == ["projects"]


def test_the_ring_and_the_pass_share_one_chat_rule(vault):  # noqa: F811
    """§8.5: a page is an unsorted chat on the brain's ring exactly when the file pass reads it
    as a chat app's chat; a coding session sits with projects (CHAT-SORTING §7), never on the
    ring; the rule names every chat_import app and no other source."""
    assert {
        x.lower() for k, x in chat_import.LABELS.items() if k not in chat_import.MEMORY_TOOLS
    } == topics.CHATS
    assert {chat_import.LABELS[a].lower() for a in chat_import.AGENTS} == topics.CODING
    v = Vault(vault)
    for k, src in enumerate(
        (
            "Gemini",
            "Claude Code",
            "Gemini CLI",
            "Codex",
            "YouTube",
            "NotebookLM",
            "Google Keep",
            "Perplexity",
        )
    ):
        _from(vault, f"src-{k}", src)
        n = v.read("resource", f"src-{k}")
        group, what = dashboard._facts(n)[2], topics.chat_app(n.kind, n.body)
        assert (group == "chats") == (what == "chat"), src
        assert (group == "projects") == (what == "coding"), src
    assert run(vault)["done"] == 3  # loose-0, and Gemini and Perplexity's: never YouTube's


def test_close_sibling_hubs_file_the_chat_under_their_parent(vault):  # noqa: F811
    """§8.6: the LCA back-off (D8 §5.2): tied leaves under one subtopic file it there."""
    page(vault, "loose-sib", f"{BASE} d0 d1")
    run(vault)
    assert hubs(vault, "loose-sib") == ["a-x"]
    assert hubs(vault, "loose-mix") == []  # its two leaves meet only at the root


def test_the_floor_and_margin_follow_the_embedding_model(vault, monkeypatch):  # noqa: F811
    """§8.7: (floor, margin) per model id; a model not listed keeps FLOOR and MARGIN."""
    assert topics.filing(Dims()) == (topics.FLOOR, topics.MARGIN) == (0.80, 0.02)
    gemma = types.SimpleNamespace(model="onnx-community/embeddinggemma-2-ONNX")
    assert topics.filing(gemma) == (0.78, 0.03)
    strict = Dims()
    strict.model = "strict/model"
    monkeypatch.setitem(topics.FILING, "strict/model", (1.01, 0.02))
    assert night_file.file_chats(Vault(vault), strict, now=NIGHT)["done"] == 0
    assert run(vault)["done"] == 1


def test_the_night_cli_turns_on_runs_and_reports(vault, monkeypatch):  # noqa: F811
    """§8.1: `keepfold night status|on|off|run` (the app.night switch never had a setter)."""
    from typer.testing import CliRunner

    from keepfold import flags
    from keepfold.cli import app as cli_app

    def call(*args, code=0):
        r = CliRunner().invoke(cli_app, ["night", *args])
        assert r.exit_code == code, r.output
        return r.output

    at = ["--vault", str(vault)]
    out = call("status", *at)
    assert "File into topics (file): off" in out and "last run: never" in out
    assert "keepfold night on" in out
    call("on")
    assert flags.night() is True and "(file): on" in call("status", *at)
    call("off")
    assert flags.night() is False
    monkeypatch.setattr(semantic, "_embedder", Dims())  # the search model, in memory
    out = call("run", *at)
    assert "filed 1, unsure 1, left 1" in out and "loose-0 -> a-x-1" in out
    assert hubs(vault, "loose-0") == ["a-x-1"]
    out = call("status", *at)
    assert "last result: unsure 1, left 1" not in out and "last result: filed 1" in out
    assert "No night pass 'nope'" in call("run", "--pass", "nope", *at, code=1)
