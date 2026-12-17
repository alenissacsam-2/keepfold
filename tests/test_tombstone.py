"""R17: a forget leaves fingerprints, and every import path asks them first, so importing the
same chat export, notes, calendar or browsing history again never brings the text back."""

import json
import re
import time
import zipfile
from datetime import UTC

import pytest
from _browse_helpers import chromium, m
from conftest import FakeEmbed
from test_browse_sites import OWNER

from keepfold import chat_import, chats, forget, importers, semantic, sources, tombstone
from keepfold.browse import build
from keepfold.browse import forget as bforget
from keepfold.browse import sources as bsources
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
PHRASE = "Royal Enfield Hunter 350"
ALONE = "Farah Siddiqui"  # only chat A names her


def _files_with(root, home, *needles):
    """Every file under the vault (but .git) and the temp home holding a needle, any case."""
    out = []
    for base in (root, home):
        for p in base.rglob("*"):
            if p.is_file() and ".git" not in p.relative_to(base).parts:
                try:
                    data = p.read_bytes().lower()
                except FileNotFoundError, PermissionError:  # gone, or being replaced
                    continue
                if any(n.lower().encode() in data for n in needles):
                    out.append(p.relative_to(base.parent).as_posix())
    return sorted(out)


def _ledger_text(root) -> str:
    """The forget ledger's files (events/YYYY/MM/redact.jsonl), as they are on disk."""
    return "".join(p.read_text("utf-8") for p in sorted(root.glob("events/*/*/redact.jsonl")))


def _export(tmp_path):
    convs = [
        {
            "uuid": "aaaaaaaa-1111",
            "name": "Therapy",
            "updated_at": "2026-10-01T10:00:00Z",
            "chat_messages": [
                {
                    "sender": "human",
                    "text": f"My therapist is Dr {ALONE} and she moved to Pune",
                    "created_at": "2026-10-01T09:00:00Z",
                },
                {"sender": "assistant", "text": "Noted.", "created_at": "2026-10-01T09:01:00Z"},
            ],
        },
        {
            "uuid": "bbbbbbbb-2222",
            "name": "Bike",
            "updated_at": "2026-10-02T10:00:00Z",
            "chat_messages": [
                {
                    "sender": "human",
                    "text": f"I commute to work every day on my {PHRASE} bike",
                    "created_at": "2026-10-02T09:00:00Z",
                },
                {"sender": "assistant", "text": "Nice.", "created_at": "2026-10-02T09:01:00Z"},
                {
                    "sender": "human",
                    "text": "I also study graph theory late at night",
                    "created_at": "2026-10-02T09:02:00Z",
                },
            ],
        },
    ]
    z = tmp_path / "export.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("data/conversations.json", json.dumps(convs))
    return z


def _import(v, z):
    chats.import_export(z, vault=v)
    return chat_import.run(v, now=time.time() + 10**5)


def _chat_pages(v):
    return {
        e["payload"]["chat_id"]: e["payload"]["pages"][0]
        for e in EventLog(v).iter_events()
        if (e.get("payload") or {}).get("kind") == "chat_saved"
    }


def test_a_forgotten_page_and_phrase_stay_gone_when_the_export_is_imported_again(
    root, home, tmp_path, monkeypatch
):
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(home / ".keepfold" / "claude-chat"))
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    v, z = Vault(root), _export(tmp_path)
    assert _import(v, z)["saved"] == 2
    pages = _chat_pages(v)
    assert len(pages) == 2 and _files_with(root, home, ALONE, PHRASE)

    # a chat page forgotten whole, and a phrase (a //forget's words) swept from the other chat
    receipt = forget.forget(v, pages["claude-ai/aaaaaaaa-1111"], also=(PHRASE,))
    said = " ".join(forget.lines(receipt))
    assert "Future imports skip it" in said and "never its text" in said, said
    assert (got := _files_with(root, home, ALONE, PHRASE, "enfield")) == [], got

    _import(v, z)  # the same export again
    idx = Index(v, Catalog.load(v))
    idx.save_snapshot()
    embed = FakeEmbed()
    semantic.vectors(idx, embed, 4)
    assert (got := _files_with(root, home, ALONE, PHRASE, "enfield")) == [], got
    assert not [
        t for t in embed.texts if re.search(r"enfield|siddiqui", t, re.IGNORECASE)
    ]  # vectors
    assert idx.find("Enfield") == [] and idx.find("Siddiqui") == []  # FTS
    assert "enfield" not in json.dumps(list(EventLog(v).iter_events())).lower()
    (bike,) = chats.export_root().rglob("bbbbbbbb-2222.jsonl")
    assert "graph theory" in bike.read_text("utf-8")  # the rest of that chat came in again

    # the ledger: a prefix and a keyed fingerprint each, no text
    raw = _ledger_text(root)
    fps = [x for ln in raw.splitlines() for x in json.loads(ln)["payload"]["fp"]]
    assert fps and all(re.fullmatch(r"[aolschpkwi]\d*:[0-9a-f]{24}", e) for e in fps)
    assert not re.search(r"enfield|siddiqui|hunter|farah", raw, re.IGNORECASE)

    # without the ledger the same import brings the text back: the test is not vacuous
    for p in root.glob("events/*/*/redact.jsonl"):
        p.unlink()
    tombstone._LEDGER.clear()
    _import(v, z)
    assert _files_with(root, home, PHRASE, ALONE)


