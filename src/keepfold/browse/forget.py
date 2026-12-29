"""Re-filtering and forgetting stored browsing.

The browsers forget old history, so a rule only reaches everything Keepfold stored when every
store is filtered again: the private day pages on disk, the per-day site counts (the
store's site_days and their backup `site-days.json`), the extension inbox and its archive,
the local model's site cache (`sites.json`), the two vector stores and the store's privacy
memo. `purge` takes out what a `Rule` matches:
`Rule.of(settings)` after a settings change (skip categories, deny and allow lists; run by
`build.run` when the fingerprint changed) and `Rule(hosts=...)` / `Rule(cats=...)` for
`keepfold browse forget --site/--category`. Writes go through `keepfold.vault`; counts only. The
browsing store (`keepfold.browse.store`) loses the matching visits and site rows (its days are
made again on the next import), and the browse-pages zips in `.keepfold/backups` the matching
site pages.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

from keepfold._proc import NO_WINDOW
from keepfold.browse import privacy, sites, store
from keepfold.browse.privacy import Settings
from keepfold.render import esc
from keepfold.vault import PRIVATE_BROWSE_DIR, Vault, VaultError

log = logging.getLogger(__name__)
# the consumed extension inbox; the extension is gone (0.3.2), its files stay
ARCHIVE = ".keepfold/browse/inbox-archive"
# a private day page's search line names its engine, not its host
ENGINE_HOSTS = {
    "google": "google.com",
    "bing": "bing.com",
    "duckduckgo": "duckduckgo.com",
    "brave": "search.brave.com",
    "youtube": "youtube.com",
    "perplexity": "perplexity.ai",
    "amazon": "amazon.com",
    "github": "github.com",
}
_DUR = re.compile(r"^(?:\d+ h)?\s*(?:\d+ min)?$")
_PDAY = re.compile(r"^browse-private-(\d{4}-\d{2}-\d{2})\.md$")
FORGET_WAIT_S = 2.0  # a forget refuses (sites.BUSY) rather than wait for an import


@dataclass(frozen=True)
class Rule:
    """What goes: a host under `hosts` (a domain covers its subdomains) or the settings'
    deny/allow lists, and text or a site in a category of `cats`: by the word lists (title,
    URL path), the local model's verdict on the text or the site's category (the
    built-in table or the model's; `verdicts` and `llm` as `purge` loads them)."""

    hosts: tuple[str, ...] = ()
    cats: frozenset[str] = frozenset()
    settings: Settings | None = None
    verdicts: dict = field(default_factory=dict, compare=False)
    llm: dict = field(default_factory=dict, compare=False)

    @classmethod
    def of(cls, settings: Settings) -> Rule:
        """The rule a settings change makes: the skip categories, and the deny and allow lists."""
        return cls(cats=frozenset(settings.skip_categories), settings=settings)

    def host(self, host: str) -> bool:
        """True when the rule drops this host (a named domain, the deny list, or off the allow
        list)."""
        host = (host or "").lower().rstrip(".").removeprefix("www.")
        settings = self.settings
        return bool(host) and (
            privacy.in_domains(host, self.hosts)
            or (
                settings is not None
                and (
                    privacy.in_domains(host, settings.deny)
                    or bool(settings.allow and not privacy.in_domains(host, settings.allow))
                )
            )
        )

    def text(self, host: str, *texts: str, path: str = "/") -> bool:
        """True when the rule drops a visit to `host` with these title or search texts: its
        host, or a text or the site in one of its categories."""
        if self.host(host):
            return True
        if not self.cats:
            return False
        texts = tuple(t.replace("\\", "") for t in texts if t)  # a page line is escaped
        return (
            privacy.category(host or "", path, " ".join(texts))[0] in self.cats
            or any(
                self.verdicts.get(privacy.text_key(privacy.clean_title(t))) in self.cats
                for t in texts
            )
            or bool(host)
            and sites.site_category(sites.site_of(host), self.llm) in self.cats
        )

    def engine(self, name: str) -> bool:
        """A search line's engine ("google"): a host of the rule or the deny list on any of
        its domains (google.co.in, google.com), or its usual host."""
        named = (*self.hosts, *(self.settings.deny if self.settings else ()))
        return any(sites.site_of(h).split(".")[0] == name for h in named) or self.host(
            ENGINE_HOSTS.get(name, "")
        )

    def site(self, site: str, cat: str, llm: dict) -> bool:
        """True when the rule drops this whole site (`cat`: the category its key carries)."""
        return (
            self.host(sites.host_of(site))
            or cat in self.cats
            or (bool(self.cats) and sites.site_category(site, llm) in self.cats)
        )

    def record(self, record: dict) -> bool:
        """An extension inbox record: True when it goes."""
        url, title = str(record.get("url") or ""), str(record.get("title") or "")
        channel = str(record.get("channel") or "")
        try:
            parts = urlsplit(url)
            host = parts.hostname or ""
        except ValueError:
            return True
        if self.text(host, title, channel, path=parts.path):
            return True
        return (
            self.settings is not None
            and privacy.filter_record(url, title, settings=self.settings, channel=channel) is None
        )


def _sig(text: str) -> str:
    """A title or search term as a private day page shows it (`esc`), hashed."""
    return sites._h(esc(text))


@dataclass
class _Gone:
    """What one forget pass over the site counts takes out: the rule and the local model's
    categories it judges by, the title hashes (`gone_titles`) and per day the `_sig` of every
    title and search term that went (`gone`), and the counts it reports."""

    rule: Rule
    llm: dict
    gone_titles: set[str]
    gone: dict[str, set[str]]
    counts: Counter

    def removed(self) -> int:
        return self.counts["site_keys"] + self.counts["site_rows"]

    def title(self, day: str, text: str) -> None:
        """Note that a title or search term went from `day`."""
        self.gone_titles.add(sites._h(text))
        self.gone[day].add(_sig(text))


def _days(
    vault: Vault, rule: Rule, llm: dict, gone_titles: set[str], gone: dict[str, set[str]]
) -> Counter:
    """Take the rule's keys and rows out of the stored site counts, out of the site-days.json
    backup `legacy.migrate` left (`.migrated`) or a site-days.json it failed to read in, and
    the torn copies set aside (`.bad-*`:
    unreadable, so they cannot be filtered). `gone[day]`: the `_sig` of every title and search
    term that went, so the day page's lines go too, whatever matched."""
    from keepfold.browse import legacy

    counts: Counter = Counter()
    days, _ = sites.load_days(vault)
    p = vault.root / sites.DAYS
    for torn in sorted(p.parent.glob(p.name + ".bad-*")):
        counts["site_days_torn"] += vault.remove(torn)
    if changed := _scrub(days, _Gone(rule, llm, gone_titles, gone, counts)):
        sites._put_days(vault, {d: days.get(d) or {} for d in changed}, checkpoint=True)
    for kept in (sites.DAYS + legacy.DONE, sites.DAYS):  # the latter: a migrate that failed
        old: Counter = Counter()
        if _scrub(backup := sites._load(vault, kept), _Gone(rule, llm, gone_titles, gone, old)):
            sites._save(vault, kept, backup)
            counts["site_days_backup"] += old["site_keys"] + old["site_rows"]
    return counts


def _scrub(days: dict, g: _Gone) -> set[str]:
    """`_days` on one {day: {key: counts}}, in place; the days it changed."""
    changed = set()
    for day, keys in days.items():
        if not isinstance(keys, dict):
            continue
        before = g.removed()
        for key in list(keys):
            _scrub_key(keys, key, day, g)
        if g.removed() > before:
            changed.add(day)
    _drop_dangling(days)
    return changed


def _scrub_key(keys: dict, key: str, day: str, g: _Gone) -> None:
    """One site key of a day: the whole key goes when the rule matches its site (or it is not
    a count at all), else only the rows of it the rule matches, and the key when none is left."""
    site, cat, _ = sites._split(key)
    entry = keys[key]
    if g.rule.site(site, cat, g.llm) or not isinstance(entry, dict):
        if isinstance(entry, dict):
            _note_key_text(entry, day, g)
        del keys[key]
        g.counts["site_keys"] += 1
        return
    _scrub_pages(entry, day, g)
    _scrub_searches(entry, day, g)
    _scrub_led(entry, g)
    if entry["n"] <= 0:
        del keys[key]
        g.counts["site_keys"] += 1


def _note_key_text(entry: dict, day: str, g: _Gone) -> None:
    """The titles and search terms of a key that goes whole, for the day page's lines."""
    for title, *_ in (entry.get("p") or {}).values():
        g.title(day, title)
    g.gone[day].update(map(_sig, entry.get("q") or {}))


def _scrub_pages(entry: dict, day: str, g: _Gone) -> None:
    """The page rows (url -> [title, visits, secs]) the rule matches; their visits and time
    leave the key's totals."""
    for url, row in list((entry.get("p") or {}).items()):
        u = urlsplit(url)
        if g.rule.text(u.hostname or "", row[0], path=u.path):
            del entry["p"][url]
            g.title(day, row[0])
            entry["n"], entry["s"] = max(0, entry["n"] - row[1]), max(0, entry["s"] - row[2])
            g.counts["site_rows"] += 1


def _scrub_searches(entry: dict, day: str, g: _Gone) -> None:
    """The search terms made on the site that the rule matches."""
    for term in [t for t in (entry.get("q") or {}) if g.rule.text("", t)]:
        entry["n"] = max(0, entry["n"] - entry["q"].pop(term))
        g.gone[day].add(_sig(term))
        g.counts["site_rows"] += 1


def _scrub_led(entry: dict, g: _Gone) -> None:
    """The search terms that led to the site (per site key) that the rule matches."""
    for terms in (entry.get("r") or {}).values():
        for term in [t for t in terms if g.rule.text("", t)]:
            del terms[term]
            g.counts["site_rows"] += 1


def _drop_dangling(days: dict) -> None:
    """Days left empty go, and so does a reference ("r", "co") to a key gone from its day."""
    for day in list(days):
        keys = days[day]
        if not isinstance(keys, dict) or not keys:
            del days[day]
            continue
        for entry in keys.values():
            for field_name in ("r", "co"):
                _drop_dead_refs(entry.get(field_name), keys)


def _drop_dead_refs(ref, keys: dict) -> None:
    """Take out of the reference map `ref` the keys that are not in `keys` or hold nothing."""
    if not isinstance(ref, dict):
        return
    for k in [k for k in ref if k not in keys or not ref[k]]:
        del ref[k]


def _fields(line: str) -> list[str]:
    """The ` · `-separated fields of a `- ` list line."""
    return line[2:].split(" · ")


def _topic_line_goes(rule: Rule, f: list[str], gone) -> bool:
    """`- title · site · time · N visits` of the Topics section."""
    if f[-1].endswith((" visits", " visit")):
        f = f[:-1]
    title = " · ".join(f[:-2])
    return len(f) >= 3 and (sites._h(title) in gone or rule.text(f[-2], title))


def _search_line_goes(rule: Rule, f: list[str], gone) -> bool:
    """`- time · term · engine` of the Searches section."""
    term = " · ".join(f[1:-1])
    return (
        sites._h(term) in gone or rule.engine(f[-1]) or rule.text(ENGINE_HOSTS.get(f[-1], ""), term)
    )


def _video_line_goes(rule: Rule, f: list[str], gone) -> bool:
    """`- time · title[ · channel] · duration` of the Videos section: a title may hold " · "
    itself."""
    return any(sites._h(" · ".join(f[1:i])) in gone for i in range(2, len(f))) or rule.text(
        "youtube.com", " · ".join(f[1:-1])
    )


# section heading -> (fewest fields a line needs to be read, the test of one line)
_LINE_TESTS = {
    "## Topics": (3, _topic_line_goes),
    "## Searches": (3, _search_line_goes),
    "## Videos": (3, _video_line_goes),
}
_SITE_SECTIONS = ("## Top sites", "## Sites I return to")


def _line_goes(rule: Rule, section: str, line: str, gone=frozenset()) -> bool:
    """A private day page line (keepfold.browse.build.private_body) the rule matches, or whose
    title or search term is in `gone` (`_sig`s of what went from that day's site counts)."""
    if not line.startswith("- ") or line in ("- none",) or line.startswith("- and "):
        return False
    f = _fields(line)
    if section in _LINE_TESTS:
        fewest, test = _LINE_TESTS[section]
        return len(f) >= fewest and test(rule, f, gone)
    if section in _SITE_SECTIONS and f:
        return rule.text(f[0])  # a sensitive category's own host counts
    return False


def _relabelled_head(rule: Rule, line: str) -> str | None:
    """A topic cluster heading `### label · time` whose label is made of matching titles
    becomes `### Other · time`; None when the heading stays."""
    if not (line.startswith("### ") and " · " in line):
        return None
    head, took = line[4:].rsplit(" · ", 1)
    if rule.text(head if "." in head and " " not in head else "", head):
        return f"### Other · {took}"
    return None


def _drop_lines(rule: Rule, body: str, gone) -> tuple[list[str], int]:
    """(the body's lines without the rule's, lines taken out or relabelled)."""
    out, section, n = [], "", 0
    for line in body.splitlines():
        if line.startswith("## "):
            section = line
        if _line_goes(rule, section, line, gone):
            n += 1
            continue
        if section == "## Topics" and (relabelled := _relabelled_head(rule, line)):
            line, n = relabelled, n + 1
        out.append(line)
    return out, n


def _drop_empty_heads(lines: list[str]) -> list[str]:
    """A Topics heading `### head · time` with no item under it goes."""
    kept, section = [], ""
    for i, line in enumerate(lines):
        if line.startswith("## "):
            section = line
        if section == "## Topics" and line.startswith("### "):
            nxt = next((x for x in lines[i + 1 :] if x.startswith(("- ", "#"))), "")
            if not nxt.startswith("- "):
                continue
        kept.append(line)
    return kept


def _redone_summary(kept: list[str]) -> str:
    """The body with its summary line made again from the topic headings and its Sessions
    section (made from every title) dropped."""
    from keepfold.browse.build import SUMMARY_HEAD

    heads = [ln[4:] for ln in _section(kept, "## Topics") if ln.startswith("### ")]
    summary = (
        ", ".join(
            f"{h.rsplit(' · ', 1)[0]} ({h.rsplit(' · ', 1)[-1]})" for h in heads[:3] if " · " in h
        )
        or "nothing kept"
    )
    return "\n".join(
        SUMMARY_HEAD + summary if ln.startswith(SUMMARY_HEAD) else ln
        for ln in _drop_section(kept, "## Sessions")
    )


def _page(rule: Rule, body: str, gone=frozenset(), redo: bool = False) -> tuple[str, int]:
    """(the body without the rule's lines, lines taken out). Topic headings left with no line
    go; when anything went, or with `redo` (a title the summary heard went, shown or not),
    the local model's summary and session lines go too (they were made from every title) and
    the summary is redone from the topic headings."""
    out, n = _drop_lines(rule, body, gone)
    if not n and not redo:
        return body, 0
    return _redone_summary(_drop_empty_heads(out)), n


def _section(lines: list[str], head: str) -> list[str]:
    """The lines under the `## ` heading `head`."""
    out, inside = [], False
    for ln in lines:
        if ln.startswith("## "):
            inside = ln == head
        elif inside:
            out.append(ln)
    return out


def _drop_section(lines: list[str], head: str) -> list[str]:
    """The lines without the `## ` heading `head` and what is under it."""
    out, inside = [], False
    for ln in lines:
        if ln.startswith("## "):
            inside = ln == head
        if not inside:
            out.append(ln)
    return out


def _pages(vault: Vault, rule: Rule, gone: dict[str, set[str]]) -> Counter:
    """Filter every private day page on disk (the visible day pages hold hub links and counts
    only, and the visible site pages are redone from the site counts); `gone` as `_days` made
    it. A page whose day lost a title has its local-model lines redone from the headings."""
    from keepfold.browse.build import PRIVATE_DIR, _page_text

    counts: Counter = Counter()
    folder = vault.root / PRIVATE_DIR
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        if not (match := _PDAY.match(path.name)):
            continue
        try:
            note = vault.read_path(path)
        except VaultError:
            continue
        day = gone.get(match.group(1), set())
        redo = bool(day) and bool(note.fields.get("browse_llm"))
        body, n = _page(rule, note.body, day, redo)
        if not n and not redo:
            continue
        fields = {k: v for k, v in note.fields.items() if k != "browse_llm"}
        vault.write_text(path, _page_text(fields, body))
        counts["day_pages"] += 1
        counts["day_lines"] += n
    return counts


def _inbox_line(rule: Rule, line: str) -> tuple[str | None, bool]:
    """One line of an inbox file under `rule`: (the line to keep, or None when its record
    goes; whether the record's excerpt was blanked because the settings keep it private).
    A line that is not JSON stays."""
    try:
        record = json.loads(line)
    except ValueError:
        return line, False
    if not isinstance(record, dict) or rule.record(record):
        return None, False
    if rule.settings is None or not record.get("excerpt"):
        return line, False
    kept = privacy.filter_record(
        str(record.get("url")),
        str(record.get("title") or ""),
        settings=rule.settings,
        channel=str(record.get("channel") or ""),
    )
    if kept is None or not kept.private:
        return line, False
    record["excerpt"] = ""
    return json.dumps(record, ensure_ascii=False), True


def _inbox_file(vault: Vault, path, rule: Rule, counts: Counter) -> None:
    """Filter one inbox or archive file in place: it is rewritten when anything went or was
    blanked, and removed when nothing is left."""
    try:
        lines = path.read_bytes().decode("utf-8", "replace").splitlines()
    except OSError:
        return
    keep, gone, blanked = [], 0, 0
    for line in lines:
        kept_line, was_blanked = _inbox_line(rule, line)
        if kept_line is None:
            gone += 1
            continue
        keep.append(kept_line)
        blanked += was_blanked
    counts["inbox_excerpts"] += blanked
    if not (gone or blanked):
        return
    if keep:
        vault.write_text(path, "\n".join(keep) + "\n")
    else:
        vault.remove(path)
    counts["inbox_records"] += gone


def _inbox(vault: Vault, rule: Rule) -> Counter:
    """Filter the extension's inbox files and their archive, record by record; a record the
    settings keep private loses its excerpt."""
    counts: Counter = Counter()
    base = vault.root / ".keepfold" / "browse"
    files = [*sorted(base.glob("inbox-*.jsonl")), *sorted((vault.root / ARCHIVE).glob("*.jsonl"))]
    with vault.lock():  # the receiver appended under the same lock (before 0.3.2)
        for path in files:
            _inbox_file(vault, path, rule, counts)
    return counts


def _cache_entry(entry: dict, gone_sites: set[str], gone_titles: set[str], counts: Counter) -> None:
    """One site's cached model output: a description made from a title that went goes; a
    related site that went is unlinked."""
    for side in ("h", "v"):
        e = entry.get(side)
        if not isinstance(e, dict):
            continue
        if set(e.get("fed") or []) & gone_titles:
            del entry[side]
            counts["cache_descriptions"] += 1
        elif any(r in gone_sites for r in e.get("related") or []):
            e["related"] = [r for r in e["related"] if r not in gone_sites]


def _cache(vault: Vault, rule: Rule, gone_titles: set[str]) -> Counter:
    """The local model's site entries: a site the rule matches goes; a description made from
    a title that went goes; a related site that went is unlinked."""
    counts: Counter = Counter()
    cache = sites.load_cache(vault)
    llm = cache["llm"]
    gone = {s for s in llm if rule.site(s, "", llm)}
    for s in gone:
        del llm[s]
        counts["cache_sites"] += 1
    for entry in llm.values():
        if isinstance(entry, dict):
            _cache_entry(entry, gone, gone_titles, counts)
    if counts:
        sites._save(vault, sites.CACHE, {"llm": llm, "hashes": cache["hashes"]})
    return counts


def prune_vectors(vault: Vault) -> Counter:
    """Drop the vector rows of pages that changed or went, with no model needed: the private
    browse vectors, the visit items' and the main index's cache (a changed page is embedded
    again later)."""
    from keepfold import semantic
    from keepfold.browse import items, vectors

    return Counter({"vectors": vectors.prune(vault) + items.prune(vault) + semantic.prune(vault)})


PRIVATE_IGNORE = PRIVATE_BROWSE_DIR + "/"
UNTRACK_MESSAGE = "keepfold: stop tracking private browse pages"


def _git_env(top: str, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """`git -C top args` with the vault's git settings and `env`; a timeout is a failed run."""
    from keepfold.session import GIT_TIMEOUT_S, git_exe, no_hooks

    try:
        return subprocess.run(
            [git_exe() or "git", *no_hooks(), "--literal-pathspecs", "-C", top, *args],
            capture_output=True,
            encoding="utf-8",
            env=env,
            timeout=GIT_TIMEOUT_S,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 1, "", "timeout")


def _ignore_private_pages(vault: Vault) -> None:
    """Add the `browse/private/` line to the vault's .gitignore when it is missing (an older
    vault); nothing for a vault that is no repo and has no .gitignore."""
    ignore = vault.root / ".gitignore"
    if not ((vault.root / ".git").exists() or ignore.is_file()):
        return
    old = ignore.read_text(encoding="utf-8") if ignore.is_file() else ""
    if PRIVATE_IGNORE not in old.splitlines():
        vault.write_text(
            ignore,
            old + ("" if old.endswith("\n") or not old else "\n") + PRIVATE_IGNORE + "\n",
        )


def _commit_without_private(top: str, spec: str) -> bool | None:
    """Commit HEAD less the private pages (built on a scratch index, so nothing else the owner
    staged is swept in) and move HEAD onto it. True when a commit was made, False when HEAD
    held none of them, None when git failed."""
    from keepfold.session import _gitz

    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(d, "index")}
        head = _gitz(top, "rev-parse", "HEAD").stdout.strip()
        # --ignore-unmatch: a page staged but never committed is in the index only
        steps = [
            ("read-tree", "HEAD"),
            ("rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", spec),
        ]
        if any(_git_env(top, *a, env=env).returncode for a in steps):
            return None
        tree = _git_env(top, "write-tree", env=env)
        if (
            not tree.returncode
            and tree.stdout.strip() == _gitz(top, "rev-parse", "HEAD^{tree}").stdout.strip()
        ):
            return False
        new = _git_env(
            top, "commit-tree", tree.stdout.strip(), "-p", head, "-m", UNTRACK_MESSAGE, env=env
        )
        if (
            tree.returncode
            or new.returncode
            or _gitz(
                top, "update-ref", "-m", UNTRACK_MESSAGE, "HEAD", new.stdout.strip(), head
            ).returncode
        ):
            log.warning(
                "browse: private pages not untracked: %s", (new.stderr or tree.stderr).strip()[:200]
            )
            return None
        return True


def untrack_private(vault: Vault) -> bool:
    """`browse/private/` stays out of the vault's git. The .gitignore line is added when
    missing (an older vault), and private pages still in the index leave it once: a commit
    made on a scratch index (HEAD less browse/private, so nothing else the owner staged is
    swept in), then the same removal in the real index; the files stay on disk. History is
    never rewritten (`keepfold doctor` warns and says how). True when a commit was made."""
    from keepfold.session import _gitz, git_busy, git_choice

    _ignore_private_pages(vault)
    if not git_choice()[0]:  # git off in settings: the repo, if any, is left alone
        return False
    root = vault.root
    tracked = _gitz(root, "ls-files", "-z", "--", PRIVATE_BROWSE_DIR)
    if tracked.returncode or not tracked.stdout.strip("\0"):
        return False
    with vault.lock():
        if git_busy(root):
            return False
        top = _gitz(root, "rev-parse", "--show-toplevel").stdout.strip()
        spec = _gitz(root, "rev-parse", "--show-prefix").stdout.strip() + PRIVATE_BROWSE_DIR
        made = False
        if _gitz(top, "rev-parse", "--verify", "-q", "HEAD").returncode == 0:
            made = _commit_without_private(top, spec)
            if made is None:
                return False
        _gitz(top, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", spec)
    return made


def drop_private_ignore(vault: Vault) -> bool:
    """`git.private_browsing` on: take Keepfold's own `browse/private/` line (that exact line,
    nothing else) out of the vault's .gitignore, so session commits take the private pages.
    True when the file changed."""
    ignore = vault.root / ".gitignore"
    if not ignore.is_file():
        return False
    old = ignore.read_text(encoding="utf-8")
    new = "".join(ln for ln in old.splitlines(keepends=True) if ln.rstrip("\r\n") != PRIVATE_IGNORE)
    if new == old:
        return False
    vault.write_text(ignore, new)
    return True


def sync_private(vault: Vault) -> bool:
    """Apply the `git.private_browsing` choice: on, drop the ignore line; off (the default),
    `untrack_private` as before. True when a commit or .gitignore change was made."""
    from keepfold.session import git_choice

    if not ((vault.root / ".git").exists() or (vault.root / ".gitignore").is_file()):
        return False  # nothing to apply (the selftest's throwaway vault): no config read
    return drop_private_ignore(vault) if git_choice()[1] else untrack_private(vault)


def private_in_history(root) -> int:
    """How many commits of the vault's history hold a browse/private/ file (0: none, or no
    repo)."""
    from keepfold.session import _gitz

    r = _gitz(root, "log", "--all", "--format=%h", "--", PRIVATE_BROWSE_DIR)
    return 0 if r.returncode else len(r.stdout.split())


def purge(
    vault: Vault,
    rule: Rule,
    *,
    settings: Settings | None = None,
    write: bool = True,
    say=None,
    hosts: set | None = None,
) -> Counter:
    """Take what `rule` matches out of every store. `write`: then redo the site pages and the
    browse index (with `settings`, default the saved ones) and prune the vectors; `build.run`
    passes False and does those itself. `hosts` is filled with the hosts of the visits
    whose whole site the rule dropped (the tombstone). Counts only."""
    with sites.busy(vault, FORGET_WAIT_S):  # an import or deepen pass would undo it
        say = say or (lambda s: None)
        from keepfold.browse import legacy

        legacy.migrate(vault)  # else an old site-days.json read in later brings the site back
        gone_titles: set[str] = set()
        gone: dict[str, set[str]] = defaultdict(set)
        llm = sites.load_cache(vault)["llm"]
        rule = replace(rule, verdicts=sites.load_verdicts(vault), llm=llm)
        counts = _days(vault, rule, llm, gone_titles, gone)
        counts.update(store.forget_rows(vault, rule, gone, _sig, hosts))
        counts.update(_pages(vault, rule, gone))
        counts.update(_inbox(vault, rule))
        counts.update(_cache(vault, rule, gone_titles))
        counts.update(store.forget_zips(vault, rule))
        if write:
            from keepfold.browse import build, load_settings

            settings = settings or load_settings()
            counts.update(
                {
                    k: v
                    for k, v in sites.write(vault, settings, say=say).items()
                    if k == "sites_removed"
                }
            )
            build.write_index(vault, visible=settings.visible_to_claude)
            counts.update(prune_vectors(vault))
        return +counts
