"""The night's extract pass (keepfold.night.extract, N7 run 1): tier 0 over the chat backlog on
vault_mini with synthetic chat pages. D8 §12.3's extract list without tier 2: tier 0, no touch
for old chats, PLAN §11's 14-day rule, the caps, the attended skip and a private canary that is
never read; a second run adds nothing; the ledger seed; the per-tick batch; perf. Run 3:
RR-10 as one fold (review.ledger) with the night's pause, Resume and meta.legacy_rr10; the
fact harvest's hand-over while app.night is on."""

import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from conftest import events, note
from test_app import app as app  # noqa: F401 (fixture: a served App)
from test_app import call
from test_app import fakes as fakes  # noqa: F401 (fixture: nothing real runs or opens)
from test_app import vault as vault  # noqa: F401 (fixture)
from test_safety_net import AT, DAY, NOW, chat

from keepfold import chat_import, claims, fact_harvest, review, undo
from keepfold import safety_net as sn
from keepfold.events import EventLog, local_day
from keepfold.night import extract, proposals
from keepfold.night.ledger import Ledger, legacy
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

OLD = AT - timedelta(days=30)
OLD_WHEN, OLD_DAY = OLD.astimezone().strftime("%Y-%m-%d %H:%M"), local_day(OLD)
TODAY = local_day(NOW)  # the day caps counts; DAY (AT's) is a day earlier from 04:00 to 06:00
CANARY = "Zanzibarquux"
PLAYS = (
    "chess",
    "tennis",
    "cricket",
    "guitar",
    "piano",
    "violin",
    "badminton",
    "football",
    "hockey",
    "golf",
    "poker",
    "drums",
)


def go(root, **kw):
    return extract.run(Vault(root), **kw)


def old_chat(root, id, *turns):
    chat(root, id, *turns, when=OLD_WHEN, day=OLD_DAY)


def live(root):
    v = Vault(root)
    return {
        r["text"]: r for r in claims.tiers(v, EventLog(v).iter_events()) if r["status"] == "live"
    }


def files(root):
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}


def row(root, page):
    led = Ledger(Vault(root))
    try:
        return led.get(extract.PASS, page)
    finally:
        led.close()


# ---- tier 0 ------------------------------------------------------------------------------


def test_a_recent_chat_gives_a_guess_stamped_since_its_day_and_counts_candidates(root):
    chat(
        root,
        "c1",
        "I moved to Pune last month. Any good cafes near the station?",
        "We decided to go with SQLite for the cache.",
    )
    out = go(root)
    assert out["chats"] == 1 and out["saved"] == 1 and out["candidates"] == 1
    line = next(t for t in live(root) if t.startswith("Moved to Pune"))
    r = live(root)[line]
    assert r["tier"] == "agent" and claims.since(line) == DAY  # a guess, served (ask)
    c = next(
        e["payload"]["change"]
        for e in events(root)
        if e["kind"] == "change" and e["payload"]["change"].get("claim") == r["id"]
    )
    assert c["producer"] == extract.FACTS and c["ext"] == extract.EXT and c["chat"] == "c1"
    assert not any("SQLite" in t for t in live(root))  # a decision is never saved
    assert row(root, "c1")["state"] == "done" and row(root, "c1")["ext"] == extract.EXT


def test_an_old_chat_gives_only_its_typed_tags_and_those_only_propose(root):
    old_chat(root, "o1", "I moved to Pune last month.", "//pref: short answers in Malayalam")
    before = len(events(root))
    out = go(root)
    assert out["chats"] == 1 and "saved" not in out and out["tags"] == 1
    assert not any(t.startswith("Moved to Pune") for t in live(root))
    assert not any("Malayalam" in t for t in live(root))  # A11: an import's tag waits
    assert "short answers in Malayalam" in (root / "inbox.md").read_text(encoding="utf-8")
    new = events(root)[before:]
    assert not [
        e
        for e in new
        if e["kind"] in ("taught", "ask", "grade")
        or e.get("payload", {}).get("kind") in ("touch", "taught")
    ]  # no touch
    assert row(root, "o1")["ext"] == extract.EXT_TAGS
    # a tag chat_import already proposed (its key, the turn's day) is not proposed again
    old_chat(root, "o2", "//pref: short answers in Malayalam")
    n = len(events(root))
    assert go(root)["tags"] == 0 and len(events(root)) == n


