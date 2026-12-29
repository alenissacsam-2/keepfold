"""The one shape every `keepfold import` source plugs into.

A `Source` says what it is (id, label, what it reads, its default tier) and yields `Item`s, or a
reason string for each entry it skips. `run` does the rest, the same for every source: the
never-capture filter (`scrub`), secret redaction, the quality gate (`unreadable`: garbled,
symbol, link-list and repeated text is kept out), the tier, dedupe, the page write through the
vault, the dry run and the report counts (`importers.report_line` prints them).

Two page shapes. `page="item"`: one `resource` page per item, `<prefix>-<title slug>`, deduped by
a sha of the item's text (notes; PDFs, highlights and mail fit here). `page="month"`: one page per
month, `<prefix>-YYYY-MM` (`<prefix>-private-YYYY-MM` when private, so private items never join a
public page), a line per item, deduped by the line (calendars; location, photo dates and Spotify
fit here). Both carry a `Source: <label> · Date: …` line (see importers' docstring). An item
source that sets `updates` dedupes by `key` (a repo's path, a book) and rewrites that page when
a re-import brings a changed text (the header's `body:` sha), keeping the owner's frontmatter,
instead of adding a second page; an unchanged text leaves the page alone.

Tiers reuse `access.Audience`: `--tier private|normal|skip` is LOCAL (pages `private: true`),
CLOUD (normal pages) or SKIP (nothing imported). The last choice per source is kept in TIERS_FILE.

What Keepfold never captures (docs/PRIVACY.md), and where each line is enforced:
- secrets, keys, passwords: `scrub` here for every source (chats.redact), and
  vault.scan_secrets on every write;
- sign-in, payment and bank pages: browse.privacy.drop_reason (browse.lists AUTH/PAY/BANK);
- adult browsing: browse.privacy.Settings.adult defaults to "skip";
- most of each AI reply in chat imports: chat_import keeps the user's own turns and, after a
  question they asked, at most 2 sentences of the answer (Chat.reply), marked as the AI's;
- code, diffs, command output from AI chats and coding sessions: chat_import (user turns and
  those sentences, code taken out; a coding session keeps paths and commit subjects only).
  A source of such text sets `drops_code` and `scrub` drops its fenced code; the owner's own
  notes keep their code;
- image or audio content: an Item is text only; importers' notes source skips non-text files
  and drops embeds;
- other people's quoted text in mail: `scrub` here, for a source that sets `strips_quotes`
  (mail); the owner's own notes and calendar keep what they quote;
- location finer than a city: `scrub` here rounds coordinates to 0.1 degree (about 10 km), for
  a source that sets `coarse_place` (location, photos); notes and calendar keep theirs;
- inferred health, sexuality, religion or politics labels: no code infers labels about the
  person; browse.lists' categories with those names only keep such visits local.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from ruamel.yaml.comments import CommentedMap

from keepfold import chats, tombstone
from keepfold.access import Audience
from keepfold.catalog import slugify
from keepfold.vault import Vault, VaultError, _dump_fm, _to_yaml, is_private

TIERS_FILE = ".keepfold/import-tiers.json"  # {source id: "local" | "cloud" | "skip"}
WORDS = {"private": Audience.LOCAL, "normal": Audience.CLOUD, "skip": Audience.SKIP}
CODE_LEFT_OUT = "[code left out]"

_HASH = re.compile(r"· sha: ([0-9a-f]{16})$", re.MULTILINE)
_DAY_LINE = re.compile(r"- (\d{4}-\d\d-\d\d): ")  # a month page's per-day summary line
# an item page's header line: label, date, origin, and (by_origin sources) a body sha
HEADER = re.compile(
    r"^Source: (.+?) · Date: (\S+)(?: · From: (.*?))?"
    r"(?: · body: ([0-9a-f]{16}))? · sha: [0-9a-f]{16}$",
    re.MULTILINE,
)
SHOWN_EDITED = 5  # Review cards of hand-edited imported pages shown at a time
EDITED = "you edited the page; it was left as it is"  # a `keeps_edits` source's skip reason
_LESS = "less than the page already has"  # an `updates` source's skip reason (`size`)
FORGOTTEN = "you forgot it (tombstone)"  # any source's skip reason for a forgotten item
_WIKI = re.compile(r"(!?)\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
# "On Tue, 3 Nov 2026 at 09:30, Asha <her address> wrote:", which mail clients may wrap once; the
# same line in German (Am .. schrieb Name:), French (Le .. a écrit :), Spanish (El .. escribió:),
# Hindi (.. ने लिखा:) and Malayalam (.. എഴുതി:, Gmail's form, not checked against a real export)
_ATTRIBUTION = re.compile(
    r"^(?:(?:On|Am|Le|El) [^\n]{1,200}(?:\n[^\n]{0,200})?"
    r"(?:wrote|a écrit|escribió|schrieb(?: [^\n]{1,200})?)"
    r"|[^\n]{1,200}(?:ने लिखा|എഴുതി))[ \t]*:[ \t]*\r?$",
    re.MULTILINE,
)
_QUOTED = re.compile(r"^[ \t]*>[^\n]*(?:\n|\Z)", re.MULTILINE)
_FORWARDED = re.compile(
    r"^[ \t]*-{2,}[ \t]*(?:Original Message|Forwarded message|Ursprüngliche Nachricht"
    r"|Weitergeleitete Nachricht|Message d'origine|Message transféré|Mensaje original"
    r"|Mensaje reenviado|अग्रेषित संदेश)[ \t]*-{2,}",
    re.MULTILINE | re.IGNORECASE,
)
# shortcut: only "lat, lon" pairs with 4+ decimals (about 10 m); a source that reads a location
# history reduces its own places to a city per day
_COORDS = re.compile(r"(?<![\d.])(-?\d{1,2}\.\d{4,})(\s*,\s*)(-?\d{1,3}\.\d{4,})(?![\d.])")
# the quality gate (`unreadable`): an item under GATE_MIN characters is never judged
GATE_MIN = 200
UNREADABLE = ("garbled", "mostly symbols", "link list", "repetitive")  # the report's order
_URL = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)
# the bulk-import caps (L23): items older than CAP_DAYS and items under THIN_CHARS characters
# are left out of a `capped` source unless the owner overrides (--all, --since, --keep-thin)
CAP_DAYS = 365
THIN_CHARS = 40
BIG_IMPORT = 200  # items read from which an import prints its estimate before it writes
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


class Caps(NamedTuple):
    """`since`: the oldest day kept (YYYY-MM-DD, "" keeps all); `thin`: the shortest text kept."""

    since: str
    thin: int


def caps(
    since: str | None = None, everything: bool = False, keep_thin: bool = False, today=None
) -> Caps:
    """The caps an import runs with: the last CAP_DAYS days unless `since` or `everything`; texts
    under THIN_CHARS unless `keep_thin`. A day exactly CAP_DAYS ago is kept."""
    if since is not None and not _DAY.fullmatch(since):
        raise VaultError("invalid_argument", "--since must be a day like 2026-01-31.")
    if since is None and not everything:
        since = ((today or date.today()) - timedelta(days=CAP_DAYS)).isoformat()
    return Caps(since or "", 0 if keep_thin else THIN_CHARS)


@dataclass
class Item:
    title: str
    date: str  # YYYY-MM-DD
    text: str  # an item page's body, or a month page's line
    origin: str = ""  # the file path or URL it came from, shown as `From:`
    tags: list[str] = field(default_factory=list)
    private: bool = False  # the item itself asks to be private (a note's frontmatter)
    key: str = ""  # what dedupe hashes when it is not `text` (a note: with its frontmatter)
    who: str = ""  # the person the item is by or with, when the source knows (an author)
    summary: str = ""  # the item's own summary, when it has one (a note's frontmatter)
    aliases: list[str] = field(default_factory=list)  # a note's checked `aliases:`
    mark: tuple[str, str] | None = None  # (cursor key, signature) once the source has a cursor


@dataclass
class Source:
    id: str  # the key its tier is remembered under: "notes", "calendar"
    label: str  # its pages' `Source:` line: "Obsidian", "Calendar"
    reads: str  # "folder" or "file"
    items: Callable[[], Iterable[Item | str]]  # a str is an entry skipped, and why
    default_tier: Audience = Audience.CLOUD
    page: str = "item"  # "item" or "month"
    prefix: str = ""  # page ids; the id when empty
    noun: str = "items"  # a month page's heading and summary: "events"
    skips: tuple[str, ...] = ()  # the skip reasons, in the order the report lists them
    # the never-capture filters past secrets, for text that is not the owner's own writing
    drops_code: bool = False  # AI or tool text: fenced code becomes CODE_LEFT_OUT
    strips_quotes: bool = False  # mail: other people's quoted text is dropped
    coarse_place: bool = False  # location, photos: coordinates rounded to 0.1 degree
    updates: bool = False  # a known `key` rewrites its page when the text changed (repos)
    # `updates`: a page's figure (Spotify hours, mail messages); a re-import with a smaller one
    # (a partial export) leaves the page as it is
    size: Callable[[str], float] | None = None
    # `updates` with `keeps_edits` (docs): a page is rewritten only while its body is as the
    # import wrote it (`_edited`); an owner-edited page stays as it is, counted under EDITED.
    # A page another source wrote, or whose body is the same, is a duplicate
    keeps_edits: bool = False
    not_summary: re.Pattern | None = None  # lines never taken as a page's summary (docs' headings)
    # `by_origin` (notes): a changed file at a known `From:` origin rewrites that page when its body
    # is as the import wrote it (the header's `body:` sha); `walk_errors` (folders the walk
    # could not read) keeps the report from counting pages as gone from the folder
    by_origin: bool = False
    walk_errors: list = field(default_factory=list)
    # (notes: loops.from_notes): called (vault, item, page id, private, report) for each
    # item page written or rewritten, never in a dry run
    made: Callable[[Vault, Item, str, bool, dict], None] | None = None
    vault: Vault | None = None  # set by `run`, for items that need it (voice memos' prompt)
    # importers.cursor.Cursor: `run` binds and saves it, marks each item that has a `mark`, and
    # counts a `cursor.UNCHANGED` entry the source skipped as a duplicate
    cursor: object | None = None
    # a bulk source (notes, documents, mail): `run`'s Caps leave out its old and thin items
    capped: bool = False
    caps: Caps | None = None  # set by `run`


def tier(value: str | Audience) -> Audience:
    """`private`, `normal` or `skip` (the CLI's words), or an Audience value (the app's)."""
    try:
        return WORDS.get(value) or Audience(value)
    except ValueError:
        raise ValueError(f"tier must be one of {', '.join(WORDS)}.") from None


def word(t: Audience) -> str:
    """The CLI's word (`private`, `normal`, `skip`) for an Audience."""
    return next(w for w, a in WORDS.items() if a is t)


