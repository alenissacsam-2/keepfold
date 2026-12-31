"""Home's boards: how much of the vault serves study, build and research, and first steps.

`signals` counts pages and events per Home group (study, build, research) so Home can order its
boards by use; `get_started` says whether a vault is new enough for the Get started card. Both
are folds over the page rows and events that `dashboard.data` has already built, never stored.
"""

from __future__ import annotations

import operator
from datetime import date, timedelta

from keepfold import flags, profiles, taint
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


# Home's boards, by the signal they serve (web/src/dash/home/model.ts has the same list)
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
    """`compute(body)` kept for each body: `memo[body]` computes it on the first look (no `.get`
    and None check in the per-page loop)."""

    def __init__(self, compute):
        super().__init__()
        self.compute = compute

    def __missing__(self, body: str):
        if len(self) > 100_000:  # many vaults in one process (tests): start again
            self.clear()
        value = self[body] = self.compute(body)
        return value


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
    """A page row's import `Source:` label (the empty string when it has none)."""
    return _LABELS[p["body"]]


def _loose_page_group(page: dict, linking: list) -> str | None:
    """The group of a page whose kind serves none: a coding app's chat or repo page is build; a
    note that links something goes to `linking`, to be counted if it links research."""
    if page["source"] in CODING_LABELS:
        return "build"
    if page["kind"] == "note" and page["links"]:
        linking.append(page)
    return None


def _count_pages(pages: list[dict], cut: str, out: dict, new: dict) -> tuple[list, list]:
    """Add each page to its group's count in `out` (and in `new`, when it is newer than `cut`).
    Returns the research resources, and the notes that link something (a note is research when
    it links one of those resources; the caller counts them after)."""
    kind_of, label_of, body_group = _KIND_GROUP.get, _LABEL_GROUP.get, _BODY_GROUP
    research, linking = [], []
    for p in pages:  # one plain pass over every page on each build: keep it to few lookups
        if (k := p["kind"]) == "resource":  # most pages; its `Source:` label: the row's or body's
            g = label_of(x) if (x := p["source"]) else body_group[p["body"]]
            if g == "research":
                research.append(p)
        elif (g := kind_of(k)) is None:
            g = _loose_page_group(p, linking)
        if g is None:
            continue
        out[g] += 1  # both dates are ISO day strings; a recent page counts twice (in the caller)
        if (p["date"] or p["updated"]) > cut:
            new[g] += 1
    return research, linking


def _count_research_notes(
    research: list[dict], linking: list[dict], cut: str, out: dict, new: dict
) -> None:
    """Count the notes that link a research resource toward research."""
    if not (linking and research):
        return
    # the research resources the notes link, found without a set of all of them
    found = (
        set()
        .union(*[p["links"] for p in linking])
        .intersection(map(operator.itemgetter("id"), research))
    )
    for p in linking:
        if not found.isdisjoint(p["links"]):
            out["research"] += 1
            if (p["date"] or p["updated"]) > cut:
                new["research"] += 1


def _is_coding_client(name: str, asked: dict[str, bool]) -> bool:
    """Whether an MCP client name is a coding app's, asked once per name (`asked` keeps it)."""
    if name not in asked:
        asked[name] = any(x in profiles.norm(name) for x in CODING_CLIENTS)
    return asked[name]


def _event_group(event: dict, kind, asked: dict[str, bool]) -> str | None:
    """The group a log or open event counts toward: a self-report is study, a coding app's
    session opening is build; None for any other."""
    if kind not in ("log", "open") or not isinstance(payload := event.get("payload"), dict):
        return None
    if kind == "log" and payload.get("kind") == "self_report":
        return "study"
    if (
        kind == "open"
        and isinstance(client := payload.get("client"), str)
        and _is_coding_client(client, asked)
    ):
        return "build"
    return None


def _repeat_open(e: dict, kind: object, opened: set[str]) -> bool:
    """True for a repeat `open` of a counted session (keepfold_start opens an adopted one again)."""
    if kind != "open" or not (sid := e.get("session")):
        return False
    if sid in opened:
        return True
    opened.add(sid)
    return False


def _count_events(events: list[dict], cut: str, out: dict, new: dict) -> None:
    """Add each event to its group's count in `out` (and in `new`, when dated after `cut`)."""
    asked: dict[str, bool] = {}  # client name -> a coding app's
    taught = recent_taught = 0  # study events, the most of them: plain counters, not dict items
    opened: set[str] = set()  # a session adopted by keepfold_start has a second `open`: count one
    for e in events:
        if (kind := e.get("kind")) in STUDY_EVENTS:
            taught += 1
            if str(e.get("day") or "") > cut:
                recent_taught += 1
            continue
        if _repeat_open(e, kind, opened):
            continue
        if (group := _event_group(e, kind, asked)) is None:
            continue
        out[group] += 1
        if str(e.get("day") or "") > cut:
            new[group] += 1
    out["study"] += taught
    new["study"] += recent_taught


def signals(
    pages: list[dict], events: list[dict], day: str, study: bool, recent: dict | None = None
) -> dict:
    """How much of the vault serves study, build and research: pages and events, those of the
    last RECENT_DAYS days counted twice. Study: concept, track and assessment pages and taught,
    ask, grade and self-report events, 0 for someone who does not study (`studies`). Build:
    project, decision and loop pages, coding apps' chats and repo pages, chats opened from a
    coding app. Research: resources saved by hand or from a research source, and notes that
    link one. A fold over the page rows and events, never stored. `recent`, if given, receives
    each group's count of last-RECENT_DAYS items (Home orders its boards by recent activity)."""
    cut = (date.fromisoformat(day) - timedelta(days=RECENT_DAYS)).isoformat()
    out = dict.fromkeys(HOME_GROUPS, 0)
    new = recent if recent is not None else {}
    new.update(out)
    if len(_LABELS) > 2 * len(pages) + 1000:  # edits leave old bodies behind: drop them
        _LABELS.clear()
        _BODY_GROUP.clear()
    research, linking = _count_pages(pages, cut, out, new)
    _count_research_notes(research, linking, cut, out, new)
    _count_events(events, cut, out, new)
    for group in out:  # a recent page or event counts twice
        out[group] += new[group]
    if not study:
        out["study"] = new["study"] = 0
    return out


def _is_own_page(page: dict) -> bool:
    """A page the person has: not a me/ page, a rollup or one of Keepfold's session receipts."""
    return page["kind"] not in ("me", "rollup") and not _is_ambient(page["kind"], page["id"])


def get_started(pages: list[dict], known: dict) -> dict | None:
    """A new vault's first steps, or None: fewer than NEW_PAGES pages besides me/, rollups
    and Keepfold's session receipts. `fact`: a live line on a me/ page; `imported`: any page an
    import or an AI app's chat import wrote. Derived on each build, never stored; the app adds
    whether an AI app is connected."""
    own = 0
    for page in pages:  # stops at NEW_PAGES: a big vault costs nothing here
        if _is_own_page(page):
            own += 1
            if own >= NEW_PAGES:
                return None
    return {"fact": known["total"]["live"] > 0, "imported": any(map(_imported, pages))}


def home_layout(cfg: dict | None = None) -> list[str] | None:
    """`app.home_layout` in config.yaml: Home's pinned group order, or None (automatic)."""
    app = (taint.config() if cfg is None else cfg).get("app")
    layout = app.get("home_layout") if isinstance(app, dict) else None
    valid = (
        isinstance(layout, list)
        and 0 < len(layout) == len(set(layout))
        and all(x in HOME_GROUPS for x in layout)
    )
    return layout if valid else None
