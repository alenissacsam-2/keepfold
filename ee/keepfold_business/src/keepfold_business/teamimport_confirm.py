"""A steward confirms imported team knowledge in bulk, and can take it back.

`keepfold business import confirm --space <id> [--batch <id>] [--filter <tag>] [--yes]` and
`import confirm undo <confirm id> [--space <id>]`.

An import lands pages through the core writer as `add` change events, so the fold
`origin.ai_pages` marks them AI. A confirm appends one `change` event per page with tool
`confirm` (outside `origin.AI_TOOLS`), which clears the mark by that same fold. Nothing else is
stored about a confirm: its id is in its events' payload, and undo finds them there and voids them.

- Only a steward of a live shared space (`exports.steward_of`, from team.db) may preview, confirm
  or undo; the command takes a space id and refuses a personal vault, a deleted or unknown space,
  and the unclaimed area (which is no space). It fails closed.
- Never confirmed: a held page (private or status held), a `me/` page, a person page, a page whose
  text the personal-info screen of the import holds (a health, HR or family word near a name).
- `--batch` takes the writer's batch id, or the team batch id an import printed (its manifest names
  the writer's batch for this space). `--filter` keeps the pages with that tag.
- The preview writes nothing. The audit holds counts only: no page id, no text, no tag.

shortcut: the contradiction count compares every selected page with every other readable page of
the space, stopping at MAX_PAIRS comparisons (the count is then a lower bound); bucket pages by
their fact bag if a space ever grows past a few thousand pages."""

from __future__ import annotations

import argparse
import json
import re
import threading
from collections import Counter
from contextlib import suppress
from pathlib import Path

from keepfold import memwrite, origin, review, seams
from keepfold.events import EventLog, live, void_event
from keepfold.vault import Vault, VaultError, is_private
from keepfold_business import audit, exports, spaces, teamimport
from keepfold_business.store import Store

MAX_PAIRS = 2_000_000
SAMPLES, SAMPLE_WORDS = 5, 8
_lock = threading.Lock()
_HEAD = re.compile(r"^(#{1,6}\s|Source:)")


class ConfirmRefused(ValueError):
    """What the command refuses; the message is safe to print (no page text)."""


def _gate(root: Path, sid: str, view) -> Path:
    """The space's vault path, or a refusal: a live shared space, and `view` its steward."""
    st = Store(root)
    sp = st.spaces_get(sid) if isinstance(sid, str) and sid else None
    path = spaces.space_root(root, sid) if sp else None
    if not (sp and not sp["deleted_at"] and (path / seams.MARKER).is_file()):
        raise ConfirmRefused("not a live shared space")
    if not exports.steward_of(root, view, sid):
        raise ConfirmRefused("only a steward of that space may confirm its pages")
    return path


def _text(note) -> str:
    return " ".join(
        ln.strip() for ln in note.body.splitlines() if ln.strip() and not _HEAD.match(ln.strip())
    )


def _printable(s: str) -> str:
    return "".join(c for c in s if c.isprintable())


def _batches(root: Path, sid: str, batch: str) -> set[str]:
    """The writer batches `batch` names in space `sid`: a team batch id's manifest says which,
    any other id is a writer batch as it is."""
    try:
        m = json.loads(teamimport._manifest_path(root, batch).read_text("utf-8"))
    except teamimport.ImportRefused, OSError, ValueError:
        return {batch}
    vs = m.get("vaults") if isinstance(m, dict) else None
    if not (isinstance(vs, list) and all(isinstance(v, dict) for v in vs)):
        raise ConfirmRefused("that import's manifest cannot be read")
    return {v["batch"] for v in vs if v.get("vault") == sid and isinstance(v.get("batch"), str)}


def _plan(root: Path, sid: str, view, batch: str | None, tag: str | None) -> dict:
    """What a confirm of `sid` would do: the pages it would confirm (`ids`, `kinds`, `samples`)
    and the counts of those held, skipped and contradicting a live page. Writes nothing."""
    path = _gate(root, sid, view)
    for what, v in (("--batch", batch), ("--filter", tag)):
        if v is not None and not (isinstance(v, str) and 0 < len(v) <= 200):
            raise ConfirmRefused(f"{what} needs a short text")
    names = teamimport.Router(root, Store(root), {}).names
    with teamimport._system(root):
        ai, via_batch, notes = _read_space(Vault(path))
    want = _batches(root, sid, batch) if batch else None
    picked, held, skipped = _select(notes, ai, via_batch, want=want, tag=tag, names=names)
    return {
        "pages": len(picked),
        "held": held,
        "skipped": skipped,
        "contradictions": _contradictions(notes, {n.id for n in picked}),
        "ids": [n.id for n in picked],
        "kinds": {n.id: n.kind for n in picked},
        "samples": [
            _printable(" ".join(_text(n).split()[:SAMPLE_WORDS])) for n in picked[:SAMPLES]
        ],
    }


