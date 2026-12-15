"""R58 T8d: the read-only walk reads the store in bulk (one query a kind, the stat from the
directory listing). Over a small generated vault of fresh, edited-outside, private, unconfirmed,
time-of-day, new and removed pages, the bulk walk gives the notes of the old per-page lookup
(one point query a page) and, as plain values, of the file walk: ids, kinds, paths, fields,
bodies and their order."""

import itertools
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import index_ro, index_store
from keepfold import vault as vault_mod
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.index_cols import plain
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

KINDS = {"note": "notes", "resource": "resources", "loop": "loops", "concept": "concepts"}
VARIANTS = (
    "fresh",
    "edited",
    "private",
    "unconfirmed",
    "timeofday",
    "new",
    "removed",
    "same_size_edit",
)
_N = itertools.count()


def per_page_lookup(root: Path, con):
    """The lookup before T8d: one point query a page, the stat checked against its row."""

    def look(path: Path, kind: str, stat):
        r = con.execute(
            "SELECT mtime_ns, size, kind, id, state, confirmed, fields, body FROM "
            "pages WHERE rel = ?",
            (path.relative_to(root).as_posix(),),
        ).fetchone()
        if (
            r is None
            or (r[0], r[1]) != tuple(stat)
            or r[2] != kind
            or r[3] != path.stem
            or r[4] != 0
            or r[5] != 1
            or vault_mod._TIMESTAMP_RE.search(r[6])
        ):
            return None
        fields = json.loads(r[6])
        return (
            vault_mod.Note(path, kind, path.stem, fields, r[7] or "")
            if isinstance(fields, dict)
            else None
        )

    return look


def text(i: int, kind: str, variant: str, rev: int = 0) -> str:
    extra = {"private": "private: true\n", "timeofday": "due: 2026-12-21 09:30:00\n"}.get(
        variant, "due: 2026-12-21\n"
    )
    return (
        f'---\nid: p{i}\ntitle: "Page {i}"\nkind: {kind}\nsummary: "rev {rev}"\n{extra}'
        f"tags: [a, b]\n---\n# Page {i}\n\nSee [[p{i + 1}]]. rev {rev}\n"
    )


def put(p: Path, body: str, age: int = 3600) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8", newline="\n")
    t = time.time() - age
    os.utime(p, (t, t))


def rows(it):
    return [
        (n.id, n.kind, n.path, n.body, json.dumps(plain(n.fields), sort_keys=True, default=repr))
        for n in it
    ]


def raw(it):  # the values as they come: the stored JSON of two store walks is the same
    return [
        (n.id, n.kind, n.path, n.body, json.dumps(n.fields, sort_keys=True, default=repr))
        for n in it
    ]


pages = st.lists(
    st.tuples(st.sampled_from(sorted(KINDS)), st.sampled_from(VARIANTS)), min_size=1, max_size=14
)


@settings(max_examples=20, deadline=None, suppress_health_check=list(HealthCheck))
@given(pages)
def test_bulk_walk_is_the_per_page_walk_and_the_file_walk(tmp_path_factory, spec):
    base = tmp_path_factory.getbasetemp() / "bulk-base"
    if not base.exists():
        base.mkdir()
        (base / ".keepfold").mkdir()
    root = tmp_path_factory.getbasetemp() / f"bulk-{next(_N)}"
    shutil.copytree(base, root)
    later = []
    for i, (kind, variant) in enumerate(spec):
        p = root / KINDS[kind] / f"p{i}.md"
        if variant != "new":
            put(p, text(i, kind, variant))
        later.append((p, i, kind, variant))
    v = Vault(root)
    Index(v, Catalog.load(v))  # the store, as a server run leaves it
    index_store.release_root(root)
    con = sqlite3.connect(root / ".keepfold" / "index.db")
    for p, i, kind, variant in later:  # then what happens behind the store's back
        if variant == "edited":
            put(p, text(i, kind, variant, 1), age=7200)  # another size and mtime
        elif variant == "same_size_edit":
            old = p.stat()
            p.write_text(
                p.read_text(encoding="utf-8").replace("rev 0", "rev 9"),
                encoding="utf-8",
                newline="\n",
            )
            os.utime(p, ns=(old.st_atime_ns, old.st_mtime_ns + 1000))  # the size is kept
        elif variant == "new":
            put(p, text(i, kind, variant))
        elif variant == "removed":
            p.unlink()
        elif variant == "unconfirmed":
            con.execute("UPDATE pages SET confirmed = 0 WHERE id = ?", (f"p{i}",))
    con.commit()
    con.close()

    for kind in (None, "note", "loop"):
        vault_mod._PARSED.clear()
        bulk = raw(Vault(root).iter_notes(kind, readonly=True))
        vault_mod._PARSED.clear()
        ro = index_ro.connect(root)
        old = raw(Vault(root).iter_notes(kind, snap=per_page_lookup(root, ro)))
        ro.close()
        vault_mod._PARSED.clear()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(index_ro, "connect", lambda root: None)
            files = rows(Vault(root).iter_notes(kind, readonly=True))
        vault_mod._PARSED.clear()
        assert bulk == old
        assert rows(Vault(root).iter_notes(kind, readonly=True)) == files
        # the dashboard's way: the parse cache seeded from the store (a key with no inode)
        vault_mod._PARSED.clear()
        for r in index_ro.pages(root):
            if r.kind in Vault.KIND_DIRS and r.kind != "browse":
                vault_mod._PARSED[root.resolve() / r.rel] = ((r.mtime_ns, r.size), r.fields, r.body)
        seeded = rows(Vault(root).iter_notes(kind, readonly=True))
        vault_mod._PARSED.clear()
        assert seeded == files
    want = sorted(f.name[:-3] for f in (root / "notes").glob("*.md"))
    assert [n.id for n in Vault(root).iter_notes("note", readonly=True)] == want


def test_lint_and_worth_a_look_take_the_notes_of_one_walk(root_plain):
    from keepfold import lint

    v = Vault(root_plain)
    for i in range(8):
        put(root_plain / "notes" / f"q{i}.md", text(i, "note", "fresh"))
    notes = list(vault_mod.read_notes(v))
    assert lint.lint_report(v, notes=notes) == lint.lint_report(v)
    assert lint.worth_a_look(v, "2026-12-11", events=[], notes=notes) == lint.worth_a_look(
        v, "2026-12-11", events=[]
    )
