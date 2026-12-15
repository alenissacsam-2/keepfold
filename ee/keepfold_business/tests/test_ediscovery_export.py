"""R26: the exports in .mem and OKF. A steward exports a space as either; anyone else is refused
exactly as for zip; the audit record carries the format; zip stays what it was."""

from __future__ import annotations

import json
import zipfile

import pytest
from keepfold_business import access, audit, exports, policy, spaces
from test_exports import CANARY, World, text  # noqa: F401  (World is the fixture's class)

from keepfold import backup, seams


@pytest.fixture
def w(team_root):
    return World(team_root)


def names(z):
    return sorted(zipfile.ZipFile(z).namelist())


@pytest.mark.parametrize("fmt", ["mem", "okf"])
def test_a_steward_exports_a_space_in_the_format(w, fmt):
    z = exports.space(w.root, w.view(w.stew), "hr", w.stew, fmt)
    body, ns = text(z)
    assert CANARY in body and "opsonly" not in body and "wesprivate" not in body
    assert z.name.endswith(f"-{fmt}.zip") and z in exports.listing(w.root)
    assert not (z.parent / "export").exists()  # only the zip stays
    if fmt == "mem":
        assert {"manifest.json", "CHECKSUMS", "items/pages.jsonl", "audit/tombstones.jsonl"} <= set(
            ns
        )
        man = json.loads(zipfile.ZipFile(z).read("manifest.json"))
        assert man["counts"]["items"] == 1
    else:
        assert "index.md" in ns and "notes/hr-page.md" in ns
        assert "type: note" in zipfile.ZipFile(z).read("notes/hr-page.md").decode()
    audit.flush(w.root)
    rec = [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "export.space"][0]
    assert rec["meta"] == {"admin": False, "format": fmt}


@pytest.mark.parametrize("fmt", ["mem", "okf"])
@pytest.mark.parametrize("who,sid", [("w", "hr"), ("stew", "ops"), ("stew", "nope")])
def test_everyone_else_is_refused_as_for_zip(w, fmt, who, sid):
    with pytest.raises(policy.Denied) as a:
        exports.space(w.root, w.view(getattr(w, who)), sid, "x", fmt)
    with pytest.raises(policy.Denied) as b:
        exports.space(w.root, w.view(getattr(w, who)), sid, "x")
    assert str(a.value) == str(b.value)
    assert not (w.root / "server" / "exports").exists() or not exports.listing(w.root)


@pytest.mark.parametrize("fmt", ["mem", "okf"])
def test_private_pages_are_included_as_in_zip(w, fmt):
    for vault, pid, word in (
        (spaces.space_root(w.root, "hr"), "hr-secret", "hrprivatecanary"),
        (spaces.ensure_personal(w.root, w.w), "own-secret", "ownprivate"),
    ):
        (vault / "notes" / f"{pid}.md").write_text(
            f'---\nid: "{pid}"\ntitle: "T"\nprivate: true\n---\n{word}\n', "utf-8"
        )
    assert "hrprivatecanary" in text(exports.space(w.root, w.view(w.stew), "hr", w.stew, fmt))[0]
    z = exports.personal(w.root, w.view(w.w), w.w, "", fmt)
    assert "ownprivate" in text(z)[0]
    assert "ownprivate" in text(exports.personal(w.root, w.view(w.w), w.w, ""))[0]  # zip too


def test_an_unknown_format_is_refused(w):
    with pytest.raises(policy.Denied):
        exports.space(w.root, w.view(w.stew), "hr", "x", "pdf")


def test_personal_in_a_format_and_zip_is_unchanged(w):
    z = exports.personal(w.root, w.view(w.w), w.w, "", "mem")
    assert "wesprivate" in text(z)[0]
    z0 = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    # the same file list as the core's own zip of that vault
    with seams.acting_as(access.SYSTEM):
        ref = backup.backup(spaces.space_root(w.root, "hr"), w.root / "ref", private=True)
    assert names(z0) == names(ref)
    audit.flush(w.root)
    rec = [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "export.space"][0]
    assert rec["meta"] == {"admin": False}  # zip: the record as it was
