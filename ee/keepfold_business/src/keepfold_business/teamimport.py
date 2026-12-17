"""Team import of another memory tool's export: `keepfold business import`.

A core adapter (`keepfold.mem_<tool>.read`) reads the file; this module decides where each record
goes and lands it through the core writer (`memwrite.run`), one vault at a time:
- a person's personal vault (`person:<email>`, a live user only),
- a shared space (`space:<id>`; the space must exist, an import never makes one),
- the sealed unclaimed area of a source user with no account yet (`unclaimed:<source user id>`),
- nowhere (`skip`).

The steps, and what each one guards:
1. Without `--yes` the command writes `scope-map.yaml` next to the file and nothing else. One row
   per distinct scope value (user, agent, session, namespace, org, project, tags) with a count,
   three masked samples and a default target the admin edits. It never overwrites a map.
2. With `--map FILE --yes` every target is validated before anything is written, then each record
   resolves by its `user` row, then project, namespace, org, agent, session, then its tags; the
   first target that is not `skip` wins. A row the map lacks gets its default.
3. Every text field of every record is masked with `idmask` (Aadhaar, PAN, passport, card) before
   it reaches the team root, in a vault, the unclaimed area or a manifest, and in the map's samples.
4. A record bound for a space never carries a private tier (a `tier_hint` private, a Mem0 health
   category, a held status) or a health, HR or family word near a name (`screen`). It is held back:
   to its own person as a held guess, else to its source user's unclaimed area, else dropped. It
   is counted, never logged with text. A shared space has no `me/` pages, so a claim bound for one
   becomes a page, and a chat never goes there.
5. An adapter `person` record with `extra.email` and `extra.role` (read or write) grants that role
   on the mapped space when the email is a live user; it never lowers a grant and never makes a
   steward. Anything else is only counted.
6. The unclaimed area is `server/imports/unclaimed/<hid>/` (`records.jsonl`, `meta.json`), `hid`
   the audit HMAC of the source user id, so no text and no raw id is ever a path. `claim` replays it
   to a person as guesses and deletes it; `unclaimed drop` and the daily job (older than
   `imports.unclaimed_days`, by the `created` stamp in `meta.json`) delete it.
7. A run is one team batch: `server/imports/batches/<batch>.json` lists the (vault, writer batch)
   pairs, unclaimed areas and grants it made, so `undo` takes it all back.
8. The audit holds counts only: never a line, a key or an email.

shortcut: the unclaimed files and manifests are written whole (atomic replace) under one process
lock, so a CLI run and the expiry job of another process could race on one area; the server and
the CLI are not meant to import at once. A run holds its records in memory (MAX_RECORDS): move to a
spool file per target if teams export more."""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import re
import shutil
import threading
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from keepfold import atomic, idmask, memrec, memwrite, seams, taint
from keepfold.vault import Vault, VaultError
from keepfold_business import access, audit, config, exports, spaces
from keepfold_business.store import PERMS, Store

DAY = 86400.0
MAP_NAME = "scope-map.yaml"
MAX_MAP = 5 * 1024 * 1024
MAX_ROWS = 2000  # rows per scope key in the map; a value past it falls back to its default
MAX_RECORDS = 200_000  # records one run holds; the rest are counted `over_cap`
MAX_AREA_RECORDS = 50_000  # lines one unclaimed area keeps
SAMPLES, SAMPLE_CHARS = 3, 120
MASK_LABEL = "team import"  # idmask notes then keep no digit at all
KEYS = (*memrec.SCOPE_KEYS, "tags")
ORDER = ("user", "project", "namespace", "org", "agent", "session")  # then tags
GRANTABLE = ("read", "write")  # never a steward from an import
_BATCH = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_HID = re.compile(r"^[0-9a-f]{16}$")
_lock = threading.Lock()

