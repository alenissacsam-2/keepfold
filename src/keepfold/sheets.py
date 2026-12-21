"""Problem sheets: a list of problems (a CSV, a Markdown list or pasted links) filed as a track.

`import_sheet` makes the track when it is missing, one problem page per new link (platform from
the link's host) and one `- [ ] [[problem-id]] Title` step per problem under a heading per topic.
It is idempotent: a problem already linked in the track adds nothing and no step is ever unticked.
Only the text it is given is read; no link is ever fetched. Every write goes through
`keepfold.vault`. The text is untrusted: titles and topics are cut to one plain line.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

from keepfold.catalog import page_slug
from keepfold.planner.sheet import LINK_RE, NO_TOPIC
from keepfold.vault import CHECKED_RE, HEADING_RE, ID_RE, UNCHECKED_RE, Vault, VaultError

TITLE_CUT, TOPIC_CUT = 160, 80
_URL = re.compile(r"https?://[^\s<>)\]\"']+")
_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")
_PAGE_WORDS = {"description", "problem", "problems", "submissions", "solutions", "editorial"}


@dataclass
class Item:
    """One problem of a sheet. `topic` is "" when the list names none."""

    title: str
    url: str
    topic: str = ""
    difficulty: str = ""


@dataclass
class Result:
    track: str
    track_created: bool = False
    added: int = 0
    already: int = 0
    problems_created: int = 0
    skipped: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _line(text: str, cut: int) -> str:
    """One plain line: spaces collapsed, no heading marks, no brackets, cut to `cut`."""
    return " ".join(text.replace("[", "(").replace("]", ")").split()).lstrip("#").strip()[:cut]


def _segments(url: str) -> list[str]:
    return [s for s in urlsplit(url).path.split("/") if s and s.lower() not in _PAGE_WORDS]


def url_key(url: str) -> str:
    """Host and path with no scheme, www, query, fragment or trailing slash: the same problem
    however its link was written."""
    parts = urlsplit(url)
    return (parts.hostname or "").removeprefix("www.").lower() + "/" + "/".join(_segments(url))


def platform_of(url: str) -> str:
    """The site's name from its host: leetcode.com -> leetcode. shortcut: the label before the
    last dot, so a co.uk host reads "co"; fine for the sites problem lists come from."""
    labels = (urlsplit(url).hostname or "").removeprefix("www.").lower().split(".")
    return labels[-2] if len(labels) > 1 else labels[0]


def _title_from(url: str) -> str:
    segments = _segments(url)
    if not segments:
        return platform_of(url)
    last = segments[-2:] if len(segments[-1]) < 3 else segments[-1:]  # a bare "A" names no problem
    return " ".join(last).replace("-", " ").replace("_", " ")


def _csv_items(text: str) -> list[Item]:
    rows = csv.DictReader(io.StringIO(text))
    items = []
    for raw in rows:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if _URL.fullmatch(row.get("url", "")):
            title = row.get("title") or _title_from(row["url"])
            items.append(Item(title, row["url"], row.get("topic", ""), row.get("difficulty", "")))
    return items


def _text_items(text: str) -> list[Item]:
    """Markdown headings name the topic; a list line or a bare line with a link is a problem."""
    items, topic = [], ""
    for line in text.splitlines():
        if heading := HEADING_RE.match(line):
            topic = heading[2] if len(heading[1]) > 1 else ""  # a # line is the list's title
            continue
        body = _BULLET.sub("", line, count=1)
        if link := _MD_LINK.search(body):
            title, url = link[1], link[2]
        elif found := _URL.search(body):
            url = found[0]
            title = body.replace(url, " ").strip(" \t-:|\u2013\u2014") or _title_from(url)
        else:
            continue
        items.append(Item(title, url, topic))
    return items


def parse(text: str) -> list[Item]:
    """The problems of a list's text, in order, with titles and topics made plain. A first line
    with `url` among its comma-separated names makes it a CSV (title, url, topic, difficulty);
    anything else is read as Markdown or one link per line."""
    text = text.lstrip("\ufeff")
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    names = [c.strip().lower() for c in first.split(",")]
    items = _csv_items(text) if "url" in names and len(names) > 1 else _text_items(text)
    return [
        Item(
            _line(i.title, TITLE_CUT) or _title_from(i.url),
            i.url,
            _line(i.topic, TOPIC_CUT),
            _line(i.difficulty, 20).lower(),
        )
        for i in items
    ]


# ---- the pages ------------------------------------------------------------------------------


def _problem_id(vault: Vault, item: Item, by_url: dict[str, str]) -> tuple[str, bool]:
    """(the problem page's id, whether it was made now): the page that already has this link, else
    a new one named for its site and title (a number is added when the id is taken)."""
    key = url_key(item.url)
    if key in by_url:
        return by_url[key], False
    base = page_slug(f"{platform_of(item.url)} {item.title}")[:76].rstrip("-") or "problem"
    fields = {"title": item.title, "url": item.url, "platform": platform_of(item.url)}
    if item.difficulty:
        fields["difficulty"] = item.difficulty
    if item.topic:
        fields["topic"] = item.topic
    fields["status"] = "todo"
    for n in range(1, 50):
        pid = base if n == 1 else f"{base}-{n}"
        try:
            vault.create_note("problem", pid, fields, f"# {item.title}\n")
        except VaultError as e:
            if e.code == "invalid_id" or "already exists" in str(e):
                continue  # the id is taken by another page
            raise
        by_url[key] = pid
        return pid, True
    raise VaultError("invalid_id", f"No free page id for '{item.title}'.")


def _ensure_track(vault: Vault, track: str, path: str, title: str | None) -> bool:
    """Make the track when it is missing; True when it was made."""
    if not ID_RE.match(track):
        raise VaultError("invalid_id", f"'{track}' is not a page id (a-z, 0-9, - and .).")
    try:
        vault.read("track", track)
        return False
    except VaultError as e:
        if e.code != "unknown_id":
            raise
    name = _line(title or track.replace("-", " ").capitalize(), TITLE_CUT)
    fields = {"title": name, "status": "active", "path": path}
    vault.create_note("track", track, fields, f"# {name}\n\n## Steps\n")
    return True


def _add_steps(text: str, groups: dict[str, list[str]]) -> str:
    """`text` with each group's step lines at the end of its heading's section, a heading made
    at the end of the page when it is missing."""
    cr = "\r" if "\r\n" in text else ""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    for topic, steps in groups.items():
        spot = _section_end(lines, topic)
        if spot is None:
            lines += ([""] if lines and lines[-1].strip() else []) + [f"## {topic}{cr}"]
            spot = len(lines)
        lines[spot:spot] = [s + cr for s in steps]
    return "\n".join(lines) + "\n"


def _section_end(lines: list[str], topic: str) -> int | None:
    """Where to add a step under `topic`: after the last non-blank line of its section."""
    start = next(
        (
            i
            for i, ln in enumerate(lines)
            if (h := HEADING_RE.match(ln.rstrip("\r"))) and h[2].casefold() == topic.casefold()
        ),
        None,
    )
    if start is None:
        return None
    end = next(
        (i for i in range(start + 1, len(lines)) if HEADING_RE.match(lines[i].rstrip("\r"))),
        len(lines),
    )
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def _linked(text: str) -> set[str]:
    """The ids the track's step lines link."""
    return {
        m[1].strip()
        for ln in text.splitlines()
        if (CHECKED_RE.match(ln) or UNCHECKED_RE.match(ln)) and (m := LINK_RE.search(ln))
    }


def import_sheet(
    vault: Vault, text: str, track: str, *, path: str = "placement", title: str | None = None
) -> Result:
    """File the problems of `text` in track `track` (made when missing, with `path` as its learning
    path and `title`). Problems already in the track are left as they are."""
    result = Result(track, _ensure_track(vault, track, path, title))
    by_url = {
        url_key(str(n.fields["url"])): n.id
        for n in vault.iter_notes("problem")
        if "url" in n.fields
    }
    linked = _linked(vault.path_for("track", track).read_text(encoding="utf-8"))
    groups: dict[str, list[str]] = {}
    for item in parse(text):
        try:
            pid, made = _problem_id(vault, item, by_url)
        except VaultError as e:
            result.skipped.append(f"{item.title}: {e}")
            continue
        result.problems_created += made
        if pid in linked:
            result.already += 1
            continue
        linked.add(pid)
        result.added += 1
        groups.setdefault(item.topic or NO_TOPIC.capitalize(), []).append(
            f"- [ ] [[{pid}]] {item.title}"
        )
    if groups:
        vault.update_text(
            vault.path_for("track", track), lambda t: _add_steps(t, groups), cap=False
        )
    return result
