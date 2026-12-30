"""The steward queue: an AI app's write to a shared space is
a proposal kept in that space's vault until a steward approves or rejects it.

On disk, in the space's vault: `.keepfold/queue/<queue id>.json` (the call, who proposed it, a
"looks like" hint), written through `vault.write_text`, and two events with no text: a `log` event
`queued` (tool, target page, page kind) and, when it closes, `queue_done` (result, the steward, the
write events an approval made). The queue id is the `queued` event's id. Pending text lives only in
that JSON file: it is under `.keepfold/`, so no index, snapshot or vector reads it; approve and
reject both delete it, so a rejected proposal's text is gone (the vault's other stores never held
it).

- `propose`: needs `write` on the space; refuses other tools and kinds, secrets, oversize and a
  proposer's 26th open proposal; says which existing pages the title looks like.
- ID numbers: Aadhaar, PAN, passport, card, CNIC, NIK and Bangladesh NID (`keepfold.idmask`) are
  replaced by a note ("[PAN removed: shared space]") before anything is stored: in a proposal's
  text, in a steward's edits and reason, and again at approval (a record queued before this rule).
  Every member of a space, and an admin's export, reads its files, so no number may reach them. The
  answers and audit records say how many (`ids_masked`) and which types, never a value. A team
  turns it off with `privacy: {hide_ids: false}` in team.yaml; a personal space is not touched.
- `pending` (a steward of the space) and `mine` (the caller's own proposals, in spaces they write).
- `approve`: a steward; the stored call runs through a core on the space vault with the proposer's
  stamp `<user-id>/<label>` as its client, so receipts attribute it to them and `undo_approval`
  can undo it. The steward may edit the call first.
- `reject`: a steward.
- conflicts: `propose` compares the lines a proposal would write with the target page's lines and
  with the other open proposals for the same page (`review.opposed`: the same facts, one
  negated or a comparative reversed; the same facts alone is a duplicate, no conflict) and stores
  `conflicts` on the record as refs only (`{"with": <queue id>|"page"}`, never text: the other
  proposal's text must go when that one is rejected). `pending` resolves them to the two
  lines for the steward; `mine` never shows them. The refs are kept incrementally: a propose
  links the proposals it clashes with (one write each), a close unlinks the closed id and, for an
  approval, flags the open proposals that clash with the lines just written as clashing with the
  page; a cascade delete (offboarding, retention) levels them all in one pass.
- decisions: approving a proposal that has conflicts, or rejecting one (with a reason, or one
  not already named by a recorded approval), logs a `decision_recorded` event (queue id, outcome,
  the steward, the page, the other queue ids, keyed marks of the page lines involved, the steward's
  optional reason; never a proposal's text). Nothing is written to the page, so an approval
  still undoes. `decisions` folds them; team forget drops them with their page
  (`drop_decisions`).
- `attribution`: a pure fold over the space's events (nothing stored) that says who proposed,
  who approved and on what day each current line of a page was written; `approve` records the
  hashes of the lines it wrote (never the text) in `queue_done` for it.
Access refusals raise `Denied("policy")`, the same for a space that is missing and one the caller
may not use; a queue id that is not there returns an error dict. Every entry point is also gated
by the core: the vault is only touched acting as the caller's own View.
Each of propose, approve and reject writes its own audit record (`queue.propose`, ...); callers
must not write a second one."""

from __future__ import annotations

import contextlib
import contextvars
import copy
import functools
import itertools
import json
import os
import re
from pathlib import Path

from keepfold import forget as core_forget
from keepfold import idmask, receipts, review, seams, taint, undo
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError, scan_secrets
from keepfold_business import audit, bearing, exports, policy, spaces
from keepfold_business import config as cfgmod
from keepfold_business.policy import Caller, Denied, Principal

DIR = ".keepfold/queue"
QID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
KINDS = ("note", "resource", "project", "decision", "loop")  # what a shared space accepts
OPS = ("append_to_section", "set_field", "check_item")  # a patch's page edits; no me/ claim ops
ARGS = {
    "keepfold_add": ("kind", "title", "fields", "raw_text"),
    "keepfold_patch": ("id", "op", "target", "text"),
}
EDITABLE = {"keepfold_add": ("title", "fields", "raw_text"), "keepfold_patch": ("target", "text")}
TITLE_MAX, ARGS_MAX = 200, 20_000  # characters of a title, and of the whole call as JSON
PER_PROPOSER, PER_SPACE = 25, 500
REASON_MAX = 300  # characters of a steward's reason for a decision
LINES, PAGE_LINES = 40, 2000  # lines of one proposal, and of one page, a conflict check reads
DECISION = "decision_recorded"
_LABEL = re.compile(r"[^\w .@-]")
WHERE = "shared space"  # idmask's label: the note a hidden number leaves
_indexes: dict[Path, spaces.Indexes] = {}


def _err(code: str, message: str) -> dict:
    return {"error": code, "message": message}


NOT_FOUND = _err("unknown_id", "No such proposal.")


def _caller(view) -> Caller:
    """The View as a Caller for the gate: only what the View allows is reachable."""
    c = seams.caller()
    if isinstance(c, Caller) and c.view == view:
        return c
    return Caller(Principal(view.user_id, "system", None, "queue"), view)


