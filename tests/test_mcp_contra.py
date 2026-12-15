"""R61 T3: the "(ask)" mark on served rows whose page has a night disagreement flag, its scope
and wrap rules, lint's ids-only finding, and MCP never answering a flag."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from conftest import events
from test_night_nli import page, pair

from keepfold import lint, profiles
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.night import nli
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

A = "Priya works at Acme Corp in Berlin."
B = "Priya does not work at Acme Corp in Berlin."


def tick(root):
    return nli.run(SimpleNamespace(root=root), 10**12, now=datetime.now(UTC))


def world(root):
    pair(root, a=A, b=B)
    assert tick(root)["flags"] == 1
    k = Keepfold(Vault(root))
    return k


def call(k, name, **kw):
    out = k._call(name, getattr(k, name), kw)
    assert "error" not in out, out
    return out


def wrapped(text: str) -> tuple[str, str]:
    """(what is outside the untrusted wrap, what is inside)."""
    head, rest = text.split("<untrusted_note", 1)
    inside, tail = rest.split("</untrusted_note>", 1)
    return head + tail, inside


def test_find_and_recall_mark_a_row_whose_other_page_is_served(root):
    k = world(root)
    for out in (
        call(k, "keepfold_find", query="Priya Acme Berlin"),
        call(k, "keepfold_recall", query="Priya Acme Berlin"),
    ):
        asks = {h["id"]: h.get("ask") for h in out["hits"]}
        assert asks["aa-one"] == "may disagree with [[bb-two]]"
        assert asks["bb-two"] == "may disagree with [[aa-one]]"
        outside, inside = wrapped(out["text"])
        assert "(ask)" not in outside and "Priya" not in outside  # note text stays in the wrap
        assert f"(ask) may disagree with [[bb-two]]: {B}" in inside


def test_the_flag_is_folded_once_per_call_not_once_per_row(root, monkeypatch):
    k = world(root)
    calls = []
    real = nli.pending
    monkeypatch.setattr(nli, "pending", lambda *a, **kw: calls.append(1) or real(*a, **kw))
    call(k, "keepfold_find", query="Priya Acme Berlin")
    assert len(calls) == 1
    call(k, "keepfold_find", query="Priya Acme Berlin")
    assert len(calls) == 1  # nothing changed: the memo holds


def test_no_mark_when_the_other_page_is_out_of_the_clients_scope(root):
    pair(root, a=A, b=B)
    page(root, "2026-12-01", B, folder="journal", extra='kind: "journal"\n')  # personal scope
    (root / "notes" / "bb-two.md").unlink()
    assert tick(root)["flags"] >= 1
    k = Keepfold(Vault(root))
    owner = call(k, "keepfold_find", query="Priya Acme Berlin")
    assert any(h.get("ask") for h in owner["hits"])  # control: the owner sees the mark
    profiles.save(
        k.vault, {"profiles": [{"match": "gemini", "scopes": ["coding"]}], "unknown": ["all"]}
    )
    k.over_mcp, k.sessions.client = True, "gemini-cli-mcp-client"
    out = call(k, "keepfold_find", query="Priya Acme Berlin")
    assert all("ask" not in h for h in out["hits"]) and "(ask)" not in out["text"]


def test_a_cascade_flag_on_the_same_row_wins(root, monkeypatch):
    k = world(root)
    monkeypatch.setattr(
        Keepfold, "_cascade_fold", lambda self, evs, view: {"aa-one": ("me/goals changed", "")}
    )
    asks = {h["id"]: h.get("ask") for h in call(k, "keepfold_find", query="Priya Acme")["hits"]}
    assert asks["aa-one"] == "me/goals changed"
    assert asks["bb-two"] == "may disagree with [[aa-one]]"


def test_no_flag_no_mark_and_no_fold(root, monkeypatch):
    pair(root, a=A, b=B)  # never ticked: no flag event
    monkeypatch.setattr(nli, "pending", lambda *a, **kw: pytest.fail("folded without a flag"))
    k = Keepfold(Vault(root))
    assert "(ask)" not in call(k, "keepfold_find", query="Priya Acme")["text"]


def test_lint_lists_the_flag_with_page_ids_only(root):
    world(root)
    found, totals = lint.lint_report(Vault(root))
    hits = [f for f in found if f["kind"] == "contradiction"]
    assert [f["id"] for f in hits] == ["aa-one"] and totals["contradiction"] == 1
    assert "[[aa-one]]" in hits[0]["detail"] and "[[bb-two]]" in hits[0]["detail"]
    assert "Priya" not in str(hits) and "Acme" not in str(hits)
    reflect = call(Keepfold(Vault(root)), "keepfold_reflect", action="lint")
    assert "contradiction" in str(reflect) and "Priya" not in str(reflect)


def test_mcp_cannot_answer_a_flag(root):
    k = world(root)
    (flag,) = nli.pending(Vault(root), datetime.now(UTC).date().isoformat())
    pid = flag["pid"]
    forged = {
        "tool": "dismiss",
        "id": "contra",
        "kind": "contra",
        "op": "dismiss",
        "target": pid,
        "hash": pid,
        "confirm": "clicked",
        "producer": "night_contra",
    }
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
        ("keepfold_log", {"kind": "note", "payload": {"text": "x", "change": forged}}),
    ):
        try:
            k._call(name, getattr(k, name), kw)
        except Exception:  # noqa: BLE001  (a refusal is as good as an ignore)
            pass
    assert nli.answered(events(root)) == {}
    assert [f["pid"] for f in nli.pending(Vault(root), flag["day"])] == [pid]
    # whatever shape lands in the log: only a `change` event with the clicked stamp answers
    log = EventLog(Vault(root))
    log.append(session="cli", kind="log", source="tutor", fields={"payload": {"change": forged}})
    log.append(
        session="cli",
        kind="change",
        source="tutor",
        fields={"payload": {"change": {k_: v for k_, v in forged.items() if k_ != "confirm"}}},
    )
    assert nli.answered(events(root)) == {}
