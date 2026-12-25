"""B4-012: a note keepfold_add writes starts a seedling unless the caller set a maturity; lint
lists a seedling not edited for 30 days. Nothing here changes a maturity afterwards."""

import os
from datetime import datetime, timedelta

import pytest

from keepfold.lint import lint_report
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def _add(v, title, **fields):
    k = Keepfold(v)
    out = k._call(
        "keepfold_add", k.keepfold_add, {"kind": "note", "title": title, "fields": fields}
    )
    return v.path_for("note", out["id"])


def test_an_added_note_is_a_seedling_unless_the_caller_set_it(root_plain):
    v = Vault(root_plain)
    assert 'maturity: "seedling"' in _add(v, "Plain one").read_text(encoding="utf-8")
    assert 'maturity: "evergreen"' in _add(v, "Set one", maturity="evergreen").read_text(
        encoding="utf-8"
    )


def test_a_bad_maturity_is_refused(root_plain):
    k = Keepfold(Vault(root_plain))
    out = k._call(
        "keepfold_add",
        k.keepfold_add,
        {"kind": "note", "title": "Bad one", "fields": {"maturity": "tree"}},
    )
    assert "maturity must be one of" in str(out)


def test_lint_lists_only_a_seedling_older_than_30_days(root_plain):
    v = Vault(root_plain)
    old, fresh, grown = (
        _add(v, "Old seed"),
        _add(v, "Fresh seed"),
        _add(v, "Grown", maturity="budding"),
    )
    when = (datetime.now() - timedelta(days=40)).timestamp()
    for p in (old, grown):
        os.utime(p, (when, when))
    found = [f for f in lint_report(v)[0] if f["kind"] == "old_seedling"]
    assert [f["id"] for f in found] == [old.stem] and fresh.exists()
