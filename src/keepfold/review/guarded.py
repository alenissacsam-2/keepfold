"""The lines an AI app may be served that need the owner's eye: instruction-like or invisible text
(`unsafe_lines`), and lines on me/core, me/setup and the teaching contract that Keepfold did not
write (`outside_lines`, against the baseline `record_baseline` takes). `guard` fails closed when
the baseline is lost."""

from __future__ import annotations

import hashlib
import json

from keepfold import claims, vault_format

from . import changes, limits

__all__ = (
    "unsafe_lines",
    "_by_app",
    "GUARDED",
    "OUTSIDE",
    "GUARD_FILE",
    "line_hash",
    "line_key",
    "guarded_lines",
    "_baseline",
    "logged_baseline",
    "guard",
    "outside_lines",
    "record_baseline",
)


def unsafe_lines(vault, events) -> list[dict]:
    """G6: the live claim lines (private pages too) whose text or section claims.unsafe flags
    and Keep has not kept, as {key, page, id, section, text (raw), what}. Keep is a `dismiss`
    change on id `unsafe` holding the key's hash (`dismissed`); the key hashes the page and the
    exact line, so a line edited since is checked again.
    G5b-6: also a line whose text or section claims.command flags, when an AI app wrote it
    (tier agent or exposed, or confirmed by a yes other than the owner's click or tag); its row
    has `command: True`. The tier fold runs only when such a line is found."""
    events = list(events)
    voided, kept = changes._voided(events), set()
    for e in events:
        c = changes._payload(e).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and c.get("tool") == "dismiss"
            and c.get("id") == "unsafe"
            and e.get("id") not in voided
        ):
            kept.add(c.get("hash"))
    out, sections = [], {}
    for r in claims.rows(vault):
        if r["status"] != "live":
            continue
        what = claims.unsafe(r["text"], r["page"]) or claims.unsafe(r["section"], r["page"])
        if not what and r["section"] not in sections:
            sections[r["section"]] = claims.command(r["section"])
        cmd = None if what else claims.command(r["text"]) or sections[r["section"]]
        if not (what or cmd):
            continue
        key = hashlib.sha256(f"{r['page']}\n{r['section']}\n{r['text']}".encode()).hexdigest()[:16]
        if changes.text_hash(key) not in kept:
            out.append(
                {
                    "key": key,
                    "page": r["page"],
                    "id": r["id"],
                    "section": r["section"],
                    "text": r["text"],
                    "what": what or cmd,
                    **({"command": True} if cmd else {}),
                }
            )
    if any(x.get("command") for x in out):
        by = {(t["page"], t["id"]): t for t in claims.tiers(vault, events)}
        out = [x for x in out if not x.get("command") or _by_app(by.get((x["page"], x["id"])))]
    return out


def _by_app(t: dict | None) -> bool:
    """G5b-6: a claims.tiers row an AI app wrote: not the owner's (a click or a //pref or
    //fact tag), nor a typed or legacy line."""
    return bool(t) and (
        t["tier"] in limits.INFERRED
        or (t["tier"] == "confirmed" and t["confirm"] not in ("clicked", "tagged"))
    )


# R5a: the pages every AI app takes as standing orders. A line on them that Keepfold did not write
# and the owner did not keep is "changed outside Keepfold" and is not served until Keep.
GUARDED = ("core", "setup", "teaching-contract")
OUTSIDE = "outside"  # the card's type and its Keep's `dismiss` id
GUARD_FILE = ".keepfold/guard-baseline.json"  # the guarded lines present at the upgrade


def line_hash(line: str) -> str:
    """R5a: a guarded line's mark: the line without its claim id, whitespace collapsed; case
    and `(confirmed …)`-style markers count, so any edit makes a new line."""
    return hashlib.sha256(" ".join(claims.strip_id(line).split()).encode()).hexdigest()[:16]


def line_key(page: str, line: str) -> str:
    """R5a: a guarded line's card key, also its mark in prime.held's set."""
    return f"{page}:{line_hash(line)}"


def guarded_lines(vault) -> list[dict]:
    """R5a: every line an AI app may be served from the GUARDED pages, as {page, section,
    line, id (a claim row's, else None), key}: on me/core and me/setup the non-blank lines of
    each `## ` section but Past and Not me, its heading included (keepfold_context serves a
    section's other lines too); on the contract every non-blank line, front matter too."""
    out = []
    for page in GUARDED:
        p = vault.root / "me" / f"{page}.md"
        text = p.read_bytes().decode("utf-8") if p.is_file() else ""
        claim = page in claims.PAGES
        ids = {r["line_no"]: r["id"] for r in claims.parse(page, text)} if claim else {}
        section = None
        for no, ln in enumerate(text.splitlines()):
            if claim and (m := claims._H2.match(ln)):
                section = m.group(1)
            if not ln.strip() or claim and (section is None or section.lower() in claims.RESERVED):
                continue
            out.append(
                {
                    "page": page,
                    "section": section,
                    "line": ln.rstrip(),
                    "id": ids.get(no),
                    "key": line_key(page, ln),
                }
            )
    return out