def _read_space(vault: Vault) -> tuple[set[str], dict[str, str | None], dict]:
    """(the ids of the AI-marked pages, each one's writer batch, every note by id) of a space."""
    events = list(EventLog(vault).iter_events())
    ai = origin.ai_pages(events)
    via_batch: dict[str, str | None] = {}
    for e in live(events):
        c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and c.get("tool") in origin.AI_TOOLS
            and isinstance(c.get("id"), str)
        ):
            via_batch[c["id"]] = c.get("batch")
    return ai, via_batch, {n.id: n for n in vault.iter_notes()}


def _select(
    notes: dict, ai: set[str], via_batch: dict, *, want: set[str] | None, tag: str | None, names
) -> tuple[list, int, int]:
    """(the AI pages to confirm, how many are held back, how many are left out): `want` limits
    them to those written by these batches, `tag` to those with the tag."""
    picked: list = []
    held = skipped = 0
    for pid in sorted(ai & notes.keys()):
        n = notes[pid]
        if (want is not None and via_batch.get(pid) not in want) or (
            tag is not None and tag not in (n.fields.get("tags") or ())
        ):
            continue
        if n.kind in ("me", "person") or teamimport.screen(
            "\n".join((n.body, str(n.fields.get("title") or ""))), names
        ):
            skipped += 1
        elif is_private(n) or str(n.fields.get("status")) == "held":
            held += 1
        else:
            picked.append(n)
    return picked, held, skipped


def _contradictions(notes: dict, ids: set[str]) -> int:
    """How many pairs (a page of `ids`, any readable page of the space) say opposite things,
    counting at most MAX_PAIRS comparisons."""
    texts = {
        i: _text(n)
        for i, n in notes.items()
        if n.kind not in ("me", "person") and not is_private(n)
    }
    pairs, seen = set(), 0
    for i in sorted(ids):
        if seen >= MAX_PAIRS:
            break
        for j, t in texts.items():
            seen += 1
            if seen > MAX_PAIRS:
                break
            if j != i and review.opposed(texts[i], t):
                pairs.add(frozenset((i, j)))
    return len(pairs)


def preview(
    root: Path, sid: str, view, *, batch: str | None = None, tag: str | None = None
) -> dict:
    """What a confirm would do, writing nothing: {pages, held, skipped, contradictions, samples}."""
    p = _plan(Path(root), sid, view, batch, tag)
    return {k: p[k] for k in ("pages", "held", "skipped", "contradictions", "samples")}


def confirm(
    root: Path,
    sid: str,
    view,
    *,
    batch: str | None = None,
    tag: str | None = None,
    via: str = "cli",
) -> dict:
    """One `confirm` change event per page. Returns the counts and the confirm id (None when
    nothing was left to confirm)."""
    root = Path(root)
    with _lock:  # planned under the lock, so a confirm in this process never acts on a stale plan
        p = _plan(root, sid, view, batch, tag)
        out = {k: p[k] for k in ("pages", "held", "skipped", "contradictions")}
        out.update(confirm=None, confirmed=0)
        if not p["ids"]:
            return out
        cid, done = memwrite.mint_batch(), 0
        hint = f"undo it with: keepfold business import confirm undo {cid} --space {sid}"
        try:
            for _ in _append_confirms(root, sid, p, cid):
                done += 1
        except (VaultError, OSError, ValueError) as e:
            _record_failed(root, view, via, sid, done)
            raise ConfirmRefused(
                f"stopped part way ({getattr(e, 'code', None) or type(e).__name__}"
                f"); {done} pages confirmed; {hint}"
            ) from e
    out.update(confirm=cid, confirmed=done)
    try:
        audit.record(
            root,
            "import.confirm",
            actor=view.user_id,
            via=via,
            space=sid,
            meta={k: out[k] for k in ("confirmed", "held", "skipped", "contradictions")},
        )
    except (OSError, ValueError) as e:
        raise ConfirmRefused(
            f"{done} pages confirmed but the audit record failed ({type(e).__name__}); {hint}"
        ) from e
    return out


def _append_confirms(root: Path, sid: str, p: dict, cid: str):
    """Append the `confirm` change event of each page in plan `p`; yields after each one."""
    with teamimport._system(root):
        log = EventLog(Vault(spaces.space_root(root, sid)))
        for pid in p["ids"]:
            log.append(
                session="cli",
                kind="change",
                source="self",
                key=f"confirm:{cid}:{pid}",
                fields={
                    "payload": {
                        "note": "confirmed",
                        "change": {
                            "tool": "confirm",
                            "id": pid,
                            "kind": p["kinds"][pid],
                            "op": "confirm",
                            "target": None,
                            "batch": cid,
                            "producer": "business:import.confirm",
                        },
                    }
                },
            )
            yield


def _record_failed(root: Path, view, via: str, sid: str, done: int) -> None:
    """Audit a confirm that stopped part way after `done` pages. Best effort: the undo hint in the
    error matters more than this record."""
    with suppress(OSError, ValueError):
        audit.record(
            root,
            "import.confirm",
            actor=view.user_id,
            via=via,
            space=sid,
            result="failed",
            meta={"confirmed": done},
        )