def _space(root, view, perm: str, sid: str) -> Path:
    """The vault of `sid`, when the View holds `perm` on it; else Denied("policy"), the same
    whether the space exists or not."""
    try:
        path = spaces.space_root(root, sid)
    except ValueError:
        raise Denied("policy") from None
    if not (policy.can(view, perm, sid) and path.is_dir() and seams.business_mode(path)):
        raise Denied("policy")
    return path


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield from _strings(k)
            yield from _strings(x)
    elif isinstance(v, list | tuple):
        for x in v:
            yield from _strings(x)


def _refused(tool: str, args) -> dict | None:
    """The error dict for a tool this space does not queue, arguments that are no object, or an
    argument the tool does not take; None when the call may go on."""
    if tool not in ARGS:
        return _err(
            "invalid_argument", "A shared space takes keepfold_add and keepfold_patch writes."
        )
    if not isinstance(args, dict):
        return _err("invalid_argument", "The call's arguments must be an object.")
    # an argument left at its default (None, False, "") is dropped; one that matters but is not
    # accepted here is refused, never silently ignored. `click` is no caller argument: the SDK
    # fills it with Keepfold's own dialog answer (me/ pages only; a shared page has none)
    bad = [
        k
        for k, v in args.items()
        if k not in ARGS[tool]
        and v not in (None, False, "", [], {})
        and k not in ("ctx", "key", "click")
    ]
    if bad:
        return _err("invalid_argument", f"A queued {tool} cannot take {', '.join(sorted(bad))}.")
    return None


def _add_error(out: dict) -> dict | None:
    """The error dict for a keepfold_add call with a bad kind, title or fields."""
    if out.get("kind") not in KINDS:
        return _err("invalid_argument", "A shared space holds only " + ", ".join(KINDS) + " pages.")
    if not isinstance(out.get("title"), str) or not out["title"].strip():
        return _err("invalid_argument", "A proposal needs a title.")
    if len(out["title"]) > TITLE_MAX:
        return _err("invalid_argument", f"The title is over {TITLE_MAX} characters.")
    if not isinstance(out.get("fields", {}), dict):
        return _err("invalid_argument", "fields must be an object.")
    return None


def _patch_error(out: dict) -> dict | None:
    """The error dict for a keepfold_patch call with a bad op, page id or text."""
    if out.get("op") not in OPS:
        return _err("invalid_argument", "A queued patch is one of " + ", ".join(OPS) + ".")
    if not isinstance(out.get("id"), str) or not isinstance(out.get("text", ""), str):
        return _err("invalid_argument", "A patch needs a page id and text.")
    return None


def _shape_error(tool: str, out: dict) -> dict | None:
    """The error dict for a call whose arguments are the wrong shape or too large."""
    err = _add_error(out) if tool == "keepfold_add" else _patch_error(out)
    if err is None and len(json.dumps(out)) > ARGS_MAX:
        return _err("invalid_argument", "The proposal is too large.")
    return err


def _clean(tool: str, args) -> tuple[dict | None, dict | None]:
    """(the call to store, None) or (None, an error dict): only the tool's own few arguments, a
    shared space's kinds, no secrets, a bounded size."""
    if err := _refused(tool, args):
        return None, err
    out = {k: args[k] for k in ARGS[tool] if k in args and args[k] is not None}
    try:
        if err := _shape_error(tool, out):
            return None, err
        for s in _strings(out):
            scan_secrets(s)
    except TypeError, ValueError:
        return None, _err("invalid_argument", "The call's arguments must be plain JSON.")
    except VaultError as e:
        return None, _err(e.code, str(e))
    return out, None


def _hide(root) -> tuple[str, ...]:
    """The ID types a shared space must not hold: all of them, unless team.yaml has `privacy:
    {hide_ids: false}` (or a shorter `hide_id_types`). A team.yaml that cannot be read masks all."""
    try:
        priv = cfgmod.load(root).extra.get("privacy")
    except cfgmod.ConfigError:
        priv = None
    return idmask.active({"privacy": priv})


def _hidden(
    root, tool: str, args: dict, reason: str | None = None
) -> tuple[dict, str | None, list]:
    """(`args` with each ID number in the text the call writes replaced, the same for `reason`, the
    types replaced). The call's ids and kind stay: they are not text. Field names are masked too:
    they become the page's front matter keys."""
    types, found = _hide(root), []
    out = {
        k: idmask.mask_obj(v, types, WHERE, found, keys=True) if k in EDITABLE[tool] else v
        for k, v in args.items()
    }
    return out, idmask.mask(reason, types, WHERE, found) if reason else reason, found


def _said(found: list) -> dict:
    """What the caller learns of a masking: how many numbers and of which types, never a value."""
    return {"ids_masked": len(found), "ids_masked_types": sorted(set(found))} if found else {}


def _meta(found: list) -> dict:
    """`_said` as audit meta (a string without spaces: the audit keeps no list)."""
    return (
        {"ids_masked": len(found), "ids_masked_types": ",".join(sorted(set(found)))}
        if found
        else {}
    )


def _stamp(view, client: str) -> str:
    return f"{view.user_id}/{_LABEL.sub('', str(client or ''))[:30].strip() or 'app'}"


def _files(vault: Vault) -> list[Path]:
    d = vault.root / DIR
    return sorted(p for p in d.glob("*.json") if QID.fullmatch(p.stem)) if d.is_dir() else []


_raw: dict[str, tuple[tuple, dict | None]] = {}


def _stat_key(st: os.stat_result) -> tuple:
    # no inode on Windows: a DirEntry's stat has none, and `_rows` reads its stats from the listing
    return (st.st_mtime_ns, st.st_size, 0 if os.name == "nt" else st.st_ino)


