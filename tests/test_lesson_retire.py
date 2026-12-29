"""Lessons that stop being served (a pure fold over the live events, computed at serve
time; nothing stored), the owner's Retire (CLI and Review), the Review `unhealthy` card, the
`stale_lesson` lint and `keepfold lessons list`. Nothing is ever deleted."""

import datetime as dt
import json
import os
import subprocess
import time

import pytest
from conftest import events, git, note
from test_lesson_health import book, ev, outcome, raw_outcome, served
from test_review import app, changes, today  # noqa: F401  (app is a fixture)
from typer.testing import CliRunner

from keepfold import delta, forget, lesson_health, lint, prime, review, tombstone, xray
from keepfold.app import server as app_server
from keepfold.cli import app as cli_app
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

EV = "01JABCDEFGHJKMNPQRSTVWXYZ0"  # a 26-character event id


def lesson(root, id, evidence="", cue="When X.", tags="[playbook]", private=False, title=None):
    return note(
        root,
        f"notes/{id}.md",
        f"title: {title or id}\nkind: note\ntags: {tags}\n"
        + ("private: true\n" if private else ""),
        f"# {id}\n\n## Cue\n{cue}\n\n## Steps\n- Do it.\n\n## Evidence\n{evidence}\n",
    )


def keep(n, pid):
    return {
        "id": f"k{n:02d}",
        "ts": f"2026-12-01T00:00:{n:02d}Z",
        "day": "2026-12-01",
        "kind": "change",
        "payload": {
            "change": {
                "tool": "dismiss",
                "id": lesson_health.KEEP,
                "kind": "me",
                "op": "dismiss",
                "hash": review.text_hash(pid),
                "confirm": "clicked",
            }
        },
    }


def void(n, ref):
    return {"id": f"v{n:02d}", "ts": f"2026-12-01T00:00:{n:02d}Z", "kind": "void", "ref": ref}


def held(root, evs, pid="a"):
    return lesson_health.withheld(Vault(root), evs, "", {pid}).get(pid)


def cli(root, *args, ok=True):
    r = CliRunner().invoke(cli_app, [*map(str, args), "--vault", str(root)])
    assert (r.exit_code == 0) == ok, r.output
    return r


def hurt(root, pid, n, verdict="hurt"):
    for _ in range(n):
        raw_outcome(root, pid, verdict, "claude-ai")


# ---- rule (a): hurt outweighs helped ----------------------------------------------------------


@pytest.mark.parametrize(
    "verdicts,why",
    [
        (["hurt", "hurt"], "hurt 2, helped 0 in the last 2 uses"),
        (
            ["hurt", "hurt", "no_effect", "no_effect", "confounded"],
            "hurt 2, helped 0 in the last 5 uses",
        ),
        (["hurt", "hurt", "hurt", "helped"], "hurt 3, helped 1 in the last 4 uses"),
        (["hurt"], None),  # one is not enough
        (["hurt", "hurt", "helped", "helped"], None),  # hurt must outweigh helped
        (
            ["hurt", "hurt", "hurt", "helped", "helped", "helped", "helped", "helped"],
            None,
        ),  # last 5
        (["helped", "helped", "hurt"], None),
    ],
)
def test_rule_a_at_and_below_the_threshold(root, verdicts, why):
    evs = [ev(i + 1, "a", v) for i, v in enumerate(verdicts)]
    assert held(root, evs) == why


def test_a_void_outcome_does_not_count(root):
    evs = [ev(1, "a", "hurt"), ev(2, "a", "hurt"), void(3, "e02")]
    assert held(root, evs) is None


def test_a_keep_resets_rule_a(root):
    evs = [ev(1, "a", "hurt"), ev(2, "a", "hurt"), ev(3, "a", "hurt")]
    assert held(root, evs) == "hurt 3, helped 0 in the last 3 uses"
    evs.append(keep(4, "a"))
    assert held(root, evs) is None
    evs += [ev(5, "a", "hurt")]
    assert held(root, evs) is None  # only the outcomes after the Keep count
    evs += [ev(6, "a", "hurt")]
    assert held(root, evs) == "hurt 2, helped 0 in the last 2 uses"
    assert held(root, [*evs, void(7, "k04")]) == "hurt 5, helped 0 in the last 5 uses"  # undone


