"""`keepfold export proof`: a document of what the student has really learned, to review and
then show a recruiter or a teacher.

Per topic: its level (the fold's own label), the checked passes behind it, the last checked
date and the imported practice counts. A pass is checked when the owner's own click, an
external score or a kept spot_check settled it; an AI app's verdict and an imported
submission are practice, not a check; a match with a key the AI app wrote is "key-checked",
also not a check. So a topic with no checked pass is "Practiced" or "Solid (key-checked)" at best,
never "Solid", and its wording is hedged. Private topics and topics with no evidence are left out.
The text holds no link, image or script, and the file goes outside the vault.
"""

from __future__ import annotations

import html
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from keepfold import levels, planner, render
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.vault import Vault

# the Honest Double scale of `keepfold_recall(check=true)`: ok, hedge, unverified
WORDING = {
    "supported": "Supported: a checked pass backs this level.",
    "hedged": "Hedged: practiced, but no checked pass yet.",
    "key": "Key-checked: an answer key the AI app wrote matched; no checked pass yet.",
}
REVIEW_NOTE = "Review it before you share it."


def signed_note(kid: str) -> str:
    """The line a signed proof carries (proof_sign): what the signature does and does not show."""
    return (
        f"Signed by Keepfold with key {kid}. `keepfold verify-proof` checks the file is unedited; "
        "it does not show the learning is real or who the person is."
    )


@dataclass
class Row:
    title: str
    level: str
    wording: str
    checked: int
    last_checked: str | None
    imported: int
    imported_passes: int


def _is_checked(e: dict, spot_kept: set[str]) -> bool:
    return (
        e.get("source") == "external"
        or (e.get("grader") or {}).get("client") == levels.APP_CLIENT
        or e.get("id") in spot_kept
    )


def _wording(supported: bool, st) -> str:
    if supported:
        return WORDING["supported"]
    return WORDING["key" if getattr(st, "key_only", False) else "hedged"]


def _evidence(events: list[dict]) -> dict[str, dict]:
    """Per concept id: checked passes, last checked day, imported grades and their passes."""
    spot_kept = levels.verified_grades(events)
    out: dict[str, dict] = defaultdict(
        lambda: {"checked": 0, "last": None, "imported": 0, "imported_passes": 0}
    )
    for e in events:
        obj = e.get("object")
        if e.get("kind") != "grade" or not isinstance(obj, str) or not obj.startswith("concept:"):
            continue
        row, correct = out[obj.removeprefix("concept:")], e.get("verdict") == "correct"
        if e.get("source") == "imported":
            row["imported"] += 1
            row["imported_passes"] += correct
        elif correct and _is_checked(e, spot_kept):
            row["checked"] += 1
            row["last"] = max(row["last"] or "", e.get("day") or "")
    return out


def build_rows(vault: Vault, now: datetime) -> tuple[list[Row], int]:
    """(the topics with evidence, how many topics were left out for none)."""
    cat = Catalog.load(vault)
    hidden = planner.hidden(vault, cat)
    events = list(EventLog(vault).iter_events())
    states, _ = planner.current_states(vault, local_day(now), events=events)
    evidence = _evidence(events)
    rows, bare = [], 0
    for entry in cat.entries.values():
        if entry.kind != "concept" or entry.id in hidden:
            continue
        st, ev = states.get(entry.id), evidence.get(entry.id)
        if not ev and (st is None or st.state == "not_started"):
            bare += 1
            continue
        ev = ev or {"checked": 0, "last": None, "imported": 0, "imported_passes": 0}
        level = levels.label(st)
        if level == "Solid" and not ev["checked"]:  # settled by a key match: not shown as Solid
            level = "Practiced"
        supported = level == "Solid"
        rows.append(
            Row(
                entry.title,
                level,
                _wording(supported, st),
                ev["checked"],
                ev["last"],
                ev["imported"],
                ev["imported_passes"],
            )
        )
    return sorted(rows, key=lambda r: (r.wording != WORDING["supported"], r.title.casefold())), bare


def _facts(r: Row) -> str:
    imported = f"{r.imported} imported ({r.imported_passes} passed)" if r.imported else "none"
    last = r.last_checked or "never"
    return f"checked passes {r.checked}, last checked {last}, imported practice {imported}"


def markdown(rows: list[Row], bare: int, day: str, signed: str = "") -> str:
    lines = [f"# Proof of practice ({day})", "", REVIEW_NOTE, ""]
    for r in rows:
        lines += [
            f"## {render.esc(r.title, 80)} - {r.level}",
            f"- {r.wording}",
            f"- {_facts(r)}",
            "",
        ]
    lines.append(f"{bare} topics are left out: no evidence yet.")
    if signed:
        lines += ["", signed]
    return "\n".join(lines) + "\n"


def page(rows: list[Row], bare: int, day: str, signed: str = "") -> str:
    """The same as HTML: every text escaped, no link, image, script or style."""
    e = html.escape
    items = "".join(
        f"<section><h2>{e(render.plain(r.title, 80))} - {e(r.level)}</h2>"
        f"<p>{e(r.wording)}</p><p>{e(_facts(r))}</p></section>"
        for r in rows
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'">'
        f"<title>Proof of practice</title></head><body><h1>Proof of practice ({e(day)})</h1>"
        f"<p>{REVIEW_NOTE}</p>{items}<p>{bare} topics are left out: no evidence yet.</p>"
        + (f"<p>{e(signed)}</p>" if signed else "")
        + "</body></html>\n"
    )
