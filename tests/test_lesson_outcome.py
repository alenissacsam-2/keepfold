"""R82 L2: keepfold_log(kind="lesson_outcome"), and `keepfold lessons outcome` for the owner's own
verdict. The event is a `log` event with payload {kind, playbook, verdict, evidence?}; the server
stamps id, ts, day, source and grader.client, so the MCP path (source tutor) and the CLI path
(source external) are told apart by `source`, never by a payload field."""

import pytest
from conftest import events, note, run
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.events import EventLog, live
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

VERDICTS = ("helped", "hurt", "no_effect", "confounded")
STAMPED = ("id", "ts", "day", "source", "predicted_p", "grader")


def book(root, id, tags="[playbook]", extra=""):
    note(
        root,
        f"notes/{id}.md",
        f"title: {id}\nkind: note\ntags: {tags}\n{extra}",
        f"# {id}\n\n## Steps\n- Lead with the result.",
    )


@pytest.fixture
def pb(root):
    book(root, "cv-bullets")
    book(root, "diary", extra="private: true\n")
    book(root, "plain-note", tags="[idea]")
    return root


def outcomes(root, source=None):
    return [
        e
        for e in events(root)
        if (e.get("payload") or {}).get("kind") == "lesson_outcome"
        and (source is None or e["source"] == source)
    ]


def log(root, payload, key=None):
    out = {}

    async def body(call):
        args = {"kind": "lesson_outcome", "payload": payload}
        out.update(await call("keepfold_log", {**args, **({"key": key} if key else {})}))

    run(root, body)
    return out


@pytest.mark.parametrize("verdict", VERDICTS)
def test_each_verdict_is_logged_with_server_stamps(pb, verdict):
    out = log(pb, {"playbook": "cv-bullets", "verdict": verdict, "evidence": "tests went green"})
    assert out["recorded"] == 1 and "error" not in out
    [e] = outcomes(pb)
    assert e["kind"] == "log" and e["source"] == "tutor"
    assert e["payload"] == {
        "kind": "lesson_outcome",
        "playbook": "cv-bullets",
        "verdict": verdict,
        "evidence": "tests went green",
    }
    assert e["id"] and e["ts"] and e["day"] and e["session"].startswith("s_")
    assert e["grader"]["client"] and "model" in e["grader"] and "object" not in e


def test_wiki_link_form_and_no_evidence(pb):
    log(pb, {"playbook": "[[cv-bullets]]", "verdict": "helped"})
    [e] = outcomes(pb)
    assert e["payload"] == {"kind": "lesson_outcome", "playbook": "cv-bullets", "verdict": "helped"}


def refused(root, payload):
    out = log(root, payload)
    assert out["error"] == "invalid_argument", out
    assert outcomes(root) == []  # nothing written
    return out["message"]


def test_unknown_not_playbook_and_private_read_the_same(pb):
    msgs = [
        refused(pb, {"playbook": i, "verdict": "helped"}) for i in ("nope", "plain-note", "diary")
    ]
    assert (
        msgs[0].replace("nope", "X")
        == msgs[1].replace("plain-note", "X")
        == msgs[2].replace("diary", "X")
    )
    assert "playbook" in msgs[0]
    assert "private" not in msgs[2].lower()


def test_bad_verdict_lists_the_four(pb):
    for bad in ("good", "", None, 3, ["helped"]):
        msg = refused(pb, {"playbook": "cv-bullets", "verdict": bad})
        assert all(v in msg for v in VERDICTS)
    assert all(v in refused(pb, {"playbook": "cv-bullets"}) for v in VERDICTS)


def test_missing_or_bad_playbook(pb):
    refused(pb, {"verdict": "helped"})
    for bad in (None, 7, ["cv-bullets"], "../x", "A B", "x" * 300):
        refused(pb, {"playbook": bad, "verdict": "helped"})


@pytest.mark.parametrize("name", [*STAMPED, "kind", "extra"])
def test_an_extra_key_is_refused_each_stamped_name_too(pb, name):
    msg = refused(pb, {"playbook": "cv-bullets", "verdict": "helped", name: "x"})
    assert name in msg


