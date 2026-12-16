"""Vault lint (docs/design/phase4-wiki.md §3): candidate problems for the model to fix.

Read-only; returns at most MAX_FINDINGS findings `{kind, id, detail}`, most severe kinds first
(SEVERITY), noisy kinds capped (KIND_CAP), plus per-kind totals before the cut. Private notes are
never reported (they still count as link sources and targets).
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from collections.abc import Mapping

from keepfold import decay
from keepfold.catalog import page_slug
from keepfold.events import DAY_ROLLOVER, EventLog
from keepfold.index import EDGE_KEYS, STOPWORDS, _edge_targets
from keepfold.people import PREFIX
from keepfold.relink import TOKEN_RE, _tgt
from keepfold.render import plain
from keepfold.textnorm import WORD_RE
from keepfold.vault import Vault, VaultError, _section, is_private, read_notes

MAX_FINDINGS = 30
# Order before the cut: broken links first, unlinked mentions (the noisiest) last.
SEVERITY = (
    "id_clash",
    "sync_conflict",
    "missing_link",
    "expired_claim",
    "contradiction",
    "merged_related",
    "orphan",
    "no_summary",
    "weak_summary",
    "links_no_reason",
    "resource_no_covers",
    "too_specific",
    "stale_lesson",
    "stale_project",
    "long_note",
    "old_fleeting",
    "unlinked_mention",
)
KIND_CAP = {"unlinked_mention": 10, "weak_summary": 10, "too_specific": 10, "stale_lesson": 10}
STALE_LESSON_DAYS = 90  # R82 L4: a playbook unused this long, whose cue or evidence page moved on
# RR-26: a summary is what search and prime show; one that only restates the title, or is a
# few words, adds no words to be found by
SUMMARY_MIN_CHARS, SUMMARY_TITLE_OVERLAP = 30, 0.7
# `keepfold lint --findability`: words of a page's second chunk that must find it in the top N
PROBE_WORDS, FINDABLE_TOP = 20, 3
LONG_NOTE_WORDS = 350
STALE_PROJECT_DAYS = 30
FLEETING_DAYS = 7
# profile pages and generated session notes have no links; browse pages hold browser titles and
# rollup pages generated counts, not the user's text to link (no mention findings)
NOT_ORPHANS = ("me", "session", "browse", "rollup")
_ANY_LINK_RE = re.compile(r"\[\[[^\]]*\]\]")
_FLEETING_RE = re.compile(r"^- \[ \] (.+?) \(fleeting, (\d{4}-\d\d-\d\d)\)\s*$")
_BARE_LINK_RE = re.compile(r"^[-*+]\s*\[\[[^\]]*\]\]\s*$")  # a ## Links bullet with no reason
# an imported page (a chat, YouTube, NotebookLM) says `Source: <app>` near its top; it is filed by
# topic, not by concept, and its text is not the user's to link: no covers or mention findings
_IMPORTED_RE = re.compile(r"^(?:Timeline: .*?· )?Source: [^\n·]+", re.MULTILINE)

# R82 L6: a lesson that names one file, person, answer or prompt will not fire again (or leaks);
# Evidence and Confidence are meant to be specific, so they are never read
RULE_HEADINGS = ("Cue", "Steps", "Pitfalls", "Done when")
EXEMPT_HEADINGS = ("Evidence", "Confidence")
_CODE_RE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
_URL_RE = re.compile(r"(?:https?://|www\.)\S+")
_SPECIFIC = (
    ("a file path", re.compile(r"(?:[\w.-]+[\\/])+[\w.-]+\.[A-Za-z][A-Za-z0-9]{0,4}\b")),
    ("an email address", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("an event id", re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")),
    ("a page link", _ANY_LINK_RE),
    ("a long quoted span", re.compile('"[^"\n]{40,}"|\u201c[^\u201d\n]{40,}\u201d')),
)


def _rule_text(body: str) -> str:
    """The Cue/Steps/Pitfalls/Done when sections; none of them: the body less Evidence and
    Confidence. Code and URLs are left out (commands and docs links are fine)."""
    lines = body.splitlines(keepends=True)

    def grab(headings) -> list[tuple[int, int]]:
        out = []
        for h in headings:
            try:
                out.append(_section(lines, h))
            except VaultError:
                pass
        return out

    spans = grab(RULE_HEADINGS)
    if spans:
        text = "\n".join("".join(lines[a:b]) for a, b in spans)
    else:
        skip = {i for a, b in grab(EXEMPT_HEADINGS) for i in range(a - 1, b)}
        text = "".join(ln for i, ln in enumerate(lines) if i not in skip)
    return _URL_RE.sub(" ", _CODE_RE.sub(" ", text))


def too_specific(body: str, person_titles=()) -> list[str]:
    """One detail per rule hit: the rule and at most 60 characters of the match."""
    text, out = _rule_text(body), []
    for rule, rx in _SPECIFIC:
        if m := rx.search(text):
            out.append(f"{rule} in the rule text: '{plain(m[0], 60)}' (see ## Evidence)")
    for t in person_titles:
        if m := re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text, re.IGNORECASE):
            out.append(f"a person's name in the rule text: '{plain(m[0], 60)}'")
            break
    return out


def stale_lesson(n, by_id: dict[str, list], used: dict, now: dt.datetime) -> str:
    """R82 L4: why playbook `n` may be stale, else "". No live `lesson_outcome` in
    STALE_LESSON_DAYS days (none ever, with its file that old: `used` is lesson_health.health),
    and a page its Cue or Evidence links changed after its last use (after its own file date when
    never used), or its Evidence links a page that no longer exists. A private page's name is
    never given. `by_id`: every page by id."""
    from keepfold import lesson_health, lessons

    sec = lessons.sections(n.body)
    own = dt.date.fromtimestamp(n.path.stat().st_mtime)
    last = used.get(n.id)
    since = dt.date.fromisoformat(last.last_day) if last and last.last_day else own
    if (now.date() - since).days <= STALE_LESSON_DAYS:
        return ""
    for part, missing in (("Cue", False), ("Evidence", True)):
        for ref in lesson_health.refs(sec.get(part, "")):
            hit = by_id.get(ref)
            if hit is None:
                if missing:
                    return f"its Evidence links [[{plain(ref, 60)}]], which no longer exists"
            elif not any(is_private(p) for p in hit) and any(
                dt.date.fromtimestamp(p.path.stat().st_mtime) > since for p in hit
            ):
                return (
                    f"[[{plain(ref, 60)}]], which its {part} links, changed after the "
                    f"playbook was last used ({since.isoformat()})"
                )
    return ""


def _out_edges(fields: Mapping, body: str) -> tuple[set[str], set[str]]:
    """(valid-id targets from frontmatter edges, raw wikilink targets from the body)."""
    fm = {t for k in EDGE_KEYS if k in fields for t in _edge_targets(fields[k])}
    # [[people/x]] (the people hub's form) is the person note x
    # TOKEN_RE skips fenced blocks and inline code, as Obsidian does
    raw = (
        _tgt(m["t"]) for m in TOKEN_RE.finditer(body if "[[" in body else "") if m["t"] is not None
    )  # no `[[`: no link token to scan for
    return fm, {t.removeprefix(PREFIX) for t in raw if t}


def lint_report(
    vault: Vault,
    now: dt.datetime | None = None,
    withheld: set[str] = frozenset(),
    notes: list | None = None,
) -> tuple[list[dict], dict]:
    """(findings sorted by SEVERITY, capped per KIND_CAP and at MAX_FINDINGS;
    {kind: total found} before any cut). `withheld`: bare ids of me/ pages whose claim text
    the caller may not see (tools.keepfold.Keepfold._withheld). `notes`: `list(read_notes(vault))`
    of a caller that walks the pages for more than this (the night pass)."""
    now = now or dt.datetime.now()
    if notes is None:
        notes = list(read_notes(vault))
    kinds_of: dict[str, list[str]] = {}
    by_id: dict[str, list] = {}
    for n in notes:
        kinds_of.setdefault(n.id, []).append(n.kind)
        by_id.setdefault(n.id, []).append(n)
    merged = {n.id for n in notes if n.kind == "concept" and n.fields.get("merged_into")}
    out: list[dict] = []
    totals: Counter = Counter()

    def add(kind: str, id: str, detail) -> None:
        # only what the cut keeps is built: a vault of 50,000 pages finds hundreds of thousands
        # of missing links, and `detail` (a string, or a function of none that gives it) is
        # formatted for the first KIND_CAP of a kind only; every one counts in `totals`
        totals[kind] += 1
        if totals[kind] <= KIND_CAP.get(kind, MAX_FINDINGS):
            out.append({"kind": kind, "id": id, "detail": detail() if callable(detail) else detail})

    private_ids = {n.id for n in notes if is_private(n)}
    for id, kinds in sorted(kinds_of.items()):
        if len(kinds) > 1 and id not in private_ids:
            add("id_clash", id, f"used by {', '.join(kinds)}")

    from keepfold import sync_copies
    from keepfold.prime import PLAYBOOK_TAG  # prime -> ... -> lint: circular at top level

    for copy, orig in sync_copies.find_visible(vault)[0]:  # never a private page's
        add(
            "sync_conflict",
            plain(copy),
            f"a sync conflict copy of {plain(orig)}: open both, "
            "keep what you want in the original, delete the copy",
        )

    edges, inbound = {}, Counter()
    for n in notes:
        fm, body = _out_edges(n.fields, n.body)
        edges[(n.kind, n.id)] = (fm, body)
        for t in (fm | body) & kinds_of.keys():
            if t != n.id:
                inbound[t] += 1

    mention = _mention_re(notes, merged)
    scan = _mention_scanner(mention) if mention else None
    from keepfold import lesson_health

    used = lesson_health.health(EventLog(vault).iter_events())  # R82 L4: last use of a playbook
    people = [
        t
        for n in notes
        if n.kind == "person"
        and not is_private(n)
        and len(t := str(n.fields.get("title") or "").strip()) >= 3
    ]
    for n in notes:
        if is_private(n):
            continue
        fm, body = edges[(n.kind, n.id)]
        for t in sorted(fm | body):
            if t not in kinds_of and not t.startswith("raw/"):
                add(
                    "missing_link",
                    n.id,
                    lambda t=t: f"links to [[{plain(t, 60)}]], which does not exist",
                )
        linked = (fm | body) & kinds_of.keys()  # not `- {n.id}` over the keys: a copy of all
        linked.discard(n.id)
        if not linked and not inbound[n.id] and n.kind not in NOT_ORPHANS:
            add("orphan", n.id, "no links in or out")
        imported = n.kind == "resource" and bool(_IMPORTED_RE.search(n.body[:600]))
        if (
            n.kind == "resource"
            and not imported
            and not _edge_targets(n.fields.get("covers") or [])
        ):
            add("resource_no_covers", n.id, "covers lists no concept")
        tags = n.fields.get("tags")
        if n.kind == "note" and PLAYBOOK_TAG in (tags if isinstance(tags, list) else [tags]):
            for why in too_specific(n.body, people):
                add("too_specific", n.id, why)
            if why := stale_lesson(n, by_id, used, now):
                add("stale_lesson", n.id, why)
        if n.kind == "project" and n.fields.get("status") == "active":
            age = (now - dt.datetime.fromtimestamp(n.path.stat().st_mtime)).days
            if age > STALE_PROJECT_DAYS:
                add("stale_project", n.id, f"active, not updated for {age} days")
        if n.kind == "note" and n.fields.get("note_type") == "permanent":
            words = len(n.body.split())
            if words > LONG_NOTE_WORDS:
                add("long_note", n.id, f"{words} words; split it into atomic notes")
            if not str(n.fields.get("summary") or "").strip():
                add("no_summary", n.id, "permanent note has no summary")
            links = _links_section(n.body)
            if not links:
                add("links_no_reason", n.id, "## Links is empty")
            elif any(_BARE_LINK_RE.match(ln) for ln in links):
                add("links_no_reason", n.id, "a ## Links bullet has no reason")
        if n.kind not in NOT_ORPHANS and (why := weak_summary(n.fields)):  # me/ labels
            add("weak_summary", n.id, why)
        for t in sorted(_edge_targets(n.fields.get("related") or [])):
            if t in merged:
                add("merged_related", n.id, f"related points at [[{t}]], which was merged")
        if mention and n.kind not in NOT_ORPHANS and not imported:
            text = _ANY_LINK_RE.sub(" ", n.body) if "[[" in n.body else n.body
            for low, (a, b) in sorted(scan(text).items()):
                cid = mention[1].get(low)  # None if case folding differs from lower()
                if cid and cid != n.id and cid not in fm and cid not in body:
                    add(
                        "unlinked_mention",
                        n.id,
                        lambda t=text[a:b], cid=cid: f"mentions '{plain(t, 60)}' without [[{cid}]]",
                    )

    from keepfold import claims  # claims -> reflect -> lint: a top-level import is circular

    today = (now - DAY_ROLLOVER).date().isoformat()  # `now` is naive local time
    for r in claims.rows(vault):  # agenda 4: served no more, but never moved automatically
        if (
            r["status"] == "live"
            and (until := claims.expired(r["text"], today))
            and r["page"] not in withheld
            and r["page"] not in private_ids
        ):
            add(
                "expired_claim",
                f"me/{r['page']}",
                f"'{plain(r['text'], 60)}' is past its "
                f"(until {until}); retire it: keepfold_patch(op='retire', target='^{r['id']}')",
            )
    live = {(r["page"], r["id"]) for r in claims.rows(vault) if r["status"] == "live"}
    for old, new, why, _ in claims.recorded_pairs(EventLog(vault).iter_events())[0].values():
        # only what events already recorded (an update_of or supersedes pair): no model call
        if (
            old in live
            and new in live
            and new[0] not in withheld
            and old[0] not in withheld
            and new[0] not in private_ids
            and old[0] not in private_ids
        ):
            add(
                "contradiction",
                f"me/{new[0]}",
                f"a recorded {why} pair: two live lines on "
                f"me/{old[0]} and me/{new[0]} may disagree; keep one or keep both",
            )
    from keepfold.night import nli

    for f in nli.pending(vault, today):  # R61 D9: the night's waiting flags, ids only (no text)
        ids = [f["a"]["page"], f["b"]["page"]]
        if not set(ids) & (withheld | private_ids):
            add(
                "contradiction",
                ids[0],
                f"[[{ids[0]}]] and [[{ids[1]}]] may disagree "
                "(the night's check); open both and answer in Review",
            )
    for text, since in old_fleeting(vault, now):
        add(
            "old_fleeting",
            f"inbox:{page_slug(text)}",
            f"fleeting since {since}; process it into a note or drop it",
        )
    rank = {k: i for i, k in enumerate(SEVERITY)}
    out.sort(key=lambda f: rank.get(f["kind"], len(SEVERITY)))  # stable: vault order within
    return out[:MAX_FINDINGS], dict(totals)


def _words(text) -> set[str]:
    return {w for w in WORD_RE.findall(str(text or "").lower()) if w not in STOPWORDS}


def weak_summary(fields: Mapping) -> str:
    """Why a set `summary` helps findability little ('' when it is fine): under
    SUMMARY_MIN_CHARS, or its words and the title's overlap by more than SUMMARY_TITLE_OVERLAP
    (Jaccard, stopwords out), so it says little the title does not."""
    summary = " ".join(str(fields.get("summary") or "").split())
    if not summary:
        return ""
    if len(summary) < SUMMARY_MIN_CHARS:
        return f"summary is under {SUMMARY_MIN_CHARS} characters"
    t, w = _words(fields.get("title")), _words(summary)
    if t and len(t & w) / len(t | w) > SUMMARY_TITLE_OVERLAP:
        return "summary mostly repeats the title"
    return ""


def findability(vault: Vault, embed=None) -> list[dict]:
    """RR-26, report only: `{kind: not_findable, id, detail}` per page (not private or hidden;
    an imported chat ranks as any page here) with a second chunk whose first PROBE_WORDS
    words, as a recall query, do not put it in the top FINDABLE_TOP. No graph
    hops; keyword only when `embed` is None. Never writes a page."""
    from keepfold import semantic
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    idx = Index(vault, Catalog.load(vault))
    out = []
    for id, n in sorted(idx._notes.items()):
        chunks = semantic._chunks(n)
        if len(chunks) < 2:
            continue
        probe = " ".join(chunks[1][1].split("\n", 1)[-1].split()[:PROBE_WORDS])  # no header
        hits = semantic.recall(idx, probe, embed, FINDABLE_TOP, hops=0, chats=True)
        if id not in [h["id"] for h in hits[:FINDABLE_TOP]]:
            out.append(
                {
                    "kind": "not_findable",
                    "id": id,
                    "detail": f"'{plain(probe, 60)}' "
                    f"from its second chunk does not find it in the top {FINDABLE_TOP}",
                }
            )
    return out


def not_shown(findings: list[dict], totals: Mapping[str, int]) -> str:
    """'140 more unlinked_mention, 2 more orphan' for what the cut hid; '' when nothing."""
    shown = Counter(f["kind"] for f in findings)
    return ", ".join(
        f"{totals[k] - shown[k]} more {k}" for k in SEVERITY if totals.get(k, 0) > shown[k]
    )


def _links_section(body: str) -> list[str]:
    """Non-blank lines under '## Links' up to the next heading; [] when there is none."""
    lines = body.splitlines()
    for i, ln in enumerate(lines):
        if ln.strip().lower() == "## links":
            rest = lines[i + 1 :]
            end = next((j for j, x in enumerate(rest) if x.startswith("#")), len(rest))
            return [x.strip() for x in rest[:end] if x.strip()]
    return []


def _mention_re(notes, merged: set[str]):
    """(one case-insensitive whole-word regex over every public concept title of 2+ words,
    lowercased title -> id), or None when there are no such titles."""
    titles = {}
    for n in notes:
        title = " ".join(str(n.fields.get("title") or "").split())
        if (
            n.kind == "concept"
            and len(title.split()) >= 2
            and not is_private(n)
            and n.id not in merged
        ):
            titles.setdefault(title.lower(), n.id)
    if not titles:
        return None
    return re.compile(rf"(?<!\w)(?:{_trie_alt(titles)})(?!\w)", re.IGNORECASE), titles


def _mention_scanner(mention):
    """text -> {lowercased match: (start, end)} of its last occurrence: what
    `{m.lower(): m for m in rx.findall(text)}` gives for `mention = _mention_re(...)` (the
    matched text is `text[start:end]`), from a faster scan. The text is lowercased once and
    matched by the same trie without IGNORECASE (the flag turns off sre's skip over characters
    that cannot start a match; this runs twice as fast). The two agree unless a text character
    is a case partner of a title character that `.lower()` does not fold to it (sre's
    `_EXTRA_CASES`: dotless i, long s, Greek variants) or the lowering changes the length
    ('İ'): such a text goes to the regex."""
    rx, titles = mention

    def slow(text):
        return {m[0].lower(): m.span() for m in rx.finditer(text)}

    try:
        from re._casefix import _EXTRA_CASES as partners
    except ImportError:  # not CPython's re: the partners are unknown
        return slow
    chars = set("".join(titles))
    if any(c.lower() != c for c in chars) or chars & {"σ", "ς"}:
        return slow  # a title character `.lower()` would change; sigma's lowering is contextual
    bad = {chr(q) for c in chars for q in partners.get(ord(c), ())}
    bad_rx = re.compile("[" + "".join(map(re.escape, sorted(bad))) + "]") if bad else None
    fast = re.compile(rf"(?<!\w)(?:{_trie_alt(titles)})(?!\w)")

    def scan(text):
        low = text.lower()
        if len(low) != len(text) or (bad_rx and bad_rx.search(low)):
            return slow(text)
        return {m[0]: m.span() for m in fast.finditer(low)}

    return scan


def _trie_alt(words) -> str:
    """One regex alternation matching any of `words`, the longest first, built as a trie: the
    flat `a|b|c...` form tries every word at every text position (about a title's count of
    steps per character; 50,000 pages made lint minutes long); a trie tries one letter."""
    trie: dict = {}
    for w in words:
        node = trie
        for ch in w:
            node = node.setdefault(ch, {})
        node[""] = {}  # a word ends here

    def emit(node: dict) -> str:
        out = ""
        while len(node) == 1 and "" not in node:  # a run of single letters: no group
            ((ch, node),) = node.items()
            out += re.escape(ch)
        kids = [re.escape(ch) + emit(sub) for ch, sub in sorted(node.items()) if ch]
        if "" in node:  # a word ends here and longer ones go on: try them first (greedy ?)
            return out + "(?:" + "|".join(kids) + ")?" if kids else out
        return out + (kids[0] if len(kids) == 1 else "(?:" + "|".join(kids) + ")")

    return emit(trie)


def old_fleeting(vault: Vault, now: dt.datetime) -> list[tuple[str, str]]:
    """(text, date) of inbox.md fleeting lines older than FLEETING_DAYS."""
    inbox = vault.root / "inbox.md"
    if not inbox.is_file():
        return []
    ms = (_FLEETING_RE.match(ln) for ln in inbox.read_bytes().decode("utf-8").splitlines())
    return [
        (m[1], m[2])
        for m in ms
        if m and (now.date() - dt.date.fromisoformat(m[2])).days > FLEETING_DAYS
    ]


def worth_a_look(
    vault: Vault, today: str, events=None, limit: int = 10, notes=None
) -> list[tuple[str, float]]:
    """(page id, decay.forgotten) of the pages FSRS does not schedule, most worth a look again
    first. Only an ordering for review prompts (decay.py); private pages are left out. A page's
    last touch is the newer of its newest touch or change event and its file's mtime day.
    `notes`: the pages, when the caller has walked them already (`lint_report`'s)."""
    seen = decay.last_touched(EventLog(vault).iter_events() if events is None else events)
    out = []
    for n in read_notes(vault) if notes is None else notes:
        if n.kind not in decay.UNSCHEDULED or is_private(n):
            continue
        mday = dt.datetime.fromtimestamp(n.path.stat().st_mtime).date().isoformat()
        out.append((n.id, decay.forgotten(max(seen.get(n.id, ""), mday), today)))
    out.sort(key=lambda t: (-t[1], t[0]))  # a tie falls back to the id
    return out[:limit]