def remembered(vault: Vault) -> dict[str, Audience]:
    """The last tier chosen per source id (empty when none was saved or the file is unreadable)."""
    try:
        d = json.loads((vault.root / TIERS_FILE).read_text("utf-8"))
    except OSError, ValueError:
        return {}
    return (
        {k: Audience(v) for k, v in d.items() if v in set(Audience)} if isinstance(d, dict) else {}
    )


def pick_tier(
    vault: Vault,
    src: Source,
    given: str | None = None,
    ask: Callable[[Source], str] | None = None,
    *,
    save: bool = True,
    said: Callable[[str], object] | None = None,
) -> tuple[Audience, str]:
    """(tier, how it was chosen): `given` (the --tier flag or the app's click), else the last
    choice for this source, else `ask` (a real terminal), else the source's default. A given or
    asked choice is remembered when `save` (not in a dry run), and a stricter one reaches the
    pages already imported (`tighten`); its one line goes to `said`."""
    last = remembered(vault)
    if given is None and src.id in last:
        return last[src.id], "your last choice"
    if given is None and ask is None:
        return src.default_tier, "the default"
    t = tier(given if given is not None else ask(src))
    if save:
        vault.write_text(
            vault.root / TIERS_FILE,
            json.dumps(
                {k: v.value for k, v in {**last, src.id: t}.items()}, indent=1, sort_keys=True
            )
            + "\n",
        )
        if (line := tighten(vault, src, last.get(src.id, src.default_tier), t)) and said:
            said(line)
    return t, "chosen"