# ---- the personal-info screen (a line bound for a SPACE) ----------------------------------------
HEALTH = frozenset(
    {
        "diagnosis",
        "diagnosed",
        "illness",
        "illnesses",
        "therapy",
        "therapist",
        "medication",
        "medications",
        "medicine",
        "pregnant",
        "pregnancy",
        "hospital",
        "hospitalised",
        "hospitalized",
        "cancer",
        "depression",
        "depressed",
        "anxiety",
        "surgery",
        "chemotherapy",
        "disability",
        "disabled",
        "diabetes",
        "diabetic",
        "medical",
        "prescription",
        "treatment",
        "symptoms",
        "mental",
        "rehab",
        "miscarriage",
        "hiv",
        "allergy",
        "allergies",
        "injury",
        "burnout",
    }
)
HR = frozenset(
    {
        "salary",
        "salaries",
        "pip",
        "disciplinary",
        "fired",
        "termination",
        "terminated",
        "grievance",
        "demoted",
        "demotion",
        "layoff",
        "layoffs",
        "severance",
        "appraisal",
        "probation",
        "harassment",
        "resignation",
        "maternity",
        "paternity",
        "warning",
        "dismissed",
        "dismissal",
        "bonus",
        "compensation",
        "redundancy",
        "suspension",
        "suspended",
    }
)
HR_PHRASES = (
    "performance review",
    "sick leave",
    "laid off",
    "written warning",
    "performance improvement",
    "performance plan",
    "notice period",
    "back pay",
)
FAMILY = frozenset(
    {
        "divorce",
        "divorced",
        "custody",
        "wife",
        "husband",
        "spouse",
        "alimony",
        "widow",
        "widower",
        "separated",
        "separation",
        "estranged",
        "affair",
        "girlfriend",
        "boyfriend",
        "fiance",
        "fiancee",
        "marriage",
        "wedding",
        "pregnant",
        "newborn",
        "bereavement",
        "funeral",
        "passed",
        "deceased",
        "orphan",
        "adoption",
        "inlaws",
    }
)
FAMILY_PHRASES = ("child support", "in-laws", "passed away", "ex-wife", "ex-husband")
SENSITIVE = HEALTH | HR | FAMILY
PHRASES = HR_PHRASES + FAMILY_PHRASES
NEAR = 6  # words
# capitalised words that begin a sentence and are not names
_STOP = frozenset(
    {
        "The",
        "A",
        "An",
        "He",
        "She",
        "They",
        "It",
        "We",
        "I",
        "You",
        "This",
        "That",
        "These",
        "Those",
        "My",
        "Our",
        "His",
        "Her",
        "Their",
        "Its",
        "Your",
        "There",
        "Here",
        "And",
        "But",
        "Or",
        "If",
        "When",
        "While",
        "After",
        "Before",
        "On",
        "In",
        "At",
        "For",
        "To",
        "Of",
        "With",
        "From",
        "As",
        "Is",
        "Was",
        "Has",
        "Had",
        "Does",
        "Did",
        "Not",
        "No",
        "So",
        "Also",
        "Then",
        "Because",
        "Since",
        "Who",
        "Which",
        "What",
        "Why",
        "How",
        "Do",
        "Are",
        "Were",
        "Be",
    }
)
_WORD = re.compile(r"[\w@.+'-]+")


def _words(line: str) -> list[str]:
    return [w.strip(".,;:!?()[]{}\"'-") for w in _WORD.findall(line)]


def _is_name(w: str, names: frozenset[str]) -> bool:
    if not w or w.lower() in SENSITIVE:
        return False
    if "@" in w or w.lower() in names:
        return True
    if not w[0].isascii():
        return w[0].isalpha()  # a word in another script: could be a name, so hold
    return len(w) > 1 and w[0].isupper() and w.title() not in _STOP  # ASHA and McKay too


def screen(text: str, names: frozenset[str] = frozenset()) -> bool:
    """Does a line of `text` hold a health, HR or family word within NEAR words of a name (a
    capitalised word, an email, or a known user's name)? Errs on the side of True."""
    for line in text.splitlines():
        ws = _words(line)
        low = [w.lower() for w in ws]
        hits = {i for i, w in enumerate(low) if any(p in SENSITIVE for p in (w, *w.split("-")))}
        for ph in PHRASES:
            n = ph.count(" ") + 1
            hits |= {
                j
                for i in range(len(low) - n + 1)
                if " ".join(low[i : i + n]) == ph
                for j in range(i, i + n)
            }
        if hits and any(
            _is_name(w, names) and any(abs(i - j) <= NEAR for j in hits) for i, w in enumerate(ws)
        ):
            return True
    return False


# ---- records ------------------------------------------------------------------------------------


def mask(rec: memrec.Record) -> memrec.Record | None:
    """`rec` with an ID number removed from every string it holds, or None if it cannot be read
    back (it then lands nowhere)."""
    d = idmask.mask_obj(memrec.to_dict(rec), idmask.TYPES, MASK_LABEL)
    got = list(memrec.read_lines([json.dumps(d, ensure_ascii=False).encode()]))
    return got[0] if got else None


def _sample(rec: memrec.Record) -> str:
    text = rec.title or rec.text or next((t.text for t in rec.turns), "")
    return " ".join(text.split())[:SAMPLE_CHARS]


def _first_words(text: str) -> str:
    return " ".join(text.split()[:8])[:60]


def _hid(root: Path, source_user: str) -> str:
    return audit.hid(root, None, idmask.mask(source_user, idmask.TYPES, MASK_LABEL))


def _source_user_ok(s: str) -> bool:
    return isinstance(s, str) and 0 < len(s) <= memrec.MAX_FIELD and s.isprintable()


def _now() -> datetime:  # tests move the clock
    return datetime.now(UTC)


@contextlib.contextmanager
def _system(root: Path):
    """The writer runs over many vaults as the maintenance caller (cascade.forget's pattern)."""
    with seams.acting_as(access.SYSTEM), taint.pinned(spaces._pinned(root)):
        yield


# ---- targets and the map ------------------------------------------------------------------------


class ImportRefused(ValueError):
    """A map or an argument the import refuses; the message is safe to print (no record text)."""


def default_target(key: str, value: str, live: dict[str, str]) -> str:
    """Where a scope value goes when the map names none: a person, an unclaimed area or skip."""
    if key != "user":
        return "skip"
    if value.lower() in live:
        return f"person:{value.lower()}"
    return f"unclaimed:{value}" if _source_user_ok(value) else "skip"