def test_a_phrase_is_cut_in_other_case_and_punctuation_and_only_where_it_may_be(root):
    v = Vault(root)
    tombstone.add(v, tombstone.phrases({PHRASE, "Dr Farah Siddiqui"}, {PHRASE}))
    t = tombstone.load(v)
    assert (
        t.redact("I ride a royal  enfield, hunter-350 daily", chat=True)
        == "I ride a [forgotten] daily"
    )
    assert t.redact("Hunter boots for 350 days", chat=True) == "Hunter boots for 350 days"
    # a phrase only `own` sweeps (too short or common for chats) is left in a chat
    assert t.redact("saw Dr Farah Siddiqui", chat=True) == "saw Dr Farah Siddiqui"
    assert t.redact("saw Dr Farah Siddiqui") == "saw [forgotten]"
    # Devanagari, with its combining marks, is one word
    tombstone.add(v, tombstone.phrases({"फराह सिद्दीकी"}, {"फराह सिद्दीकी"}))
    assert tombstone.load(v).redact("मैं फराह सिद्दीकी से मिला", chat=True) == "मैं [forgotten] से मिला"
    assert tombstone.load(v).host("www.a.lichess.org") is False  # no host forgotten yet
    tombstone.add(v, tombstone.host_entries(["lichess.org"]))
    assert tombstone.load(v).host("www.a.lichess.org") and not tombstone.load(v).host("chess.com")


def test_a_forgotten_note_stays_forgotten_and_its_phrase_is_cut_from_other_notes(
    root, home, tmp_path
):
    notes = tmp_path / "Notes"
    notes.mkdir()
    (notes / "Therapy plan.md").write_text(
        "# Therapy plan\n\nSessions with Dr Farah Siddiqui every second Tuesday.\n", "utf-8"
    )
    (notes / "Garden.md").write_text(
        "# Garden\n\nTomatoes need sun. Ask Farah Siddiqui about her herb garden.\n", "utf-8"
    )
    v = Vault(root)
    assert importers.import_notes(v, notes)["new"] == 2
    (plan,) = [p for p in (root / "resources").glob("*.md") if "Therapy" in p.read_text("utf-8")]
    for p in (root / "resources").glob("*garden*.md"):  # the garden page goes by hand
        p.unlink()
    receipt = forget.forget(v, plan.stem, also=(ALONE,))
    assert "Future imports skip it" in " ".join(forget.lines(receipt))

    r = importers.import_notes(v, notes)  # the same folder again
    assert not [p for p in (root / "resources").glob("*.md") if "Therapy" in p.read_text("utf-8")]
    assert r["reasons"].get(sources.FORGOTTEN) == 1, r
    (garden,) = (root / "resources").glob("*garden*.md")
    text = garden.read_text("utf-8")
    assert "siddiqui" not in text.lower() and "[forgotten]" in text and "Tomatoes" in text
    assert _files_with(root, home, "Siddiqui") == []


def test_a_forgotten_calendar_month_does_not_come_back(root):
    ics = root.parent / "cal.ics"
    ics.write_text(
        "BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20261104T090000Z\n"
        "SUMMARY:Dentist appointment at Smile Clinic\nEND:VEVENT\n"
        "BEGIN:VEVENT\nDTSTART:20261105T090000Z\nSUMMARY:Pay the electricity bill now"
        "\nEND:VEVENT\nEND:VCALENDAR\n",
        "utf-8",
    )
    v = Vault(root)
    assert importers.import_calendar(v, ics)["new"] == 2
    (month,) = (root / "resources").glob("calendar-*.md")
    forget.forget(v, month.stem)
    assert not list((root / "resources").glob("calendar-*.md"))
    r = importers.import_calendar(v, ics)
    assert r["new"] == 0 and not list((root / "resources").glob("calendar-*.md"))
    assert r["reasons"].get(sources.FORGOTTEN) == 2