def _read_rec(path: str, key: tuple) -> dict | None:
    """The parsed, validated proposal in `path`, or None when missing, damaged, or mismatched.
    A propose, approve or reject reads every open record (to count the caps and find the group),
    and opening and parsing each file grows with the open records, so the parsed record is kept by
    (mtime, size, file id) and read again only when the stat changes; every write below drops its
    entry. The returned dict IS the cached one: read it, never mutate it (`_load` copies).
    shortcut: another process rewriting a record to the same size inside one clock tick, with a
    reused file id (on Windows the id is always 0), would be missed. Today every writer runs in
    the server process (web routes, hooks), and its writes drop the entry. Add a per-record
    version in the file name if a second writer process ever appears. A racy-mtime guard would
    stop caching the records a burst of proposals has just written."""
    if (hit := _raw.get(path)) and hit[0] == key:
        return hit[1]
    try:
        rec = json.loads(Path(path).read_text("utf-8"))
    except OSError, ValueError:
        return None
    ok = (
        isinstance(rec, dict)
        and rec.get("id") == Path(path).stem
        and rec.get("tool") in ARGS
        and isinstance(rec.get("args"), dict)
        and isinstance(rec.get("by"), str)
    )
    if len(_raw) >= 1024:
        _raw.clear()
    rec = rec if ok else None
    _raw[path] = (key, rec)
    return rec


def _load(vault: Vault, path: Path) -> dict | None:
    """The proposal in `path`, or None when it is damaged or is not the file its name says. The
    caller owns the returned record (a deep copy: its nested values may be changed freely)."""
    seams.check(vault.root, "read")
    try:
        rec = _read_rec(str(path), _stat_key(path.stat()))
    except OSError:
        return None
    return copy.deepcopy(rec) if rec is not None else None


def _rows(sid: str, vault: Vault) -> list[dict]:
    """The open proposals of the space, oldest first, each with `space`. Read-only: the nested
    values (`args`, `conflicts`, ...) are the cache's own, so a caller that hands a row on or
    changes it takes a `copy.deepcopy` first (`pending`, `mine` do)."""
    d = vault.root / DIR
    try:
        with os.scandir(d) as it:
            ents = sorted(
                (e for e in it if e.name.endswith(".json") and QID.fullmatch(e.name[:-5])),
                key=lambda e: e.name,
            )
    except OSError:  # no queue folder
        return []
    if ents:
        seams.check(vault.root, "read")  # depends on the root and the caller, never on the file
    out = []
    for e in ents:
        try:
            rec = _read_rec(e.path, _stat_key(e.stat()))
        except OSError:  # closed between the listing and the stat
            continue
        if rec is not None:
            out.append({**rec, "space": sid})
    return out


def _event(vault: Vault, kind: str, payload: dict, client: str) -> dict:
    return EventLog(vault).append(
        session="cli",
        kind="log",
        source="self",
        grader={"client": client},
        fields={"payload": {"kind": kind, **payload}},
    )


def _like(root, view, sid: str, tool: str, args: dict) -> list[str]:
    """The ids in the space that a new page's title looks like (the rule keepfold_add applies when
    it writes). Best effort: a space that cannot be indexed gives none."""
    if tool != "keepfold_add":
        return []
    try:
        if root not in _indexes:
            _indexes[root] = spaces.Indexes(root)
        idx, lock = _indexes[root].get(view, sid)
        with lock:
            return idx.title_matches(args["title"], args["kind"], 3)
    except VaultError:
        return []


# ---- the entry points ------------------------------------------------------------------------


def _bearing(root, view, sid: str, rec: dict) -> dict:
    """`{"decisions": [...]}` for a proposal that edits a page, when the team's switch is on (see
    bearing.py); {} for an add or a team that turned it off, so those replies keep today's shape."""
    page = _page_of(rec)
    if page is None or not bearing.enabled(root):
        return {}
    if root not in _indexes:
        _indexes[root] = spaces.Indexes(root)
    return {"decisions": bearing.for_page(_indexes[root], view, sid, page)}


def _file_proposal(vault: Vault, rec: dict, open_: list[dict]) -> None:
    """Write the new proposal `rec` (with its conflict refs) and link the open proposals `open_`
    it clashes with, one write each. Runs under the vault lock."""
    hits = [{"with": c["with"]} for c in conflicts_for(vault, rec, open_)]
    path = vault.root / DIR / f"{rec['id']}.json"
    vault.write_text(
        path, json.dumps({**rec, **({"conflicts": hits} if hits else {})}, ensure_ascii=False)
    )
    _raw.pop(str(path), None)
    for r in open_:
        if any(h["with"] == r["id"] for h in hits) and (
            cur := _load(vault, vault.root / DIR / f"{r['id']}.json")
        ):
            # the record as it is now, not as the snapshot had it: a propose that
            # landed between the two has linked it too
            refs = cur.get("conflicts") or []
            if all(c["with"] != rec["id"] for c in refs):
                _store(vault, cur, [*refs, {"with": rec["id"]}])


