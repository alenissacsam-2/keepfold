"""Home's signals: how much of the vault serves study, build and research; first steps."""

from __future__ import annotations

import operator
from datetime import date, timedelta

from keepfold import (
    flags,
    profiles,
    taint,
)
from keepfold.dashboard.rows import _IMPORTED, _imported, _is_ambient
from keepfold.vault import Vault

STUDY_KINDS = ("concept", "track", "assessment")


def studies(vault: Vault, events: list[dict], notes: dict | None = None) -> bool:
    """Whether the person studies: any concept, track (study plan) or assessment page, private
    ones too, or any grade not voided (a removed sample's seed grades are voided). A fold over
    pages and events, never stored. `notes`, build_data's parsed notes by kind; without them
    the kind folders are only listed. Never in the Personal or Business edition (flags.edition):
    the study layer is off there, and the notes and events stay as they are."""
    if flags.edition() != "student":
        return False
    if any(notes[k] if notes is not None else vault.note_paths(k) for k in STUDY_KINDS):
        return True
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    return any(e.get("kind") == "grade" and e.get("id") not in voided for e in events)


# UX-E: Home's boards by the signal they serve (web/src/dash/home/model.ts, HOME_GROUPS)
HOME_GROUPS = ("study", "build", "research")
RECENT_DAYS = 30  # a page or event this recent counts twice
BUILD_KINDS = ("project", "decision", "loop")  # the "Projects, decisions and loops" lobe
STUDY_EVENTS = ("taught", "ask", "grade")
CODING_LABELS = ("Claude Code", "Git")  # `Source:` labels of coding apps' chats and repo pages
# MCP client names of coding apps, normalised (profiles.norm), as profiles.DEFAULT matches them
CODING_CLIENTS = (
    "claudecode",
    "cursor",
    "codex",
    "visualstudiocode",
    "copilot",
    "geminicli",
    "windsurf",
    "antigravity",
    "cline",
    "opencode",
    "jetbrains",
)
# a resource saved by hand (no label: a link, a paper) or from Zotero, documents, highlights or
# notes; not calendar, mail, photos, chats and the like
RESEARCH_LABELS = ("", "Zotero", "Documents", "Highlights", "Pocket", "Obsidian", "Notion", "Notes")
NEW_PAGES = 10  # Get started: a vault with fewer pages of its own is new


# a body -> its import `Source:` label: a build reuses an unchanged page's row and body (the same
# string), so `signals` scans each body once (the scan cost ~8 ms on 5k pages every build)
class _ByBody(dict):
    """`fn(body)` kept for each body: `memo[body]` computes it on the first look (no `.get` and
    None check in the per-page loop)."""

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def __missing__(self, body: str):
        if len(self) > 100_000:  # many vaults in one process (tests): start again
            self.clear()
        v = self[body] = self.fn(body)
        return v


# a page's Home group by its kind, and by its `Source:` label (coding wins over research)
_KIND_GROUP = {**dict.fromkeys(STUDY_KINDS, "study"), **dict.fromkeys(BUILD_KINDS, "build")}
_LABEL_GROUP = {
    **dict.fromkeys(RESEARCH_LABELS, "research"),
    **dict.fromkeys(CODING_LABELS, "build"),
}
_LABELS = _ByBody(
    lambda body: ("Source: " in body and (m := _IMPORTED.search(body)) and m[1]) or ""
)
_BODY_GROUP = _ByBody(lambda body: _LABEL_GROUP.get(_LABELS[body]))  # a resource's, by its body


def _label(p: dict) -> str:
    return _LABELS[p["body"]]


