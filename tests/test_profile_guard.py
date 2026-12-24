"""X-SEC 3: an AI app's inference about me/profile (who the user is) waits for Approve in the
Keepfold app like a teaching rule; their own words (user_confirmed) are written at once."""

import pytest
from conftest import pipeline_patch, run

from keepfold import claims
from keepfold.app import server
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

GUESS = {
    "id": "me/profile",
    "op": "append_to_section",
    "target": "Brief",
    "text": "- Is a night owl",
}


@pytest.fixture
def app(root):
    (root / ".keepfold").mkdir(exist_ok=True)
    return server.App(root)


def profile(root) -> str:
    return (root / "me" / "profile.md").read_text("utf-8")


def test_an_unconfirmed_profile_line_becomes_a_card_and_writes_nothing(root, app):
    before = profile(root)

    async def body(call):
        for _ in range(2):  # a repeat is still one waiting line
            out = await call("keepfold_patch", GUESS)
            assert (out["changed"], out["queued"]) == (False, True)
            assert "awaits the user's OK" in out["summary"]

    run(root, body)
    assert profile(root) == before
    (p,) = app.review()["pending"]
    assert (p["page"], p["section"], p["text"]) == ("profile", "Brief", "Is a night owl")


def test_approving_the_card_writes_the_line_as_the_users_click(root, app):
    async def body(call):
        await call("keepfold_patch", GUESS)

    run(root, body)
    (p,) = app.review()["pending"]
    app.review_approve({"key": p["key"]})
    assert "Is a night owl" in profile(root)
    assert app.review()["pending"] == []
    v = Vault(root)
    (row,) = [r for r in claims.tiers(v, EventLog(v).iter_events()) if "night owl" in r["text"]]
    assert (row["tier"], row["confirm"]) == ("confirmed", "clicked")


def test_their_own_words_are_written_at_once(root, app):
    async def body(call):
        out = await call("keepfold_patch", {**GUESS, "user_confirmed": True})
        assert out["changed"] is True and not out.get("queued")

    run(root, body)
    assert "Is a night owl" in profile(root)
    assert app.review()["pending"] == []


def test_the_sweep_never_files_a_waiting_profile_line_as_a_guess(root, app):
    async def body(call):
        await call("keepfold_patch", GUESS)

    run(root, body)
    from keepfold.tools.keepfold import Keepfold

    Keepfold(Vault(root)).tidy()
    assert "night owl" not in profile(root)
    assert [p["page"] for p in app.review()["pending"]] == ["profile"]


def test_other_claim_pages_still_take_a_guess_at_once(root):
    (root / "me" / "preferences.md").write_bytes(b"# Preferences\n\n## Coding\n")

    async def body(call):
        out = await call(
            "keepfold_patch",
            {
                "id": "me/preferences",
                "op": "append_to_section",
                "target": "Coding",
                "text": "- Vim",
            },
        )
        assert out["changed"] is True

    run(root, body)
    assert "Vim" in (root / "me" / "preferences.md").read_text("utf-8")


def test_keepfolds_own_passes_still_write_their_guesses(root):
    """The fact harvest, the night and imports call the method in process: their lines are
    stamped guesses (served `(ask)`), not cards."""
    out = pipeline_patch(root, **GUESS)
    assert out["changed"] is True
    assert "night owl" in profile(root)


def test_a_line_for_a_section_the_page_lacks_is_refused_not_queued(root, app):
    async def body(call):
        out = await call("keepfold_patch", {**GUESS, "target": "Nope"})
        assert out["error"] == "invalid_argument"

    run(root, body)
    assert app.review()["pending"] == []