def check_target(target, sids: set[str]) -> str:
    """`target` as the one of the four forms, or an ImportRefused."""
    if not isinstance(target, str):
        raise ImportRefused("a target must be text")
    form, _, val = target.strip().partition(":")
    ok = (
        target.strip() == "skip"
        or (form == "person" and "@" in val and 3 <= len(val) <= 254 and val.isprintable())
        or (form == "space" and val in sids)
        or (form == "unclaimed" and _source_user_ok(val))
    )
    if not ok:
        raise ImportRefused(
            f"bad target {target.strip()[:60]!r}: use person:<email>, "
            "space:<an existing space id>, unclaimed:<source user id> or skip"
        )
    return target.strip() if form != "person" else f"person:{val.lower()}"


def load_map(path: Path, tool: str, sids: set[str]) -> dict[tuple[str, str], str]:
    """The edited scope map as {(key, value): target}; ImportRefused if it is not this tool's."""
    from ruamel.yaml import YAML, YAMLError

    try:
        if path.stat().st_size > MAX_MAP:
            raise ImportRefused("the scope map is too large")
        data = YAML(typ="safe").load(path.read_text("utf-8"))
    except (OSError, ValueError, YAMLError) as e:
        raise ImportRefused(f"the scope map cannot be read ({type(e).__name__})") from e
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list) or (data.get("source") not in (None, tool)):
        raise ImportRefused(f"the scope map is not one for --source {tool}")
    out: dict[tuple[str, str], str] = {}
    for r in rows:
        if (
            not isinstance(r, dict)
            or r.get("key") not in KEYS
            or not isinstance(r.get("value"), str)
            or (r["key"], r["value"]) in out
        ):
            raise ImportRefused("a scope map row needs a key, a value and a target, once each")
        out[(r["key"], r["value"])] = check_target(r.get("target"), sids)
    return out


class _MapRows:
    """The scope map's rows while the records are read: one per distinct (key, value), with its
    count, its masked samples and its default target. A key keeps at most MAX_ROWS rows; a value
    past that is only counted in `extra`."""

    def __init__(self, live: dict[str, str]):
        self.live = live
        self.rows: dict[tuple[str, str], dict] = {}
        self.per_key: Counter = Counter()
        self.extra: set[tuple[str, str]] = set()

    def add(self, key: str, value: str, sample: str) -> None:
        """Count one record under (key, value), with its `sample` line (empty: none)."""
        row = self.rows.get((key, value))
        if row is None:
            if self.per_key[key] >= MAX_ROWS:
                self.extra.add((key, value))
                return
            self.per_key[key] += 1
            row = self.rows[(key, value)] = {
                "key": key,
                "value": value,
                "count": 0,
                "samples": [],
                "target": default_target(key, value, self.live),
            }
        row["count"] += 1
        if sample and len(row["samples"]) < SAMPLES:
            row["samples"].append(sample)

    def sorted(self) -> list[dict]:
        """The rows by key order, then busiest first."""
        return sorted(self.rows.values(), key=_row_order)


def _row_order(row: dict) -> tuple[int, int, str]:
    return KEYS.index(row["key"]), -row["count"], row["value"]


def write_map(path: Path, tool: str, records, live: dict[str, str]) -> tuple[list[dict], int, int]:
    """Read `records`; write the map. Returns (its rows, records read, rows past the cap)."""
    rows, n = _MapRows(live), 0
    for rec in records:
        n += 1
        if (rec := mask(rec)) is None:
            continue
        sample = _sample(rec)
        pairs = [(k, rec.scope[k]) for k in memrec.SCOPE_KEYS if k in rec.scope]
        for k, v in [*pairs, *(("tags", t) for t in rec.tags)]:
            rows.add(k, v, sample)
    out = rows.sorted()
    _dump_map(path, tool, out)
    return out, n, len(rows.extra)


def _dump_map(path: Path, tool: str, rows: list[dict]) -> None:
    """Write the scope map file for the admin to edit."""
    import io

    from ruamel.yaml import YAML

    buf = io.StringIO(
        "# Edit each target: person:<email>, space:<space id>, "
        "unclaimed:<source user id> or skip.\n"
    )
    buf.seek(0, 2)
    y = YAML(typ="safe")
    y.allow_unicode = True
    y.default_flow_style = False
    y.dump({"source": tool, "rows": rows}, buf)
    atomic.replace(path, buf.getvalue())


# ---- routing ------------------------------------------------------------------------------------


