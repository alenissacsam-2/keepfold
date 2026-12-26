"""Tally and GST imports into one space per client (`spaces.import_clients`): a member of
client A's space cannot find, recall or read client B's pages, and the same askers find their
own (paired askers, as the leak gate does)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

import kit
import pytest
from keepfold_business import audit, federate, policy, spaces
from keepfold_business import root as rootmod

from keepfold import importers, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parents[3] / "tests" / "fixtures"
ARORA, BHATIA = (importers.client_slug(n) for n in ("Arora Traders Pvt Ltd", "Bhatia Exports"))
NEW = importers.client_slug("27AAAPA1234A1ZT")  # a GST client with no space yet
SA, SB = f"client-{ARORA}", f"client-{BHATIA}"
A_WORD, B_WORD = "Zephyrine", "Quokka"
A_PAGE, B_PAGE = "tally-ledger-zephyrine-mills", "tally-ledger-quokka-agro-traders"


@pytest.fixture
def w(team_root):
    rootmod.set_setting(team_root, "team_id", "t-test")
    st = kit.store(team_root)
    admin = kit.user(st, "root", "admin")
    ann, bob, cy = (kit.user(st, n) for n in ("ann", "bob", "cy"))
    got = spaces.import_clients(team_root, st, importers.tally_sources(FIX / "tally"), admin)
    assert set(got) == {ARORA, BHATIA}
    st.grants_add(SA, ann, "read", admin)
    st.grants_add(SB, bob, "read", admin)
    return type(
        "W",
        (),
        {
            "root": team_root,
            "st": st,
            "admin": admin,
            "u": {"ann": ann, "bob": bob, "cy": cy},
            "ix": spaces.Indexes(team_root),
        },
    )


@contextmanager
def acting(w, who):
    p = kit.principal(w.u[who])
    with seams.acting_as(kit.caller(w.root, w.u[who])):
        yield policy.view_for(w.root, p)


def seen(w, who, word) -> str:
    """Everything `who` can get for `word` through find, recall and read, as one string."""
    out = []
    with acting(w, who) as v:
        out += [
            json.dumps(federate.find(v, w.ix, word)),
            json.dumps(federate.recall(v, w.ix, word)),
        ]
        for sid in (SA, SB):
            for page in (A_PAGE, B_PAGE):
                try:
                    out.append(json.dumps(federate.read(v, w.ix, f"@{sid}/{page}")))
                except VaultError as e:
                    out.append(f"refused:{e.code}")
    return "\n".join(out)


def test_each_client_has_its_own_space_with_only_its_pages(w):
    for sid, own, other in ((SA, A_WORD, B_WORD), (SB, B_WORD, A_WORD)):
        text = "\n".join(
            p.read_text("utf-8")
            for p in kit.kind_dir(spaces.space_root(w.root, sid), "resource").glob("*.md")
        )
        assert own in text and other not in text
    for uid in w.u.values():  # nothing in anyone's personal space
        assert not spaces.personal_root(w.root, uid).exists()


def test_a_member_cannot_find_recall_or_read_the_other_client(w):
    # paired askers: the control must see its own client's words, or the probe proves nothing
    assert A_WORD in seen(w, "ann", A_WORD)
    assert B_WORD in seen(w, "bob", B_WORD)
    assert f"@{SA}/{A_PAGE}" in json.dumps(_find(w, "ann", A_WORD))
    assert B_WORD not in seen(w, "ann", B_WORD) and "Quokka" not in seen(w, "ann", "Agro")
    assert A_WORD not in seen(w, "bob", A_WORD)
    assert "refused:unknown_id" in seen(w, "ann", B_WORD)  # the read of @client-bhatia/...
    # a member of neither sees nothing of either
    assert A_WORD not in seen(w, "cy", A_WORD) and B_WORD not in seen(w, "cy", B_WORD)


def _find(w, who, word):
    with acting(w, who) as v:
        return federate.find(v, w.ix, word)


def test_gst_returns_land_in_their_own_client_space_too(w, tmp_path):
    for n in ("gstr1_042026.json", "gstr3b_042026.json"):  # the Arora GSTIN's two returns
        (tmp_path / n).write_bytes((FIX / "gst" / n).read_bytes())
    got = spaces.import_clients(
        w.root, w.st, importers.gst_sources(tmp_path, client="Arora Traders Pvt Ltd"), w.admin
    )
    assert set(got) == {ARORA} and got[ARORA]["imported"] == 2  # joins the Tally client's space
    assert any(
        "GSTR-3B" in p.read_text("utf-8")
        for p in kit.kind_dir(spaces.space_root(w.root, SA), "resource").glob("gst-*.md")
    )
    assert not list(kit.kind_dir(spaces.space_root(w.root, SB), "resource").glob("gst-*.md"))


def test_reimport_is_idempotent_and_dry_run_writes_nothing(w):
    before = sorted(
        p.name for p in kit.kind_dir(spaces.space_root(w.root, SA), "resource").glob("*.md")
    )
    again = spaces.import_clients(w.root, w.st, importers.tally_sources(FIX / "tally"), w.admin)
    assert again[ARORA]["imported"] == 0 and again[BHATIA]["imported"] == 0
    assert (
        sorted(p.name for p in kit.kind_dir(spaces.space_root(w.root, SA), "resource").glob("*.md"))
        == before
    )
    new = importers.gst_sources(FIX / "gst")  # clients that have no space yet
    dry = spaces.import_clients(w.root, w.st, new, w.admin, dry_run=True)
    assert dry[NEW]["imported"] == 2
    assert w.st.spaces_get(f"client-{NEW}") is None
    assert not (w.root / "spaces" / f"client-{NEW}").exists()


def test_import_is_audited_with_counts_and_no_client_text(w):
    audit.flush(w.root)
    text = "".join(
        p.read_text("utf-8")
        for p in (w.root / "server").rglob("*")
        if p.is_file() and p.suffix in (".jsonl", ".log", ".json")
    )
    assert '"import.run"' in text and SA in text
    assert A_WORD not in text and B_WORD not in text and "29BBBCS5678B1Z4" not in text


def test_a_deleted_or_vaultless_client_space_is_refused(w):
    spaces.delete(w.root, w.st, SB, by=w.admin)
    with pytest.raises(ValueError, match="deleted"):
        spaces.import_clients(w.root, w.st, importers.tally_sources(FIX / "tally"), w.admin)


def test_cli_imports_a_client_per_company(team_root, capsys):
    from keepfold_business import teamimport

    rootmod.set_setting(team_root, "team_id", "t-test")
    kit.user(kit.store(team_root), "root", "admin")
    args = [str(FIX / "tally"), "--source", "tally", "--root", str(team_root)]
    assert teamimport.cli_import([*args, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert f"{SA}: 5 new" in out and "dry run" in out
    assert not (team_root / "spaces" / SA).exists()
    assert teamimport.cli_import(args) == 0 and (team_root / "spaces" / SB).is_dir()