_STRICT = (Audience.CLOUD, Audience.LOCAL, Audience.SKIP)  # loosest first


def _labels(src: Source) -> set[str]:
    """Every `Source:` label a tier key's pages carry: notes import as Obsidian, Notion or
    Notes, highlights as Highlights or Pocket."""
    from keepfold import importers  # it imports this module

    return {
        src.label,
        *{"notes": importers.LABELS.values(), "highlights": ("Highlights", "Pocket")}.get(
            src.id, ()
        ),
    }


def _resource_pages(vault: Vault):
    """The *.md files of the resource folders (either layout's; the saved chats' folder aside)."""
    return (p for d in Vault.main_dirs("resource") for p in (vault.root / d).glob("*.md"))


def source_pages(vault: Vault, src: Source) -> list[Path]:
    """The pages earlier imports of `src`'s tier key wrote: resources/ pages whose header line
    (just under the title) is `Source: <one of its labels> · Date: …`."""
    labels, out = _labels(src), []
    for p in sorted(_resource_pages(vault)):
        try:  # an import page's frontmatter is short: its first 8 KB hold the header line
            with p.open("rb") as f:
                head = f.read(8192).decode("utf-8", "replace").split("\n---\n", 1)[-1]
        except OSError:
            continue
        m = re.search(r"^Source: (.+?) · Date: ", "\n".join(head.split("\n")[:6]), re.MULTILINE)
        if m and m.group(1) in labels:
            out.append(p)
    return out


def tighten(vault: Vault, src: Source, old: Audience, new: Audience) -> str | None:
    """A stricter tier reaches the pages already imported. To private: each of
    `source_pages` not private yet gets `private: true` (through the vault). To skip: nothing
    is deleted; the line says how many pages are still there and how to forget them. A looser
    or the same tier changes nothing (never un-privates). The line to show, or None."""
    if _STRICT.index(new) <= _STRICT.index(old):
        return None
    pages = source_pages(vault, src)
    if new is Audience.SKIP:
        n = len(pages)
        return (
            (
                f"{n:,} page{'s' * (n != 1)} from {src.label} {'are' if n != 1 else 'is'} "
                f"still in your vault; to forget them, delete the pages in resources/ that say "
                f'"Source: {src.label}" under their title.'
            )
            if n
            else None
        )
    made = 0
    for p in pages:
        try:
            if is_private(vault.read_path(p)):
                continue
            vault._edit_fields("resource", p.stem, {"private": True})
        except VaultError:  # a page with broken frontmatter is left as it is
            continue
        made += 1
    return (
        f"Made {made:,} earlier page{'s' * (made != 1)} from {src.label} private." if made else None
    )