class Router:
    """Where each (masked) record goes. `buckets` holds the records per destination:
    ("p", user id), ("s", space id) or ("u", hid)."""

    def __init__(self, root: Path, st: Store, rows: dict[tuple[str, str], str]):
        self.root, self.rows = root, rows
        users = st.users_list(status="active")
        self.live = {u["email"].lower(): u["id"] for u in users}
        self.names = frozenset(
            x
            for u in users
            for x in (u["email"].split("@")[0].lower(), *(p.lower() for p in u["name"].split()))
            if len(x) > 1
        )
        self.sids = {s["id"] for s in st.spaces_list()}
        self.buckets: dict[tuple[str, str], list[memrec.Record]] = defaultdict(list)
        self.n: Counter = Counter()
        self.no_account: Counter = Counter()
        self.grants: dict[tuple[str, str], str] = {}
        self.records = 0

    def target(self, key: str, value: str) -> str:
        """The map's target for (key, value), else its default."""
        return self.rows.get((key, value)) or default_target(key, value, self.live)

    def dest(self, rec: memrec.Record) -> str:
        """The first target of a record that is not skip: its scope keys in ORDER, then its tags."""
        for k in ORDER:
            if (v := rec.scope.get(k)) and (t := self.target(k, v)) != "skip":
                return t
        for tag in rec.tags:
            if (t := self.target("tags", tag)) != "skip":
                return t
        return "skip"

    def add(self, key: tuple[str, str], rec: memrec.Record, counter: str) -> None:
        """Put `rec` in bucket `key`, counted under `counter` (a full area counts `over_cap`)."""
        if key[0] == "u" and len(self.buckets[key]) >= MAX_AREA_RECORDS:
            self.n["over_cap"] += 1
            return
        self.buckets[key].append(rec)
        self.n[counter] += 1

    def place(self, rec: memrec.Record) -> None:
        """Route one masked record to a person, an unclaimed area or a space, or count why not."""
        self.records += 1
        if self.records > MAX_RECORDS:
            self.n["over_cap"] += 1
            return None
        if rec.kind == "person":
            return self.role(rec)
        form, _, val = self.dest(rec).partition(":")
        if form == "person":
            if (uid := self.live.get(val)) is None:
                self.no_account[val] += 1
                self.n["no_account"] += 1
            else:
                self.add(("p", uid), rec, "to_person")
        elif form == "unclaimed":
            self.add(("u", _hid(self.root, val)), rec, "to_unclaimed")
        elif form == "space":
            self.to_space(val, rec)
        else:
            self.n["no_target"] += 1

    def to_space(self, sid: str, rec: memrec.Record) -> None:
        """Route a record for space `sid`: no chat, a held one held back, a claim as a page."""
        if rec.kind == "chat":
            self.n["chat_to_space"] += 1
        elif self.held(rec):
            self.hold_back(rec)
        else:
            if rec.kind == "claim":  # a shared space has no me/ pages
                rec = replace(rec, kind="page", title=rec.title or _first_words(rec.text))
            self.add(("s", sid), rec, "to_space")

    def held(self, rec: memrec.Record) -> bool:
        """Is `rec` private or caught by the personal-info screen? Counts why."""
        if rec.tier_hint == "private" or rec.status == "held" or rec.category.lower() == "health":
            self.n["held_private"] += 1
            return True
        text = "\n".join((rec.text, rec.title, rec.note, *rec.tags))
        if screen(text, self.names):
            self.n["held_screen"] += 1
            return True
        return False

    def hold_back(self, rec: memrec.Record) -> None:
        """Its person as a held guess, else its source user's unclaimed area, else dropped (no
        user in its scope). Never a space."""
        held = replace(rec, tier_hint="private")
        u = rec.scope.get("user")
        # the user row first; a row of skip, a space or a person with no account falls back to
        # the default, so a held line never lands in a space nor is lost while its owner is known
        for t in (
            (self.rows.get(("user", u), "skip"), default_target("user", u, self.live)) if u else ()
        ):
            form, _, val = t.partition(":")
            if form == "person" and (uid := self.live.get(val)):
                return self.add(("p", uid), held, "held_to_person")
            if form == "unclaimed":
                return self.add(("u", _hid(self.root, val)), held, "held_to_unclaimed")
        self.n["held_dropped"] += 1

    def role(self, rec: memrec.Record) -> None:
        """Note a person record's role as a grant on its mapped space, else count it listed."""
        form, _, sid = self.dest(rec).partition(":")
        uid = self.live.get(rec.extra.get("email", "").strip().lower())
        role = rec.extra.get("role", "").strip().lower()
        if form == "space" and sid in self.sids and uid and role in GRANTABLE:
            old = self.grants.get((sid, uid), "read")
            self.grants[(sid, uid)] = max(old, role, key=PERMS.index)
        else:
            self.n["roles_listed"] += 1


def _tally(res: memwrite.Result, into: Counter) -> None:
    into["landed"] += res.landed
    into["held"] += res.held
    into["duplicate"] += res.duplicate + res.already
    into["skipped"] += sum(res.skipped.values())
    into["failed"] += len(res.failed)


# ---- the unclaimed area -------------------------------------------------------------------------


def _imports(root: Path) -> Path:
    return root / "server" / "imports"


def _area(root: Path, hid: str) -> Path:
    if not _HID.match(hid):
        raise ImportRefused("not an unclaimed area")
    return _imports(root) / "unclaimed" / hid


