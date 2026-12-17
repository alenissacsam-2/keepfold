"""The playbooks block: which playbook notes a prompt matches, and which are withheld.

A playbook is a `note` page tagged `playbook`. Both keepfold_prime and the prime hook's later-turn
delta (keepfold.delta.playbooks) select with `playbooks`. Part of `keepfold.prime`.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime

from keepfold import access, claims, lesson_health, origin, render
from keepfold.vault import Vault, VaultError

from . import matching

__all__ = [
    "PRIME_PLAYBOOKS",
    "PLAYBOOK_TAG",
    "PLAYBOOK_SUMMARY",
    "PLAYBOOK_SAYS",
    "OWNER_EDIT_SLACK",
    "playbooks",
    "withheld_playbooks",
    "unconfirmed_notes",
]

# playbooks the prompt matches are served out of the Related budget
PRIME_PLAYBOOKS, PLAYBOOK_TAG, PLAYBOOK_SUMMARY = 2, "playbook", 60
PLAYBOOK_SAYS = (
    "Follow it for this task (keepfold_read it first); if the user corrects how, "
    "keepfold_patch that playbook." + lesson_health.says()
)
# a playbook file changed this long after the last write Keepfold logged on it: the owner edited it
OWNER_EDIT_SLACK = 2


def _matching_playbooks(
    notes: dict, pool, *, mute: set[str], scopes, want: set[str], rank: dict[str, int]
) -> list[tuple]:
    """[(recall rank, -shared words, id, title, summary)] of the playbooks that match, best first.
    A playbook matches when it is a recall hit (`rank`) or shares a content word (`want`) with its
    title and summary; a muted one, or one whose `scope` the client's `scopes` lack, is out."""
    found = []
    for i, n in notes.items() if pool is None else ((i, n) for i in pool if (n := notes.get(i))):
        f, tags = n["fields"], n["fields"].get("tags")
        if (
            n["kind"] != "note"
            or i in mute
            or PLAYBOOK_TAG not in (tags if isinstance(tags, list) else [tags])
        ):
            continue
        if not access.scope_own(scopes, f.get("scope")):
            continue
        summary = render.plain(str(f.get("summary") or ""), PLAYBOOK_SUMMARY)
        shared = sum(t in f"{n['title']} {summary}".lower() for t in want)
        if i in rank or shared:
            found.append((rank.get(i, len(rank)), -shared, i, n["title"], summary))
    found.sort()
    return found


def _cue_hits(vault: Vault, found: list[tuple], want: set[str]) -> dict:
    """{id: how many of `want` the playbook's `## Cue` section holds}; a page that cannot be read
    has none."""
    cues = {}
    for x in found:
        with contextlib.suppress(VaultError):
            cues[x[2]] = lesson_health.cue_hits(vault.read("note", x[2]).body, want)
    return cues