def propose(root, view, sid: str, tool: str, args: dict, client: str) -> dict:
    """Queue `tool(**args)` for space `sid`. `client` is the app's label (the token's); the
    stored stamp is `<user-id>/<label>`, never taken from the call. Returns {"id", "status":
    "queued", "looks_like": [page ids]} or an error dict. Denied("policy") without write."""
    root = Path(root).resolve()
    path = _space(root, view, "write", sid)
    clean, err = _clean(tool, args)
    if err:
        return err
    clean, _, found = _hidden(root, tool, clean)  # before anything is stored or compared
    stamp = _stamp(view, client)
    with seams.acting_as(_caller(view)):
        vault = Vault(path)
        like = _like(root, view, sid, tool, clean)  # an index read, outside the vault lock
        shown = _bearing(root, view, sid, {"tool": tool, "args": clean})
        target = clean.get("id", "") if tool == "keepfold_patch" else ""
        kind = clean.get("kind", "")
        with vault.lock():  # the snapshot of the open proposals and the refs written from it
            open_ = _rows(sid, vault)
            if (
                len(open_) >= PER_SPACE
                or sum(r["by"] == view.user_id for r in open_) >= PER_PROPOSER
            ):
                return _err(
                    "invalid_argument",
                    "Too many proposals are waiting in this space; "
                    "ask a steward to clear the queue.",
                )
            ev = _event(vault, "queued", {"tool": tool, "target": target, "page_kind": kind}, stamp)
            rec = {
                "id": ev["id"],
                "tool": tool,
                "args": clean,
                "by": view.user_id,
                "client": stamp,
                "ts": ev["ts"],
                "looks_like": like,
            }
            _file_proposal(vault, rec, open_)
    audit.record(
        root,
        "queue.propose",
        actor=view.user_id,
        via=exports.caller_via(),
        space=sid,
        meta={"tool": tool, **_meta(found)},
    )
    return {"id": ev["id"], "status": "queued", "looks_like": like, **shown, **_said(found)}


def pending(root, view, sid: str) -> list[dict]:
    """The open proposals of `sid`, oldest first, with their text and `conflicts` ([{"with":
    queue id|"page", "page"?, "yours", "line"}]: the line this proposal would write and the line
    it opposes). Denied("policy") unless the
    View's user is a steward of the space."""
    path = _space(Path(root).resolve(), view, "steward", sid)
    with seams.acting_as(_caller(view)):
        vault = Vault(path)
        rows = copy.deepcopy(_rows(sid, vault))  # the caller gets these: not the cache's own
        return [
            {
                **r,
                "conflicts": conflicts_for(vault, r, rows) if r.get("conflicts") else [],
                **_bearing(Path(root).resolve(), view, sid, r),
            }
            for r in rows
        ]


def mine(root, view) -> list[dict]:
    """The caller's own open proposals in the spaces they can write, oldest first."""
    root, out = Path(root).resolve(), []
    for sid in sorted(view.write):
        try:
            path = _space(root, view, "write", sid)
        except Denied:
            continue
        with seams.acting_as(_caller(view)):
            out += [
                copy.deepcopy({k: v for k, v in r.items() if k != "conflicts"})  # steward-only
                for r in _rows(sid, Vault(path))
                if r["by"] == view.user_id
            ]
    return sorted(out, key=lambda r: r["id"])


def _open(root, view, sid: str, qid) -> tuple[Vault, Path, dict] | None:
    """(vault, file, proposal) of `qid` in `sid`, for a steward; None when there is none.
    The file is looked up in this space's own queue folder only."""
    vault = Vault(_space(root, view, "steward", sid))
    if not (isinstance(qid, str) and QID.fullmatch(qid)):
        return None
    p = vault.root / DIR / f"{qid}.json"
    rec = _load(vault, p) if p.is_file() else None
    return (vault, p, rec) if rec else None


def _close(
    vault: Vault,
    p: Path,
    rec: dict,
    *,
    qid: str,
    result: str,
    view,
    wrote: list[str] | None = None,
    page: str | None = None,
    **more,
) -> None:
    """Delete the proposal, log `queue_done`, and unlink `qid` from the proposals that name it.
    `wrote` (an approval's lines, as written) also flags the open proposals of the group that
    clash with them as clashing with the page; for an add, `page` (the page the approval made) is
    added to their `looks_like`, which is where `conflicts_for` finds a page to compare."""
    vault.remove(p)  # the text goes first: a crash after it leaves a queued event with no file
    _raw.pop(str(p), None)
    _event(
        vault,
        "queue_done",
        {"ref": qid, "result": result, "by": view.user_id, **more},
        view.user_id,
    )
    named = [
        vault.root / DIR / f"{c['with']}.json"
        for c in rec.get("conflicts") or ()
        if QID.fullmatch(c["with"])
    ]  # the refs are two-way: these are the holders
    wrote_ix = _index(wrote or [])
    with vault.lock():  # a propose linking the same record waits: no lost ref
        for q in _files(vault) if wrote else named:
            if (r := _load(vault, q)) is not None:
                _unlink(vault, r, rec, qid, written_ix=wrote_ix, page=page)


def _unlink(vault: Vault, r: dict, closed: dict, qid: str, *, written_ix: dict, page) -> None:
    """Drop `qid` from open proposal `r`'s refs; when the closed proposal wrote lines
    (`written_ix`) that `r` clashes with, flag `r` as clashing with the page. Rewrites `r` only
    when it changes."""
    refs, like = [c for c in r.get("conflicts") or () if c["with"] != qid], None
    if written_ix and _flags_page(r, closed, refs, written_ix):
        refs.append({"with": "page"})
        like = _with_page(r, page)  # an add: the new page, so it shows
    if like or refs != (r.get("conflicts") or []):
        _store(vault, {**r, "looks_like": like} if like else r, refs)