def _coarse(m: re.Match) -> str:
    lat, lon = float(m.group(1)), float(m.group(3))
    if abs(lat) > 90 or abs(lon) > 180:
        return m.group(0)
    return f"{lat:.1f}{m.group(2)}{lon:.1f}"


def scrub(text: str, src: Source | None = None) -> str:
    """The never-capture filter every imported text passes: secrets become [redacted], always.
    Per `src`: `drops_code` turns fenced code blocks into CODE_LEFT_OUT, `strips_quotes` drops
    quoted mail (the `>` lines after an "On … wrote:" line, and everything from an "Original
    Message" or "Forwarded message" line on), `coarse_place` rounds coordinates to 0.1 degree."""
    if src and src.drops_code:
        text = _drop_code(text)
    if src and src.strips_quotes:
        text = _drop_quoted_mail(text)
    if src and src.coarse_place:
        text = _COORDS.sub(_coarse, text)
    return chats.redact(text)


def _drop_code(text: str) -> str:
    """`text` with each fenced code block replaced by one CODE_LEFT_OUT line."""
    out, fence = [], ""
    for line in text.splitlines(keepends=True):
        if fence:
            closing = line.strip()
            if closing.startswith(fence) and not closing.strip(fence[0]):
                fence = ""
            continue
        if m := _FENCE.match(line):
            fence = m.group(1)
            out.append(CODE_LEFT_OUT + ("\n" if line.endswith("\n") else ""))
            continue
        out.append(line)
    return "".join(out)


def _drop_quoted_mail(text: str) -> str:
    """`text` without the lines quoted after an "On … wrote:" line, and without everything from
    a forwarded-message line on."""
    if m := _ATTRIBUTION.search(text):
        text = text[: m.start()] + _QUOTED.sub("", text[m.end() :])
    if m := _FORWARDED.search(text):
        text = text[: m.start()]
    return text


def link_lines(lines: list[str]) -> int:
    """How many of `lines` are mostly a web address (over half their non-space characters)."""
    return sum(2 * sum(len(u) for u in _URL.findall(ln)) > len(ln.replace(" ", "")) for ln in lines)


def unreadable(text: str) -> str | None:
    """Why an item's text is garbage (an UNREADABLE reason), or None when it reads as text:
    U+FFFD over 5% of its non-space characters (a bad decode), letters, digits and marks under
    25% of them, over 60% of its non-empty lines mostly a URL, or 10+ lines of which under 30%
    are distinct. Text under GATE_MIN characters always passes."""
    chars = [c for c in text if not c.isspace()]
    if len(text) < GATE_MIN or not chars:
        return None
    if text.count("�") > 0.05 * len(chars):
        return "garbled"
    # a mark counts: a Devanagari or Tamil vowel sign is a mark, not a letter
    if sum(c.isalnum() or unicodedata.category(c)[0] == "M" for c in chars) < 0.25 * len(chars):
        return "mostly symbols"
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if link_lines(lines) > 0.6 * len(lines):
        return "link list"
    if len(lines) >= 10 and len(set(lines)) < 0.3 * len(lines):
        return "repetitive"
    return None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _free_id(vault: Vault, base: str, taken: set[str]) -> str:
    """`base`, or `base-2`, `-3`… when a page of any kind (ids are unique across kinds) or this
    import already has it."""
    nid, n = base, 2
    while nid in taken or any(
        (vault.root / d / f"{nid}.md").exists() for k in vault.KIND_DIRS for d in vault.dirs(k)
    ):
        nid = f"{base[:78].rstrip('-.')}-{n}"
        n += 1
    taken.add(nid)
    return nid


def _known_hashes(vault: Vault) -> dict[str, Path | None]:
    """sha -> the page that carries it."""
    return {
        h: p
        for p in _resource_pages(vault)
        for h in _HASH.findall(p.read_text("utf-8", errors="replace"))
    }


def run(
    vault: Vault,
    src: Source,
    tier: Audience = Audience.CLOUD,
    dry_run: bool = False,
    caps: Caps | None = None,
) -> dict:
    """Import `src` at `tier`. The report: `read` (entries, skipped ones too), `imported` (new
    pages for item sources, new lines for month sources), `private`, `duplicate`, `reasons`
    (skip reason -> count), `items` (items read), `pages` (pages they belong on) and `updated`
    (pages rewritten by a source that `updates` or `by_origin`), `unreadable` (quality-gate
    reason -> count: the items `unreadable` kept out, for every source) and, for a `by_origin`
    source, `gone` (earlier pages whose file was not in this walk: counted, never deleted, and
    not counted when the walk had errors), and the counts a `made` hook adds (notes: `loops`,
    `loops_over`, `loops_unsafe`). `caps` (a `capped` source only): `capped` counts the items it
    left out, {"old": n, "thin": n}; they are not `items`."""
    r = {
        "read": 0,
        "imported": 0,
        "private": 0,
        "duplicate": 0,
        "updated": 0,
        "reasons": dict.fromkeys(src.skips, 0),
        "items": 0,
        "pages": 0,
        "tier": tier.value,
        "unreadable": {},
        "capped": {"old": 0, "thin": 0},
    }
    if tier is Audience.SKIP:
        return r
    src.vault = vault
    src.caps = caps if src.capped else None
    if src.cursor:
        src.cursor.bind(vault, src.id, save=not dry_run)
    ok = False
    try:
        (_items if src.page == "item" else _months)(vault, src, tier is Audience.LOCAL, dry_run, r)
        ok = True
    finally:  # a cancelled run keeps what it finished
        if src.cursor:
            src.cursor.finish(ok)
    return r


