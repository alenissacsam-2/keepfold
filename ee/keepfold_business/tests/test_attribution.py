"""Per-line attribution in shared spaces. `queue.attribution` is a pure fold over a space's
events (nothing stored); the member page JSON carries it as `attribution`, behind the read gate."""

from __future__ import annotations

import hashlib

import kit
import pytest
from gate_kit import build_world, leaks, sign_in_both
from keepfold_business import policy, queue
from test_queue import ADD, World, read_events
from ulid import ULID
from webkit import call

from keepfold import seams
from keepfold.events import EventLog

PATCH = {"id": "plan", "op": "append_to_section", "target": "Notes"}


@pytest.fixture
def w(team_root):
    return World(team_root)


def fold(w, page="plan"):
    from keepfold_business import access

    with seams.acting_as(access.SYSTEM):
        return queue.attribution(w.vault(), page)


def make_plan(w):
    from keepfold_business import access

    with seams.acting_as(access.SYSTEM):
        w.vault().create_note("note", "plan", {"title": "Plan"}, "# Plan\n\n## Notes\n")


def patch(w, text, uid=None):
    return w.propose(uid or w.b, tool="keepfold_patch", args={**PATCH, "text": text})["id"]


def approve(w, qid, **kw):
    return queue.approve(w.root, w.view(w.a), "ops", qid, **kw)


def by_line(rows):
    return {r["line"].lstrip("-* ").strip(): r for r in rows}


def test_an_approved_proposal_names_its_proposer_and_its_steward(w):
    make_plan(w)
    assert approve(w, patch(w, "alpha line"))["ok"]
    row = by_line(fold(w))["alpha line"]
    assert (row["proposer"], row["approver"]) == (w.b, w.a) and row["day"]


def test_a_steward_edit_is_the_stewards_own_line(w):
    make_plan(w)
    edits = {"text": "first draft line\nsteward added"}
    assert approve(w, patch(w, "first draft line"), edits=edits)["ok"]
    rows = by_line(fold(w))
    first = rows["first draft line"]
    assert (first["proposer"], first["approver"]) == (w.b, w.a)
    assert (rows["steward added"]["proposer"], rows["steward added"]["approver"]) == (w.a, w.a)


def test_a_direct_write_has_no_approver(w):
    make_plan(w)
    sid, mark = f"s_{ULID()}", queue._hash(w.vault(), "plan", "direct line")
    with seams.acting_as(policy.Caller(policy.Principal(w.c, "system", None, "t"), w.view(w.c))):
        log = EventLog(w.vault())
        log.append(
            session=sid,
            kind="open",
            source="tutor",
            mode="ambient",
            fields={"payload": {"pid": 1, "client": f"{w.c}/cli"}},
        )
        log.append(
            session=sid,
            kind="change",
            source="tutor",
            mode="ambient",
            fields={
                "payload": {
                    "note": "patched",
                    "change": {
                        "tool": "patch",
                        "id": "plan",
                        "op": "append_to_section",
                        "target": "Notes",
                        "kind": "note",
                        "lines": [mark],
                    },
                }
            },
        )
    (kit.page_path(w.ops, "note", "plan")).write_text(
        (kit.page_path(w.ops, "note", "plan")).read_text("utf-8") + "- direct line\n", "utf-8"
    )
    row = by_line(fold(w))["direct line"]
    assert (row["proposer"], row["approver"]) == (w.c, None)


def test_a_later_change_to_one_line_reattributes_only_that_line(w):
    make_plan(w)
    assert approve(w, patch(w, "keep me\nchange me"))["ok"]
    assert approve(w, patch(w, "change me", uid=w.c))["ok"]  # the same line written again, by cleo
    rows = by_line(fold(w))
    assert rows["keep me"]["proposer"] == w.b
    assert rows["change me"]["proposer"] == w.c