def _put_unclaimed(root: Path, hid: str, tool: str, batch: str, recs: list[memrec.Record]) -> int:
    d = _area(root, hid)
    d.mkdir(parents=True, exist_ok=True)
    f = d / "records.jsonl"
    old = f.read_text("utf-8") if f.is_file() else ""
    room = max(MAX_AREA_RECORDS - old.count("\n"), 0)
    new = recs[:room]
    atomic.replace(
        f,
        old
        + "".join(
            json.dumps(
                {"batch": batch, "tool": tool, "rec": memrec.to_dict(r)},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
            for r in new
        ),
    )
    _touch_meta(d, old.count("\n") + len(new))
    return len(new)


def _touch_meta(d: Path, count: int) -> None:
    created = _created(d) or _now()
    atomic.replace(
        d / "meta.json",
        json.dumps({"created": created.isoformat(timespec="seconds"), "count": count}),
    )


def _created(d: Path) -> datetime | None:
    try:
        got = datetime.fromisoformat(json.loads((d / "meta.json").read_text("utf-8"))["created"])
    except OSError, ValueError, KeyError, TypeError:
        return None
    return got if got.tzinfo else got.replace(tzinfo=UTC)


def _lines(d: Path) -> list[dict]:
    try:
        text = (d / "records.jsonl").read_text("utf-8")
    except OSError, UnicodeDecodeError:
        return []
    out = []
    for ln in text.splitlines():
        try:
            row = json.loads(ln)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("rec"), dict):
            out.append(row)
    return out


def _keep_only(d: Path, rows: list[dict]) -> None:
    """Rewrite an area to `rows`, or delete it when none are left."""
    if rows:
        atomic.replace(
            d / "records.jsonl",
            "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows),
        )
        _touch_meta(d, len(rows))
    else:
        shutil.rmtree(d, ignore_errors=True)


def _record_of(row: dict) -> memrec.Record | None:
    got = list(memrec.read_lines([json.dumps(row["rec"], ensure_ascii=False).encode()]))
    return got[0] if got else None


# ---- the batch manifest -------------------------------------------------------------------------


def _manifest_path(root: Path, batch: str) -> Path:
    if not isinstance(batch, str) or not _BATCH.match(batch):
        raise ImportRefused("not an import batch id")
    return _imports(root) / "batches" / f"{batch}.json"


def _save_manifest(root: Path, m: dict) -> None:
    p = _manifest_path(root, m["batch"])
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(p, json.dumps(m, separators=(",", ":")))


def _grant(st: Store, root: Path, sid: str, uid: str, perm: str, *, by: str, via: str) -> None:
    st.grants_add(sid, uid, perm, by)
    audit.record(root, "grant.add", actor=by, via=via, space=sid, meta={"user": uid, "perm": perm})


@contextlib.contextmanager
def _stopped(root: Path, batch: str, actor: str, via: str):
    """A write that fails part way still names its batch, so what landed can be undone (a vault
    the writer was in the middle of is not in the manifest: undo it by hand if it matters)."""
    try:
        yield
    except (VaultError, OSError) as e:
        audit.record(
            root, "import.run", actor=actor, via=via, result="failed", meta={"batch": batch}
        )
        why = getattr(e, "code", None) or type(e).__name__
        raise ImportRefused(
            f"stopped part way ({why}); undo what landed with: "
            f"keepfold business import undo {batch}"
        ) from e


# ---- the commands -------------------------------------------------------------------------------


def run_import(
    root: Path,
    tool: str,
    file: Path,
    map_path: Path | None,
    yes: bool,
    *,
    actor: str = "cli",
    via: str = "cli",
) -> dict:
    """The dry run (no `map_path`: write the map), the checked plan (a map, no `yes`: write
    nothing) or the run. Returns the counts; raises ImportRefused for what it refuses."""
    if tool not in memrec.ADAPTERS:
        raise ImportRefused(f"--source must be one of {', '.join(memrec.ADAPTERS)}")
    if yes and map_path is None:
        raise ImportRefused("--yes needs --map: run without --yes first to make the scope map")
    st = Store(root)
    sids = _space_ids(root, st)
    rep = memrec.Report()
    records = importlib.import_module(f"keepfold.mem_{tool}").read(file, rep)
    live = {u["email"].lower(): u["id"] for u in st.users_list(status="active")}
    if map_path is None:
        return _write_scope_map(root, tool, file, records, live=live, rep=rep, actor=actor, via=via)
    rt = _route(Router(root, st, load_map(map_path, tool, sids)), records)
    n = rt.records
    out = {
        "mode": "plan" if not yes else "run",
        "read": n,
        "reader_skipped": rep.skipped,
        "n": rt.n,
        "no_account": rt.no_account,
        "grants": len(rt.grants),
        "targets": len(rt.buckets),
    }
    if not yes:
        audit.record(
            root,
            "import.dryrun",
            actor=actor,
            via=via,
            meta={"tool": tool, "read": n, **rt.n, "grants": len(rt.grants)},
        )
        return out
    batch, done = _land(root, st, rt, tool, actor=actor, via=via)
    out.update(batch=batch, done=done)
    audit.record(
        root,
        "import.run",
        actor=actor,
        via=via,
        meta={"tool": tool, "batch": batch, "read": n, **rt.n, **done},
    )
    return out


def _space_ids(root: Path, st: Store) -> set[str]:
    """The ids of the spaces that exist as vaults; an import maps to these only."""
    return {
        s["id"]
        for s in st.spaces_list()
        if (spaces.space_root(root, s["id"]) / seams.MARKER).is_file()
    }


def _route(rt: Router, records) -> Router:
    """Mask each record and place it with the router `rt`; one that cannot be read is counted."""
    for rec in records:
        if (m := mask(rec)) is not None:
            rt.place(m)
        else:
            rt.n["unreadable"] += 1
    return rt