def _forgotten(it: Item, src: Source, tomb: tombstone.Tombstone) -> bool:
    """Is this item one a forget took out (the tombstone: its sha, its file, its month line,
    a title that is wholly forgotten)? Else its text and names lose each forgotten phrase, the
    dedupe key staying the text as it was (a page left as the owner wrote it still matches)."""
    if (
        (tomb.sha(_sha(it.key or it.text)) if src.page == "item" else tomb.line(it.text))
        or (it.origin and tomb.line(it.origin))
        or tomb.redact(it.title).strip() == tombstone.MARK
    ):
        return True
    if (text := tomb.redact(it.text)) != it.text:
        it.key, it.text = it.key or it.text, text
    it.title, it.origin, it.who, it.summary = (
        tomb.redact(x) for x in (it.title, it.origin, it.who, it.summary)
    )
    it.aliases = [tomb.redact(a) for a in it.aliases]
    return False


def _count_skip(src: Source, r: dict, reason: str) -> None:
    """An entry the source skipped: a duplicate when its cursor says it is unchanged, else a
    reason counted under `reasons`."""
    if src.cursor and reason == src.cursor.UNCHANGED:
        r["duplicate"] += 1
    else:
        r["reasons"][reason] = r["reasons"].get(reason, 0) + 1


def _capped(it: Item, caps: Caps | None) -> str | None:
    """ "old" or "thin" when `caps` leave this item out; a date that is not a day is kept."""
    if caps is None:
        return None
    if caps.since and _DAY.fullmatch(it.date) and it.date < caps.since:
        return "old"
    return "thin" if len(it.text.strip()) < caps.thin else None


def _read(src: Source, r: dict, walked: set[str] | None = None):
    tomb = tombstone.load(src.vault) if src.vault else tombstone.Tombstone()
    for it in src.items():
        r["read"] += 1
        if isinstance(it, str):
            _count_skip(src, r, it)
            continue
        if tomb and _forgotten(it, src, tomb):
            r["reasons"][FORGOTTEN] = r["reasons"].get(FORGOTTEN, 0) + 1
            continue
        if walked is not None:  # every origin the walk saw, a gated item's too
            walked.add(scrub(it.origin, src))
        if reason := _capped(it, src.caps):
            r["capped"][reason] += 1
            continue
        it.text = it.text.replace("\r\n", "\n")  # as `untouched` reads a page back
        if bad := unreadable(it.text):
            r["unreadable"][bad] = r["unreadable"].get(bad, 0) + 1
        else:
            r["items"] += 1
            yield it


def _resource_fields(title: str, date: str, summary: str) -> dict:
    """The frontmatter every imported page starts from."""
    return {
        "title": title,
        "kind": "resource",
        "resource_type": "other",
        "status": "reference",
        "covers": [],
        "related": [],
        "date": date,
        "summary": summary,
    }


class _Todo(NamedTuple):
    """One item page to write: its id, the item, its dedupe sha, whether it is private, and the
    existing page it rewrites (None for a new page)."""

    nid: str
    item: Item
    sha: str
    hidden: bool
    old: Path | None


def _items(vault: Vault, src: Source, private: bool, dry_run: bool, r: dict) -> None:
    todo = _plan_items(vault, src, private, r)
    new = [t for t in todo if t.old is None]
    r["imported"], r["pages"] = len(new), len(todo)
    r["private"] = sum(t.hidden for t in new)
    if dry_run and len(new) == len(todo):
        return
    # [[Title]] links between this import's public pages keep working; others become plain text
    ids = {slugify(t.item.title): t.nid for t in todo if not t.hidden}
    writer = _ItemWriter(vault, src, ids, dry_run, r)
    for t in todo:
        writer.write(t)
        if src.cursor and t.item.mark:
            src.cursor.mark(*t.item.mark, t.nid)


def _plan_items(vault: Vault, src: Source, private: bool, r: dict) -> list[_Todo]:
    """Read the source and decide each item's page: new, a rewrite of a known page, or nothing
    (a duplicate, counted in `r`). A `by_origin` source also counts earlier pages `gone`."""
    known, seen, taken, todo = _known_hashes(vault), set(), set(), []
    origins, walked = (_by_origin(vault, src), set()) if src.by_origin else ({}, None)
    for it in _read(src, r, walked):
        h = _sha(it.key or it.text)
        old = known.get(h)
        if h in seen or (h in known and not (src.updates and old)):
            r["duplicate"] += 1
            if src.cursor and it.mark and old:
                src.cursor.mark(*it.mark, old.stem)
            continue
        seen.add(h)
        todo.append(
            _plan_one(vault, src, it, sha=h, old=old, private=private, ids=(origins, taken))
        )
    if walked is not None and not src.walk_errors:
        r["gone"] = sum(o not in walked for o in origins)
    return todo


