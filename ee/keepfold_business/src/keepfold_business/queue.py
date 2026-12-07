"""The steward queue (design §2.3, §3, §4 threat 7, §8 B8): an AI app's write to a shared space is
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
- `pending` (a steward of the space) and `mine` (the caller's own proposals, in spaces they write).
- `approve`: a steward; the stored call runs through a core on the space vault with the proposer's
  stamp `<user-id>/<label>` as its client, so receipts attribute it to them and `undo_approval`
  can undo it. The steward may edit the call first.
- `reject`: a steward.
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
import json
import re
from pathlib import Path

from keepfold import receipts, seams, taint, undo
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError, scan_secrets
from keepfold_business import audit, policy, spaces
from keepfold_business.policy import Caller, Denied, Principal

DIR = ".keepfold/queue"
QID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
KINDS = ("note", "resource", "project", "decision", "loop")  # what a shared space accepts (§2.3)
OPS = ("append_to_section", "set_field", "check_item")  # a patch's page edits; no me/ claim ops
ARGS = {"keepfold_add": ("kind", "title", "fields", "raw_text"),
        "keepfold_patch": ("id", "op", "target", "text")}
EDITABLE = {"keepfold_add": ("title", "fields", "raw_text"),
            "keepfold_patch": ("target", "text")}
TITLE_MAX, ARGS_MAX = 200, 20_000  # characters of a title, and of the whole call as JSON
PER_PROPOSER, PER_SPACE = 25, 500
_LABEL = re.compile(r"[^\w .@-]")
_indexes: dict[Path, spaces.Indexes] = {}


def _err(code: str, message: str) -> dict:
    return {"error": code, "message": message}


NOT_FOUND = _err("unknown_id", "No such proposal.")


def _via(view) -> str:
    c = seams.caller()
    return getattr(getattr(c, "principal", None), "via", None) or "system"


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


def _clean(tool: str, args) -> tuple[dict | None, dict | None]:
    """(the call to store, None) or (None, an error dict): only the tool's own few arguments, a
    shared space's kinds, no secrets, a bounded size."""
    if tool not in ARGS:
        return None, _err("invalid_argument", "A shared space takes keepfold_add and "
                          "keepfold_patch writes.")
    if not isinstance(args, dict):
        return None, _err("invalid_argument", "The call's arguments must be an object.")
    # an argument left at its default (None, False, "") is dropped; one that matters but is not
    # accepted here is refused, never silently ignored. `click` is no caller argument: the SDK
    # fills it with Keepfold's own dialog answer (me/ pages only; a shared page has none)
    bad = [k for k, v in args.items() if k not in ARGS[tool] and v not in (None, False, "", [], {})
           and k not in ("ctx", "key", "click")]
    if bad:
        return None, _err("invalid_argument",
                          f"A queued {tool} cannot take {', '.join(sorted(bad))}.")
    out = {k: args[k] for k in ARGS[tool] if k in args and args[k] is not None}
    try:
        if tool == "keepfold_add":
            if out.get("kind") not in KINDS:
                return None, _err("invalid_argument", "A shared space holds only "
                                  + ", ".join(KINDS) + " pages.")
            if not isinstance(out.get("title"), str) or not out["title"].strip():
                return None, _err("invalid_argument", "A proposal needs a title.")
            if len(out["title"]) > TITLE_MAX:
                return None, _err("invalid_argument", f"The title is over {TITLE_MAX} characters.")
            if not isinstance(out.get("fields", {}), dict):
                return None, _err("invalid_argument", "fields must be an object.")
        else:
            if out.get("op") not in OPS:
                return None, _err("invalid_argument", "A queued patch is one of "
                                  + ", ".join(OPS) + ".")
            if not isinstance(out.get("id"), str) or not isinstance(out.get("text", ""), str):
                return None, _err("invalid_argument", "A patch needs a page id and text.")
        if len(json.dumps(out)) > ARGS_MAX:
            return None, _err("invalid_argument", "The proposal is too large.")
        for s in _strings(out):
            scan_secrets(s)
    except (TypeError, ValueError):
        return None, _err("invalid_argument", "The call's arguments must be plain JSON.")
    except VaultError as e:
        return None, _err(e.code, str(e))
    return out, None


def _stamp(view, client: str) -> str:
    return f"{view.user_id}/{_LABEL.sub('', str(client or ''))[:30].strip() or 'app'}"


def _files(vault: Vault) -> list[Path]:
    d = vault.root / DIR
    return sorted(p for p in d.glob("*.json") if QID.fullmatch(p.stem)) if d.is_dir() else []


def _load(vault: Vault, path: Path) -> dict | None:
    """The proposal in `path`, or None when it is damaged or is not the file its name says."""
    seams.check(vault.root, "read")
    try:
        rec = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(rec, dict) and rec.get("id") == path.stem and rec.get("tool") in ARGS \
        and isinstance(rec.get("args"), dict) and isinstance(rec.get("by"), str)
    return rec if ok else None


