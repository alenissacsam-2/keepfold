"""R04: half-life classes for me/ claim lines. A line whose last confirmation, edit or creation is
older than its page's half-life is served (ask), like a guess; nothing is stored and its status
never changes."""

from datetime import UTC, date, datetime, timedelta

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import claims, prime
from keepfold.events import local_day
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)
DAY = local_day(NOW)
ASK = " (ask)"
SECTION = {"goals": "Now", "preferences": "Coding"}  # any other page: "Notes"


def cid(i: int) -> str:
    return f"c-a{chr(97 + i)}aaa"


def aged(days: int) -> str:
    return (date.fromisoformat(DAY) - timedelta(days=days)).isoformat()


def page(root, name, *lines, front=""):
    (root / "me").mkdir(exist_ok=True)
    body = "".join(f"{ln}\n" for ln in lines)
    (root / "me" / f"{name}.md").write_text(
        f"{front}# {name}\n\n## {SECTION.get(name, 'Notes')}\n{body}", encoding="utf-8"
    )


def change(cid, day, pg="preferences"):
    """A yes clicked in the Keepfold app: tier confirmed, never a late relay."""
    return {
        "kind": "change",
        "day": day,
        "session": "s1",
        "payload": {
            "change": {
                "id": pg,
                "kind": "me",
                "tier": "confirmed",
                "claim": cid,
                "confirm": "clicked",
            }
        },
    }


def reconfirm(cid, day, eid="e1"):
    return {
        "kind": "log",
        "id": eid,
        "day": day,
        "payload": {"kind": "reconfirm", "claim": cid, "verdict": "yes"},
    }


def labels(root, events, today=DAY):
    served = prime.served_claims(Vault(root), list(events), today=today)
    return {text: lab for (_, _, text), (lab, _) in served.items()}


def one(root, pg, days, text="Line one", extra=""):
    page(root, pg, f"- {text}{extra} ^c-aaaaa")
    return labels(root, [change("c-aaaaa", aged(days), pg)])[f"{text}{extra}"]


@pytest.mark.parametrize("pg,life", [("goals", 30), ("preferences", 180), ("setup", 180)])
def test_class_boundaries(tmp_path, pg, life):
    """Older than the half-life is asked about; exactly the half-life is not."""
    assert claims.HALF_LIFE[pg] == life
    assert one(tmp_path, pg, life - 1) == ""
    assert one(tmp_path, pg, life) == ""
    assert one(tmp_path, pg, life + 1) == ASK


@pytest.mark.parametrize("pg", ["profile", "personality", "core", "voice"])
def test_stable_pages_never_go_stale(tmp_path, pg):
    assert pg not in claims.HALF_LIFE
    assert one(tmp_path, pg, 3650) == ""


def test_a_reconfirm_resets_the_clock(tmp_path):
    page(tmp_path, "preferences", "- Likes tea ^c-aaaaa")
    old = change("c-aaaaa", aged(400))
    assert labels(tmp_path, [old]) == {"Likes tea": ASK}
    assert labels(tmp_path, [old, reconfirm("c-aaaaa", aged(10))]) == {"Likes tea": ""}
    # a yes 200 days ago is itself older than 180 days
    assert labels(tmp_path, [old, reconfirm("c-aaaaa", aged(200))]) == {"Likes tea": ASK}
    # a voided yes counts for nothing
    void = {"kind": "void", "ref": "e1"}
    assert labels(tmp_path, [old, reconfirm("c-aaaaa", aged(10)), void]) == {"Likes tea": ASK}
    # a rewrite (a newer change event) resets it too
    assert labels(tmp_path, [old, change("c-aaaaa", aged(5))]) == {"Likes tea": ""}


def test_stamps_in_the_line_date_it(tmp_path):
    assert one(tmp_path, "preferences", 400, "Likes tea", f" (confirmed {aged(10)})") == ""
    assert one(tmp_path, "preferences", 400, "Likes tea", f" (confirmed {aged(300)})") == ASK
    assert one(tmp_path, "preferences", 400, "Likes tea", f" (since {aged(10)})") == ""


def test_an_undated_line_is_not_marked(tmp_path):
    """No event and no stamp: its age is unknown, so no mark (as review.stale)."""
    page(tmp_path, "preferences", "- Typed by hand ^c-aaaaa")
    assert labels(tmp_path, []) == {"Typed by hand": ""}