def _plan_one(vault, src: Source, it: Item, *, sha: str, old: Path | None, private: bool, ids):
    """The page for one new item. `old` is the page that already carries its `sha`, if any;
    `ids` is (earlier pages by origin, ids this import already took)."""
    origins, taken = ids
    if old:  # `updates`: compared with its page when written; a private page stays private
        return _Todo(old.stem, it, sha, private or it.private or _was_private(vault, old), old)
    at = origins.get(scrub(it.origin, src)) if it.origin else None
    if at and untouched(at[1]):  # a hand-edited page keeps its text: a new page
        hidden = private or it.private or _was_private(vault, at[0])
        return _Todo(at[0].stem, it, sha, hidden, at[0])
    # the id comes from the filtered title, so a key in a title never reaches a file name
    slug = slugify(scrub(it.title, src)) or "untitled"
    nid = _free_id(vault, f"{src.prefix or src.id}-{slug}"[:81].rstrip("-."), taken)
    return _Todo(nid, it, sha, private or it.private, None)


class _ItemWriter:
    """Writes or rewrites the pages of one item-source import (`_items`)."""

    def __init__(self, vault: Vault, src: Source, ids: dict, dry_run: bool, report: dict):
        self.vault, self.src, self.ids = vault, src, ids
        self.dry_run, self.report = dry_run, report

    def write(self, t: _Todo) -> None:
        """Create the page, or rewrite the old one unless it must stay as it is."""
        src, it = self.src, t.item
        body = self._body(it, it.text)
        fields = self._fields(it, body, t.hidden)
        body = f"{facts(it, src)}\n\n{body}".strip()  # the facts are body too
        origin = f" · From: {scrub(it.origin, src)}" if it.origin else ""
        mark = f" · body: {_sha(body)}" if src.by_origin or src.updates else ""
        page = (
            f"# {fields['title']}\n\nSource: {src.label} · Date: {it.date}{origin}{mark}"
            f" · sha: {t.sha}\n\n{body}\n"
        )
        if t.old is None:
            if not self.dry_run:
                self.vault.create_note("resource", t.nid, fields, page, cap=False)
                self._made(t)
            return
        self._rewrite(t, fields, page, body)

    def _body(self, it: Item, text: str) -> str:
        """The body text (no facts) the import writes for `it` holding `text`."""

        def link(m):
            if m.group(1):  # an embedded image or file
                return ""
            to = self.ids.get(slugify(PurePosixPath(m.group(2)).stem))
            shown = m.group(3) or m.group(2)
            return f"[[{to}|{shown}]]" if to else shown

        return scrub(_WIKI.sub(link, text), self.src).strip().removeprefix(f"# {it.title}\n")

    def _fields(self, it: Item, body: str, hidden: bool) -> dict:
        """The frontmatter of the item's page."""
        src = self.src
        first = next(
            (
                s.strip("# ").strip()
                for s in body.splitlines()
                if s.strip("# ").strip()
                and not (src.not_summary and src.not_summary.fullmatch(s.strip()))
            ),
            it.title,
        )
        fields = _resource_fields(scrub(it.title, src), it.date, first[:160])
        if it.tags:
            fields["tags"] = list(it.tags)
        if it.aliases:
            fields["aliases"] = [scrub(a, src) for a in it.aliases]
        if hidden:
            fields["private"] = True
        return fields

    def _made(self, t: _Todo) -> None:
        if self.src.made:
            self.src.made(self.vault, t.item, t.nid, t.hidden, self.report)

    def _rewrite(self, t: _Todo, fields: dict, page: str, body: str) -> None:
        """Rewrite the page an `updates` or `by_origin` import already wrote, unless it is the
        same, the owner edited it, or the new text holds less."""
        r, it = self.report, t.item
        cur = t.old.read_text("utf-8", errors="replace")
        reason, was = self._skip_reason(it, cur, body)
        if reason == "duplicate":
            r["duplicate"] += 1
            return
        if reason:
            r["reasons"][reason] = r["reasons"].get(reason, 0) + 1
            return
        # the owner's tags, links and status stay; the import's own keys move
        fields = {
            **(_fields(self.vault, t.old) or fields),
            **{k: fields[k] for k in ("title", "date", "summary", "aliases") if k in fields},
            **({"private": True} if t.hidden else {}),
        }
        text = _note_text(t.nid, fields, page)
        if cur == text:
            r["duplicate"] += 1
            return
        r["updated"] += 1
        r["private"] += t.hidden
        if not self.dry_run:
            self.vault.update_text(t.old, self._keep_edit(text, was), cap=False)
            self._made(t)

    def _skip_reason(self, it: Item, cur: str, body: str) -> tuple[str | None, str]:
        """(why the old page `cur` is left alone, the text its key's page holds): "duplicate", a
        reason counted under `reasons`, or None to rewrite it."""
        src = self.src
        if not src.by_origin and (m := HEADER.search(cur)) and m.group(4) == _sha(body):
            return "duplicate", ""  # `updates`: the same text as last time; the owner's edits stay
        was = self._body(it, it.key or it.text) if src.keeps_edits else ""  # as its key's page
        if src.keeps_edits and (reason := self._edit_reason(it, cur, body, was)):
            return reason, was
        if src.size and src.size(body) < src.size(cur):
            return _LESS, was
        return None, was

    def _edit_reason(self, it: Item, cur: str, body: str, was: str) -> str | None:
        """For a `keeps_edits` source: "duplicate" when the page is another file's or source's,
        EDITED when the owner changed it, else None."""
        if (m := HEADER.search(cur)) and (
            m.group(1) not in _labels(self.src)
            or _rest(cur, m) == body
            or (it.origin and m.group(3) and m.group(3) != scrub(it.origin, self.src))
        ):
            # another source's page, the same body (no mark yet), or another file that opens
            # with the same text (the key): never rewrite a page another file made
            return "duplicate"
        return EDITED if _edited(cur, was) else None

    def _keep_edit(self, text: str, was: str):
        """The update function: `text`, unless the page was edited since the check above."""
        src = self.src

        def apply(cur: str) -> str:
            if (src.by_origin and untouched(cur) is False) or (
                src.keeps_edits and _edited(cur, was)
            ):
                return cur
            return text

        return apply