def _rows(sid: str, vault: Vault) -> list[dict]:
    return [{**r, "space": sid} for p in _files(vault) if (r := _load(vault, p))]


def _event(vault: Vault, kind: str, payload: dict, client: str) -> dict:
    return EventLog(vault).append(session="cli", kind="log", source="self", grader={
        "client": client}, fields={"payload": {"kind": kind, **payload}})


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

def propose(root, view, sid: str, tool: str, args: dict, client: str) -> dict:
    """Queue `tool(**args)` for space `sid`. `client` is the app's label (the token's); the
    stored stamp is `<user-id>/<label>`, never taken from the call. Returns {"id", "status":
    "queued", "looks_like": [page ids]} or an error dict. Denied("policy") without write."""
    root = Path(root).resolve()
    path = _space(root, view, "write", sid)
    clean, err = _clean(tool, args)
    if err:
        return err
    stamp = _stamp(view, client)
    with seams.acting_as(_caller(view)):
        vault = Vault(path)
        open_ = _rows(sid, vault)
        if len(open_) >= PER_SPACE or sum(r["by"] == view.user_id for r in open_) >= PER_PROPOSER:
            return _err("invalid_argument", "Too many proposals are waiting in this space; "
                        "ask a steward to clear the queue.")
        like = _like(root, view, sid, tool, clean)
        target = clean.get("id", "") if tool == "keepfold_patch" else ""
        kind = clean.get("kind", "")
        ev = _event(vault, "queued", {"tool": tool, "target": target, "page_kind": kind}, stamp)
        rec = {"id": ev["id"], "tool": tool, "args": clean, "by": view.user_id, "client": stamp,
               "ts": ev["ts"], "looks_like": like}
        vault.write_text(vault.root / DIR / f"{ev['id']}.json", json.dumps(rec, ensure_ascii=False))
    audit.record(root, "queue.propose", actor=view.user_id, via=_via(view), space=sid,
                 meta={"tool": tool})
    return {"id": ev["id"], "status": "queued", "looks_like": like}


def pending(root, view, sid: str) -> list[dict]:
    """The open proposals of `sid`, oldest first, with their text. Denied("policy") unless the
    View's user is a steward of the space."""
    path = _space(Path(root).resolve(), view, "steward", sid)
    with seams.acting_as(_caller(view)):
        return _rows(sid, Vault(path))


def mine(root, view) -> list[dict]:
    """The caller's own open proposals in the spaces they can write, oldest first."""
    root, out = Path(root).resolve(), []
    for sid in sorted(view.write):
        try:
            path = _space(root, view, "write", sid)
        except Denied:
            continue
        with seams.acting_as(_caller(view)):
            out += [r for r in _rows(sid, Vault(path)) if r["by"] == view.user_id]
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


def _close(vault: Vault, p: Path, qid: str, result: str, view, **more) -> None:
    vault.remove(p)  # the text goes first: a crash after it leaves a queued event with no file
    _event(vault, "queue_done", {"ref": qid, "result": result, "by": view.user_id, **more},
           view.user_id)


def reject(root, view, sid: str, qid: str) -> dict:
    """Delete proposal `qid` (its text is gone, not hidden) and close it. A steward only."""
    root = Path(root).resolve()
    with seams.acting_as(_caller(view)):
        got = _open(root, view, sid, qid)
        if got is None:
            return NOT_FOUND
        _close(got[0], got[1], qid, "rejected", view)
    audit.record(root, "queue.reject", actor=view.user_id, via=_via(view), space=sid)
    return {"ok": True, "id": qid, "status": "rejected"}


def _edited(tool: str, args: dict, edits) -> tuple[dict | None, dict | None]:
    if not edits:
        return args, None
    if not isinstance(edits, dict) or set(edits) - set(EDITABLE[tool]):
        return None, _err("invalid_argument", "A steward may edit "
                          + ", ".join(EDITABLE[tool]) + ".")
    return _clean(tool, {**args, **edits})


