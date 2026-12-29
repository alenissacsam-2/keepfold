"""keepfold.capture.capture on a fixture vault, with no app in the way: the shell's `/add` and the
app's hotkey box share it. A runner like the app's `_with_core` (an `app_clicks` core, its session
closed at once); made-up vaults and a temp home only."""

import socket
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from keepfold import capture as cap_mod
from keepfold.capture import CAPTURE_MAX, capture
from keepfold.events import EventLog, local_day
from keepfold.tools.keepfold import Keepfold
from keepfold.vault import Vault


def _today() -> date:
    return date.fromisoformat(local_day(datetime.now(UTC)))


@pytest.fixture
def run(root_committed, home):
    core = Keepfold(Vault(root_committed))
    core.app_clicks = True

    def go(fn, summary):
        try:
            return fn(core)
        finally:
            if core.sessions.current is not None:
                core.sessions.close(summary=summary)

    go.root = root_committed
    return go


def _changes(root) -> set:  # a refusal may open and close a session, but changes nothing
    return {e["id"] for e in EventLog(Vault(root)).iter_events() if e["kind"] == "change"}


def _journal(root) -> str:
    p = Vault(root).path_for("journal", _today().isoformat())
    lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
    return "\n".join(x for x in lines if x.startswith("- ") and " session " not in x)


def test_a_text_line_is_a_journal_line_with_its_dates_pinned(run):
    before = {e["id"] for e in EventLog(Vault(run.root)).iter_events()}
    out = capture("call mom tomorrow", run)
    assert out["kind"] == "journal" and out["said"].startswith("Added to today's journal ")
    tomorrow = (_today() + timedelta(days=1)).isoformat()
    assert f"call mom tomorrow ({tomorrow})" in _journal(run.root)
    new = [e["kind"] for e in EventLog(Vault(run.root)).iter_events() if e["id"] not in before]
    assert new == ["open", "change", "close"]  # one closed session: `keepfold undo` takes it back


def test_a_tag_goes_the_chats_way(run):
    out = capture("//pref: Short answers please", run)
    assert out == {"kind": "tag", "said": "//pref saved to me/preferences"}
    assert "Short answers please" in (run.root / "me/preferences.md").read_text("utf-8")
    assert capture("//pref: Short answers please", run)["said"] == "Already saved today."
    assert _journal(run.root) == ""


def test_off_is_not_a_capture(run):
    with pytest.raises(ValueError, match="//off only works in a chat"):
        capture("//off", run)


def test_a_link_is_saved_once_and_never_fetched(run, monkeypatch):
    def no_net(*a, **k):
        raise AssertionError("capture must not touch the network")

    monkeypatch.setattr(socket.socket, "connect", no_net)
    monkeypatch.setattr(socket, "create_connection", no_net)
    assert capture("  https://example.com/notes/graphs/  ", run) == {
        "kind": "link",
        "said": "Link saved",
    }
    (page,) = list(Vault(run.root).iter_notes("resource"))
    assert page.fields["title"] == "example.com/notes/graphs"
    assert page.fields["url"] == "https://example.com/notes/graphs/"
    out = capture("https://example.com/notes/graphs", run)  # no trailing slash: the same page
    assert out["said"] == "Already saved: example.com/notes/graphs"
    assert len(list(Vault(run.root).iter_notes("resource"))) == 1
    assert capture("read https://example.com/x later", run)["kind"] == "journal"  # in a sentence


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("   ", "Type something"),
        (None, "Type something"),
        (42, "Type something"),
        ("x" * (CAPTURE_MAX + 1), "1,000 characters"),
        ("<private>only this</private>", "never saved"),
        ("my key is sk-ant-api03-" + "a" * 40, "key or token"),
    ],
)
def test_refusals_write_nothing(run, text, said):
    before = _changes(run.root)
    with pytest.raises(ValueError) as e:
        capture(text, run)
    assert said.lower() in str(e.value).lower()
    assert _changes(run.root) == before and _journal(run.root) == ""


def test_the_size_limit_is_inclusive(run):
    assert capture("y" * CAPTURE_MAX, run)["kind"] == "journal"


def test_control_characters_are_stored_as_text(run):
    line = "note \x1b[31mred\x1b[0m $(touch pwned) `id` <script>x</script>"
    assert capture(line, run)["kind"] == "journal"
    assert not (run.root / "pwned").exists()
    saved = _journal(run.root)
    assert "$(touch pwned)" in saved and "<script>x</script>" in saved
    assert "\x1b[31mred" in saved  # kept verbatim as text


def test_every_write_goes_through_the_vault(run, monkeypatch):
    seen = []
    for name in ("write_text", "update_text", "append_event"):
        if (orig := getattr(Vault, name, None)) is not None:
            monkeypatch.setattr(
                Vault,
                name,
                lambda self, *a, _o=orig, _n=name, **k: (seen.append(_n), _o(self, *a, **k))[1],
            )
    capture("a plain line", run)
    assert seen  # something went through keepfold.vault, and capture.py writes no file itself
    src = Path(cap_mod.__file__).read_text(encoding="utf-8")
    assert "open(" not in src and "write_text" not in src and "os.replace" not in src