def _flags_page(r: dict, closed: dict, refs: list[dict], written_ix: dict) -> bool:
    """Does open proposal `r` clash with the lines just written (`written_ix`, an `_index`) and
    not yet say so? Only a proposal of the closed one's group can."""
    return (
        _group(r) == _group(closed)
        and all(c["with"] != "page" for c in refs)
        and _first(_texts(r), written_ix) is not None
    )


def _with_page(r: dict, page: str | None) -> list[str] | None:
    """`r`'s `looks_like` with the new `page` added, when `r` is an add that lacks it; else None."""
    if page and _page_of(r) is None and page not in (r.get("looks_like") or ()):
        return [*(r.get("looks_like") or ()), page]
    return None


def reject(root, view, sid: str, qid: str, reason: str | None = None) -> dict:
    """Delete proposal `qid` (its text is gone, not hidden) and close it. A steward only.
    `reason` (one line, kept in the decision record) is optional; a proposal that has conflicts
    leaves a decision record (see the module doc)."""
    root = Path(root).resolve()
    reason, err = _reason(reason)
    if err:
        return err
    found: list = []
    reason = idmask.mask(reason, _hide(root), WHERE, found) if reason else reason
    with seams.acting_as(_caller(view)):
        got = _open(root, view, sid, qid)
        if got is None:
            return NOT_FOUND
        vault, p, rec = got
        hits = conflicts_for(vault, rec, _rows(sid, vault))
        _close(vault, p, rec, qid=qid, result="rejected", view=view)
        if hits and (reason or not _lost(vault, qid)):
            _decide(
                vault, view, rec, outcome="rejected", hits=hits, page=_page_of(rec), reason=reason
            )
    audit.record(
        root,
        "queue.reject",
        actor=view.user_id,
        via=exports.caller_via(),
        space=sid,
        meta=_meta(found) or None,
    )
    return {"ok": True, "id": qid, "status": "rejected", **_said(found)}


def _edited(tool: str, args: dict, edits) -> tuple[dict | None, dict | None]:
    if not edits:
        return args, None
    if not isinstance(edits, dict) or set(edits) - set(EDITABLE[tool]):
        return None, _err(
            "invalid_argument", "A steward may edit " + ", ".join(EDITABLE[tool]) + "."
        )
    return _clean(tool, {**args, **edits})


def approve(
    root, view, sid: str, qid: str, edits: dict | None = None, reason: str | None = None
) -> dict:
    """Run proposal `qid` as its proposer's app and close it. A steward only; `edits` (title,
    fields, raw_text for an add; target, text for a patch) replace those parts first. A call the
    core refuses (a duplicate title, a page that is gone) returns its error and the proposal
    stays queued: edit it, or reject it. Returns {"ok": True, "id", "result" (the tool's answer),
    "events" (the write events, for `undo_approval`)}. `reason` is optional, like `reject`'s; a
    proposal that has conflicts leaves a decision record."""
    root = Path(root).resolve()
    reason, err = _reason(reason)
    if err:
        return err
    with seams.acting_as(_caller(view)):
        got = _open(root, view, sid, qid)
        if got is None:
            return NOT_FOUND
        vault, p, rec = got
        args, err = _edited(rec["tool"], rec["args"], edits)
        if err:
            return err
        args, reason, found = _hidden(root, rec["tool"], args, reason)  # an edit, or an old record
        # the call as it will run (edited, masked), before the write adds its own line. An add
        # whose edited title looks like a page is refused by the core, so `looks_like` stays
        final_rec = {**rec, "args": args}
        hits = conflicts_for(vault, final_rec, _rows(sid, vault))
        out, made = _run_approved(root, vault, rec, args)
        if "error" in out:
            return {k: v for k, v in out.items() if k in ("error", "message", "did_you_mean")}
        page = out.get("id") or args.get("id")
        page = page if isinstance(page, str) else None
        lines, steward_lines = _approved_marks(vault, page, rec["tool"], args, rec["args"])
        _close(
            vault,
            p,
            rec,
            qid=qid,
            result="approved",
            view=view,
            wrote=_texts(final_rec),
            page=page,
            events=made,
            lines=lines,
            steward_lines=steward_lines,
        )
        if hits:
            _decide(vault, view, rec, outcome="approved", hits=hits, page=page, reason=reason)
    audit.record(
        root,
        "queue.approve",
        actor=view.user_id,
        via=exports.caller_via(),
        space=sid,
        ids=[i for i in (out.get("id"),) if isinstance(i, str)],
        meta={"tool": rec["tool"], "edited": bool(edits), **_meta(found)},
    )
    return {"ok": True, "id": qid, "result": out, "events": made, **_said(found)}


def _run_approved(root, vault: Vault, rec: dict, args: dict) -> tuple[dict, list[str]]:
    """Run the stored call (with `args`) through a core on the space vault as the proposer's app:
    (the tool's answer, the ids of the write events it made)."""
    from keepfold.mcp_server import Keepfold

    core = Keepfold(vault, "owner", build=None)
    core._ctx = contextvars.copy_context()  # the index thread acts as the same caller
    core.sessions.client = rec["client"]  # the proposer's stamp: receipts name them
    with taint.pinned(spaces._pinned(root)):
        out = core._call(rec["tool"], getattr(core, rec["tool"]), dict(args))
        made = []
        if (s := core.sessions.current) is not None:
            made = [
                e["id"] for e in EventLog(vault).iter_events(session=s.id) if receipts.writes(e)
            ]
            with contextlib.suppress(VaultError):
                core.sessions.close(summary="Approved from the steward queue.")
    return out, made


