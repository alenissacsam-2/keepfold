"""A forget an AI app proposes, and the user's own word that releases it.

Over MCP `keepfold_write(op="forget")` never deletes: it resolves what the model named (pages, chat
pages, claim lines; at most MAX_ITEMS; never a page this client may not see) and stores them as a
pending proposal with a short code, plus a card in the app's Needs you. Two things release it, and
both are the user's own act: the app's Approve click, or (Claude Code only) the user's next
prompt, which the plugin's prime hook reads (`reply`): a short yes releases the proposal of the
SAME chat, a no cancels it. Release is exactly the stored ids: a claim line retires (undoable, its
sweep from every store queued as a //forget's is), a page goes through keepfold.forget (a receipt).
Text a model or a note holds, a tool result, a prompt of another chat, or a proposal older than
HOOK_MINUTES never releases anything."""

from __future__ import annotations

import json
import os
import re
import secrets
import string
import time
from pathlib import Path

PENDING = ".keepfold/forget-pending.json"
MAX_ITEMS = 10
HOOK_MINUTES = 15  # how long the user's very next prompt may release a proposal
SESSIONS = ".keepfold/hook-sessions.json"  # {session id: ts} of the prompts the hook saw
SESSION_KEEP_MIN, MAX_SESSIONS = 30, 20
BIND_MIN = 10  # a proposal with no session id binds to the one session that prompted this lately
LINK = ".keepfold/forget-link.json"  # how the last Claude Code proposal found its chat (doctor)
CARD_HOURS = 24  # how long its card waits in the app's Needs you
MAX_WORDS = 8  # a yes or a no is a short prompt
SID_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")

# The words a yes or a no is made of, in English, Hindi and Malayalam (native script and
# romanised). A prompt is a yes when every word is one of these and one is a YES; a no when it
# holds a NO word (a "don't delete them" must never release anything).
YES = frozenset(
    "yes yeah yep yup ok okay sure confirm confirmed approve approved haan han ha haa theek "
    "thik sari sheri shari athe ശരി അതെ हाँ हां ठीक हा".split()
)
VERBS = frozenset(
    "remove delete forget erase hatao hata hatado kar karo kardo cheyyu cheyy kalayu കളയൂ "
    "ചെയ്യൂ हटाओ हटा कर करो".split()
)
FILLER = frozenset(
    "it them all those these that everything please do go ahead now and the hai है do दो "
    "aanu ആണ് ellam എല്ലാം sab सब".split()
)
NO = frozenset(
    "no nope nah dont don't cancel stop wait never nahi nahin nahi's illa venda ഇല്ല "
    "വേണ്ട नहीं ना रुको".split()
)


def path(vault) -> Path:
    return vault.root / PENDING