def _write_scope_map(
    root: Path, tool: str, file: Path, records, *, live: dict[str, str], rep, actor: str, via: str
) -> dict:
    """The dry run of `run_import`: write `scope-map.yaml` next to `file`, never over a map."""
    target = file.resolve().parent / MAP_NAME
    if target.exists():
        raise ImportRefused(f"{target} exists: edit it and run with --map, or delete it first")
    rows, n, over = write_map(target, tool, records, live)
    audit.record(
        root,
        "import.dryrun",
        actor=actor,
        via=via,
        meta={"tool": tool, "read": n, "rows": len(rows), "over_rows": over},
    )
    return {
        "mode": "map",
        "path": target,
        "rows": rows,
        "read": n,
        "over_rows": over,
        "reader_skipped": rep.skipped,
    }


def _land(
    root: Path, st: Store, rt: Router, tool: str, *, actor: str, via: str
) -> tuple[str, Counter]:
    """Write every bucket of the routed records and every grant, saving the batch manifest as it
    goes. Returns (the batch id, the counts of what landed)."""
    batch = memwrite.mint_batch()
    m = {
        "batch": batch,
        "tool": tool,
        "created": _now().isoformat(timespec="seconds"),
        "vaults": [],
        "unclaimed": [],
        "grants": [],
    }
    done: Counter = Counter()
    with _lock, _stopped(root, batch, actor, via):
        for key in list(rt.buckets):
            _land_bucket(root, key, rt.buckets.pop(key), m, done, tool=tool)
            _save_manifest(root, m)
        for (sid, uid), perm in rt.grants.items():
            prev = next((g["perm"] for g in st.grants_list(sid) if g["principal"] == uid), None)
            if prev is None or PERMS.index(prev) < PERMS.index(perm):
                # in the manifest before the store: undo skips a grant that never landed
                m["grants"].append({"space": sid, "user": uid, "perm": perm, "prev": prev})
                _save_manifest(root, m)
                _grant(st, root, sid, uid, perm, by=actor, via=via)
                done["grants"] += 1
    return batch, done


def _land_bucket(
    root: Path, key: tuple[str, str], recs: list, m: dict, done: Counter, *, tool: str
) -> None:
    """Land one destination's records, and note it in the manifest `m` and the counts `done`."""
    kind, ident = key
    if kind == "u":
        done["unclaimed"] += _put_unclaimed(root, ident, tool, m["batch"], recs)
        m["unclaimed"].append(ident)
        return
    path = spaces.ensure_personal(root, ident) if kind == "p" else spaces.space_root(root, ident)
    with _system(root):
        res = memwrite.run(Vault(path), tool, records=iter(recs), report=memrec.Report(), yes=True)
    m["vaults"].append({"vault": ident, "batch": res.batch})
    _tally(res, done)


def undo(root: Path, batch: str, actor: str = "cli", via: str = "cli") -> dict:
    """Take back one import batch: its vault writes, unclaimed lines and grants. Returns counts."""
    p = _manifest_path(root, batch)
    try:
        m = json.loads(p.read_text("utf-8"))
    except OSError, ValueError:
        raise ImportRefused(
            f"No import batch {batch}; each import run prints its batch id."
        ) from None
    st, got = Store(root), Counter()
    with _lock:
        _undo_vaults(root, m, got)
        _undo_unclaimed(root, m, batch, got)
        _undo_grants(root, st, m, got, actor=actor, via=via)
        p.unlink(missing_ok=True)
    audit.record(root, "import.undo", actor=actor, via=via, meta={"batch": batch, **got})
    return dict(got)


def _undo_vaults(root: Path, m: dict, got: Counter) -> None:
    """Undo the writer batch in each vault the manifest `m` lists."""
    for v in m.get("vaults", ()):
        key = v["vault"]
        path = (
            spaces.personal_root(root, key)
            if key.startswith("u-")
            else spaces.space_root(root, key)
        )
        if not (path / seams.MARKER).is_file():
            got["vaults_gone"] += 1  # the person or space was removed since
            continue
        try:
            with _system(root):
                memwrite.undo_batch(Vault(path), v["batch"])
            got["vaults"] += 1
        except VaultError as e:
            if e.code != "unknown_id":  # nothing of that run was written there
                raise


def _undo_unclaimed(root: Path, m: dict, batch: str, got: Counter) -> None:
    """Drop this batch's lines from each unclaimed area the manifest lists."""
    for h in m.get("unclaimed", ()):
        d = _area(root, h)
        keep = [r for r in _lines(d) if r.get("batch") != batch]
        if len(keep) == len(_lines(d)):
            continue
        got["unclaimed"] += len(_lines(d)) - len(keep)
        _keep_only(d, keep)