def _approved_marks(
    vault: Vault, page: str | None, tool: str, args: dict, orig_args: dict
) -> tuple[list[str], list[str]]:
    """The keyed marks of the lines an approval wrote on `page`, and of those the steward's edit
    added (`args` against the proposer's `orig_args`); both empty when the call made no page."""
    final, orig = _written(tool, args), _written(tool, orig_args)
    if page is None:
        return [], []
    return (
        sorted(_hash(vault, page, n) for n in final),
        sorted(_hash(vault, page, n) for n in final - orig),
    )


def _norm(line: str) -> str:
    """A line as the attribution matches it: no heading or list marker, no checkbox, whitespace
    collapsed, case folded."""
    return " ".join(_plain(line).split()).casefold()


def _hash(vault: Vault, page: str, line: str) -> str:
    """The keyed mark of a line of `page` (HMAC with the audit key, via `audit.hid`), so a reader
    of the event log cannot guess lines from their hashes, nor compare them across pages."""
    return audit.hid(vault.root.parent.parent, vault.root.name, f"line/{page}/{_norm(line)}")


def _norms(text: str) -> set[str]:
    return {n for ln in text.splitlines() if (n := _norm(ln))}


def _written(tool: str, args: dict) -> set[str]:
    """The normalized lines a call writes: an add's title, body and string fields; a patch's
    text. Only their keyed marks are logged, never the text."""
    if tool == "keepfold_patch":
        return _norms(str(args.get("text") or ""))
    parts = [args.get("title"), args.get("raw_text"), *(args.get("fields") or {}).values()]
    return set().union(*(_norms(p) for p in parts if isinstance(p, str)))


def _uid(stamp) -> str | None:
    return stamp.partition("/")[0] if isinstance(stamp, str) and stamp else None


def _note(vault: Vault, page_id: str):
    for kind in KINDS:
        try:
            return vault.read(kind, page_id)
        except VaultError:
            continue
    return None


def _body(vault: Vault, page_id: str) -> str | None:
    return n.body if (n := _note(vault, page_id)) is not None else None


def attribution(vault: Vault, page_id: str, events: list | None = None) -> list[dict]:
    """Who wrote each current body line of `page_id` (frontmatter skipped), a fold over the
    space's events like `git blame`: {"line", "proposer", "approver", "day"} with user ids (the
    web layer turns them into names). The newest event whose written line hashes hold the line
    wins; lines are matched by normalized text, not position. Sources, oldest to newest:
    - a `queue_done` that approved: its `lines` go to the proposer (the `queued` event's stamp)
      and the steward (`by`); `steward_lines`, the ones the steward's edit added, go to the
      steward as writer and approver;
    - a `change` event of this page with `lines`: a direct write, by the stamp of the session's
      `open` event (or the event's own grader), approver None.
    A line no event holds (imported, edited on disk) has proposer, approver and day None. Voided
    events count for nothing. Needs the caller's read context (`seams.acting_as`); the caller
    must have passed the page read gate first. `events` is the space's log when the caller has
    read it already (`who` reads it once per space, not once per hit)."""
    body = _body(vault, page_id)
    if body is None:
        return []
    if events is None:
        events = list(EventLog(vault).iter_events())
    held = _held_lines(events, page_id)
    none = {"proposer": None, "approver": None, "day": None}
    return [
        {"line": ln, **held.get(_hash(vault, page_id, ln), none)}
        for ln in body.splitlines()
        if _norm(ln)
    ]


def _held_lines(events: list, page_id: str) -> dict[str, dict]:
    """Line hash -> the newest entry holding it, folded over `events` (see `attribution`)."""
    by_id = {e["id"]: e for e in events}
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    opened = {
        e["session"]: (e.get("payload") or {}).get("client")
        for e in events
        if e.get("kind") == "open"
    }
    held: dict[str, dict] = {}
    for e in events:
        p = e.get("payload") if isinstance(e.get("payload"), dict) else {}
        if e["id"] in voided:
            continue
        # the kind tests stay in this loop: it runs once per event of the space (a helper call
        # per event measured 25% slower); the helpers run only for the events that match
        if (
            e.get("kind") == "log"
            and p.get("kind") == "queue_done"
            and p.get("result") == "approved"
        ):
            held.update(_approval_lines(e, p, by_id, page_id))
        elif (
            e.get("kind") == "change"
            and isinstance(p.get("change"), dict)
            and p["change"].get("id") == page_id
            and p["change"].get("lines")
        ):
            held.update(_change_lines(e, p, opened))
    return held


def _change_lines(e: dict, p: dict, opened: dict) -> dict[str, dict]:
    """The lines a direct `change` event `e` (payload `p`) wrote, by the stamp of its session's
    `open` event (or the event's own grader), approver None."""
    who = _uid((e.get("grader") or {}).get("client") or opened.get(e.get("session")))
    return {h: {"proposer": who, "approver": None, "day": e["day"]} for h in p["change"]["lines"]}


def _approval_lines(e: dict, p: dict, by_id: dict, page_id: str) -> dict[str, dict]:
    """The lines a `queue_done` approval event `e` (payload `p`) wrote on `page_id`, each with its
    proposer, approver and day; empty when the approval made no change to that page."""
    made = [
        by_id[i].get("payload", {}).get("change", {}) for i in p.get("events") or () if i in by_id
    ]
    if not any(isinstance(c, dict) and c.get("id") == page_id for c in made):
        return {}
    q = by_id.get(p.get("ref"))
    who = _uid(((q or {}).get("grader") or {}).get("client"))
    held = {
        h: {"proposer": who, "approver": p.get("by"), "day": e["day"]} for h in p.get("lines") or ()
    }
    for h in p.get("steward_lines") or ():
        held[h] = {"proposer": p.get("by"), "approver": p.get("by"), "day": e["day"]}
    return held