def test_a_forgotten_site_is_not_imported_again(root, home, tmp_path):
    local = tmp_path / "local"
    hist = local / "Google" / "Chrome" / "User Data" / "Default" / "History"
    rows = [
        (m(0), "https://lichess.org/study/abc", "Chess openings for beginners", 300),
        (m(20), "https://www.chess.com/lessons/1", "Chess tactics lesson", 300),
    ]
    chromium(hist, rows)

    def run():
        return build.run(
            Vault(root),
            bsources.discover(local, tmp_path / "roaming"),
            OWNER,
            tz=UTC,
            now=m(0, 2),
            embed=FakeEmbed(),
        )

    run()
    assert _files_with(root, home, "lichess")
    receipt = forget.browse(Vault(root), bforget.Rule(hosts=("lichess.org",)), "lichess.org")
    said = " ".join(forget.lines(receipt))
    assert "Future imports skip it" in said and "deny_domains" not in said, said
    assert _files_with(root, home, "lichess") == []

    hist.unlink()  # the browser's history file again, and a fresh visit to the same site
    chromium(hist, [*rows, (m(40, 1), "https://lichess.org/study/new", "Chess new study", 300)])
    run()
    assert _files_with(root, home, "lichess", "new study") == []
    assert _files_with(root, home, "chess.com")  # the other site is kept
    assert not re.search(r"lichess", _ledger_text(root), re.IGNORECASE)


def test_a_forgotten_category_site_is_not_imported_again(root, home, tmp_path):
    local = tmp_path / "local"
    hist = local / "Google" / "Chrome" / "User Data" / "Default" / "History"
    rows = [
        (m(0), "https://www.pornhub.com/view_video.php?viewkey=zz", "ADULTMARK clip", 600),
        (m(20), "https://www.chess.com/lessons/1", "Chess tactics lesson", 300),
    ]
    chromium(hist, rows)

    def run():
        return build.run(
            Vault(root),
            bsources.discover(local, tmp_path / "roaming"),
            OWNER,
            tz=UTC,
            now=m(0, 2),
            embed=FakeEmbed(),
        )

    run()
    assert _files_with(root, home, "pornhub")
    v = Vault(root)
    forget.browse(v, bforget.Rule(cats=frozenset({"adult"})), "category adult")
    assert tombstone.load(v).host("pornhub.com") and not tombstone.load(v).host("chess.com")
    assert _files_with(root, home, "pornhub", "ADULTMARK") == []

    hist.unlink()
    chromium(
        hist,
        [
            *rows,
            (m(40, 1), "https://www.pornhub.com/view_video.php?viewkey=yy", "ADULTMARK again", 600),
        ],
    )
    run()
    assert _files_with(root, home, "pornhub", "ADULTMARK") == []
    assert _files_with(root, home, "chess.com")


def test_the_fact_harvest_saves_no_line_with_a_forgotten_phrase(root):
    from keepfold import claims, fact_harvest

    v = Vault(root)
    tombstone.add(v, tombstone.phrases({"Moved to Pune"}, {"Moved to Pune"}))
    counts, _ = fact_harvest._save(
        v,
        [
            ("c1", "profile", "Moved to Pune", False),
            ("c1", "profile", "Likes chess endgames", False),
        ],
    )
    assert counts["forgotten"] == 1 and counts["saved"] == 1, counts
    texts = " ".join(r["text"] for r in claims.rows(Vault(root)))
    assert "chess endgames" in texts and "Pune" not in texts
    assert _files_with(root, root.parent / "home", "Pune") == []


def test_keepfold_chats_read_cuts_forgotten_phrases_and_refuses_a_forgotten_chat(root, chats_dir):
    from conftest import run

    alpha = "D--proj-alpha/aaaa-1111"
    v = Vault(root)
    tombstone.add(v, tombstone.phrases({"BFS explores level"}, {"BFS explores level"}))
    got = {}

    async def read(call):
        got["out"] = await call("keepfold_chats", {"action": "read", "id": alpha})

    run(root, read)
    assert "shortest paths" in got["out"]["text"] and "explores level" not in got["out"]["text"]
    tombstone.add(v, [tombstone.chat_entry("claude-code", alpha)])

    async def refused(call):
        out = await call("keepfold_chats", {"action": "read", "id": alpha})
        assert "No chat" in json.dumps(out) and "text" not in out

    run(root, refused)


def test_the_digest_leaves_out_forgotten_chats_and_phrases(root, home, tmp_path, monkeypatch):
    from keepfold import digest

    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(home / ".keepfold" / "claude-chat"))
    chats.import_export(_export(tmp_path))
    v = Vault(root)
    assert {c["id"] for c in digest.new_chats(set())} == {
        "claude-ai/aaaaaaaa-1111",
        "claude-ai/bbbbbbbb-2222",
    }
    tombstone.add(
        v,
        [
            tombstone.chat_entry("claude-chat", "claude-ai/aaaaaaaa-1111"),
            *tombstone.phrases({PHRASE}, {PHRASE}),
        ],
    )
    (row,) = digest.new_chats(set(), tomb=tombstone.load(v))
    assert row["id"] == "claude-ai/bbbbbbbb-2222"
    assert "enfield" not in json.dumps(row).lower() and "[forgotten]" in row["query"]