SUMMARY_CHARS = 200


def facts(it: Item, src: Source) -> str:
    """The fact header an item page's body starts with, so the page's first passage
    answers alone: `When:` (the item's date), then `Who:` and `Summary:` only when the source
    knows them (a book's author; a note's own `summary:` or `description:`), cut at a word.
    Nothing is inferred. The `Source:` header line above it is unchanged."""
    out = [f"When: {it.date}"]
    for name, value in (("Who", it.who), ("Summary", it.summary)):
        if value := " ".join(value.split()):
            if len(value) > SUMMARY_CHARS:
                value = value[:SUMMARY_CHARS].rsplit(" ", 1)[0].rstrip(",;:") + "…"
            out.append(f"{name}: {scrub(value, src)}")
    return "\n".join(out)


def untouched(text: str) -> bool | None:
    """Whether an imported page's body is as its import wrote it (the header's `body:`
    sha); None for a page with no body sha (imported before the sha was written, or by another
    source)."""
    m = HEADER.search(text)
    if not m or not m.group(4):
        return None
    return _sha(_rest(text, m)) == m.group(4)


def _rest(text: str, m: re.Match) -> str:
    """An imported page's body under its header line, as `untouched` hashes it."""
    return text[m.end() :].replace("\r\n", "\n").strip()


def _edited(cur: str, was: str) -> bool:
    """Whether the owner edited an imported page: its body no longer matches its `body:`
    sha, or (a page written with no sha: the docs import before it kept one) its text under the fact
    lines is no longer `was`, the text the import wrote; a page whose header is gone too."""
    m = HEADER.search(cur)
    if not m:
        return True
    return untouched(cur) is False if m.group(4) else _rest(cur, m).split("\n\n", 1)[-1] != was


def _by_origin(vault: Vault, src: Source) -> dict[str, tuple[Path, str]]:
    """Origin -> (the newest page an earlier import of `src`'s labels wrote for it, its
    text); newest by header Date, then id length and id (`x-2` is newer than `x`)."""
    labels, best = _labels(src), {}
    for p in source_pages(vault, src):
        text = p.read_text("utf-8", errors="replace")
        m = HEADER.search(text)
        if m and m.group(3) and m.group(1) in labels:
            rank = (m.group(2), len(p.stem), p.stem)
            if m.group(3) not in best or rank > best[m.group(3)][0]:
                best[m.group(3)] = (rank, p, text)
    return {o: (p, text) for o, (_, p, text) in best.items()}


def _fields(vault: Vault, page: Path) -> dict:
    try:
        return {k: v for k, v in vault.read_path(page).fields.items() if k != "id"}
    except VaultError:
        return {}


def edited_pages(vault: Vault, events) -> list[dict]:
    """The Review cards for an imported page edited by hand (its body no longer matches its
    `body:` sha) that a later import of the same file left alone, writing a newer page
    instead. {key, page, new, title, private}, at most SHOWN_EDITED; Dismiss (a `dismiss`
    change on id `imports` holding the key) closes one. Nothing is stored: a fold over the
    header lines."""
    from keepfold import importers, review, voice_memos  # they import modules that import this

    events = list(events)
    groups = defaultdict(list)
    # by_origin sources' labels (notes, voice memos): an `updates` page has no -2
    notes = {*importers.LABELS.values(), voice_memos.LABEL}
    for p in sorted(_resource_pages(vault)):
        text = p.read_text("utf-8", errors="replace")
        if (m := HEADER.search(text)) and m.group(3) and m.group(1) in notes:
            groups[m.group(1), m.group(3)].append(((m.group(2), len(p.stem), p.stem), p, text))
    out = []
    for pages in groups.values():
        pages.sort()
        newest = pages[-1][1]
        for _, p, text in pages[:-1]:
            key = review.text_hash(f"{p.stem} {newest.stem}")
            if untouched(text) is False and not review.dismissed(events, "imports", key):
                f = _fields(vault, p)
                out.append(
                    {
                        "key": key,
                        "page": p.stem,
                        "new": newest.stem,
                        "title": str(f.get("title") or p.stem),
                        "private": _was_private(vault, p),
                    }
                )
    return out[:SHOWN_EDITED]