# ---- conflicts and decisions -----------------------------------------------------------------


def _plain(line: str) -> str:
    """A line with no heading, list marker or checkbox, trimmed; its case and spacing stay."""
    return re.sub(r"^\s*(?:#+\s+|[-*+]\s+(?:\[[ xX]\]\s+)?)", "", line).strip()


def _texts(rec: dict) -> list[str]:
    """The lines a proposal would write, as people wrote them: an add's title, body and string
    fields; an append's text. A set_field or a tick is no statement to compare. At most LINES.
    shortcut: only a proposal's first LINES lines are compared (a clash further down is not
    flagged), so a 20k-character proposal cannot make every propose, approve and reject slow;
    raise LINES (or compare per page section) if real proposals run longer than that."""
    a = rec["args"]
    if rec["tool"] == "keepfold_patch":
        parts = [a.get("text")] if a.get("op") == "append_to_section" else []
    else:
        parts = [a.get("title"), a.get("raw_text"), *(a.get("fields") or {}).values()]
    lines = (s for p in parts if isinstance(p, str) for s in _plain_lines(p))
    return list(itertools.islice(lines, LINES))


@functools.lru_cache(maxsize=256)  # bounds memory (texts reach 20k chars); covers 200 rivals
def _plain_lines(text: str) -> tuple[str, ...]:
    return tuple(s for ln in text.splitlines() if (s := _plain(ln)))


def _bare(pid) -> str:
    return str(pid).removesuffix(".md").rpartition("/")[2]


def _page_of(rec: dict) -> str | None:
    """The page id a patch edits; None for an add (its page does not exist yet)."""
    return _bare(rec["args"].get("id")) if rec["tool"] == "keepfold_patch" else None


def _group(rec: dict) -> tuple:
    """Proposals that can contradict each other: appends to one page, or adds of one kind."""
    return (
        ("page", _page_of(rec))
        if rec["tool"] == "keepfold_patch"
        else ("add", rec["args"].get("kind"))
    )


def _pages(rec: dict) -> list[str]:
    """The existing pages a proposal is compared with: the patch's page; an add's look-alikes."""
    return [_page_of(rec)] if rec["tool"] == "keepfold_patch" else list(rec.get("looks_like") or [])


@functools.lru_cache(maxsize=65_536)  # a line is parsed once, however many propose calls see it
def _key(line: str) -> frozenset:
    """The bag `review.opposed` needs equal on both lines (it compares the bags without the
    `_POLE` words), so two lines can only be opposite when their keys are equal."""
    return review._bag(line) - review._POLE


def _index(lines: list[str]) -> dict[frozenset, list[str]]:
    """The lines by `_key`: a line is compared only with the lines of its own key."""
    out: dict[frozenset, list[str]] = {}
    for ln in lines:
        out.setdefault(_key(ln), []).append(ln)
    return out


def _first(mine: list[str], theirs: dict[frozenset, list[str]]) -> tuple[str, str] | None:
    """The first (line of mine, line of theirs) that `review.opposed` calls opposite, `theirs` an
    `_index`. Two lines with the same facts are a copy, never a clash."""
    return next(
        ((a, b) for a in mine for b in theirs.get(_key(a), ()) if review.opposed(a, b)), None
    )


def _clash(mine: list[str], theirs: list[str]) -> tuple[str, str] | None:
    return _first(mine, _index(theirs))


def _page_lines(vault: Vault, pid: str) -> list[str] | None:
    """The lines of page `pid` a proposal is compared with (None: no such page): its body, then
    its text fields (an add puts its title and `fields` in the front matter, where `_texts` of
    that add already looks).
    shortcut: the first PAGE_LINES lines; raise it if a page that long still must be checked."""
    if (note := _note(vault, pid)) is None:
        return None
    parts = [note.body, *(v for k, v in note.fields.items() if k != "id")]
    lines = (t for p in parts if isinstance(p, str) for ln in p.splitlines() if (t := _plain(ln)))
    return list(itertools.islice(lines, PAGE_LINES))


def conflicts_for(vault: Vault, rec: dict, rows: list[dict]) -> list[dict]:
    """The conflicts of proposal `rec` now: the other open proposals `rows` of its group and the
    page it edits (an add: its look-alikes) that say the opposite of one of its lines. Items
    {"with": queue id|"page", "page"?, "yours", "line"}. Cheap, no model. Near-linear in the open
    lines: each rival's lines are looked up by key, never compared pair by pair, and at most
    LINES lines of a proposal and PAGE_LINES of a page count."""
    mine, out = _texts(rec), []
    if not mine:
        return out
    key = _group(rec)
    for r in rows:
        if r["id"] != rec["id"] and _group(r) == key and (c := _clash(mine, _texts(r))):
            out.append({"with": r["id"], "yours": c[0], "line": c[1]})
    for pid in _pages(rec):
        if (lines := _page_lines(vault, pid)) is not None and (c := _clash(mine, lines)):
            out.append({"with": "page", "page": pid, "yours": c[0], "line": c[1]})
            break
    return out