def test_evidence_is_one_short_line(pb):
    ok = {"playbook": "cv-bullets", "verdict": "helped"}
    assert "300" in refused(pb, {**ok, "evidence": "e" * 301})
    refused(pb, {**ok, "evidence": 5})
    refused(pb, {**ok, "evidence": "two\nlines"})
    assert log(pb, {**ok, "evidence": "e" * 300})["recorded"] == 1


def test_a_key_retry_writes_nothing(pb):
    p = {"playbook": "cv-bullets", "verdict": "hurt"}
    log(pb, p, key="k-1")
    [first] = outcomes(pb)
    log(pb, p, key="k-1")
    assert outcomes(pb) == [first]


def test_void_cancels_one(pb):
    log(pb, {"playbook": "cv-bullets", "verdict": "hurt"})
    log(pb, {"playbook": "cv-bullets", "verdict": "helped"})
    first, second = outcomes(pb)
    out = None

    async def body(call):
        nonlocal out
        out = await call(
            "keepfold_log",
            {"kind": "void", "payload": {"event_id": first["id"], "reason": "wrong lesson"}},
        )

    run(pb, body)
    assert out["voided"] == first["id"]
    kept = [
        e["id"]
        for e in live(EventLog(Vault(pb)).iter_events())
        if (e.get("payload") or {}).get("kind") == "lesson_outcome"
    ]
    assert kept == [second["id"]]


def cli(*args, ok=True):
    r = CliRunner().invoke(app, [str(a) for a in args])
    if ok:
        assert r.exit_code == 0, r.output
    return r


def test_cli_writes_the_same_event_with_its_own_source(pb):
    log(pb, {"playbook": "cv-bullets", "verdict": "helped", "evidence": "x"})
    cli("lessons", "outcome", "[[cv-bullets]]", "helped", "--evidence", "x", "--vault", pb)
    [mcp] = outcomes(pb, "tutor")
    [mine] = outcomes(pb, "external")
    assert mine["payload"] == mcp["payload"] and mine["session"] == "cli"
    assert mine["source"] != mcp["source"] and mine["id"] != mcp["id"] and mine["ts"]


def test_cli_refuses_like_the_tool_and_writes_nothing(pb):
    before = events(pb)
    for args in (
        ("cv-bullets", "good"),
        ("nope", "helped"),
        ("plain-note", "helped"),
        ("diary", "helped"),
        ("cv-bullets", "helped", "--evidence", "e" * 301),
    ):
        r = cli("lessons", "outcome", *args, "--vault", pb, ok=False)
        assert r.exit_code == 1 and "invalid_argument" in r.output
    assert events(pb) == before
    assert cli("lessons", "outcome", "diary", "helped", "--vault", pb, ok=False).output.replace(
        "diary", "X"
    ) == cli("lessons", "outcome", "nope", "helped", "--vault", pb, ok=False).output.replace(
        "nope", "X"
    )


def test_outcomes_load_back_through_events_live(pb):
    log(pb, {"playbook": "cv-bullets", "verdict": "confounded"})
    cli("lessons", "outcome", "cv-bullets", "no_effect", "--vault", pb)
    got = [
        e
        for e in live(EventLog(Vault(pb)).iter_events())
        if (e.get("payload") or {}).get("kind") == "lesson_outcome"
    ]
    assert [(e["source"], e["payload"]["verdict"]) for e in got] == [
        ("tutor", "confounded"),
        ("external", "no_effect"),
    ]


def test_a_page_the_view_hides_reads_like_an_unknown_one(pb):
    # the MCP path passes the index's `_private` (a private parent, a page withheld from the app)
    from keepfold.events import lesson_outcome_payload
    from keepfold.vault import VaultError

    v = Vault(pb)
    assert lesson_outcome_payload(v, {"playbook": "cv-bullets", "verdict": "helped"})
    msgs = []
    for pid, hidden in (("cv-bullets", {"cv-bullets"}), ("nope", set())):
        with pytest.raises(VaultError) as e:
            lesson_outcome_payload(v, {"playbook": pid, "verdict": "helped"}, hidden=hidden)
        msgs.append(str(e.value).replace(pid, "X"))
    assert msgs[0] == msgs[1]