def test_a_keep_of_another_playbook_does_not_reset(root):
    evs = [ev(1, "a", "hurt"), ev(2, "a", "hurt"), keep(3, "b")]
    assert held(root, evs) == "hurt 2, helped 0 in the last 2 uses"


def test_source_never_weights_an_outcome(root):
    evs = [ev(1, "a", "hurt", source="external"), ev(2, "a", "hurt", source="tutor")]
    assert held(root, evs) == "hurt 2, helped 0 in the last 2 uses"


# ---- rule (b): the evidence is gone -----------------------------------------------------------


def test_rule_b_a_voided_evidence_event(root):
    lesson(root, "a", f"Rests on {EV}.")
    base = {
        "id": EV,
        "ts": "2026-12-01T00:00:01Z",
        "day": "2026-12-01",
        "kind": "log",
        "payload": {"kind": "note", "text": "x"},
    }
    assert held(root, [base]) is None
    assert held(root, [base, void(2, EV)]) == lesson_health.UNDONE == "its evidence was undone"
    assert held(root, []) is None  # an id the log never held is not a reason


def test_rule_b_a_forgotten_evidence_page(root):
    note(root, "notes/proof.md", "title: Proof\nkind: note\n", "# Proof\n\nZqfacts about it.")
    lesson(root, "a", "[[proof]] and a contrast.")
    lesson(root, "kept", "no links here")
    assert held(root, []) is None
    forget.page(Vault(root), "proof")
    assert not (root / "notes/proof.md").exists() and (root / "notes/a.md").exists()
    assert held(root, []) == lesson_health.FORGOTTEN == "its evidence was forgotten"
    # a lesson written later that still names the forgotten page (the tombstone knows its id)
    lesson(root, "late", "[[proof]]")
    assert lesson_health.withheld(Vault(root), [], "", {"late"}) == {
        "late": "its evidence was forgotten"
    }
    assert tombstone.read(Vault(root)).has(*tombstone.id_entry("proof"))


def test_rule_b_a_page_removed_by_hand_is_not_withheld(root):
    lesson(root, "a", "[[never-was]]")
    assert held(root, []) is None


def test_rule_b_wins_over_rule_a_and_ignores_a_keep(root):
    lesson(root, "a", f"{EV}")
    base = {"id": EV, "ts": "2026-12-01T00:00:01Z", "kind": "log", "payload": {"kind": "x"}}
    evs = [base, void(2, EV), ev(3, "a", "hurt"), ev(4, "a", "hurt"), keep(5, "a")]
    assert held(root, evs) == "its evidence was undone"


# ---- prime and delta ---------------------------------------------------------------------------


def test_prime_and_delta_drop_a_withheld_playbook_and_serve_a_healthy_one(root):
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    q = "Help me write the CV bullets"
    book(root, "cv-good", "CV bullets good", "x")
    book(root, "cv-bad", "CV bullets bad", "x")
    outcome(root, "cv-good", "helped")
    hurt(root, "cv-bad", 2)
    assert prime.unconfirmed_notes(Vault(root), {"cv-bad"}, []) == set()
    assert "cv-bad" not in served(root, q) and "cv-good" in served(root, q)
    Index(Vault(root), Catalog.load(Vault(root))).save_snapshot()
    evs = list(EventLog(Vault(root)).iter_events())
    _, got = delta.playbooks(Vault(root), q, set(), None, evs, "claude-ai")
    assert got == ["cv-good"]
    # a Keep brings it back, until two more hurt it
    EventLog(Vault(root)).append(
        session="cli",
        kind="change",
        source="tutor",
        fields={"payload": {"change": keep(1, "cv-bad")["payload"]["change"]}},
    )
    assert "cv-bad" in served(root, q)
    hurt(root, "cv-bad", 2)
    assert "cv-bad" not in served(root, q)