def approve(root, view, sid: str, qid: str, edits: dict | None = None) -> dict:
    """Run proposal `qid` as its proposer's app and close it. A steward only; `edits` (title,
    fields, raw_text for an add; target, text for a patch) replace those parts first. A call the
    core refuses (a duplicate title, a page that is gone) returns its error and the proposal
    stays queued: edit it, or reject it. Returns {"ok": True, "id", "result" (the tool's answer),
    "events" (the write events, for `undo_approval`)}."""
    from keepfold.mcp_server import Keepfold
    root = Path(root).resolve()
    with seams.acting_as(_caller(view)):
        got = _open(root, view, sid, qid)
        if got is None:
            return NOT_FOUND
        vault, p, rec = got
        args, err = _edited(rec["tool"], rec["args"], edits)
        if err:
            return err
        core = Keepfold(vault, "owner", build=None)
        core._ctx = contextvars.copy_context()  # the index thread acts as the same caller
        core.sessions.client = rec["client"]  # the proposer's stamp: receipts name them
        with taint.pinned(spaces._pinned(root)):
            out = core._call(rec["tool"], getattr(core, rec["tool"]), dict(args))
            made = []
            if (s := core.sessions.current) is not None:
                made = [e["id"] for e in EventLog(vault).iter_events(session=s.id)
                        if receipts.writes(e)]
                with contextlib.suppress(VaultError):
                    core.sessions.close(summary="Approved from the steward queue.")
        if "error" in out:
            return {k: v for k, v in out.items() if k in ("error", "message", "did_you_mean")}
        page = out.get("id") or args.get("id")
        final, orig = _written(rec["tool"], args), _written(rec["tool"], rec["args"])
        marks = (lambda ns: sorted(_hash(vault, page, n) for n in ns)) if isinstance(page, str) \
            else (lambda ns: [])
        _close(vault, p, qid, "approved", view, events=made, lines=marks(final),
               steward_lines=marks(final - orig))
    audit.record(root, "queue.approve", actor=view.user_id, via=_via(view), space=sid,
                 ids=[i for i in (out.get("id"),) if isinstance(i, str)],
                 meta={"tool": rec["tool"], "edited": bool(edits)})
    return {"ok": True, "id": qid, "result": out, "events": made}


def _norm(line: str) -> str:
    """A line as the attribution matches it: no heading or list marker, no checkbox, whitespace
    collapsed, case folded."""
    s = re.sub(r"^\s*(?:#+\s+|[-*+]\s+(?:\[[ xX]\]\s+)?)", "", line)
    return " ".join(s.split()).casefold()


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


def _body(vault: Vault, page_id: str) -> str | None:
    for kind in KINDS:
        try:
            return vault.read(kind, page_id).body
        except VaultError:
            continue
    return None


def attribution(vault: Vault, page_id: str) -> list[dict]:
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
    must have passed the page read gate first."""
    body = _body(vault, page_id)
    if body is None:
        return []
    events = list(EventLog(vault).iter_events())
    by_id = {e["id"]: e for e in events}
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    opened = {e["session"]: (e.get("payload") or {}).get("client")
              for e in events if e.get("kind") == "open"}
    held: dict[str, dict] = {}  # line hash -> the newest entry holding it
    for e in events:
        p = e.get("payload") if isinstance(e.get("payload"), dict) else {}
        if e["id"] in voided:
            continue
        if e.get("kind") == "log" and p.get("kind") == "queue_done" \
                and p.get("result") == "approved":
            made = [by_id[i].get("payload", {}).get("change", {}) for i in p.get("events") or ()
                    if i in by_id]
            if not any(isinstance(c, dict) and c.get("id") == page_id for c in made):
                continue
            q = by_id.get(p.get("ref"))
            who = _uid(((q or {}).get("grader") or {}).get("client"))
            for h in p.get("lines") or ():
                held[h] = {"proposer": who, "approver": p.get("by"), "day": e["day"]}
            for h in p.get("steward_lines") or ():
                held[h] = {"proposer": p.get("by"), "approver": p.get("by"), "day": e["day"]}
        elif e.get("kind") == "change" and isinstance(p.get("change"), dict) \
                and p["change"].get("id") == page_id and p["change"].get("lines"):
            who = _uid((e.get("grader") or {}).get("client") or opened.get(e.get("session")))
            for h in p["change"]["lines"]:
                held[h] = {"proposer": who, "approver": None, "day": e["day"]}
    none = {"proposer": None, "approver": None, "day": None}
    return [{"line": ln, **held.get(_hash(vault, page_id, ln), none)}
            for ln in body.splitlines() if _norm(ln)]


def undo_approval(root, view, sid: str, qid: str) -> dict:
    """Undo what approving `qid` wrote (`undo.undo_receipt`, so the page is deleted only while
    unchanged since). A steward only. Returns {"ok": True, "undone", "kept"}."""
    root = Path(root).resolve()
    vault = Vault(_space(root, view, "steward", sid))
    with seams.acting_as(_caller(view)):
        done = next((e["payload"] for e in EventLog(vault).iter_events()
                     if e.get("kind") == "log" and isinstance(e.get("payload"), dict)
                     and e["payload"].get("kind") == "queue_done"
                     and e["payload"].get("ref") == qid
                     and e["payload"].get("result") == "approved"), None)
        if done is None:
            return NOT_FOUND
        n = undo.undo_receipt(vault, receipts.find(vault, list(done.get("events") or [])))
    return {"ok": True, "undone": n["undone"], "kept": n["kept"]}