def signals(
    pages: list[dict], events: list[dict], day: str, study: bool, recent: dict | None = None
) -> dict:
    """How much of the vault serves study, build and research: pages and events, those of the
    last RECENT_DAYS days counted twice. Study: concept, track and assessment pages and taught,
    ask, grade and self-report events, 0 for someone who does not study (`studies`). Build:
    project, decision and loop pages, coding apps' chats and repo pages, chats opened from a
    coding app. Research: resources saved by hand or from a research source, and notes that
    link one. A fold over the page rows and events, never stored. `recent`, if given, receives
    each group's count of last-RECENT_DAYS items (PLAN §13.1: Home's order by activity)."""
    cut = (date.fromisoformat(day) - timedelta(days=RECENT_DAYS)).isoformat()
    out = dict.fromkeys(HOME_GROUPS, 0)
    new = recent if recent is not None else {}
    new.update(out)
    kind_of, label_of, body_group = _KIND_GROUP.get, _LABEL_GROUP.get, _BODY_GROUP
    if len(_LABELS) > 2 * len(pages) + 1000:  # edits leave old bodies behind: drop them
        _LABELS.clear()
        _BODY_GROUP.clear()
    res, notes = [], []  # research resources; notes that may link one (counted after)
    for p in pages:  # one plain pass over every page on each build: keep it to few lookups
        if (k := p["kind"]) == "resource":  # most pages; its `Source:` label: the row's or body's
            if (g := label_of(x) if (x := p["source"]) else body_group[p["body"]]) == "research":
                res.append(p)
        elif (g := kind_of(k)) is None:
            if p["source"] in CODING_LABELS:  # a chat or repo page of a coding app
                g = "build"
            elif k == "note" and p["links"]:
                notes.append(p)
        if g is None:
            continue
        out[g] += 1  # both dates are ISO day strings; a recent page counts twice (below)
        if (p["date"] or p["updated"]) > cut:
            new[g] += 1
    if notes and res:  # the research resources the notes link, found without a set of all of them
        found = (
            set()
            .union(*[p["links"] for p in notes])
            .intersection(map(operator.itemgetter("id"), res))
        )
        for p in notes:
            if not found.isdisjoint(p["links"]):
                out["research"] += 1
                if (p["date"] or p["updated"]) > cut:
                    new["research"] += 1
    coding: dict[str, bool] = {}  # client name -> a coding app's, asked once per name
    taught = recent_taught = 0  # study events, the most of them: plain counters, not dict items
    for e in events:
        if (k := e.get("kind")) in STUDY_EVENTS:
            taught += 1
            if str(e.get("day") or "") > cut:
                recent_taught += 1
            continue
        if k in ("log", "open") and isinstance(pl := e.get("payload"), dict):
            if k == "log" and pl.get("kind") == "self_report":
                g = "study"
            elif (
                k == "open"
                and isinstance(c := pl.get("client"), str)
                and (
                    coding[c]
                    if c in coding
                    else coding.setdefault(c, any(x in profiles.norm(c) for x in CODING_CLIENTS))
                )
            ):
                g = "build"
            else:
                continue
        else:
            continue
        out[g] += 1
        if str(e.get("day") or "") > cut:
            new[g] += 1
    out["study"] += taught
    new["study"] += recent_taught
    for g in out:  # a recent page or event counts twice
        out[g] += new[g]
    if not study:
        out["study"] = new["study"] = 0
    return out


def get_started(pages: list[dict], known: dict) -> dict | None:
    """A new vault's first steps, or None: fewer than NEW_PAGES pages besides me/, rollups
    and Keepfold's session receipts. `fact`: a live line on a me/ page; `imported`: any page an
    import or an AI app's chat import wrote. Derived on each build, never stored; the app adds
    whether an AI app is connected."""
    own = 0
    for p in pages:  # stops at NEW_PAGES: a big vault costs nothing here
        if p["kind"] not in ("me", "rollup") and not (
            p["kind"] == "session" and _is_ambient(p["kind"], p["id"])
        ):
            own += 1
            if own >= NEW_PAGES:
                return None
    return {"fact": known["total"]["live"] > 0, "imported": any(map(_imported, pages))}


def home_layout(cfg: dict | None = None) -> list[str] | None:
    """`app.home_layout` in config.yaml: Home's pinned group order, or None (automatic)."""
    a = (taint.config() if cfg is None else cfg).get("app")
    v = a.get("home_layout") if isinstance(a, dict) else None
    ok = isinstance(v, list) and 0 < len(v) == len(set(v)) and all(x in HOME_GROUPS for x in v)
    return v if ok else None