def test_prime_drops_a_playbook_whose_evidence_event_was_undone(root):
    from keepfold.events import void_event

    book(root, "cv-lesson", "CV bullets lesson", "x")
    raw_outcome(root, "other", "helped", "claude-ai")  # any live event can be cited as evidence
    (first,) = [e for e in EventLog(Vault(root)).iter_events() if e["kind"] == "log"]
    (root / "notes/cv-lesson.md").write_text(
        f"---\ntitle: CV\nkind: note\ntags: [playbook]\nsummary: x\n---\n# T\n\n## Cue\nCV.\n\n"
        f"## Evidence\nSaw {first['id']}.\n",
        encoding="utf-8",
    )
    assert "cv-lesson" in served(root, "Help me write the CV bullets")
    void_event(
        EventLog(Vault(root)), session="cli", event_id=first["id"], reason="x", source="self"
    )
    assert "cv-lesson" not in served(root, "Help me write the CV bullets")


# ---- retire, from the CLI ----------------------------------------------------------------------


def committed(root, path):
    """`path` in the vault's git history, so an undo has a version to go back to."""
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return path


def head_subject(root):
    return subprocess.run(
        ["git", "-C", str(root), "log", "-1", "--format=%s"],
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()


def test_retire_from_the_cli_swaps_the_tag_and_writes_past(root):
    p = committed(root, lesson(root, "a", "x", tags="[playbook, other]"))
    before = p.read_bytes()
    r = cli(root, "lessons", "retire", "a", "--why", "the API changed\nsince")
    assert "retired playbook a" in r.output
    text = p.read_text("utf-8")
    assert "playbook-past" in text and "other" in text and "playbook," not in text
    assert "## Past" in text and f"Retired {today()}: the API changed since" in text
    assert "tags: [playbook]" not in text and p.exists()
    (c,) = [c for c in changes(root, "a") if c["op"] == "append_to_section"]
    assert c["target"] == "Past" and c["tier"] == "confirmed" and c["confirm"] == "clicked"
    assert Vault(root).read("note", "a").fields["tags"] == ["playbook-past", "other"]
    sid = head_subject(root).split()[2]  # keepfold: session s_...
    assert head_subject(root).startswith("keepfold: session s_"), head_subject(root)
    cli(root, "undo", sid)
    assert p.read_bytes().replace(b"\r\n", b"\n") == before  # undo restores (git may use CRLF)


def test_retire_without_a_why_names_the_withheld_reason(root):
    lesson(root, "a")
    hurt(root, "a", 3)
    cli(root, "lessons", "retire", "a")
    assert f"Retired {today()}: hurt 3, helped 0 in the last 3 uses" in (
        root / "notes/a.md"
    ).read_text("utf-8")


def test_retire_works_on_a_private_page(root):
    p = lesson(root, "a", private=True)
    cli(root, "lessons", "retire", "a", "--why", "done")
    assert "playbook-past" in p.read_text("utf-8")


def test_retire_refuses_a_page_that_is_not_a_playbook(root):
    p = note(root, "notes/plain.md", "title: Plain\nkind: note\n", "# Plain")
    q = lesson(root, "past", tags="[playbook-past]")
    for pid, path in (("plain", p), ("past", q), ("missing", None)):
        b = path.read_bytes() if path else None
        r = cli(root, "lessons", "retire", pid, ok=False)
        # a page that is not a playbook is invalid_argument (2); a missing one is unknown_id (1)
        assert r.exit_code == (1 if pid == "missing" else 2) and "error (" in r.output
        assert path is None or path.read_bytes() == b
    assert "not a playbook" in cli(root, "lessons", "retire", "plain", ok=False).output


def test_a_retired_page_is_no_playbook_anywhere_and_tagging_it_back_revives_it(root):
    book(root, "cv-a", "CV bullets a", "x")
    q = "Help me write the CV bullets"
    assert "cv-a" in served(root, q)
    cli(root, "lessons", "retire", "cv-a")
    assert "cv-a" not in served(root, q) and (root / "notes/cv-a.md").exists()
    assert "cv-a" not in [r["id"] for r in lesson_health.listing(Vault(root), [])]
    p = root / "notes/cv-a.md"
    p.write_text(p.read_text("utf-8").replace("playbook-past", "playbook"), encoding="utf-8")
    assert "cv-a" in served(root, q)


# ---- Review: unhealthy, Keep, Retire, and unused -----------------------------------------------


def old_book(root, id, days=90, **kw):
    p = lesson(root, id, **kw)
    t = time.time() - days * 86400
    os.utime(p, (t, t))
    return p


def test_unhealthy_lists_with_reason_and_is_not_doubled_in_unused(root, app):  # noqa: F811
    old_book(root, "sick")
    old_book(root, "idle")
    old_book(root, "gone", evidence=f"cited {EV}")
    lesson(root, "private-sick", private=True)
    hurt(root, "sick", 2)
    hurt(root, "private-sick", 2)
    xray.record(Vault(root), "keepfold_prime", "cursor", {"playbooks": []}, {}, 10)
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="external",
        fields={"payload": {"kind": "note", "text": "x"}},
        now=None,
    )
    view = app.review()
    assert [x["id"] for x in view["unhealthy"]] == ["sick"]  # `gone` cites an id never logged
    (x,) = view["unhealthy"]
    assert (x["reason"], x["keepable"], x["path"], x["title"]) == (
        "hurt 2, helped 0 in the last 2 uses",
        True,
        "notes/sick.md",
        "sick",
    )
    assert [u["id"] for u in view["unused"]] == ["gone", "idle"]  # sick is not also unused
    assert "unhealthy" in review.SPARE_CARDS


