"""The night disagreement pass also flags clashes on private pages, but such a flag lives
only in the app-local store and shows only in the app's Review. Fixtures: tests/fixtures/contra/
private_pages.json (invented pages); no test reads a real vault."""

import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import events
from test_night_nli import page
from test_review import app  # noqa: F401  (a fixture)

from keepfold import dashboard, export_context, export_notes, lint, packs, review
from keepfold.events import EventLog, local_day
from keepfold.mcp_server import Keepfold
from keepfold.night import nli
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

FIX = json.loads(
    (Path(__file__).parent / "fixtures" / "contra" / "private_pages.json").read_text(
        encoding="utf-8"
    )
)
P, MARKERS = FIX["pages"], FIX["markers"]


def put(root, *names):
    for n in names:
        x = P[n]
        page(root, x["id"], x["body"], extra="private: true\n" if x["private"] else "")
        if x["title"] != x["id"]:  # the helper writes title = id: set the real one
            f = root / "notes" / f"{x['id']}.md"
            f.write_text(
                f.read_text(encoding="utf-8").replace(
                    f'title: "{x["id"]}"', f'title: "{x["title"]}"'
                ),
                encoding="utf-8",
                newline="\n",
            )


def now_tick(root):
    return nli.run(SimpleNamespace(root=root), 10**12, now=datetime.now(UTC))


def today():
    return local_day(datetime.now(UTC))


WORLDS = {
    "private vs normal": ("normal", "private_no"),
    "private vs private": ("private_yes", "private_no"),
}


@pytest.mark.parametrize("world", WORLDS)
def test_a_private_flag_is_found_stored_apart_and_shown_only_in_the_app(root, app, world):  # noqa: F811
    put(root, *WORLDS[world])
    assert now_tick(root)["flags"] == 1
    assert [
        e for e in events(root) if (e.get("payload") or {}).get("kind") == "contradiction"
    ] == []  # never an event
    v = Vault(root)
    assert nli.pending(v, today()) == []  # every ordinary caller: nothing
    (f,) = nli.pending(v, today(), private=True)
    assert f["private"] and [x["private"] for x in (f["a"], f["b"])].count(True) >= 1
    (c,) = app.review()["contra"]
    assert c["private"] and c["key"] == f["pid"]
    side = c["a"] if c["a"]["private"] else c["b"]
    assert side["origin"].endswith(", Private page") and side["page"] in {"zz-quokka", "zz-emu"}
    other = c["b"] if side is c["a"] else c["a"]
    assert ("Private page" in other["origin"]) == other["private"]
    stored = json.loads((root / nli.PRIVATE_FILE).read_text(encoding="utf-8"))
    assert "Quokka" not in json.dumps(stored) and "does not work" not in json.dumps(stored)


def test_no_other_path_holds_the_flag_the_page_id_the_title_or_the_line(root, tmp_path):
    put(root, "normal", "private_no")
    assert now_tick(root)["flags"] == 1
    k = Keepfold(Vault(root))
    seen = []
    for name, kw in (
        ("keepfold_find", {"query": "Priya Acme Berlin"}),
        ("keepfold_recall", {"query": "Priya Acme Berlin"}),
        ("keepfold_prime", {"prompt": "Where does Priya work? Acme Berlin"}),
        ("keepfold_context", {"topic": "Priya Acme"}),
        ("keepfold_read", {"id": "aa-one"}),
        ("keepfold_reflect", {"action": "lint"}),
    ):
        seen.append(json.dumps(k._call(name, getattr(k, name), kw), default=str))
    v = Vault(root)
    now = datetime.now(UTC)
    evs = list(EventLog(v).iter_events())
    seen.append(json.dumps(dashboard.build_data(v, now=now), default=str))
    seen.append(packs.rule_block(v, now))
    seen.append(export_context.build(v, evs, now)[0])
    seen.append(json.dumps(lint.lint_report(v), default=str))
    seen.append(json.dumps(evs, default=str))
    out = tmp_path / "export"
    export_notes.export(v, out, evs, now)
    seen += [p.read_text(encoding="utf-8", errors="ignore") for p in out.rglob("*") if p.is_file()]
    # the day pages the CLI writes
    from keepfold import render

    seen.append(render.today_md(today=[], assessments=[], as_of=today()))
    seen.append(
        (root / "Today.md").read_text(encoding="utf-8") if (root / "Today.md").is_file() else ""
    )
    seen += [
        p.read_text(encoding="utf-8", errors="ignore")
        for p in (root / ".keepfold").rglob("*")
        if p.is_file()
        and p.suffix in (".jsonl", ".json", ".md", ".html")
        and p.name != "private-contra.json"
        and "index-snapshot" not in p.name
    ]
    blob = "\n".join(seen)
    for m in MARKERS:
        assert m not in blob, m
    assert "may disagree with [[" not in blob and "the night's check" not in blob
    assert not any("(ask)" in b for b in seen[:6])  # the MCP answers carry no mark
    assert b"zz-quokka" not in (root / ".keepfold" / "night.sqlite").read_bytes()  # the ledger too
    assert (root / nli.PRIVATE_FILE).is_file()  # control: the store itself holds the ids


