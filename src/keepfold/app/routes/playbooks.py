"""Starter playbooks (PLAN-1.0 13.2 idea 7): `GET /api/playbooks/gallery` lists the templates in
assets/playbooks (id, title, one-line summary); `POST /api/playbooks/copy {id}` writes one into the
vault as the owner's own `note` page tagged `playbook`, through `vault.create_note`. A name
clash gets a number; a copy never overwrites. The template text is Keepfold's own."""

from __future__ import annotations

from pathlib import Path

from keepfold.catalog import page_slug
from keepfold.prime import PLAYBOOK_TAG
from keepfold.vault import ID_RE, Vault, VaultError

DIR = Path(__file__).resolve().parents[2] / "assets" / "playbooks"


def templates() -> dict[str, tuple[str, str, str]]:
    """{id: (title, summary, body)}: line 1 is `# Title`, the next text line the summary."""
    out = {}
    for p in sorted(DIR.glob("*.md")):
        head, _, rest = p.read_text(encoding="utf-8").partition("\n\n## Steps")
        title, _, summary = head.partition("\n\n")
        title = title.removeprefix("# ").strip()
        out[p.stem] = (title, summary.strip(), f"# {title}\n\n## Steps{rest}")
    return out


class PlaybooksRoutes:
    GET = {"/api/playbooks/gallery": "playbooks_gallery"}
    POST = {"/api/playbooks/copy": "playbooks_copy"}

    def playbooks_gallery(self) -> dict:
        return {
            "rows": [{"id": i, "title": t, "summary": s} for i, (t, s, _) in templates().items()]
        }

    def playbooks_copy(self, body: dict) -> dict:
        tid = body.get("id")
        found = templates().get(tid) if isinstance(tid, str) and ID_RE.fullmatch(tid) else None
        if not found:
            raise ValueError("That playbook is not in the gallery.")
        title, summary, text = found
        v, base = Vault(self.need_root()), page_slug(title)
        for n in range(1, 100):
            nid = base if n == 1 else f"{base}-{n}"
            name = title if n == 1 else f"{title} {n}"
            if v.path_for("note", nid).is_file():
                continue
            try:  # create_note refuses an existing id under the lock: no overwrite
                v.create_note(
                    "note",
                    nid,
                    {"title": name, "kind": "note", "tags": [PLAYBOOK_TAG], "summary": summary},
                    text.replace(f"# {title}", f"# {name}", 1),
                )
            except VaultError as e:
                if "already" in str(e):
                    continue
                raise
            return {"id": nid, "title": name}
        raise ValueError("Too many copies of that playbook already.")