def _store(vault: Vault, rec: dict, conflicts: list[dict]) -> None:
    """Rewrite the stored proposal `rec` with these conflict refs (none: the key is dropped).
    shortcut: the record is rewritten without a lock; a close racing it in the same instant could
    leave the closed file back. A lock per queue if that ever shows."""
    p = vault.root / DIR / f"{rec['id']}.json"
    rec = {k: v for k, v in rec.items() if k not in ("conflicts", "space")}
    if p.is_file():
        vault.write_text(
            p,
            json.dumps(
                {**rec, **({"conflicts": conflicts} if conflicts else {})}, ensure_ascii=False
            ),
        )
        _raw.pop(str(p), None)


def _refresh(vault: Vault) -> None:
    """Level the stored `conflicts` refs of every open proposal with `conflicts_for`, rewriting a
    record only when its refs change. A full pass, for the rare cascade deletes (O(n^2) in a
    group); propose and close keep the refs incrementally."""
    rows = [r for p in _files(vault) if (r := _load(vault, p))]
    for r in rows:
        want = [{"with": c["with"]} for c in conflicts_for(vault, r, rows)]
        if want != (r.get("conflicts") or []):
            _store(vault, r, want)


def _reason(reason) -> tuple[str | None, dict | None]:
    """(a steward's reason as one trimmed line, None) or (None, an error dict)."""
    if reason in (None, ""):
        return None, None
    if not isinstance(reason, str):
        return None, _err("invalid_argument", "The reason must be text.")
    one = " ".join(reason.split())
    if len(one) > REASON_MAX:
        return None, _err("invalid_argument", f"The reason is over {REASON_MAX} characters.")
    try:
        scan_secrets(one)
    except VaultError as e:
        return None, _err(e.code, str(e))
    return one or None, None


def _log_events(vault: Vault, kind: str):
    """The `log` events of the space whose payload has this `kind`, oldest first."""
    return (
        e
        for e in EventLog(vault).iter_events()
        if e.get("kind") == "log"
        and isinstance(e.get("payload"), dict)
        and e["payload"].get("kind") == kind
    )


def _decision_events(vault: Vault) -> list[dict]:
    return list(_log_events(vault, DECISION))


def _lost(vault: Vault, qid: str) -> bool:
    """Has a recorded approval already named `qid` as the proposal it won over?"""
    return any(
        e["payload"].get("outcome") == "approved" and qid in e["payload"].get("others", ())
        for e in _decision_events(vault)
    )


def _decide(
    vault: Vault,
    view,
    rec: dict,
    *,
    outcome: str,
    hits: list[dict],
    page: str | None,
    reason: str | None,
) -> None:
    """Record the decision a steward made on a conflicting proposal: one event with the queue ids
    and keyed marks of the page lines (never a proposal's text; the loser is only its queue id).
    The page is not touched, so the approval still undoes."""
    others = sorted(h["with"] for h in hits if h["with"] != "page")
    marks = sorted({_hash(vault, h["page"], h["line"]) for h in hits if h["with"] == "page"})
    _event(
        vault,
        DECISION,
        {
            "ref": rec["id"],
            "outcome": outcome,
            "by": view.user_id,
            "page": page,
            "others": others,
            "page_lines": marks,
            **({"reason": reason} if reason else {}),
        },
        view.user_id,
    )


def decisions(vault: Vault, page_id: str | None = None) -> list[dict]:
    """The recorded decisions of a space, oldest first (of one page when `page_id`): {"id", "day",
    "ref", "outcome", "by", "page", "others", "page_lines", "reason"?}. A fold over its events.
    Needs the caller's read context (`seams.acting_as`) and a passed read gate."""
    want = _bare(page_id) if page_id else None
    return [
        {"id": e["id"], "day": e["day"], **{k: v for k, v in e["payload"].items() if k != "kind"}}
        for e in _decision_events(vault)
        if want is None or e["payload"].get("page") == want
    ]


def drop_decisions(vault: Vault, pages) -> int:
    """Team forget: the decision events about `pages` (ids) keep only their stamp. Runs before the
    core's forget, which would otherwise scrub the page id out of them first. Events changed."""
    ids = {_bare(p) for p in pages}

    def fix(ev):
        p = ev.get("payload") if isinstance(ev, dict) else None
        if isinstance(p, dict) and p.get("kind") == DECISION and p.get("page") in ids:
            return {**ev, "payload": {"kind": DECISION, "forgotten": True}}
        return ev

    return sum(
        core_forget._rewrite(vault, f, fix, (DECISION,))
        for f in sorted((vault.root / "events").glob("*/*/*.jsonl"))
    )


def refresh(vault: Vault) -> None:
    """Level every proposal's stored conflict refs after proposals were deleted (offboarding,
    retention)."""
    _refresh(vault)


def undo_approval(root, view, sid: str, qid: str) -> dict:
    """Undo what approving `qid` wrote (`undo.undo_receipt`, so the page is deleted only while
    unchanged since). A steward only. Returns {"ok": True, "undone", "kept"}."""
    root = Path(root).resolve()
    vault = Vault(_space(root, view, "steward", sid))
    with seams.acting_as(_caller(view)):
        done = next(
            (
                e["payload"]
                for e in _log_events(vault, "queue_done")
                if e["payload"].get("ref") == qid and e["payload"].get("result") == "approved"
            ),
            None,
        )
        if done is None:
            return NOT_FOUND
        n = undo.undo_receipt(vault, receipts.find(vault, list(done.get("events") or [])))
    return {"ok": True, "undone": n["undone"], "kept": n["kept"]}