def undo(root: Path, sid: str, view, cid: str, via: str = "cli") -> dict:
    """Void the events of confirm `cid` in space `sid`; the AI mark comes back. A second call
    finds nothing. `undo.undo_receipt` is not used: it keeps a `change` event that did not add a
    page ("an edit"), so a confirm is voided directly, as it voids any other logged entry."""
    root = Path(root)
    path = _gate(root, sid, view)
    with _lock, teamimport._system(root):
        log = EventLog(Vault(path))
        ids = [
            e["id"]
            for e in live(log.iter_events())
            if e.get("kind") == "change"
            and isinstance((c := (e.get("payload") or {}).get("change")), dict)
            and c.get("tool") == "confirm"
            and c.get("batch") == cid
        ]
        done = 0
        try:
            for i in ids:
                void_event(log, session="cli", event_id=i, reason="confirm undo", source="self")
                done += 1
        except VaultError, OSError, ValueError:
            audit.record(
                root,
                "import.confirm.undo",
                actor=view.user_id,
                via=via,
                space=sid,
                result="failed",
                meta={"undone": done},
            )
            raise
    out = {"undone": len(ids)}
    audit.record(root, "import.confirm.undo", actor=view.user_id, via=via, space=sid, meta=out)
    return out


# ---- the CLI ------------------------------------------------------------------------------------


def _parse(args: list[str], root_parent) -> argparse.Namespace:
    """The arguments of `import confirm` or, when `args` starts with `undo`, `confirm undo`."""
    prog = "keepfold business import confirm"
    if args[:1] == ["undo"]:
        ap = argparse.ArgumentParser(parents=[root_parent], prog=f"{prog} undo")
        ap.add_argument("confirm_id", help="The confirm id the confirm printed.")
        ap.add_argument("--space", help="The space (default: every space you steward).")
        return ap.parse_args(args[1:])
    ap = argparse.ArgumentParser(
        parents=[root_parent],
        prog=prog,
        description=(
            "Confirm a shared space's imported pages in bulk, so they stop being marked as "
            "AI-written. Without --yes it only previews. Held pages, pages about a person, me/ "
            "and person pages are never confirmed. Undo: import confirm undo <confirm id>."
        ),
    )
    ap.add_argument("--space", required=True, help="The shared space id.")
    ap.add_argument("--batch", help="Only the pages of this import batch.")
    ap.add_argument("--filter", dest="tag", help="Only the pages with this tag.")
    ap.add_argument("--yes", action="store_true", help="Confirm them (else a preview).")
    return ap.parse_args(args)


def _cli_undo(root: Path, store, op, a, *, who: dict, typer) -> None:
    """`import confirm undo`: void the confirm in the named space, or in every space the operator
    stewards."""
    sids = (
        [a.space]
        if a.space
        else [s["id"] for s in store.spaces_list() if exports.steward_of(root, op.view, s["id"])]
    )
    if not sids:
        raise ConfirmRefused("only a steward of that space may confirm its pages")
    got = Counter()
    for sid in sids:
        got.update(undo(root, sid, op.view, a.confirm_id, **who))
    typer.echo(
        f"Undid confirm {a.confirm_id}: "
        + (f"{got['undone']} pages marked as AI again" if got["undone"] else "nothing left")
        + "."
    )


def _cli_preview(root: Path, op, a, typer) -> None:
    """`import confirm` without --yes: say what a confirm would do."""
    p = preview(root, a.space, op.view, batch=a.batch, tag=a.tag)
    typer.echo(
        f"Would confirm {p['pages']} pages; {p['held']} held pages and "
        f"{p['skipped']} about a person, me/ or person pages left out; "
        f"{p['contradictions']} contradictions with live pages."
    )
    for s in p["samples"]:
        typer.echo(f"  {s}")
    typer.echo("Nothing was written. Add --yes to confirm.")


def _cli_confirm(root: Path, op, a, who: dict, typer) -> None:
    """`import confirm --yes`: confirm the pages and print the undo command."""
    r = confirm(root, a.space, op.view, batch=a.batch, tag=a.tag, **who)
    if r["confirm"] is None:
        typer.echo("Nothing to confirm.")
    else:
        typer.echo(
            f"Confirm {r['confirm']}: {r['confirmed']} pages confirmed; undo it "
            f"with `keepfold business import confirm undo {r['confirm']}`."
        )


def cli(args: list[str]) -> int:
    """`import confirm --space <id> [--batch B] [--filter TAG] [--yes]`, `import confirm undo
    <confirm id> [--space <id>]`. Run by the team operator on the server machine."""
    import typer

    from keepfold_business.tokens import ROOT, cli_store

    a = _parse(args, ROOT)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    root = store.root.resolve()
    op = exports.operator(root)
    who = {"via": op.principal.via}
    try:
        if "confirm_id" in vars(a):
            _cli_undo(root, store, op, a, who=who, typer=typer)
        elif not a.yes:
            _cli_preview(root, op, a, typer)
        else:
            _cli_confirm(root, op, a, who, typer)
    except ConfirmRefused as e:
        typer.echo(f"Not confirmed: {e}.", err=True)
        return 1
    except (OSError, VaultError, ValueError, KeyError, TypeError) as e:
        typer.echo(f"Not confirmed: {getattr(e, 'code', None) or type(e).__name__}.", err=True)
        return 1
    return 0