def test_until_lines_keep_their_own_expiry(tmp_path):
    """A line with its own `(until …)` day is not aged by the half-life; past its day it is
    dropped as before."""
    live = one(tmp_path, "preferences", 400, "Exam prep", " (until 2099-01-01)")
    assert live == ""
    page(tmp_path, "preferences", "- Exam prep (until 2026-01-01) ^c-aaaaa")
    parts, _ = prime.core(Vault(tmp_path), "exam prep", [change("c-aaaaa", aged(400))], NOW)
    assert not any("Exam prep" in p for p in parts)


def test_guesses_and_the_status_are_unchanged(tmp_path):
    """A half-life only adds the (ask) label: the row stays live, no property is written."""
    page(tmp_path, "goals", "- Learn Rust ^c-aaaaa")
    v = Vault(tmp_path)
    before = (tmp_path / "me" / "goals.md").read_bytes()
    assert labels(tmp_path, [change("c-aaaaa", aged(90), "goals")]) == {"Learn Rust": ASK}
    assert [r["status"] for r in claims.rows(v)] == ["live"]
    assert (tmp_path / "me" / "goals.md").read_bytes() == before
    assert not list(tmp_path.glob("**/*half*"))


def test_served_by_prime_with_the_legend(tmp_path):
    page(tmp_path, "preferences", "- Old habit ^c-aaaaa", "- Fresh habit ^c-bbbbb")
    evs = [change("c-aaaaa", aged(300)), change("c-bbbbb", aged(3))]
    parts, _ = prime.core(Vault(tmp_path), "habit", evs, NOW)
    block = next(p for p in parts if p.startswith("## Preferences\n"))
    assert "- [Coding] Old habit (ask)" in block and "- [Coding] Fresh habit\n" in block
    assert not any(p.startswith("## Learned lately") for p in parts)  # a guess's block
    assert any(p.startswith("## How to read the claims\n") for p in parts)


@pytest.mark.parametrize("private", [False, True])
def test_context_over_mcp_marks_old_lines_and_withholds_private_pages(root_plain, private):
    from conftest import run

    page(
        root_plain,
        "preferences",
        "- Old habit (confirmed 2026-01-01) ^c-aaaaa",
        front="---\nprivate: true\n---\n" if private else "",
    )

    async def body(call):
        ctx = (await call("keepfold_context"))["context"]
        if private:
            assert "Old habit" not in ctx and "(ask)" not in ctx
        else:
            assert "Old habit" in ctx and "(ask)" in ctx

    run(root_plain, body)


def test_no_today_means_no_half_life(tmp_path):
    """Callers that pass no day (rules files, export) serve as before."""
    page(tmp_path, "preferences", "- Likes tea ^c-aaaaa")
    old = [change("c-aaaaa", aged(400))]
    assert {
        t: lab for (_, _, t), (lab, _) in prime.served_claims(Vault(tmp_path), old).items()
    } == {"Likes tea": ""}


@settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    ages=st.lists(st.integers(0, 5000), min_size=7, max_size=7),
    yes=st.lists(st.one_of(st.none(), st.integers(0, 5000)), min_size=7, max_size=7),
)
def test_serving_is_pure_and_matches_the_class(tmp_path_factory, ages, yes):
    """The same vault and events give the same marks twice, and each mark is exactly 'older
    than the page's half-life since its latest touch'."""
    root = tmp_path_factory.mktemp("hl")
    names = claims.PAGES
    for i, pg in enumerate(names):
        page(root, pg, f"- Line {pg} ^{cid(i)}")
    events = []
    for i, pg in enumerate(names):
        events.append(change(cid(i), aged(ages[i]), pg))
        if yes[i] is not None:
            events.append(reconfirm(cid(i), aged(yes[i]), f"e{i}"))
    first, second = labels(root, events), labels(root, events)
    assert first == second
    for i, pg in enumerate(names):
        touch = min([ages[i], *(y for y in [yes[i]] if y is not None)])
        life = claims.HALF_LIFE.get(pg)
        assert first[f"Line {pg}"] == (ASK if life is not None and touch > life else "")