def test_a_line_no_event_holds_is_unknown_and_frontmatter_is_skipped(w):
    make_plan(w)
    p = kit.page_path(w.ops, "note", "plan")
    p.write_text(p.read_text("utf-8") + "hand typed line\n", "utf-8")
    rows = fold(w)
    row = by_line(rows)["hand typed line"]
    assert (row["proposer"], row["approver"], row["day"]) == (None, None, None)
    assert not any(r["line"].startswith(("---", "id:", "title:")) for r in rows)


def test_a_rejected_proposal_never_appears(w):
    make_plan(w)
    qid = patch(w, "rejected quartzkiwi line")
    assert queue.reject(w.root, w.view(w.a), "ops", qid)["ok"]
    assert "quartzkiwi" not in "\n".join(str(r) for r in fold(w))
    assert not any(h for e in read_events(w) for h in (e.get("payload") or {}).get("lines") or ())


def test_the_log_holds_line_hashes_never_the_text(w):
    got = w.propose(args={**ADD, "title": "Hashonly title"})["id"]
    assert approve(w, got)["ok"]
    log = "\n".join(str(e) for e in read_events(w))
    bare = hashlib.sha256(b"hashonly title").hexdigest()[:16]
    assert "Hashonly" not in log and bare not in log  # keyed, so a line cannot be guessed


# ---- the web route ---------------------------------------------------------------------------


@pytest.fixture
def web(team_root, team_cfg, https_app):
    return sign_in_both(build_world(team_root, team_cfg, https_app))


def hr_approved(web, uid, line="webline one"):
    from gate_kit import HR_PAGE
    from keepfold_business import access

    del access
    a = web.ids["a"]
    if uid != a:  # a is the steward of hr already
        web.store.grants_add("hr", uid, "write", a)
    v = policy.view_for(web.root, policy.Principal(uid, "mcp", None, "t"))
    with seams.acting_as(policy.Caller(policy.Principal(uid, "mcp", None, "t"), v)):
        qid = queue.propose(
            web.root,
            v,
            "hr",
            "keepfold_patch",
            {"id": HR_PAGE, "op": "append_to_section", "target": "Notes", "text": line},
            "claude-ai",
        )["id"]
    va = policy.view_for(web.root, policy.Principal(a, "mcp", None, "t"))
    with seams.acting_as(policy.Caller(policy.Principal(a, "mcp", None, "t"), va)):
        assert queue.approve(web.root, va, "hr", qid)["ok"]


def test_the_page_json_carries_names_not_emails(web):
    from gate_kit import HR_REF

    hr_approved(web, web.ids["a"])
    r = call(web, "a", "GET", f"/api/team/read?ref={HR_REF}").json()
    row = next(x for x in r["attribution"] if x["line"].endswith("webline one"))
    assert row["proposer"] == row["approver"] == "Alice" and row["day"]
    assert "@" not in str(r["attribution"])


def test_a_deleted_user_reads_as_a_former_member(web):
    from gate_kit import HR_REF

    hr_approved(web, web.ids["b"])
    web.store.users_delete(web.ids["b"])
    r = call(web, "a", "GET", f"/api/team/read?ref={HR_REF}").json()
    row = next(x for x in r["attribution"] if x["line"].endswith("webline one"))
    assert row["proposer"] == "a former member" and row["approver"] == "Alice"


def test_a_member_without_read_gets_the_page_refusal(web):
    from gate_kit import HR_REF

    hr_approved(web, web.ids["a"])
    forbidden = call(web, "b", "GET", f"/api/team/read?ref={HR_REF}")
    missing = call(web, "b", "GET", "/api/team/read?ref=@hr/no-such-page")
    assert forbidden.status_code == missing.status_code == 404
    assert forbidden.text == missing.text and "attribution" not in forbidden.text
    assert not leaks(forbidden.text)


def test_a_personal_page_has_no_attribution(web):
    from gate_kit import B_PAGE

    assert call(web, "b", "GET", f"/api/team/read?ref={B_PAGE}").json()["attribution"] is None
