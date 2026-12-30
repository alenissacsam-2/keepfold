"""Server-made strings the RC walkthrough (rows 12-14) found English in a hi or ml app.

Each one goes through `t` with the request's language; hi and ml (machine drafts) carry its key."""

import json

import pytest
from conftest import tiers

from keepfold import cli, doctor, i18n, interview
from keepfold.app.status import facts
from keepfold.semantic import languages
from keepfold.vault import Vault

LANGS = ("hi", "ml")


def _table(lang):
    return json.loads((i18n.DIR / f"{lang}.json").read_text(encoding="utf-8"))


@pytest.fixture(params=LANGS)
def lang(request, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", request.param)
    return request.param


# ---- row 12: the restore-test line on Settings, Dashboard and notes folder ----


def test_restore_line_is_worded(lang, root_plain):
    english = doctor.restore_test({})[2]
    assert english in _table(lang)
    assert facts.vault(root_plain)["restore_test"][1] == _table(lang)[english]