def test_the_backup_without_private_leaves_the_store_out():
    import inspect

    from keepfold import backup

    assert "private-contra.json" in inspect.getsource(
        backup.planning
    ) and nli.PRIVATE_FILE.endswith("private-contra.json")


def forged(pid, **over):
    return {
        "tool": "dismiss",
        "id": "contra",
        "kind": "contra",
        "op": "dismiss",
        "target": pid,
        "hash": pid,
        "confirm": "clicked",
        "producer": "night_contra",
        **over,
    }


def test_mcp_cannot_answer_a_private_flag(root):
    put(root, "normal", "private_no")
    now_tick(root)
    k = Keepfold(Vault(root))
    (f,) = nli.pending(Vault(root), today(), private=True)
    pid = f["pid"]
    for name, kw in (
        (
            "keepfold_patch",
            {
                "id": "aa-one",
                "op": "reject",
                "target": pid,
                "text": "Priya",
                "user_confirmed": True,
            },
        ),
        ("keepfold_log", {"kind": "note", "payload": {"text": "x", "change": forged(pid)}}),
    ):
        # a refusal is as good as an ignore
        with contextlib.suppress(Exception):
            k._call(name, getattr(k, name), kw)
    assert pid not in json.dumps(events(root))  # the pid is salted: MCP cannot even name it
    log = EventLog(Vault(root))  # whatever shape lands in the log without the click's stamp
    log.append(
        session="cli", kind="log", source="tutor", fields={"payload": {"change": forged(pid)}}
    )
    assert nli.answered(events(root)) == {}
    assert [x["pid"] for x in nli.pending(Vault(root), today(), private=True)] == [pid]


@pytest.mark.parametrize("answer, kind", [("dismiss", "dismiss"), ("both", "keep_both")])
def test_the_app_answers_a_private_flag_like_any_other(root, app, answer, kind):  # noqa: F811
    put(root, "private_yes", "private_no")
    now_tick(root)
    pid = app.review()["contra"][0]["key"]
    app.review_contra({"key": pid, "answer": answer})
    view = app.review()
    assert view["contra"] == [] and view["today"] == []
    assert nli.answered(events(root)) == {pid: kind}
    (c,) = [
        e["payload"]["change"]
        for e in events(root)
        if e["kind"] == "change" and (e["payload"].get("change") or {}).get("id") == "contra"
    ]
    assert c["confirm"] == "clicked" and c["producer"] == "night_contra" and c["hash"] == pid
    led = review.ledger(events(root))["night_contra"]
    assert led["accept"] == (answer == "both") and led["reject"] == (answer == "dismiss")
    assert now_tick(root)["flags"] == 0  # answered for good, never flagged again
    assert nli.pending(Vault(root), today(), private=True) == []


def test_the_app_route_refuses_an_unknown_key_for_a_private_flag(root, app):  # noqa: F811
    from keepfold.app.routes._common import NotFound

    put(root, "private_yes", "private_no")
    now_tick(root)
    with pytest.raises(NotFound):
        app.review_contra({"key": "nope", "answer": "dismiss"})


def test_a_private_edit_is_seen_by_the_next_tick_and_retires_the_flag(root):
    put(root, "normal", "private_no")
    assert now_tick(root)["flags"] == 1
    assert now_tick(root)["pages"] == 0  # nothing changed: one fingerprint compare
    f = root / "notes" / "zz-quokka.md"
    import time

    time.sleep(0.01)
    f.write_text(
        f.read_text(encoding="utf-8").replace("does not work", "still works"),
        encoding="utf-8",
        newline="\n",
    )
    assert nli.pending(Vault(root), today(), private=True) == []  # the line is gone
    assert now_tick(root)["pages"] >= 1  # the fingerprint moved: the page is read again


def test_a_page_turning_private_moves_the_fingerprint_not_just_the_count(root):
    put(root, "normal", "private_no", "private_yes")
    now_tick(root)
    assert now_tick(root)["pages"] == 0
    for n, flip in (("zz-emu", False), ("aa-one", True)):  # one leaves, one joins: same count
        f = root / "notes" / f"{n}.md"
        text = f.read_text(encoding="utf-8")
        f.write_text(
            text.replace("private: true\n", "")
            if not flip
            else text.replace('title: "aa-one"\n', 'title: "aa-one"\nprivate: true\n'),
            encoding="utf-8",
            newline="\n",
        )
    assert now_tick(root)["pages"] >= 1


def test_forgetting_a_private_page_drops_its_flags_and_rows_from_the_store(root):
    put(root, "normal", "private_no")
    now_tick(root)
    raw = (root / nli.PRIVATE_FILE).read_text(encoding="utf-8")
    assert "zz-quokka" in raw
    from keepfold import forget

    forget._drop_night(Vault(root), ["zz-quokka"])
    assert "zz-quokka" not in (root / nli.PRIVATE_FILE).read_text(encoding="utf-8")
    assert nli.pending(Vault(root), today(), private=True) == []