def test_the_14_day_rule(root):
    for k, days in ((1, 13), (2, 15)):
        at = NOW - timedelta(days=days)
        chat(
            root,
            f"c{k}",
            f"I play {PLAYS[k]}.",
            when=at.astimezone().strftime("%Y-%m-%d %H:%M"),
            day=local_day(at),
        )
    assert go(root)["saved"] == 1
    assert {t.split(" (since")[0] for t in live(root)} >= {"Plays tennis"}
    assert not any(t.startswith("Plays cricket") for t in live(root))


def test_a_coding_page_is_read_only_through_its_in_my_words_lines(root):
    body = (
        f"# Coding in app\n\nTimeline: · Source: Claude Code · Date: {DAY}\n\n"
        "## What I asked\n- I live in Berlin\n\n## In my words\n\n"
        "**Me:** I moved to Pune last month.\n\n## Files touched\n- I work at Initech\n"
    )
    note(
        root,
        "resources/code1.md",
        'title: "Coding in app"\nkind: resource\nresource_type: other\n',
        body,
    )
    assert go(root)["saved"] == 1
    assert {t.split(" (since")[0] for t in live(root)} & {
        "Moved to Pune",
        "Lives in Berlin",
        "Works at Initech",
    } == {"Moved to Pune"}


# ---- skips --------------------------------------------------------------------------------


def test_a_private_chat_is_never_read(root, monkeypatch):
    seen = []
    for mod, name in ((fact_harvest, "tier0"), (sn, "chat_of"), (chat_import, "_hash")):
        real = getattr(mod, name)
        monkeypatch.setattr(
            mod,
            name,
            lambda *a, _r=real: (
                seen.append(" ".join(str(getattr(x, "body", x)) for x in a)) or _r(*a)
            ),
        )
    chat(root, "p1", f"I live in {CANARY}.", private=True)
    chat(root, "c1", "I moved to Pune last month.")
    out = go(root)
    assert out["skipped_private"] == 1 and out["saved"] == 1
    assert not [s for s in seen if CANARY in s]
    assert row(root, "p1")["state"] == "skip" and row(root, "p1")["hash"] is None
    for p, b in files(root).items():
        if p.name != "p1.md":
            assert CANARY.encode() not in b, p


def test_an_attended_chat_and_a_folded_copy_are_skipped(root):
    chat(root, "c1", "I moved to Pune last month.")
    chat(root, "c2", "I moved to Pune last month.")
    EventLog(Vault(root)).append(
        session="import",
        kind="log",
        source="imported",
        fields={"payload": {"kind": "harvested", "chats": ["c1"], "dupes": {"c2": "c1"}}},
    )
    out = go(root)
    assert out["skipped_attended"] == 1 and out["skipped_copy"] == 1 and "saved" not in out


# ---- idempotency, batches, the seed ------------------------------------------------------


def test_a_second_run_adds_no_event_and_no_byte(root):
    chat(root, "c1", "I moved to Pune last month.")
    old_chat(root, "o1", "//fact: I was born in Kochi")
    chat(root, "p1", "I live in Delhi.", private=True)
    assert go(root)["saved"] == 1
    before = files(root)
    assert go(root) == {}
    assert files(root) == before
    # only a Topics line or frontmatter changed: the row takes the new sig, nothing is read
    p = root / "resources" / "c1.md"
    p.write_text(
        p.read_text(encoding="utf-8").replace('title: "Chat c1"', 'title: "C1"'), encoding="utf-8"
    )
    n = len(events(root))
    assert go(root) == {"chats": 1} and len(events(root)) == n
    assert go(root) == {}


def test_a_tick_reads_a_bounded_batch_newest_first(root):
    for k in range(5):
        at = NOW - timedelta(days=k)
        chat(
            root,
            f"chat-{local_day(at)}-x{k}-abcdef",
            "Hello there.",
            when=at.astimezone().strftime("%Y-%m-%d %H:%M"),
            day=local_day(at),
        )
    out = go(root, batch=2)
    assert out["chats"] == 2 and out["left"] == 3
    done = {r["item"] for r in Ledger(Vault(root)).items(extract.PASS)}
    assert done == {f"chat-{local_day(NOW - timedelta(days=k))}-x{k}-abcdef" for k in (0, 1)}
    assert go(root, until=time.monotonic() - 1)["left"] == 3  # past its deadline: reads none