def test_review_keep_resets_the_outcomes_and_is_stamped(root, app):  # noqa: F811
    lesson(root, "sick")
    hurt(root, "sick", 2)
    assert [x["id"] for x in app.review()["unhealthy"]] == ["sick"]
    app.review_lesson_keep({"id": "sick"})
    view = app.review()  # the click answers only that it is written
    assert view["unhealthy"] == []
    (c,) = changes(root, lesson_health.KEEP)
    assert (c["card"], c["hash"], c["tool"]) == ("unhealthy", review.text_hash("sick"), "dismiss")
    hurt(root, "sick", 1)
    assert app.review()["unhealthy"] == []
    hurt(root, "sick", 1)
    assert [x["id"] for x in app.review()["unhealthy"]] == ["sick"]
    with pytest.raises(app_server.NotFound):
        app.review_lesson_keep({"id": "nope"})


def test_review_keep_is_refused_for_gone_evidence(root, app):  # noqa: F811
    note(root, "notes/proof.md", "title: Proof\nkind: note\n", "# Proof\n\nZqother facts.")
    lesson(root, "a", "[[proof]]")
    forget.page(Vault(root), "proof")
    (x,) = app.review()["unhealthy"]
    assert (x["reason"], x["keepable"]) == ("its evidence was forgotten", False)
    with pytest.raises(app_server.NotFound):
        app.review_lesson_keep({"id": "a"})
    assert app.review()["unhealthy"][0]["id"] == "a"


def test_review_retire_swaps_the_tag_stamps_the_card_and_undo_restores(root, app):  # noqa: F811
    p = committed(root, lesson(root, "sick"))
    before = p.read_bytes()
    hurt(root, "sick", 2)
    app.review_lesson_retire({"id": "sick"})
    view = app.review()  # the click answers only that it is written
    assert view["unhealthy"] == []
    text = p.read_text("utf-8")
    assert "playbook-past" in text and f"Retired {today()}: hurt 2, helped 0" in text
    (c,) = changes(root, "sick")
    assert c["card"] == "unhealthy" and c["target"] == "Past"
    cli(root, "undo", head_subject(root).split()[2])
    assert p.read_bytes().replace(b"\r\n", b"\n") == before
    for bad in ("nope", "sick-not-there"):
        with pytest.raises(app_server.NotFound):
            app.review_lesson_retire({"id": bad})


def test_review_retire_refuses_a_healthy_or_plain_page(root, app):  # noqa: F811
    lesson(root, "fine")
    note(root, "notes/plain.md", "title: Plain\nkind: note\n", "# Plain")
    for pid in ("fine", "plain"):
        with pytest.raises(app_server.NotFound):
            app.review_lesson_retire({"id": pid})
    assert "tags: [playbook]" in (root / "notes/fine.md").read_text("utf-8")