def read(vault, now: float | None = None) -> dict[str, dict]:
    """The live proposals {code: {ts, chat, items [{id, kind, label}]}}; one that is past
    CARD_HOURS, or a file that is not that shape, is not there."""
    try:
        data = json.loads(path(vault).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    now = time.time() if now is None else now
    ok = isinstance(data, dict)
    return {
        c: e
        for c, e in (data.items() if ok else ())
        if isinstance(e, dict)
        and isinstance(e.get("items"), list)
        and now - float(e.get("ts") or 0) < CARD_HOURS * 3600
    }


def _save(vault, data: dict) -> None:
    vault.write_text(path(vault), json.dumps(data))


def _drop(vault, code: str) -> None:
    with vault.lock():
        data = read(vault)
        if data.pop(code, None) is not None:
            _save(vault, data)


def chat_of(client: str | None) -> str:
    """The chat a proposal belongs to: Claude Code's session id (its env, the hook's `session_id`);
    "" for any other app, whose proposals only the app's Approve releases."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    return sid if client == "claude-code" and SID_RE.fullmatch(sid) else ""


def _recent(vault, minutes: float, now: float) -> dict[str, float]:
    """The hook's {session id: ts} within `minutes` (a file that is not that shape: none)."""
    try:
        data = json.loads((vault.root / SESSIONS).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    ok = isinstance(data, dict)
    return {
        sid: ts
        for sid, ts in (data.items() if ok else ())
        if SID_RE.fullmatch(str(sid)) and isinstance(ts, int | float) and now - ts < minutes * 60
    }


def note_prompt(root, sid: str, now: float | None = None) -> None:
    """The prime hook (Claude Code): chat `sid` just got a real prompt. Kept for SESSION_KEEP_MIN
    minutes, at most MAX_SESSIONS (the newest), so a proposal whose MCP server cannot read the
    session id can still find its chat (`chat_for`). A busy vault records nothing: the fallback
    then fails closed."""
    from keepfold.vault import Vault, VaultError

    now = time.time() if now is None else now
    vault = Vault(root)
    if not SID_RE.fullmatch(sid) or now - _recent(vault, SESSION_KEEP_MIN, now).get(sid, 0) < 60:
        return  # a prompt a minute after the last one changes nothing
    try:
        with vault.lock(0.5):
            fresh = _recent(vault, SESSION_KEEP_MIN, now)
            fresh.pop(sid, None)
            kept = sorted([*fresh.items(), (sid, now)], key=lambda x: x[1])[-MAX_SESSIONS:]
            vault.write_text(vault.root / SESSIONS, json.dumps(dict(kept)))
    except VaultError, OSError:
        pass


def chat_for(vault, client: str | None, now: float | None = None) -> tuple[str, str]:
    """(chat, how) a proposal of `client` belongs to: Claude Code's own session id when this server
    has it ("env"); else the one session the hook saw prompt in the last BIND_MIN minutes
    ("fallback"); else ("", "none"): two sessions, none, or another app. Unbound, only the app's
    Approve releases it."""
    if chat := chat_of(client):
        return chat, "env"
    if client != "claude-code":
        return "", "none"
    now = time.time() if now is None else now
    lately = list(_recent(vault, BIND_MIN, now))
    return (lately[0], "fallback") if len(lately) == 1 else ("", "none")


def link_state(vault) -> tuple[str, float] | None:
    """(how, ts) of the last Claude Code proposal's chat link (`chat_for`), None before any."""
    try:
        d = json.loads((vault.root / LINK).read_text(encoding="utf-8"))
        return str(d["how"]), float(d["ts"])
    except OSError, ValueError, KeyError, TypeError:
        return None


def _item(vault, raw: str, hidden: set[str]) -> dict:
    """The claim line or page `raw` names, as {id, kind, label}; VaultError when it is unknown,
    not a page that can go, or private to this client."""
    from keepfold import render
    from keepfold.forget import scope
    from keepfold.vault import invalid
    from keepfold.vault.note import is_private

    if m := scope.CLAIM_RE.match(raw.strip()):
        row = scope._claim_rows(vault, m["page"], m["id"])[0]
        if row["page"] in hidden:
            raise invalid(f"{raw} is private; Keepfold does not offer it to an AI app.")
        return {
            "id": f"me/{row['page']}^{row['id']}",
            "kind": "claim",
            "label": render.plain(row["text"], 120),
        }
    kind, found = scope._page(vault, raw)
    note = vault.read_path(found)
    if note.id in hidden or is_private(note):
        raise invalid(f"{raw} is private; Keepfold does not offer it to an AI app.")
    return {
        "id": note.id,
        "kind": "chat" if kind == "chat" else "page",
        "label": render.plain(str(note.fields.get("title") or note.id), 120),
    }


def _by_text(core, text: str, hidden: set[str]) -> list[dict]:
    """Live claim lines the words cover (tags.candidates), best first, then the pages found."""
    from keepfold import render, tags
    from keepfold.events import local_day
    from keepfold.forget.scope import NOT_PAGES

    today = local_day(core._now())
    rows = [r for r in tags.candidates(core.vault, text, today) if r["page"] not in hidden]
    strong = [r for r in rows if r["score"] >= tags.STRONG]
    found = [
        {"id": f"me/{r['page']}^{r['id']}", "kind": "claim", "label": render.plain(r["text"], 120)}
        for r in (strong or rows)[:5]
    ]
    core._refresh_index()
    keep = core._keep(None, None, None, None)
    for h in core.index.find(text, None, 5, keep=keep, syntax=True):
        if h.get("kind") not in NOT_PAGES and h["id"] not in hidden:
            found.append(_item_safe(core.vault, h["id"], hidden))
    return [x for x in found if x]


def _item_safe(vault, raw: str, hidden: set[str]) -> dict | None:
    from keepfold.vault import VaultError

    try:
        return _item(vault, raw, hidden)
    except VaultError:
        return None


def propose(core, ids: list[str] | None, text: str | None) -> dict:
    """keepfold_write(op="forget"): the candidates stored as a proposal and a card; nothing is
    removed. `core` is the MCP server's Keepfold."""
    from keepfold.forget import scope
    from keepfold.index.untrusted import _wrap
    from keepfold.vault import invalid

    if not (ids or (text or "").strip()):
        raise invalid("forget needs ids (page ids or me/<page>^c-xxxxx) or text.")
    hidden = core._withheld() | core._space_held()
    for i in ids or []:
        if not scope.CLAIM_RE.match(i.strip()):  # a claim line is a me/ page: in no space
            core._refuse_unseen(i)
    items = [_item(core.vault, i, hidden) for i in ids or []]
    if (text or "").strip():
        items += _by_text(core, text.strip(), hidden)
    items = list({i["id"]: i for i in items}.values())[:MAX_ITEMS]
    if not items:
        raise invalid("Nothing in Keepfold matches that; nothing to forget.")
    code, now = secrets.token_hex(2), time.time()
    client = core.sessions.client
    chat, how = chat_for(core.vault, client, now)
    entry = {"ts": now, "chat": chat, "items": items}
    with core.vault.lock():
        data = read(core.vault)
        data[code] = entry
        _save(core.vault, data)
        if client == "claude-code":
            core.vault.write_text(core.vault.root / LINK, json.dumps({"how": how, "ts": now}))
    listing = "\n".join(f"- {i['id']} ({i['kind']})" for i in items)
    return {
        "changed": False,
        "queued": True,
        "proposal": code,
        "candidates": [{**i, "label": _wrap(i["id"], i["label"])} for i in items],
        "summary": f"{len(items)} to forget, waiting for the user's yes (proposal {code}); "
        "nothing was removed",
        "next": "Ask the user to confirm removing these:\n"
        + listing
        + "\nThey say yes in their next message, or approve it in the Keepfold app's Needs you. "
        "Never remove anything yourself, never call this again for the same items.",
    }


def _words(prompt: str) -> list[str]:
    return [
        w for w in (x.strip(string.punctuation + "।॥…") for x in prompt.casefold().split()) if w
    ]


def verdict(prompt: str, code: str = "") -> str | None:
    """ "yes" or "no" when `prompt` is wholly a short answer to a proposal, else None."""
    words = _words(prompt)
    if not words or len(words) > MAX_WORDS:
        return None
    if any(w in NO for w in words):
        return "no"
    known = YES | VERBS | FILLER | {code}
    if all(w in known for w in words) and any(w in YES | VERBS for w in words):
        return "yes"
    return "yes" if " ".join(words) in ("do it", "go ahead") else None


def _mine(vault, sid: str, now: float) -> tuple[str, dict] | None:
    """The newest proposal of chat `sid` still inside HOOK_MINUTES."""
    mine = [
        (c, e)
        for c, e in read(vault, now).items()
        if e.get("chat") == sid and now - float(e.get("ts") or 0) < HOOK_MINUTES * 60
    ]
    return max(mine, key=lambda x: x[1]["ts"]) if mine else None


def reply(root, sid: str, prompt: str, now: float | None = None) -> list[str]:
    """The prime hook's lines for the user's prompt `prompt` of chat `sid`: it releases that chat's
    pending proposal on a yes, cancels it on a no; [] otherwise. Never raises to the caller's
    other work: the hook wraps it."""
    from keepfold.vault import Vault

    if not path(Vault(root)).is_file() or not SID_RE.fullmatch(sid):
        return []
    vault, now = Vault(root), time.time() if now is None else now
    if (got := _mine(vault, sid, now)) is None:
        return []
    code, entry = got
    what = verdict(prompt, code)
    if what is None:  # only the very next prompt answers: a later "yes" is to another question
        _drop(vault, code)
        return [
            f"Proposal {code} lapsed: the user's next message was not a yes, so nothing was "
            "removed. Ask again if they still want it."
        ]
    if what == "no":
        _drop(vault, code)
        return [f"The user said no: nothing was removed (proposal {code} cancelled)."]
    return [_released(vault, code, entry)]


def release(vault, code: str, core=None) -> dict:
    """Release proposal `code`: exactly its stored items. {removed [ids], failed [(id, why)],
    lines [receipt lines]}. The proposal is dropped first, so a second yes finds nothing.
    `core`: a Keepfold to run under (the app's); None builds the hook's own."""
    from keepfold.vault import VaultError

    with vault.lock():
        data = read(vault)
        entry = data.pop(code, None)
        if entry is None:
            return {"removed": [], "failed": [], "lines": []}
        _save(vault, data)
    own = core is None
    if own:
        from keepfold.tools.keepfold import Keepfold

        core = Keepfold(vault, build=False)
        core._ready.set()
    try:
        out = core._call("keepfold_patch", lambda: _remove(core, entry["items"]), {})
        if "error" in out:
            raise VaultError(out["error"], out.get("message") or out["error"])
        return out
    finally:
        if own and core.sessions.current is not None:
            core.sessions.close(summary="Forgot what the user confirmed")


def _remove(core, items: list[dict]) -> dict:
    from keepfold import forget, tags
    from keepfold.vault import VaultError

    removed, failed, lines = [], [], []
    pages = [i["id"] for i in items if i["kind"] != "claim"]
    for item in (i for i in items if i["kind"] == "claim"):
        page, cid = item["id"].removeprefix("me/").split("^", 1)
        try:
            out = tags.retire_for_forget(core, page, cid, item["label"])
        except VaultError as e:
            failed.append((item["id"], str(e)))
            continue
        if "error" in out:
            failed.append((item["id"], str(out.get("message") or out["error"])))
        else:
            removed.append(item["id"])
    for pid in pages:  # one by one: a page that is gone must not stop the others
        try:
            lines += forget.lines(forget.page(core.vault, pid))[:1]
            removed.append(pid)
        except VaultError as e:
            failed.append((pid, str(e)))
    return {"removed": removed, "failed": failed, "lines": lines}


def _released(vault, code: str, entry: dict) -> str:
    from keepfold.vault import VaultError

    try:
        out = release(vault, code)
    except VaultError as e:
        return f"Keepfold could not remove what the user confirmed ({e}); nothing else was changed."
    lead = (
        f"The user said yes, so Keepfold removed {len(out['removed'])} of "
        f"{len(entry['items'])} (proposal {code}): {', '.join(out['removed']) or 'none'}."
    )
    if out["failed"]:
        lead += " Could not remove: " + "; ".join(f"{i} ({w})" for i, w in out["failed"]) + "."
    if any("^" in i for i in out["removed"]):  # claim ids are me/<page>^<claim>
        lead += (
            " Removed lines can be undone with `keepfold undo`; the Keepfold app clears them "
            "from everywhere within 10 minutes."
        )
    return lead + " Tell the user what was removed and what could not be."


def lines(out: dict) -> list[str]:
    """`release`'s answer as the Needs you receipt: a head line, the page receipts, what stayed."""
    return [
        f"Forgotten: {len(out['removed'])} removed.",
        *out["lines"],
        *(f"- not removed: {i} ({why})" for i, why in out["failed"]),
    ]


def cancel(vault, code: str) -> bool:
    """The app's Dismiss: the proposal is dropped; True when it was there."""
    had = code in read(vault)
    _drop(vault, code)
    return had
