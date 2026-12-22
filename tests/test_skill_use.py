"""`keepfold_log(kind="skill_use")`: names only, strict validation, plumbing dropped. The event
is a `log` event with payload {kind, task?, used, playbook?, verdict?}; the server stamps id, ts,
day, source and grader.client."""

import pytest
from conftest import events, note, run

from keepfold.events import EventLog, live
from keepfold.skill_use import is_plumbing
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

STAMPED = ("id", "ts", "day", "source", "predicted_p", "grader", "kind")


@pytest.fixture
def pb(root):
    for pid, tags, extra in (
        ("cv-bullets", "[playbook]", ""),
        ("diary", "[playbook]", "private: true\n"),
        ("plain-note", "[idea]", ""),
    ):
        note(
            root, f"notes/{pid}.md", f"title: {pid}\nkind: note\ntags: {tags}\n{extra}", f"# {pid}"
        )
    return root


def uses(root):
    return [e for e in events(root) if (e.get("payload") or {}).get("kind") == "skill_use"]


def log(root, payload, key=None):
    out = {}

    async def body(call):
        args = {"kind": "skill_use", "payload": payload}
        out.update(await call("keepfold_log", {**args, **({"key": key} if key else {})}))

    run(root, body)
    return out


def refused(root, payload):
    out = log(root, payload)
    assert out["error"] == "invalid_argument", out
    assert uses(root) == []  # nothing written
    return out["message"]


def test_a_valid_call_appends_one_stamped_event(pb):
    out = log(
        pb,
        {
            "task": "design an app for a shop",
            "used": ["skill:impeccable", "skill:brainstorming", "mcp:figma", "agent:Explore"],
            "playbook": "[[cv-bullets]]",
            "verdict": "helped",
        },
    )
    assert out["recorded"] == 1 and "error" not in out
    [e] = uses(pb)
    assert e["kind"] == "log" and e["source"] == "tutor"
    assert e["payload"] == {
        "kind": "skill_use",
        "task": "design an app for a shop",
        "used": ["skill:impeccable", "skill:brainstorming", "mcp:figma", "agent:Explore"],
        "playbook": "cv-bullets",
        "verdict": "helped",
    }
    assert e["id"] and e["ts"] and e["day"] and e["grader"]["client"] and "object" not in e


def test_task_playbook_and_verdict_are_optional(pb):
    log(pb, {"used": ["skill:impeccable"]})
    [e] = uses(pb)
    assert e["payload"] == {"kind": "skill_use", "used": ["skill:impeccable"]}


@pytest.mark.parametrize("name", [*STAMPED, "message", "args"])
def test_an_extra_key_is_refused_each_stamped_name_too(pb, name):
    msg = refused(pb, {"used": ["skill:impeccable"], name: "x"})
    assert name in msg and ("server fills" in msg) == (name in STAMPED)


@pytest.mark.parametrize(
    "bad",
    ["impeccable", "tool:x", "skill:", "skill:a b", "skill:x\n", "skill:" + "a" * 61, 7, None, ""],
)
def test_a_bad_name_is_refused(pb, bad):
    refused(pb, {"used": ["skill:impeccable", bad]})


def test_used_must_be_a_list_of_one_to_twelve(pb):
    for bad in (None, "skill:impeccable", [], {"skill:a": 1}):
        refused(pb, {"used": bad})
    refused(pb, {"task": "x"})
    refused(pb, {"used": [f"skill:s{i}" for i in range(13)]})
    assert log(pb, {"used": [f"skill:s{i}" for i in range(12)]})["recorded"] == 1


def test_task_is_one_line_of_at_most_100(pb):
    ok = {"used": ["skill:impeccable"]}
    assert "100" in refused(pb, {**ok, "task": "t" * 101})
    refused(pb, {**ok, "task": 5})
    refused(pb, {**ok, "task": "two\nlines"})
    assert log(pb, {**ok, "task": "t" * 100})["recorded"] == 1


@pytest.mark.parametrize(
    "name",
    [
        "mcp:savvy-progress",
        "mcp:mcp__savvy-progress__step",
        "mcp:ccd_session",
        "mcp:mcp__ccd_directory__change_directory",
        "mcp:visualize",
        "mcp:scheduled-tasks",
        "mcp:keepfold",
        "mcp:mcp__keepfold__keepfold_log",
        "mcp:mcp__cortex__cortex_prime",
        "mcp:plugin:keepfold:keepfold",
        "skill:keepfold",
        "skill:keepfold:keepfold",
        "skill:cortex",
        "slash:model",
        "slash:compact",
    ],
)
def test_plumbing_names_are_plumbing(name):
    assert is_plumbing(name)


@pytest.mark.parametrize(
    "name",
    ["skill:impeccable", "mcp:figma", "slash:review", "skill:keepfold-notes", "agent:Explore"],
)
def test_real_work_is_not_plumbing(name):
    assert not is_plumbing(name)


def test_plumbing_is_dropped_and_repeats_merged(pb):
    log(
        pb,
        {
            "used": [
                "mcp:savvy-progress",
                "skill:impeccable",
                "slash:model",
                "skill:keepfold",
                "skill:impeccable",
                "mcp:visualize",
            ]
        },
    )
    [e] = uses(pb)
    assert e["payload"]["used"] == ["skill:impeccable"]


def test_an_all_plumbing_list_is_refused(pb):
    msg = refused(pb, {"used": ["mcp:savvy-progress", "slash:compact", "skill:keepfold"]})
    assert "plumbing" in msg


def test_bad_verdict_lists_the_four(pb):
    for bad in ("good", "", 3, ["helped"]):
        msg = refused(pb, {"used": ["skill:impeccable"], "verdict": bad})
        assert all(v in msg for v in ("helped", "hurt", "no_effect", "confounded"))


def test_unknown_not_playbook_and_private_read_the_same(pb):
    msgs = [
        refused(pb, {"used": ["skill:impeccable"], "playbook": i})
        for i in ("nope", "plain-note", "diary")
    ]
    assert (
        msgs[0].replace("nope", "X")
        == msgs[1].replace("plain-note", "X")
        == msgs[2].replace("diary", "X")
    )
    assert "private" not in msgs[2].lower()
    for bad in (7, ["cv-bullets"], "../x", "x" * 300):
        refused(pb, {"used": ["skill:impeccable"], "playbook": bad})


def test_a_key_retry_writes_nothing(pb):
    p = {"used": ["skill:impeccable"]}
    log(pb, p, key="k-1")
    [first] = uses(pb)
    log(pb, p, key="k-1")
    assert uses(pb) == [first]


def test_a_voided_event_is_ignored_by_live(pb):
    log(pb, {"used": ["skill:impeccable"]})
    log(pb, {"used": ["skill:brainstorming"]})
    first, second = uses(pb)

    async def body(call):
        await call(
            "keepfold_log",
            {"kind": "void", "payload": {"event_id": first["id"], "reason": "wrong"}},
        )

    run(pb, body)
    kept = [
        e["id"]
        for e in live(EventLog(Vault(pb)).iter_events())
        if (e.get("payload") or {}).get("kind") == "skill_use"
    ]
    assert kept == [second["id"]]