def test_the_ledger_is_seeded_once_from_the_old_stores_which_stay_as_they_were(root, monkeypatch):
    chat(root, "c1", "I moved to Pune last month.")
    chat(root, "c2", "I play chess.")
    v = Vault(root)

    def rec(page, **kw):
        st = (root / "resources" / f"{page}.md").stat()
        return {
            "sig": [st.st_mtime_ns, st.st_size],
            "hash": chat_import._hash(v.read("resource", page).body),
            "what": "done",
            **kw,
        }

    (root / ".keepfold").mkdir(exist_ok=True)
    fh = root / fact_harvest.STATE
    fh.write_text(json.dumps({"c1": rec("c1", l2=False), "_passes": []}), encoding="utf-8")
    sn_ = root / sn.STATE
    sn_.write_text(json.dumps({"c2": rec("c2", l2=None), "c1": rec("c1")}), encoding="utf-8")
    olds = {fh: fh.read_bytes(), sn_: sn_.read_bytes()}
    read = []
    real = fact_harvest.tier0
    monkeypatch.setattr(fact_harvest, "tier0", lambda t, p=None: read.append(t) or real(t, p))
    out = go(root)
    # c1: the fact harvest read it, so it is read for proposals only and gives no guess again
    assert sorted(read) == [["I moved to Pune last month."], ["I play chess."]]
    assert out["saved"] == 1 and out["facts"] == 1
    assert row(root, "c1")["ext"] == "legacy" and row(root, "c1")["tier"] == 0
    led = Ledger(v)
    try:
        assert led.get(proposals.PASS, "c1")["ext"] == proposals.EXT
    finally:
        led.close()
    assert row(root, "c2")["ext"] == extract.EXT
    assert {p: p.read_bytes() for p in olds} == olds
    led = Ledger(v)
    try:
        assert led.seed(v) == 0 and led.meta("seeded") == 1
    finally:
        led.close()


# ---- caps ---------------------------------------------------------------------------------


def test_at_most_five_guesses_a_day_and_the_rest_wait(root):
    for k in range(7):
        chat(root, f"c{k}", f"I play {PLAYS[k]}.")
    out = go(root)
    assert out["saved"] == 5 and out["capped"] == 2
    capped = [r for r in Ledger(Vault(root)).items(extract.PASS) if r["state"] == "todo"]
    assert len(capped) == 2 and all(
        r["why"] == "capped" and r["retry_at"] > time.time() + 3000 for r in capped
    )
    c = extract.caps(extract.FACTS, events(root), Vault(root))
    assert c["guesses"] == 5 and c["unconfirmed"] == 5 and c["guesses_left"] == 0
    n = len(events(root))
    assert go(root) == {} and len(events(root)) == n  # waiting: not read again this hour


def test_at_most_ten_unconfirmed_guesses_live(root, monkeypatch):
    monkeypatch.setitem(extract.L1, "guesses_day", 50)
    for k in range(12):
        chat(root, f"c{k}", f"I play {PLAYS[k]}.")
    out = go(root)
    assert out["saved"] == 10 and out["capped"] == 2
    assert extract.caps(extract.FACTS, events(root), Vault(root))["unconfirmed"] == 10


def _guess(i, day, ts):
    return {
        "id": f"g{i}",
        "kind": "change",
        "ts": ts,
        "day": day,
        "session": f"s{i}",
        "payload": {
            "change": {
                "tool": "patch",
                "id": "profile",
                "kind": "me",
                "op": "append_to_section",
                "claim": f"c-aaa{chr(97 + i)}a",
                "tier": "agent",
                "producer": extract.FACTS,
            }
        },
    }