def playbooks(
    vault: Vault,
    prompt: str,
    hits: list[dict],
    notes: dict,
    mute: set[str],
    scopes,
    evs: list[dict],
    client: str | None = None,
    health: dict | None = None,
    pool=None,
) -> list[tuple[str, str]]:
    """[(id, "- [[id]] title: summary")] of the playbooks (`note` pages tagged `playbook`) the
    prompt matches, best first: recall `hits`, then by the content words (`matching.terms`)
    their title and summary share. `notes` ({id: {kind, title, fields}}, as the index holds them)
    holds no private page; a muted one, or one whose `scope` the client's `scopes` (None: all)
    lack, is out, and so is each `withheld_playbooks` one (an agent's until the owner confirms
    it) and each `lesson_health.withheld` one (hurt outweighs helped, or its evidence is gone).
    The matches are ranked by lesson_health.rank (a net-negative one last, never dropped; else
    the page's `## Cue` match, then the net helped, then the last use) and a line with outcomes
    ends in lesson_health.suffix for `client`. `health`: lesson_health.health(evs), when the
    caller holds it memoized; a page's outcomes count the same whoever logged them. `pool`: the
    ids of every playbook page (the keys of `Index.playbook_scopes`), when the caller has them;
    None reads every page of `notes`."""
    want = matching.terms(prompt)
    rank = {h["id"]: n for n, h in enumerate(hits) if h.get("match") != "linked"}
    found = _matching_playbooks(notes, pool, mute=mute, scopes=scopes, want=want, rank=rank)
    if not found:  # no match: skip the health fold over every event
        return []
    health = lesson_health.health(evs) if health is None else health
    ids = {x[2] for x in found}
    out = withheld_playbooks(vault, ids, evs) | set(
        lesson_health.withheld(vault, evs, "", ids, health)
    )
    found = [x for x in found if x[2] not in out]
    if not found:
        return []
    found = lesson_health.rank([(x[2], *x) for x in found], health, _cue_hits(vault, found, want))
    # an agent's playbook is withheld until the owner confirms it, so one served is [you]
    return [
        (
            i,
            f"- [[{i}]] {origin.tag(origin.YOU)} {origin.neutral(str(title))}"
            + (f": {origin.neutral(summary)}" if summary else "")
            + lesson_health.suffix(health.get(i), client),
        )
        for i, _, _, _, title, summary in found
    ]


def _logged_note_changes(evs: list[dict], ids: set[str]):
    """(change, ts) of each logged `change` event on a note page of `ids`, in log order."""
    for e in evs:
        pl = e.get("payload") if e.get("kind") == "change" else None
        c = pl.get("change") if isinstance(pl, dict) else None
        if isinstance(c, dict) and c.get("kind") == "note" and c.get("id") in ids:
            yield c, e.get("ts")


def withheld_playbooks(vault: Vault, ids: set[str], evs: list[dict]) -> set[str]:
    """The playbooks of `ids` prime does not serve: one an agent wrote that the owner has not
    confirmed (`unconfirmed_notes`; an AI app follows a playbook's steps all the same), and one
    written through Keepfold (a logged write) whose title, summary or text claims.unsafe flags,
    as an about-me line (links pass: a playbook may name a docs page). A page with no logged
    write is the owner's own and is not checked."""
    out = unconfirmed_notes(vault, ids, evs)
    logged = {c["id"] for c, _ in _logged_note_changes(evs, ids)}
    for i in sorted(logged - out):
        try:
            n = vault.read("note", i)
        except VaultError:
            out.add(i)
            continue
        if claims.unsafe(
            f"{n.fields.get('title') or ''}\n{n.fields.get('summary') or ''}\n{n.body}"
        ):
            out.add(i)
    return out


def _edited_since(vault: Vault, id: str, ts) -> bool:
    """Was the note file changed after the write Keepfold logged at `ts`? shortcut: any later
    write Keepfold did not log (a relink) reads as the owner's edit; record a hash with each
    write if that ever matters."""
    try:
        return (
            vault.path_for("note", id).stat().st_mtime
            > datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
            + OWNER_EDIT_SLACK
        )
    except OSError, TypeError, ValueError:
        return False


def unconfirmed_notes(vault: Vault, ids: set[str], evs: list[dict]) -> set[str]:
    """Which of the note `ids` an agent wrote and the owner has not confirmed: the last write
    Keepfold logged on the page (its `keepfold_add`, or a `keepfold_patch` with its `tier` as for
    claims) is not the owner's (`confirmed`, or `clicked` in the app), and the file has not
    changed since. A page with no logged write is the owner's own; filing it under a topic
    (`set_topics`) is no write about its content."""
    last, at = {}, {}
    for c, ts in _logged_note_changes(evs, ids):
        at[c["id"]] = ts
        if c.get("op") != "set_topics":
            last[c["id"]] = c
    out = set()
    for i, c in last.items():
        if c.get("tier") == "confirmed" or c.get("confirm") == "clicked":
            continue
        if not _edited_since(vault, i, at[i]):
            out.add(i)
    return out