def _undo_grants(root: Path, st: Store, m: dict, got: Counter, *, actor: str, via: str) -> None:
    """Put each grant the batch made back to what it was, unless someone changed it since."""
    for g in m.get("grants", ()):
        now = next(
            (x["perm"] for x in st.grants_list(g["space"]) if x["principal"] == g["user"]), None
        )
        if now != g["perm"]:  # changed by someone since: leave it
            continue
        if g["prev"] is None:
            st.grants_remove(g["space"], g["user"])
            audit.record(
                root,
                "grant.remove",
                actor=actor,
                via=via,
                space=g["space"],
                meta={"user": g["user"]},
            )
        else:
            _grant(st, root, g["space"], g["user"], g["prev"], by=actor, via=via)
        got["grants"] += 1


def claim(root: Path, email: str, source_user: str, actor: str = "cli", via: str = "cli") -> dict:
    """Replay a source user's unclaimed area into the personal vault of the live user `email`
    (as guesses, through the writer), then delete it unless something failed; rows it cannot read
    stay in the area."""
    st = Store(root)
    u = st.users_by_email(email)
    if u is None or u["status"] != "active":
        raise ImportRefused("no active user has that email")
    if not _source_user_ok(source_user):
        raise ImportRefused("not a source user id")
    d = _area(root, _hid(root, source_user))
    if not d.is_dir():
        raise ImportRefused("nothing is waiting for that source user")
    by_tool: dict[str, list[memrec.Record]] = defaultdict(list)
    got: Counter = Counter()
    with _lock:
        bad = []
        for row in _lines(d):
            rec = _record_of(row)
            if rec is None or row.get("tool") not in memrec.ADAPTERS:
                got["unreadable"] += 1
                bad.append(row)  # kept for a later version or the admin, never lost silently
            else:
                by_tool[row["tool"]].append(rec)
        path = spaces.ensure_personal(root, u["id"])
        for tool, recs in by_tool.items():
            with _system(root):
                _tally(
                    memwrite.run(
                        Vault(path), tool, records=iter(recs), report=memrec.Report(), yes=True
                    ),
                    got,
                )
        if not got["failed"]:
            _keep_only(d, bad)
            if not d.exists():
                got["area_deleted"] = 1
    audit.record(root, "import.claim", actor=actor, via=via, meta=dict(got))
    return dict(got)


def drop(root: Path, source_user: str, actor: str = "cli", via: str = "cli") -> int:
    """Delete a source user's waiting unclaimed area; returns the lines dropped."""
    if not _source_user_ok(source_user):
        raise ImportRefused("not a source user id")
    d = _area(root, _hid(root, source_user))
    if not d.is_dir():
        raise ImportRefused("nothing is waiting for that source user")
    n = len(_lines(d))
    with _lock:
        shutil.rmtree(d, ignore_errors=True)
    audit.record(root, "import.unclaimed.drop", actor=actor, via=via, meta={"records": n})
    return n


def expire(root: Path, days: int) -> int:
    """Delete the unclaimed areas created more than `days` ago (the `created` stamp in their
    meta file, never the folder's mtime); an area with no readable stamp gets one now. Returns
    the number of areas deleted."""
    base, areas, lines = _imports(root) / "unclaimed", 0, 0
    if not base.is_dir():
        return 0
    cutoff = _now() - timedelta(days=days)
    with _lock:
        for d in sorted(base.iterdir()):
            if not (d.is_dir() and _HID.match(d.name)):
                continue
            made = _created(d)
            if made is None:
                _touch_meta(d, len(_lines(d)))
            elif made < cutoff:
                lines += len(_lines(d))
                shutil.rmtree(d, ignore_errors=True)
                areas += 1
    if areas:
        audit.record(
            root,
            "import.unclaimed.expire",
            actor="system",
            via="job",
            meta={"areas": areas, "records": lines, "days": days},
        )
    return areas


def team_parts(root, cfg) -> tuple[list, list]:
    """No routes (nothing serves server/imports); one daily job, not run at start."""
    from keepfold_business.server import Job

    root = Path(root).resolve()
    return [], [
        Job(
            "teamimport.unclaimed_expire",
            lambda: expire(root, config.unclaimed_days(cfg)),
            every=DAY,
            on_start=False,
        )
    ]


# ---- the CLI ------------------------------------------------------------------------------------


def _table(rows: list[dict]) -> list[str]:
    out = [f"{'key':10} {'count':>6}  {'value':30} target"]
    for r in rows[:30]:
        out.append(f"{r['key']:10} {r['count']:>6}  {r['value'][:30]:30} {r['target']}")
    if len(rows) > 30:
        out.append(f"... and {len(rows) - 30} more rows in the file.")
    return out


def cli_import(args: list[str]) -> int:
    """`keepfold business import <file> --source <tool> [--map scope-map.yaml] [--yes]`, and
    `import undo <batch>`, `import claim <email> --source-user <id>`,
    `import unclaimed drop <source user id>`. Run by the team admin on the server machine."""
    import typer

    from keepfold_business.tokens import ROOT, cli_store

    first = args[0] if args else ""
    if first == "confirm":
        return importlib.import_module("keepfold_business.teamimport_confirm").cli(args[1:])
    if first == "fetch":
        from keepfold_business import teamimport_fetch

        return teamimport_fetch.cli(args[1:])
    if first in ("undo", "claim", "unclaimed"):
        a = _subcommand_parser(first, ROOT).parse_args(args[1:])
        a.cmd = first
    else:
        a = _import_parser(ROOT).parse_args(args)
        a.cmd = None
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    root = store.root.resolve()
    op = exports.operator(root)
    who = {"actor": op.view.user_id, "via": op.principal.via}
    try:
        return _run_command(root, store, a, typer, who)
    except ImportRefused as e:
        typer.echo(f"Not imported: {e}.", err=True)
        return 1
    except (OSError, VaultError, ValueError, KeyError, TypeError) as e:  # a damaged manifest too
        typer.echo(f"Not imported: {getattr(e, 'code', None) or type(e).__name__}.", err=True)
        return 1


