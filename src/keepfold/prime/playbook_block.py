"""The playbooks block: which playbook notes a prompt matches and which are withheld."""

from __future__ import annotations

from datetime import UTC, datetime

from keepfold import (
    access,
    claims,
    lesson_health,
    origin,
    render,
)
from keepfold.vault import (
    Vault,
    VaultError,
)

from .matching import terms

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


# G4: playbooks (notes tagged `playbook`) the prompt matches, out of the Related budget
PRIME_PLAYBOOKS, PLAYBOOK_TAG, PLAYBOOK_SUMMARY = 2, "playbook", 60
PLAYBOOK_SAYS = (
    "Follow it for this task (keepfold_read it first); if the user corrects how, "
    "keepfold_patch that playbook." + lesson_health.says()
)
# a playbook file changed this long after the last write Keepfold logged on it: the owner edited it
OWNER_EDIT_SLACK = 2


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
    """G4: [(id, "- [[id]] title: summary")] of the playbooks (`note` pages tagged
    `playbook`) the prompt matches, best first: recall `hits`, then by the content words
    (pref_rows' terms) their title and summary share. `notes` ({id: {kind, title, fields}},
    as the index holds them) holds no private page; a muted one, or one whose `scope` the
    client's `scopes` (None: all) lack, is out, and so is each `withheld_playbooks` one (R5b:
    an agent's until the owner confirms it) and each `lesson_health.withheld` one (R82 L4: hurt
    outweighs helped, or its evidence is gone). keepfold_prime and the prime hook's later-turn
    delta (keepfold.delta.playbooks) both select with this. R82 L3: the matches are then ranked
    by lesson_health.rank (a net-negative one last, never dropped; else the page's `## Cue`
    match, then the net helped, then the last use) and a line with outcomes ends in
    lesson_health.suffix for `client`. `health`: lesson_health.health(evs), when the caller
    holds it memoized; a page's outcomes count the same whoever logged them. `pool`: the ids
    of every playbook page (the keys of `Index.playbook_scopes`), when the caller has them; None
    reads every page of `notes`."""
    want = terms(prompt)
    rank = {h["id"]: n for n, h in enumerate(hits) if h.get("match") != "linked"}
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
    if not found:  # no match: skip the health fold over every event
        return []
    health = lesson_health.health(evs) if health is None else health
    ids = {x[2] for x in found}
    # R82 L4: also one lesson_health.withheld names (hurt outweighs helped, evidence gone)
    out = withheld_playbooks(vault, ids, evs) | set(
        lesson_health.withheld(vault, evs, "", ids, health)
    )
    found = [x for x in found if x[2] not in out]
    if not found:
        return []
    cues = {}
    for x in found:
        try:
            cues[x[2]] = lesson_health.cue_hits(vault.read("note", x[2]).body, want)
        except VaultError:
            pass
    found = lesson_health.rank([(x[2], *x) for x in found], health, cues)
    # R05: an agent's playbook is withheld until the owner confirms it, so one served is [you]
    return [
        (
            i,
            f"- [[{i}]] {origin.tag(origin.YOU)} {origin.neutral(str(title))}"
            + (f": {origin.neutral(summary)}" if summary else "")
            + lesson_health.suffix(health.get(i), client),
        )
        for i, _, _, _, title, summary in found
    ]


def withheld_playbooks(vault: Vault, ids: set[str], evs: list[dict]) -> set[str]:
    """R5b: the playbooks of `ids` prime does not serve: one an agent wrote that the owner has
    not confirmed (`unconfirmed_notes`; served "(ask)" before R5b, but an AI app follows a
    playbook's steps all the same), and one written through Keepfold (a logged write) whose
    title, summary or text claims.unsafe flags, as an about-me line (links pass: a playbook
    may name a docs page). A page with no logged write is the owner's own and is not checked."""
    out = unconfirmed_notes(vault, ids, evs)
    logged = set()
    for e in evs:
        pl = e.get("payload") if e.get("kind") == "change" else None
        c = pl.get("change") if isinstance(pl, dict) else None
        if isinstance(c, dict) and c.get("kind") == "note" and c.get("id") in ids:
            logged.add(c["id"])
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


def unconfirmed_notes(vault: Vault, ids: set[str], evs: list[dict]) -> set[str]:
    """G4: which of the note `ids` an agent wrote and the owner has not confirmed: the last
    write Keepfold logged on the page (its `keepfold_add`, or a `keepfold_patch` with its `tier`
    as for claims) is not the owner's (`confirmed`, or `clicked` in the app), and the file
    has not changed since. A page with no logged write is the owner's own; filing it under
    a topic (`set_topics`) is no write about its content."""
    last, at = {}, {}
    for e in evs:
        pl = e.get("payload") if e.get("kind") == "change" else None
        c = pl.get("change") if isinstance(pl, dict) else None
        if isinstance(c, dict) and c.get("kind") == "note" and c.get("id") in ids:
            at[c["id"]] = e.get("ts")
            if c.get("op") != "set_topics":
                last[c["id"]] = c
    out = set()
    for i, c in last.items():
        if c.get("tier") == "confirmed" or c.get("confirm") == "clicked":
            continue
        ts = at[i]
        try:  # shortcut: any later write Keepfold did not log (a relink) reads as the owner's
            # edit; record a hash with each write if that ever matters
            edited = (
                vault.path_for("note", i).stat().st_mtime
                > datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
                + OWNER_EDIT_SLACK
            )
        except OSError, TypeError, ValueError:
            edited = False
        if not edited:
            out.add(i)
    return out
