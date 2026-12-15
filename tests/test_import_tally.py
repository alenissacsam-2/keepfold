"""R52: Tally XML exports as client pages (`importers.tally_sources`, `import_clients`)."""

import shutil
from pathlib import Path

import pytest

from keepfold import importers
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault, VaultError

FIX = Path(__file__).parent / "fixtures" / "tally"
ARORA, BHATIA = (importers.client_slug(n) for n in ("Arora Traders Pvt Ltd", "Bhatia Exports"))


def _vault(tmp_path) -> Vault:
    root = tmp_path / "vault"
    root.mkdir(parents=True, exist_ok=True)
    return Vault(root)


def _pages(v: Vault, slug: str) -> dict[str, str]:
    d = importers.client_dir(v, slug) / "resources"
    return {p.name: p.read_text("utf-8") for p in sorted(d.glob("*.md"))} if d.is_dir() else {}


def test_gstin_checksum_and_shape():
    ok = "27AAPFU0939F1ZV"  # GSTN's published sample
    assert importers.valid_gstin(ok)
    assert not importers.valid_gstin(ok[:-1] + "W")  # wrong check character
    assert not importers.valid_gstin("00AAPFU0939F1ZV")  # no state 00
    assert not importers.valid_gstin("39AAPFU0939F1ZV")  # no state 39
    assert not importers.valid_gstin("27aapfu0939f1zv")  # upper case only
    assert not importers.valid_gstin("27AAPFU0939F1Z")  # 14 characters
    assert not importers.valid_gstin("27AAPFU0939F1XV")  # no Z in position 14


def test_inr_grouping_and_decimals():
    assert importers._inr("1234567.8") == "12,34,567.80"
    assert importers._inr("-999") == "-999.00"
    assert importers._dec("-1,25,000.00 Dr") == importers._dec("-125000")
    assert importers._dec("1e999999") is None and importers._dec("NaN") is None


def test_one_source_per_company_and_pages_read(tmp_path):
    srcs = importers.tally_sources(FIX)
    assert set(srcs) == {ARORA, BHATIA}
    v = _vault(tmp_path)
    r = importers.import_clients(v, srcs)
    a = r[ARORA]
    assert a["imported"] == 5 and a["reasons"]["invalid GSTIN"] == 1  # Typo Brothers skipped
    text = "\n".join(_pages(v, ARORA).values())
    assert "Zephyrine Mills" in text and "Typo Brothers" not in text
    assert "Opening balance: -1,25,000.00" in text  # Indian grouping, sign as written
    assert "Sales: 2 vouchers, total 1,77,000.00" in text
    assert "Open bill INV-2: 59,000.00 due 2026-04-27 (overdue at 2026-05-20)" in text
    assert "INV-1" not in text  # settled by the receipt
    assert "Quokka" not in text  # the other client
    # the personal vault itself got nothing
    assert not (v.root / "resources").exists() or not list((v.root / "resources").glob("*.md"))


def test_pages_are_private_by_default_and_tier_can_be_set(tmp_path):
    v = _vault(tmp_path)
    importers.import_clients(v, importers.tally_sources(FIX))
    assert all("private: true" in t for t in _pages(v, ARORA).values())
    v2 = Vault(_vault(tmp_path / "x").root)
    importers.import_clients(v2, importers.tally_sources(FIX), tier="normal")
    assert not any("private: true" in t for t in _pages(v2, ARORA).values())


def test_dry_run_writes_nothing(tmp_path):
    v = _vault(tmp_path)
    r = importers.import_clients(v, importers.tally_sources(FIX), dry_run=True)
    assert r[ARORA]["imported"] == 5
    assert not (v.root / "clients").exists()


def test_reimport_is_idempotent(tmp_path):
    v = _vault(tmp_path)
    importers.import_clients(v, importers.tally_sources(FIX))
    before = _pages(v, ARORA)
    r = importers.import_clients(v, importers.tally_sources(FIX))
    assert r[ARORA]["imported"] == 0 and r[ARORA]["duplicate"] == 5
    assert _pages(v, ARORA) == before


def test_changed_export_updates_the_page_not_a_second_one(tmp_path):
    v = _vault(tmp_path)
    src = tmp_path / "t"
    src.mkdir()
    xml = (FIX / "arora.xml").read_text("utf-8")
    (src / "a.xml").write_text(xml, "utf-8")
    importers.import_clients(v, importers.tally_sources(src))
    n = len(_pages(v, ARORA))
    (src / "a.xml").write_text(xml.replace("50000.00", "60000.00"), "utf-8")
    r = importers.import_clients(v, importers.tally_sources(src))
    assert r[ARORA]["updated"] == 1 and len(_pages(v, ARORA)) == n
    assert "60,000.00" in "\n".join(_pages(v, ARORA).values())


def test_client_override_and_missing_company(tmp_path):
    src = tmp_path / "t"
    src.mkdir()
    (src / "a.xml").write_text(
        (FIX / "arora.xml")
        .read_text("utf-8")
        .replace("<SVCURRENTCOMPANY>Arora Traders Pvt Ltd</SVCURRENTCOMPANY>", ""),
        "utf-8",
    )
    with pytest.raises(VaultError, match="names no company"):
        importers.tally_sources(src)
    assert set(importers.tally_sources(src, client="Arora Group")) == {
        importers.client_slug("Arora Group")
    }