def _subcommand_parser(name: str, root_parent) -> argparse.ArgumentParser:
    """The arguments of `import undo`, `import claim` and `import unclaimed`."""
    ap = argparse.ArgumentParser(parents=[root_parent], prog=f"keepfold business import {name}")
    if name == "undo":
        ap.add_argument("batch", help="The batch id the import printed.")
    elif name == "claim":
        ap.add_argument("email", help="The person's email (a live user).")
        ap.add_argument("--source-user", required=True, help="The user id in the export.")
    else:
        ap.add_argument("what", choices=("drop",))
        ap.add_argument("source_user", help="The user id in the export.")
    return ap


def _import_parser(root_parent) -> argparse.ArgumentParser:
    """The arguments of `import <file> --source <tool>`."""
    ap = argparse.ArgumentParser(
        parents=[root_parent],
        prog="keepfold business import",
        description=(
            "Land another memory tool's export in the team. Without --yes it only writes "
            f"{MAP_NAME} next to the file for you to edit. Also: import undo <batch>, "
            "import claim <email> --source-user <id>, import unclaimed drop <source user id>, "
            "import confirm --space <id> (confirm a space's imported pages), "
            "import fetch --from <tool> --namespace <ns> --out <folder>."
        ),
    )
    ap.add_argument("file", type=Path)
    ap.add_argument("--source", required=True, help=f"The tool: {', '.join(memrec.ADAPTERS)}.")
    ap.add_argument("--map", type=Path, help="The edited scope map.")
    ap.add_argument("--yes", action="store_true", help="Land the records (needs --map).")
    ap.add_argument(
        "--client",
        help="With --source tally or gst: name the client's space "
        "(default: Tally's company, a return's GSTIN).",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="With --source tally or gst: count, write nothing.",
    )
    return ap


def _run_command(root: Path, store, a, typer, who: dict) -> int:
    """Run the parsed import command `a`; returns the exit code."""
    if a.cmd == "undo":
        got = undo(root, a.batch, **who)
        typer.echo(
            f"Undid batch {a.batch}: "
            + (
                ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(got.items()))
                or "nothing left"
            )
        )
    elif a.cmd == "claim":
        got = claim(root, a.email, a.source_user, **who)
        typer.echo(
            "Gave the waiting lines to that person: "
            + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(got.items()))
        )
        return int(bool(got.get("failed")))
    elif a.cmd == "unclaimed":
        typer.echo(f"Dropped {drop(root, a.source_user, **who)} waiting lines.")
    elif a.source in ("tally", "gst"):
        return _clients(root, store, a, typer, who)
    else:
        return _report(run_import(root, a.source, a.file, a.map, a.yes, **who), a, typer)
    return 0


def _clients(root: Path, store, a, typer, who: dict) -> int:
    """`--source tally|gst`: one space per client (spaces.import_clients), no scope map."""
    from keepfold import importers

    srcs = (importers.tally_sources if a.source == "tally" else importers.gst_sources)(
        a.file, a.client
    )
    for slug, r in spaces.import_clients(root, store, srcs, dry_run=a.dry_run, **who).items():
        typer.echo(
            f"{spaces.CLIENT_PREFIX}{slug}: {r['imported']} new, {r['updated']} updated, "
            f"{r['duplicate']} already there, {sum(r['reasons'].values())} skipped"
            + (" (dry run: nothing written)" if a.dry_run else "")
        )
    return 0


def _report(r: dict, a, typer) -> int:
    if r["mode"] == "map":
        typer.echo(f"Read {r['read']} records ({r['reader_skipped']} the reader skipped).")
        for line in _table(r["rows"]):
            typer.echo(line)
        if r["over_rows"]:
            typer.echo(f"{r['over_rows']} more values were not listed; they use their default.")
        typer.echo(
            f"Wrote {r['path']}. Edit the targets, then run:\n  keepfold business import "
            f"{a.file} --source {a.source} --map {r['path']} --yes"
        )
        return 0
    n = r["n"]
    typer.echo(
        f"{'Plan' if r['mode'] == 'plan' else 'Run'}: read {r['read']}; "
        + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in sorted(n.items()))
    )
    for email, c in r["no_account"].most_common(10):
        typer.echo(
            f"  no account for {email} ({c} records): map them to unclaimed:<source user id>"
        )
    if r["mode"] == "plan":
        typer.echo("Nothing was written. Add --yes to land it.")
        return 0
    typer.echo("Landed: " + ", ".join(f"{v} {k}" for k, v in sorted(r["done"].items())))
    typer.echo(f"Batch {r['batch']}: undo it with `keepfold business import undo {r['batch']}`.")
    return int(bool(r["done"].get("failed")))