def test_the_monthly_cap_counts_the_unhealthy_stamp(root, app):  # noqa: F811
    for i in range(review.STALE_PER_MONTH + 1):
        lesson(root, f"sick{i}")
        hurt(root, f"sick{i}", 2)
    assert len(app.review()["unhealthy"]) == review.STALE_PER_MONTH
    app.review_lesson_keep({"id": "sick0"})
    assert len(app.review()["unhealthy"]) == review.STALE_PER_MONTH - 1


def test_the_api_serves_unhealthy_and_guards_its_routes(root, app):  # noqa: F811
    from test_app import _serve
    from test_app import call as api

    lesson(root, "sick", title="<b>Bold</b> [x](http://evil.test/a)")
    hurt(root, "sick", 2)
    srv, a = _serve(root)
    try:
        code, js, raw, _ = api(a, "GET", "/api/review")
        assert code == 200 and b"evil.test" not in raw and b"<b>" not in raw
        assert js["unhealthy"][0]["title"] == "Bold x"
        assert api(a, "GET", "/api/review/lesson/retire")[0] == 405
        assert api(a, "POST", "/api/review/lesson/retire", {"id": "nope"})[0] == 404
        assert api(a, "POST", "/api/review/lesson/keep", {"id": "nope"})[0] == 404
        code, js, _, _ = api(a, "POST", "/api/review/lesson/retire", {"id": "sick"})
        assert code == 200 and js == {"ok": True}
        assert api(a, "GET", "/api/review")[1]["unhealthy"] == []
    finally:
        srv.shutdown()
        srv.server_close()


# ---- the stale_lesson lint ---------------------------------------------------------------------


def age(p, days):
    t = time.time() - days * 86400
    os.utime(p, (t, t))


def stale(root):
    found, _ = lint.lint_report(Vault(root))
    return {f["id"]: f["detail"] for f in found if f["kind"] == "stale_lesson"}


def used_on(root, pid, days_ago):
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="external",
        now=dt.datetime.now(dt.UTC) - dt.timedelta(days=days_ago),
        fields={"payload": {"kind": "lesson_outcome", "playbook": pid, "verdict": "helped"}},
    )


def test_lint_flags_a_changed_linked_page_and_names_it(root):
    proof = note(root, "notes/proof.md", "title: Proof\nkind: note\n", "# Proof\n\nA fact.")
    age(lesson(root, "a", "[[proof]]"), 200)
    age(proof, 10)  # changed after the lesson's own file date
    assert stale(root) == {
        "a": "[[proof]], which its Evidence links, changed after the playbook "
        f"was last used ({dt.date.fromtimestamp(time.time() - 200 * 86400)}"
        ")"
    }


def test_lint_flags_a_changed_cue_page(root):
    proof = note(root, "notes/rule.md", "title: Rule\nkind: note\n", "# Rule\n\nx")
    age(lesson(root, "a", cue="When [[rule]] applies.", evidence="x"), 200)
    age(proof, 5)
    assert "[[rule]], which its Cue links" in stale(root)["a"]


def test_lint_flags_a_missing_evidence_page(root):
    age(lesson(root, "a", "[[gone-page]]"), 200)
    assert stale(root) == {"a": "its Evidence links [[gone-page]], which no longer exists"}


def test_lint_does_not_flag_a_playbook_used_lately_or_a_page_not_changed(root):
    proof = note(root, "notes/proof.md", "title: Proof\nkind: note\n", "# Proof\n\nA fact.")
    age(proof, 300)
    age(lesson(root, "unchanged", "[[proof]]"), 200)
    age(lesson(root, "lately", "[[proof]] [[gone-page]]"), 200)
    used_on(root, "lately", 3)
    age(lesson(root, "young", "[[gone-page]]"), 5)  # never used, but its file is not old
    assert stale(root) == {}


