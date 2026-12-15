"""R52: GSTR-1 and GSTR-3B return JSON as client pages (`importers.gst_sources`)."""

import json
import shutil
from pathlib import Path

import pytest

from keepfold import importers
from keepfold.vault import Vault, VaultError

FIX = Path(__file__).parent / "fixtures" / "gst"
A, B = (importers.client_slug(g) for g in ("27AAAPA1234A1ZT", "29BBBCS5678B1Z4"))


def _vault(tmp_path) -> Vault:
    root = tmp_path / "vault"
    root.mkdir(parents=True, exist_ok=True)
    return Vault(root)


def _pages(v: Vault, slug: str) -> dict[str, str]:
    d = importers.client_dir(v, slug) / "resources"
    return {p.name: p.read_text("utf-8") for p in sorted(d.glob("*.md"))} if d.is_dir() else {}


def test_one_client_per_gstin_and_page_per_period(tmp_path):
    srcs = importers.gst_sources(FIX)
    assert set(srcs) == {A, B}
    v = _vault(tmp_path)
    r = importers.import_clients(v, srcs)
    assert r[A]["imported"] == 2 and r[B]["imported"] == 1
    text = "\n".join(_pages(v, A).values())
    assert "GSTR-1, period 2026-04" in text and "GSTR-3B, period 2026-04" in text
    assert "B2B taxable value: 1,60,000.00" in text
    assert "29BBBCS5678B1Z4 Zephyrine Mills: 2 invoices, 1,77,000.00" in text
    assert "07CCCPD9012C1Z8 (name not in the return): 1 invoice" in text
    assert "5208 Cotton woven fabric: qty 1200.5" in text
    assert "Integrated tax: outward 27,000.00, ITC 5,000.00, payable 22,000.00" in text
    assert "Quokka" not in text  # client B's counterparty
    assert all("private: true" in t for t in _pages(v, B).values())


def test_amounts_are_decimals_never_floats(tmp_path):
    d = json.loads((FIX / "gstr1_042026.json").read_text())
    d["b2b"][0]["inv"][0]["val"] = 0.1
    d["b2b"][0]["inv"][1]["val"] = 0.2
    (tmp_path / "r.json").write_text(json.dumps(d))
    text = next(importers.gst_sources(tmp_path)[A].items()).text
    assert "2 invoices, 0.30" in text  # 0.1 + 0.2 is exact


def test_dry_run_and_reimport(tmp_path):
    v = _vault(tmp_path)
    importers.import_clients(v, importers.gst_sources(FIX), dry_run=True)
    assert not (v.root / "clients").exists()
    importers.import_clients(v, importers.gst_sources(FIX))
    before = _pages(v, A)
    r = importers.import_clients(v, importers.gst_sources(FIX))
    assert r[A]["imported"] == 0 and r[A]["duplicate"] == 2 and _pages(v, A) == before


def test_client_override_groups_returns_of_one_client(tmp_path):
    assert set(importers.gst_sources(FIX, client="Arora Traders")) == {
        importers.client_slug("Arora Traders")
    }


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d.update(gstin="27AAAPA1234A1ZS"),  # bad check character
        lambda d: d.update(gstin="00AAAPA1234A1ZT"),
        lambda d: d.update(gstin=None),
        lambda d: d["b2b"][0].update(ctin="29BBBCS5678B1Z9"),
    ],
)
def test_bad_gstin_refused_with_a_clear_error(tmp_path, edit):
    d = json.loads((FIX / "gstr1_042026.json").read_text())
    edit(d)
    (tmp_path / "r.json").write_text(json.dumps(d))
    with pytest.raises(VaultError, match="not a valid GSTIN") as e:
        importers.gst_sources(tmp_path)
    assert "29BBBCS5678B1Z9" not in str(e.value)  # a file's text is not echoed


def test_period_and_shape_errors(tmp_path):
    d = json.loads((FIX / "gstr1_042026.json").read_text())
    d["fp"] = "132026"
    (tmp_path / "r.json").write_text(json.dumps(d))
    with pytest.raises(VaultError, match="no period"):
        importers.gst_sources(tmp_path)
    (tmp_path / "r.json").write_text("{not json")
    with pytest.raises(VaultError, match="not readable JSON"):
        importers.gst_sources(tmp_path)
    (tmp_path / "r.json").write_text('{"other": 1}')
    with pytest.raises(VaultError, match="no GSTR"):
        importers.gst_sources(tmp_path)


def test_size_cap_honoured(tmp_path, monkeypatch):
    shutil.copy(FIX / "gstr1_042026.json", tmp_path / "r.json")
    monkeypatch.setattr(importers, "MAX_ENTRY", 100)
    with pytest.raises(VaultError, match="too big"):
        importers.gst_sources(tmp_path)


def test_counterparty_names_lose_links(tmp_path):
    d = json.loads((FIX / "gstr1_042026.json").read_text())
    d["b2b"][0]["cname"] = "![x](http://e.test/p.png) [go](http://e.test)"
    (tmp_path / "r.json").write_text(json.dumps(d))
    assert "http://e.test" not in next(importers.gst_sources(tmp_path)[A].items()).text