def _was_private(vault: Vault, page: Path) -> bool:
    """Whether a page an `updates` import rewrites is private now (set by an earlier private
    import or by hand); a page that does not parse counts as private (fail closed)."""
    try:
        return is_private(vault.read_path(page))
    except VaultError:
        return True


def _note_text(nid: str, fields: dict, body: str) -> str:
    """The text `Vault.create_note` writes, to compare with and rewrite an updated page."""
    data = CommentedMap((k, _to_yaml(v)) for k, v in {"id": nid, **fields}.items())
    return "---\n" + _dump_fm(data, "\n") + "---\n" + body


class _MonthPlan(NamedTuple):
    """What one month page of one tier still needs: lines to add and per-day lines to swap."""

    nid: str
    page: Path
    twin: Path  # the same month's page of the other tier
    mine: set[str]  # lines already on `page`
    theirs: set[str]  # lines on `twin` (emptied when a private import must not touch it)
    add: list[str]
    swap: dict[str, str]  # an old per-day line -> its replacement


def _months(vault: Vault, src: Source, private: bool, dry_run: bool, r: dict) -> None:
    months = defaultdict(set)
    for it in _read(src, r):
        months[it.date[:7], private or it.private].add(f"- {scrub(it.text, src)}")
    r["pages"] = len(months)
    for (month, hidden), lines in sorted(months.items()):
        plan = _plan_month(vault, src, month, hidden, lines)
        r["imported"] += len(plan.add)
        r["updated"] += len(plan.swap)
        r["private"] += len(plan.add) if hidden else 0
        if dry_run or not (plan.add or plan.swap):
            continue
        _swap_day_lines(vault, plan)
        if plan.mine or not plan.add:
            # shortcut: later imports append, so a month is sorted within each import only
            if plan.add:
                heading = src.noun.capitalize()
                vault.append_to_section(
                    "resource", plan.nid, heading, "\n".join(plan.add), cap=False
                )
            continue
        _create_month_page(vault, src, month, hidden, plan)
    r["duplicate"] = r["items"] - r["imported"] - r["updated"]


def _plan_month(vault: Vault, src: Source, month: str, hidden: bool, lines: set[str]):
    """The lines a month page of this tier must gain and the per-day lines it must replace."""
    prefix = src.prefix or src.id
    nid = f"{prefix}-private-{month}" if hidden else f"{prefix}-{month}"
    page = vault.path_for("resource", nid)
    # the other tier's page of the month too: a tier made stricter (or looser) since then
    # never writes the same line twice
    twin = vault.path_for(
        "resource", f"{prefix}-{month}" if hidden else f"{prefix}-private-{month}"
    )
    mine = set(page.read_text("utf-8").splitlines()) if page.is_file() else set()
    theirs = set(twin.read_text("utf-8").splitlines()) if twin.is_file() else set()
    add = sorted(lines - mine - theirs)
    # a per-day summary line ("- YYYY-MM-DD: …", photos and location) replaces that day's,
    # never in a public page from a private import
    if hidden and theirs and not _was_private(vault, twin):
        theirs = set()
    old = {m.group(1): ln for ln in mine | theirs if (m := _DAY_LINE.match(ln))}
    swap = {old[m.group(1)]: ln for ln in add if (m := _DAY_LINE.match(ln)) and m.group(1) in old}
    add = [ln for ln in add if ln not in swap.values()]
    return _MonthPlan(nid, page, twin, mine, theirs, add, swap)


def _swap_day_lines(vault: Vault, plan: _MonthPlan) -> None:
    """Replace the old per-day lines in whichever page holds them."""
    if not plan.swap:
        return
    swap = plan.swap
    for q in (plan.page, plan.twin):
        if q.is_file() and (q == plan.page or plan.theirs):
            vault.update_text(
                q,
                lambda t, s=swap: "".join(
                    s.get(x.rstrip("\r\n"), x.rstrip("\r\n")) + x[len(x.rstrip("\r\n")) :]
                    for x in t.splitlines(keepends=True)
                ),
                cap=False,
            )


def _create_month_page(vault: Vault, src: Source, month: str, hidden: bool, plan) -> None:
    """The first page of a month: its frontmatter, a heading and the lines."""
    title = f"{src.label} {month}"
    fields = _resource_fields(title, f"{month}-01", f"{src.label} {src.noun} in {month}")
    if hidden:
        fields["private"] = True
    vault.create_note(
        "resource",
        plan.nid,
        fields,
        f"# {src.label} {month}\n\nSource: "
        f"{src.label} · Date: {month}-01\n\n## {src.noun.capitalize()}\n"
        + "\n".join(plan.add)
        + "\n",
        cap=False,
    )
