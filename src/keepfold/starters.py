"""Starter packs: a few pages and a study plan a fresh vault can add in one click.

Each pack is a folder in assets/starters: `pack.md` (title, summary) and one file per page
(`kind`, `title`, `summary` above a `---` line, then the body). The pack's own text, no link
or image. `listing` is the preview and writes nothing. `add` creates each page through
`vault.create_note`, stamped `starter: <pack>`, and never overwrites a page. `remove` deletes
only the pages that still carry that stamp and the packaged text, so a page the owner edited
or ticked stays.
"""

from __future__ import annotations

import re
from pathlib import Path

from keepfold.vault import ID_RE, Vault, VaultError

DIR = Path(__file__).parent / "assets" / "starters"
MARK = "starter"
_OUTLINE = re.compile(r"^## (.+?)\s*$", re.MULTILINE)


def _read(path: Path) -> tuple[dict[str, str], str]:
    """(the `key: value` lines above the `---` line, the body below it) of a pack file."""
    head, _, body = path.read_text(encoding="utf-8").partition("\n---\n")
    fields = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
    return fields, body.lstrip("\n")


def packs() -> dict[str, dict]:
    """{pack id: {title, summary, pages: [{id, kind, title, summary, body}]}}, in folder order."""
    out = {}
    for folder in sorted(p for p in DIR.iterdir() if p.is_dir()):
        meta, _ = _read(folder / "pack.md")
        pages = []
        for f in sorted(folder.glob("*.md")):
            if f.name != "pack.md":
                fields, body = _read(f)
                pages.append({"id": f.stem, **fields, "body": body})
        out[folder.name] = {"title": meta["title"], "summary": meta["summary"], "pages": pages}
    return out


def _stamped(v: Vault, pack: str, page: dict):
    """The vault's note for a pack page when it carries this pack's stamp, else None."""
    if not v.path_for(page["kind"], page["id"]).is_file():
        return None
    note = v.read(page["kind"], page["id"])
    return note if note.fields.get(MARK) == pack else None


def listing(v: Vault) -> list[dict]:
    """The preview of every pack: its pages with their headings, and whether it was added.
    Reads only; nothing is written."""
    return [
        {
            "id": pid,
            "title": p["title"],
            "summary": p["summary"],
            "added": any(_stamped(v, pid, pg) for pg in p["pages"]),
            "pages": [
                {
                    "id": pg["id"],
                    "kind": pg["kind"],
                    "title": pg["title"],
                    "summary": pg["summary"],
                    "outline": _OUTLINE.findall(pg["body"]),
                }
                for pg in p["pages"]
            ],
        }
        for pid, p in packs().items()
    ]


def _pack(pack_id) -> dict:
    found = packs().get(pack_id) if isinstance(pack_id, str) and ID_RE.fullmatch(pack_id) else None
    if found is None:
        raise ValueError("That starter pack does not exist.")
    return found


def add(v: Vault, pack_id) -> dict:
    """Create the pack's pages that are not there yet. {added: ids, skipped: ids already taken}."""
    pack, added, skipped = _pack(pack_id), [], []
    for pg in pack["pages"]:
        fields = {k: pg[k] for k in ("kind", "title", "summary")}
        fields |= {"status": "active"} if pg["kind"] == "track" else {}
        try:
            v.create_note(pg["kind"], pg["id"], {**fields, MARK: pack_id}, pg["body"])
        except VaultError as e:
            if "already" not in str(e):
                raise
            skipped.append(pg["id"])
        else:
            added.append(pg["id"])
    return {"added": added, "skipped": skipped}


def remove(v: Vault, pack_id) -> dict:
    """Delete the pack's pages that still hold the packaged text. {removed: ids, kept: ids the
    owner changed}; a page that is gone or not the pack's is not listed."""
    pack, removed, kept = _pack(pack_id), [], []
    for pg in pack["pages"]:
        note = _stamped(v, pack_id, pg)
        if note is None:
            continue
        if note.body.strip() == pg["body"].strip():
            v.remove(v.path_for(pg["kind"], pg["id"]))
            removed.append(pg["id"])
        else:
            kept.append(pg["id"])
    return {"removed": removed, "kept": kept}