def _baseline(vault) -> dict | None:
    """R5a: GUARD_FILE's {page: line hashes}, None when it is missing or unreadable."""
    try:
        got = json.loads((vault.root / GUARD_FILE).read_bytes())
    except OSError, ValueError:
        return None
    return (
        got.get("lines") if isinstance(got, dict) and isinstance(got.get("lines"), dict) else None
    )


def logged_baseline(events) -> dict | None:
    """The baseline's copy in the log (format step 0006, keepfold.migrations): the newest
    `change` event with payload note `guard_baseline`, its {page: line hashes}; else None."""
    for e in reversed(list(events)):
        p = changes._payload(e) if e.get("kind") == "change" else {}
        if p.get("note") == "guard_baseline" and isinstance(p.get("lines"), dict):
            return p["lines"]
    return None


def guard(vault, events) -> tuple[dict | None, set]:
    """R5a: ({page: line hashes Keepfold wrote or found at the baseline}, None before the
    baseline is taken; the hashes of the kept card keys). Written: an unvoided change on a
    GUARDED page listing its `lines` (keepfold_patch), or a retire's `kept` line it stamped with
    `(since …)` (R13a); kept: a `dismiss` change on id OUTSIDE. The baseline is GUARD_FILE, else
    its copy in the log; with both gone from a vault whose format step 0006 ran, it is empty, so
    every line Keepfold did not write counts as changed outside (D7 §2.7: fails closed)."""
    events = list(events)
    base = _baseline(vault)
    if base is None:
        base = logged_baseline(events)
    if base is None and "0006-baselines" in vault_format.applied_ids(
        vault_format.state(vault.root).stamp
    ):
        base = {}
    voided, ok, kept = changes._voided(events), {p: set() for p in GUARDED}, set()
    for e in events:
        c = changes._payload(e).get("change") if e.get("kind") == "change" else None
        if not isinstance(c, dict) or e.get("id") in voided:
            continue
        if c.get("id") in GUARDED and isinstance(c.get("lines"), list):
            ok[c["id"]].update(h for h in c["lines"] if isinstance(h, str))
        elif c.get("tool") == "dismiss" and c.get("id") == OUTSIDE:
            kept.add(c.get("hash"))
        k = c.get("kept")  # R13a: the line a retire stamped `(since …)`, as Keepfold wrote it
        if isinstance(k, dict) and k.get("page") in GUARDED and isinstance(k.get("line"), str):
            ok[k["page"]].add(k["line"])
    if base is None:
        return None, kept
    for p in GUARDED:
        if isinstance(got := base.get(p), list):
            ok[p].update(h for h in got if isinstance(h, str))
    return ok, kept


def outside_lines(vault, events) -> list[dict]:
    """R5a: the `guarded_lines` changed outside Keepfold: neither written by Keepfold, present at
    the baseline nor kept; [] before the baseline is taken. A removed line needs no guard."""
    ok, kept = guard(vault, events)
    if ok is None:
        return []
    return [
        x
        for x in guarded_lines(vault)
        if line_hash(x["line"]) not in ok[x["page"]] and changes.text_hash(x["key"]) not in kept
    ]


def record_baseline(vault) -> bool:
    """R5a, first run: with no GUARD_FILE yet, every guarded line present now is written there
    as Keepfold's own (through keepfold.vault, under its lock), so nothing the owner has on upgrade
    is withheld. A cache file, as the X-ray's, never a note; True when it wrote one. Run once by
    format step 0006 (keepfold.migrations), which also copies it into the log; prime and Review
    no longer take it lazily."""
    path = vault.root / GUARD_FILE
    if path.is_file() or not vault_format.writable(vault.root):  # D7 §2.6: taken when writable
        return False
    with vault.lock():
        if path.is_file():  # another process took it meanwhile
            return False
        lines: dict[str, set[str]] = {p: set() for p in GUARDED}
        for x in guarded_lines(vault):
            lines[x["page"]].add(line_hash(x["line"]))
        vault.write_text(path, json.dumps({"lines": {p: sorted(h) for p, h in lines.items()}}))
    return True