def test_lint_flags_after_the_last_use_not_the_file_date(root):
    proof = note(root, "notes/proof.md", "title: Proof\nkind: note\n", "# Proof\n\nA fact.")
    age(proof, 150)
    age(lesson(root, "a", "[[proof]]"), 200)
    used_on(root, "a", 100)  # used 100 days ago, after the page last changed
    assert stale(root) == {}
    age(proof, 40)  # the page changed after that use
    assert "[[proof]]" in stale(root)["a"]


def test_lint_never_names_a_private_page_or_flags_a_private_playbook(root):
    sec = note(root, "notes/secret.md", "title: S\nkind: note\nprivate: true\n", "# S\n\nx")
    age(lesson(root, "a", "[[secret]]"), 200)
    age(lesson(root, "p", "[[gone-page]]", private=True), 200)
    age(sec, 5)
    assert stale(root) == {}


def test_lint_caps_stale_lesson_like_too_specific():
    assert lint.KIND_CAP["stale_lesson"] == lint.KIND_CAP["too_specific"] == 10
    assert lint.SEVERITY.index("stale_lesson") == lint.SEVERITY.index("too_specific") + 1


# ---- lessons list ------------------------------------------------------------------------------


def test_lessons_list_rows_and_private_hidden_without_the_flag(root):
    lesson(root, "good", title="Good one")
    lesson(root, "sick", title="Sick one")
    lesson(root, "hush", private=True)
    note(root, "notes/plain.md", "title: Plain\nkind: note\n", "# Plain")
    raw_outcome(root, "good", "helped", "claude-ai")
    raw_outcome(root, "good", "helped", "gemini")
    raw_outcome(root, "good", "no_effect", "gemini")
    hurt(root, "sick", 2)
    rows = json.loads(cli(root, "lessons", "list", "--json").output)
    assert [r["id"] for r in rows] == ["good", "sick"]
    good, sick = rows
    assert good["served"] is True and good["reason"] == ""
    assert good["counts"] == {"helped": 2, "hurt": 0, "no_effect": 1, "confounded": 0}
    assert good["clients"] == ["gemini", "claude-ai"] and good["last"] == today()
    assert sick["served"] is False and sick["reason"] == "hurt 2, helped 0 in the last 2 uses"
    out = cli(root, "lessons", "list").output.splitlines()
    assert out[0].startswith(
        f"good: Good one | served | helped 2 hurt 0 no_effect 1 confounded 0 | last {today()}"
    )
    assert "not served: hurt 2, helped 0 in the last 2 uses" in out[1] and len(out) == 2
    every = json.loads(cli(root, "lessons", "list", "--json", "--private").output)
    (h,) = [r for r in every if r["id"] == "hush"]
    assert h["served"] is False and h["reason"].startswith("private")


def test_lessons_list_says_why_an_agents_playbook_is_not_served(root):
    from conftest import run

    async def go(c):
        await c(
            "keepfold_add",
            {"kind": "note", "title": "Agent book", "fields": {"tags": ["playbook"]}},
        )

    run(root, go)
    (r,) = json.loads(cli(root, "lessons", "list", "--json").output)
    assert (r["id"], r["served"], r["reason"]) == (
        "agent-book",
        False,
        "waiting for your confirmation",
    )


def test_lessons_list_prints_a_hostile_title_plain(root):
    lesson(root, "evil", title='"<b>Bold</b>\\nsecond [x](http://evil.test/a) line"')
    out = cli(root, "lessons", "list").output
    assert "<b>" not in out and "evil.test" not in out and len(out.strip().splitlines()) == 1
    assert out.startswith("evil: Bold second x line | served")


def test_lessons_has_no_args_help():
    r = CliRunner().invoke(cli_app, ["lessons"])
    assert "list" in r.output and "retire" in r.output and "outcome" in r.output


def test_nothing_is_stored_a_withheld_fold_writes_no_file(root):
    lesson(root, "a")
    hurt(root, "a", 2)
    before = sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts)
    mtimes = {p: p.stat().st_mtime_ns for p in before}
    assert lesson_health.withheld(Vault(root), EventLog(Vault(root)).iter_events())
    after = sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts)
    assert after == before and all(p.stat().st_mtime_ns == mtimes[p] for p in after)
    assert events(root)  # the outcomes are the only inputs
