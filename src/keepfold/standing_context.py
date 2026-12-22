"""Pilot (W2-8, behind `mcp.standing`): the user's Profile, Preferences and teaching contract in
the server instructions of the AI apps on `mcp.standing_clients`, with a hash.

`initialize` adds the blocks as `keepfold_prime` would serve them for an empty prompt, under the
hash of their text, and remembers the hash it sent that app. The app's prime then leaves those
three blocks out while their hash is still the one sent, and the room goes to the blocks the
prompt picks. When the hash changed (the user edited a page or a claim since `initialize`) the
prime sends them as it always did, so the app never works from stale lines. Everyone else, and
every app with the flag off, keeps today's prime.

The blocks are the ones `prime.core` builds, so they carry its `<untrusted_note>` wrapping,
the app's profile scopes and withheld pages; ID numbers are masked as in any result.
"""

from __future__ import annotations

import hashlib

from keepfold import access, flags, idmask, prime, profiles
from keepfold.prime import PRIME_COVERAGE_KEEP, PRIME_RELATED_MIN

HEAD = "Keepfold standing context"
# the blocks that move into the instructions; the claim legend rides along when they need it
MOVED = ("## Profile\n", "## Preferences\n", "## Teaching contract (core)\n")
LEGEND = "## How to read the claims\n"
INTRO = (
    "The user's profile, preferences and teaching contract from Keepfold. keepfold_prime "
    "leaves them out while its reply names this hash."
)
NOTE = "Profile, Preferences and the teaching contract are in your instructions (hash {digest})."


def on_for(client: str) -> bool:
    """Is `client` on the allowlist (`mcp.standing_clients`, matched as a profile's `match`)?"""
    name = profiles.norm(client)
    return bool(name) and any(profiles.norm(m) in name for m in flags.standing_clients())


def _hidden(core) -> tuple[str, ...]:
    """The ID types masked in results to this server's apps (none for `--private`)."""
    return () if core.private else idmask.active()


def build(core, client: str) -> tuple[str, str]:
    """(the standing text, its hash) for `client`: `prime.core`'s blocks for an empty prompt under
    the app's profile scopes and character budget, ID numbers masked; ("", "") when it has none.
    Recomputed on each call (the folds under it are cached), so it can never be stale."""
    vault = core.vault
    scopes = profiles.scopes_for(profiles.load(vault), client)
    parts, _ = prime.core(
        vault,
        "",
        core.log.view(),
        core._now(),
        profiles.withheld(vault, scopes),
        None,
        None if scopes is None else (lambda p, h: access.scope_section(scopes, p, h)),
        client,
        total=profiles.prime_chars(vault, client),
        keep=PRIME_RELATED_MIN + PRIME_COVERAGE_KEEP,
    )
    text = idmask.mask(
        "\n\n".join(p for p in parts if p.startswith((*MOVED, LEGEND))), _hidden(core)
    )
    return (text, hashlib.sha256(text.encode()).hexdigest()[:12]) if text else ("", "")


def instructions(core, client: str) -> str:
    """What `initialize` adds to `client`'s instructions; "" when the pilot is off for it. It
    records the hash sent: that is what `held` compares against."""
    if core.role != "owner" or not on_for(client):
        return ""
    text, digest = build(core, client)
    if not digest:
        return ""
    core._standing_sent[profiles.norm(client)] = digest
    return f"## {HEAD} (hash {digest})\n{INTRO}\n\n{text}"


def held(core) -> str | None:
    """The hash of the standing text this app's instructions hold, while it is still the text its
    prime would send; None for any other case (the prime then sends the blocks)."""
    client = core.sessions.client or ""
    sent = core._standing_sent.get(profiles.norm(client))
    if not sent or core.role != "owner" or not on_for(client):
        return None
    return sent if build(core, client)[1] == sent else None


def drop(parts: list[str], digest: str) -> int:
    """Take the moved blocks out of a prime's `parts` (in place) and add a one-line note; the
    characters it frees, net of the note (0 and no note when none was there)."""
    gone = [p for p in parts if p.startswith(MOVED)]
    if not gone:
        return 0
    note = f"## Standing context\n{NOTE.format(digest=digest)}"
    parts[:] = [*(p for p in parts if not p.startswith(MOVED)), note]
    return sum(len(p) + 2 for p in gone) - len(note) - 2
