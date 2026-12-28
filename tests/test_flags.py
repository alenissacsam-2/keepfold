"""SETUP (Wave B): the config switches' defaults and fail-closed reads, doctor's unknown-key scan
knowing their keys, and `source: "night"` never taken from a tool payload (I2)."""

import pytest
from conftest import events, run

from keepfold import doctor, flags, taint

DEFAULTS = {
    flags.night: True,  # the student edition, which an unset edition reads as
    flags.warm_hook: True,
    flags.prime_rank: "words",
    flags.ask_gate: False,
    flags.date_conflicts: False,  # the held-out check failed (docs/benchmarks/dates.md)
    flags.mcp_tools: "student",  # the student default
}


def cfg(home, text):
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(text, encoding="utf-8")


def test_defaults(home):
    for fn, want in DEFAULTS.items():
        assert fn() == want, fn.__name__


def test_set_values_are_read(home):
    cfg(home, "app: {night: true, warm_hook: true}\nprime: {rank: other}\nmcp: {tools: few}\n")
    assert (flags.night(), flags.warm_hook(), flags.prime_rank(), flags.mcp_tools()) == (
        True,
        True,
        "other",
        "few",
    )


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("", True),  # unset: on for the student edition
        ("edition: personal\n", True),
        ("edition: business\n", False),
        ("edition: business\napp: {night: true}\n", True),
        ("app: {night: false}\n", False),
        ("edition: personal\napp: {night: false}\n", False),
        ("app: {night: 1}\n", True),  # not a boolean: the default
    ],
)
def test_night_is_on_by_default_except_for_business_and_off_only_when_set_false(home, text, want):
    cfg(home, text)
    assert flags.night() is want


@pytest.mark.parametrize(
    "text",
    [
        "app: {night: yes please, warm_hook: 1}\nprime: 3\nmcp: [x]\n",
        "app: [night]\nprime: {rank: 5}\nmcp: {tools: ''}\n",
    ],
)
def test_odd_values_give_the_defaults(home, text):
    cfg(home, text)
    for fn, want in DEFAULTS.items():
        assert fn() == want, fn.__name__


@pytest.mark.gate("G17")
def test_a_broken_config_fails_closed(home):
    cfg(home, "app:\n\tnight: true\n")  # a tab: unreadable
    assert taint.config_error() is not None
    for fn, want in DEFAULTS.items():
        assert fn() == (False if fn is flags.night else want), fn.__name__  # the night stays off


def test_doctor_does_not_warn_on_the_new_keys(home):
    cfg(
        home,
        "exclude: [x]\napp: {night: true, warm_hook: true}\nprime: {rank: words}\n"
        "mcp: {tools: all}\n",
    )
    assert taint.unknown_keys() == []
    assert doctor.check_exclude()[0] == "PASS"


def test_a_payload_source_night_gets_the_servers_source(root):
    async def body(call):
        await call("keepfold_start", {"model": "test-model"})
        await call(
            "keepfold_log",
            {
                "kind": "self_report",
                "payload": {"concept": "arrays-basics", "verdict": "correct", "source": "night"},
            },
        )
        await call("keepfold_end", {})

    run(root, body)
    assert "night" not in [e["source"] for e in events(root)]
