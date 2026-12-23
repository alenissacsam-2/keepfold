"""The About screen draws the starter playbooks' titles and lines in the user's language.

web/src/screens/about.tsx keeps a t() pair per template (assets/playbooks/*.md stays English: it is
the copied page), so a new or edited template needs its pair, and hi and ml entries."""

import json
import re
from pathlib import Path

from keepfold.app.routes.playbooks import templates

ROOT = Path(__file__).resolve().parents[1]
ABOUT = (ROOT / "web/src/screens/about.tsx").read_text(encoding="utf-8")
I18N = ROOT / "src/keepfold/assets/i18n"


def test_every_starter_playbook_has_a_translatable_title_and_line():
    for pid, (title, summary, _) in templates().items():
        pair = re.search(rf"'{pid}': \[t\('(.*?)'\), t\('(.*?)'\)\]", ABOUT)
        assert pair, f"about.tsx has no PLAYBOOK entry for {pid}"
        assert (pair[1], pair[2]) == (title, summary), pid
        for code in ("hi", "ml"):
            table = json.loads((I18N / f"{code}.json").read_text(encoding="utf-8"))
            assert table.get(title) and table.get(summary), f"{code} lacks {pid}"
