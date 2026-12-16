"""Client walls for the accountant's imports: a client's name becomes a folder slug, and
each client's Source runs into its own sub-vault under `clients/`.
"""

from __future__ import annotations

from pathlib import Path

from keepfold import sources
from keepfold.vault import Vault, VaultError

__all__ = [
    "client_slug",
    "client_dir",
    "import_clients",
]


def client_slug(key: str) -> str:
    """The client's folder and space name, without the `client-` prefix (a space id adds it): the
    readable slug and 6 hex of the name with case, spacing and punctuation aside but `&` kept. So
    'Arora Traders Pvt. Ltd.' and 'arora traders pvt ltd' share a wall, while 'Sharma & Sons' and
    'Sharma and Sons', or two long names cut at the same place, never do (a slug alone would).
    Letters, marks (an Indic vowel sign or virama tells names apart) and digits count; a name
    with no Latin slug (all Hindi, say) is named by 16 hex alone."""
    import hashlib
    import unicodedata

    from keepfold.catalog import slugify

    folded = unicodedata.normalize("NFKC", key).casefold()
    same = " ".join(
        "".join(
            c if unicodedata.category(c)[0] in "LMN" else " " if c != "&" else " & " for c in folded
        ).split()
    )
    if not same:
        raise VaultError("invalid_argument", "A client needs a name or a GSTIN to name its space.")
    code = hashlib.sha256(same.encode()).hexdigest()
    slug = slugify(key)[:60].rstrip("-")
    return f"{slug}-{code[:6]}" if slug else code[:16]


def client_dir(vault: Vault, slug: str) -> Path:
    """Plain Keepfold: a client's pages live in their own sub-vault, `<vault>/clients/<slug>`
    (`client_slug`: name and code), which the personal vault's index never reads."""
    return vault.root / "clients" / slug


def import_clients(
    vault: Vault, srcs: dict[str, sources.Source], dry_run: bool = False, tier: str | None = None
) -> dict[str, dict]:
    """Plain Keepfold: each client's Source runs into its own `clients/<slug>/` vault, private
    unless `tier` says otherwise. Nothing goes into `vault` itself. Returns slug -> report."""
    out = {}
    for slug, src in srcs.items():
        d = client_dir(vault, slug)
        if not dry_run:
            d.mkdir(parents=True, exist_ok=True)
        out[slug] = sources.run(Vault(d), src, sources.tier(tier or "private"), dry_run)
    return out