def _ts(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _cards(rejects: list[bool]):
    """A guess per item, 5 days old; a True one voided an hour later each."""
    out, t0 = [], NOW - timedelta(days=5)
    for i, no in enumerate(rejects):
        t = t0 + timedelta(minutes=i)
        out.append(_guess(i, local_day(t), _ts(t)))
        if no:
            out.append(
                {
                    "id": f"v{i}",
                    "kind": "void",
                    "ref": f"g{i}",
                    "ts": _ts(NOW - timedelta(hours=len(rejects) - i)),
                }
            )
    return out


def test_the_pause_after_five_undos_in_a_row_or_over_40_percent_rejects(root):
    v = Vault(root)
    caps = lambda evs: extract.caps(extract.FACTS, evs, v, NOW)  # noqa: E731
    assert caps(_cards([True] * 5))["paused"] and caps(_cards([True] * 5))["guesses_left"] == 0
    assert not caps(_cards([True] * 4 + [False]))["paused"]
    assert not caps(_cards([True] * 4))["paused"]
    assert caps(_cards([True, False] * 5))["paused"]  # 5 of 10
    four = caps(_cards([True, False, False] * 3 + [True]))  # 4 of 10
    assert not four["paused"] and (four["accept"], four["reject"]) == (6, 4)
    resumed = _cards([True] * 5) + [
        {
            "id": "r",
            "kind": "change",
            "ts": _ts(NOW),
            "day": TODAY,
            "payload": {
                "change": {"tool": "resume", "producer": extract.FACTS, "confirm": "clicked"}
            },
        }
    ]
    assert not caps(resumed)["paused"] and caps(resumed)["reject"] == 0
    other = caps(
        [
            {**e, "payload": {"change": {**e["payload"]["change"], "producer": "x"}}}
            if e["kind"] == "change"
            else e
            for e in _cards([True] * 5)
        ]
    )
    assert not other["paused"]  # another producer's cards


def test_proposals_a_day_and_open_max(root):
    v = Vault(root)
    evs = [
        {
            "id": f"p{i}",
            "kind": "log",
            "ts": _ts(NOW),
            "day": TODAY,
            "source": "night",
            "payload": {"kind": "proposed", "pid": f"pid{i}", "producer": extract.PAGES},
        }
        for i in range(3)
    ]
    c = extract.caps(extract.PAGES, evs, v, NOW)
    assert (c["proposals"], c["open"], c["proposals_left"]) == (3, 3, 0)
    evs.append(
        {
            "id": "d",
            "kind": "change",
            "ts": _ts(NOW),
            "day": TODAY,
            "payload": {
                "change": {
                    "tool": "dismiss",
                    "id": "night",
                    "hash": "pid0",
                    "producer": extract.PAGES,
                    "confirm": "clicked",
                }
            },
        }
    )
    c = extract.caps(extract.PAGES, evs, v, NOW)
    assert c["open"] == 2 and c["reject"] == 1
    old = NOW - timedelta(days=2)
    evs = [
        {
            "id": f"p{i}",
            "kind": "log",
            "ts": _ts(old),
            "day": local_day(old),
            "payload": {"kind": "proposed", "pid": f"pid{i}", "producer": extract.PAGES},
        }
        for i in range(10)
    ]
    c = extract.caps(extract.PAGES, evs, v, NOW)
    assert (c["proposals"], c["open"], c["proposals_left"]) == (0, 10, 0)  # OPEN_MAX


# ---- perf ---------------------------------------------------------------------------------


@pytest.mark.perf
def test_at_most_60_events_per_1000_chats(root):
    for k in range(1000):
        at = (NOW if k < 300 else OLD) - timedelta(minutes=k)
        turns = (
            [
                f"I play {PLAYS[k % len(PLAYS)]}.",
                "I moved to Pune last month.",
                "We decided to go with SQLite.",
            ]
            if k < 300
            else ["Explain heaps to me."]
        )
        if k % 100 == 50:
            turns.append(f"//pref: answers in style {k}")
        chat(
            root,
            f"chat-{local_day(at)}-n{k}-abcdef",
            *turns,
            when=at.astimezone().strftime("%Y-%m-%d %H:%M"),
            day=local_day(at),
        )
    before = len(events(root))
    t0, ticks = time.perf_counter(), 0
    while go(root).get("chats"):
        ticks += 1
    took = time.perf_counter() - t0
    added = len(events(root)) - before
    print(f"1000 chats: {ticks} ticks, {took:.1f} s, {added} events")
    assert ticks == 5 and added <= 60
    assert datetime.now(UTC) - NOW < timedelta(hours=1)  # the chats' ages held


# ---- RR-10 as one fold (run 3) ------------------------------------------------------------


def log(root):
    """The event log in time order (conftest.events goes file by file)."""
    return list(EventLog(Vault(root)).iter_events())


def _guesses(root):
    return [
        e
        for e in events(root)
        if e["kind"] == "change"
        and e["payload"]["change"].get("producer") == extract.FACTS
        and e["payload"]["change"].get("claim")
    ]


def test_five_undone_guesses_pause_the_night_on_status_and_resume_clears_it(app, vault):  # noqa: F811
    for k in range(5):
        chat(vault, f"c{k}", f"I play {PLAYS[k]}.")
    assert go(vault)["saved"] == 5
    for e in _guesses(vault):
        undo.undo_event(Vault(vault), e["id"])
    assert review.ledger(log(vault))[extract.FACTS] == {"accept": 0, "reject": 5, "paused": True}
    assert extract.caps(extract.FACTS, log(vault), Vault(vault))["guesses_left"] == 0
    _, st, _, _ = call(app, "GET", "/api/status")
    row = next(r for r in st["rows"] if r["id"] == f"review-{extract.FACTS}")
    assert row["resume"] == extract.FACTS
    assert call(app, "POST", "/api/review/resume", {"producer": extract.FACTS})[0] == 200
    c = extract.caps(extract.FACTS, log(vault), Vault(vault))
    assert not c["paused"] and (c["accept"], c["reject"]) == (0, 0)
    assert call(app, "POST", "/api/review/resume", {"producer": extract.FACTS})[0] == 404


def test_undo_last_night_takes_back_the_guesses_the_night_saved(root):
    chat(root, "c1", "I moved to Pune last month. Any good cafes near the station?")
    assert go(root)["saved"] == 1
    (g,) = _guesses(root)  # a `change` from fact_harvest's session, not source night
    assert g["source"] != "night" and g in undo.night_events(log(root), g["day"])
    v = Vault(root)
    assert undo.undo_night(v, g["day"]) == {"undone": 1}
    assert not any(t.startswith("Moved to Pune") for t in live(root))
    page = g["payload"]["change"]["id"]
    text = (root / f"me/{page}.md").read_text("utf-8").replace("\r\n", "\n")
    assert "## Not me\n- Moved to Pune" in text
    assert undo.undo_night(v, g["day"]) == {}  # a second Undo does nothing


def test_the_fact_harvests_undone_passes_carry_over_once_as_legacy_rr10(root):
    (root / ".keepfold").mkdir(exist_ok=True)
    fh = root / fact_harvest.STATE
    fh.write_text(
        json.dumps(
            {"_passes": [{"session": "s_gone", "ts": NOW.isoformat(), "day": DAY, "saved": 25}]}
        ),
        encoding="utf-8",
    )
    before = fh.read_bytes()
    v = Vault(root)
    led = Ledger(v)
    try:
        led.seed(v)
        assert led.meta("legacy_rr10") == {"accept": 0, "reject": 25}
    finally:
        led.close()
    assert fh.read_bytes() == before
    assert legacy(v) == {extract.FACTS: {"accept": 0, "reject": 25}}
    evs = log(root)
    assert review.ledger(evs, legacy(v))[extract.FACTS]["paused"]
    assert extract.caps(extract.FACTS, evs, v, legacy=legacy(v))["guesses_left"] == 0
    chat(root, "c1", "I play chess.")
    assert go(root)["capped"] == 1  # paused: the guess waits
    resumed = evs + [
        {
            "id": "r",
            "kind": "change",
            "payload": {
                "change": {"tool": "resume", "producer": extract.FACTS, "confirm": "clicked"}
            },
        }
    ]
    assert not review.ledger(resumed, legacy(v))[extract.FACTS]["paused"]


# ---- the hand-over (run 3) ----------------------------------------------------------------


def test_with_app_night_on_the_fact_harvest_leaves_the_chats_to_the_night(vault, monkeypatch):  # noqa: F811
    from keepfold import flags
    from keepfold.app import server

    app_ = server.App(vault)
    ran = []
    monkeypatch.setattr(chat_import, "enabled", lambda: True)
    monkeypatch.setattr(fact_harvest, "run", lambda *a, **k: ran.append(1) or {})
    monkeypatch.setattr(fact_harvest, "pending", lambda v: True)
    monkeypatch.setattr(fact_harvest, "paused", lambda v: False)
    monkeypatch.setattr(fact_harvest.localllm, "enabled", lambda: True)
    monkeypatch.setattr(fact_harvest, "cli_runner", lambda: object())
    monkeypatch.setattr(fact_harvest.sn, "background_tools", lambda: (None, None))
    monkeypatch.setattr(flags, "night", lambda: True)
    assert fact_harvest.auto(app_) is None and fact_harvest.after_chat(app_) is None
    assert ran == []
    monkeypatch.setattr(flags, "night", lambda: False)  # off: today's behaviour
    assert fact_harvest.auto(app_) == {} and fact_harvest.after_chat(app_) == {}
    assert ran == [1, 1]