def test_names_one_slug_would_merge_stay_apart(tmp_path):
    """Two companies whose slugs match (`&` spelled out, a long name cut at 60) are two clients;
    one company in other case and punctuation is one."""
    xml = (FIX / "bhatia.xml").read_text("utf-8")
    for i, name in enumerate(("Sharma &amp; Sons", "Sharma and Sons", "SHARMA &amp;  SONS.")):
        (tmp_path / f"{i}.xml").write_text(xml.replace("Bhatia Exports", name), "utf-8")
    srcs = importers.tally_sources(tmp_path)
    assert len(srcs) == 2 and all(s.startswith("sharma-and-sons-") for s in srcs)
    long = "Shree Ganesh Enterprises Private Limited Trading Division Branch Office "
    assert importers.client_slug(long + "Mumbai") != importers.client_slug(long + "Pune")


def test_slug_spacing_and_scripts():
    """`&` and `_` spacing never split one client; an Indic vowel sign or virama never merges
    two; a name with no Latin slug still gets a space id; a name of punctuation alone has none."""
    import re

    s = importers.client_slug
    assert s("Sharma&Sons") == s("Sharma & Sons") and s("Arora_Traders") == s("Arora Traders")
    assert s("शरमा") != s("शरम") and s("ശർമ") != s("ശരമ")
    assert all(re.fullmatch(r"[0-9a-f]{16}", s(n)) for n in ("शर्मा ट्रेडर्स", "ശർമ"))
    assert re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,80}", "client-" + s("x" * 200))
    with pytest.raises(VaultError):
        s(" .,- ")


@pytest.mark.parametrize(
    "decl", ['<!DOCTYPE x [<!ENTITY a "b">]>', "<!doctype x>", '<!ENTITY a "b">']
)
def test_dtd_and_entities_refused(tmp_path, decl):
    (tmp_path / "e.xml").write_text(
        f'<?xml version="1.0"?>{decl}<ENVELOPE><SVCURRENTCOMPANY>X</SVCURRENTCOMPANY>'
        "&a;</ENVELOPE>",
        "utf-8",
    )
    with pytest.raises(VaultError, match="DTD or entity"):
        importers.tally_sources(tmp_path)


def test_dtd_refused_in_utf16_too(tmp_path):
    (tmp_path / "e.xml").write_bytes('<!DOCTYPE x [<!ENTITY a "b">]><E/>'.encode("utf-16"))
    with pytest.raises(VaultError, match="DTD or entity"):
        importers.tally_sources(tmp_path)


def test_utf16_export_with_control_references_reads(tmp_path):
    xml = (
        (FIX / "bhatia.xml")
        .read_text("utf-8")
        .replace('Quokka Agro Traders">', 'Quokka Agro Traders&#4;">', 1)
    )
    (tmp_path / "b.xml").write_bytes(xml.replace("UTF-8", "UTF-16").encode("utf-16"))
    assert set(importers.tally_sources(tmp_path)) == {BHATIA}


def test_not_xml_and_no_xml_refused(tmp_path):
    (tmp_path / "e.xml").write_text("<ENVELOPE><oops>", "utf-8")
    with pytest.raises(VaultError, match="not readable XML"):
        importers.tally_sources(tmp_path)
    (tmp_path / "e.xml").unlink()
    (tmp_path / "n.txt").write_text("hi")
    with pytest.raises(VaultError, match="no Tally"):
        importers.tally_sources(tmp_path)


def test_size_cap_honoured(tmp_path, monkeypatch):
    shutil.copy(FIX / "arora.xml", tmp_path / "a.xml")
    monkeypatch.setattr(importers, "MAX_ENTRY", 100)
    with pytest.raises(VaultError, match="too big"):
        importers.tally_sources(tmp_path)


def test_untrusted_names_lose_links_and_images(tmp_path):
    xml = (
        (FIX / "bhatia.xml")
        .read_text("utf-8")
        .replace(
            'NAME="Quokka Agro Traders"',
            'NAME="Evil ![x](http://e.test/p.png) [click](http://e.test) &lt;b&gt;"',
        )
    )
    (tmp_path / "b.xml").write_text(xml, "utf-8")
    v = _vault(tmp_path / "v")
    importers.import_clients(v, importers.tally_sources(tmp_path))
    text = "\n".join(_pages(v, BHATIA).values())
    assert "http://e.test" not in text and "![" not in text


def test_find_in_the_client_vault_only(tmp_path):
    v = _vault(tmp_path)
    # private pages are markers in the index, not text: find needs the normal tier
    importers.import_clients(v, importers.tally_sources(FIX), tier="normal")
    cv = Vault(importers.client_dir(v, ARORA))
    idx = Index(cv, Catalog.load(cv))
    assert idx.find("Zephyrine") and not idx.find("Quokka")


def test_cli_import_clients(tmp_path):
    from typer.testing import CliRunner

    from keepfold.cli import app

    v = _vault(tmp_path)
    args = ["import-clients", str(FIX), "--source", "tally", "--vault", str(v.root)]
    r = CliRunner().invoke(app, [*args, "--dry-run"])
    assert r.exit_code == 0 and "dry run" in r.output and not (v.root / "clients").exists()
    r = CliRunner().invoke(app, args)
    assert r.exit_code == 0 and (v.root / "clients" / ARORA / "resources").is_dir(), r.output
    assert CliRunner().invoke(app, [*args, "--source", "x"]).exit_code != 0
