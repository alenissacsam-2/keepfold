"""Starter playbooks: `GET /api/playbooks/gallery` lists the templates in
assets/playbooks (id, title, one-line summary); `POST /api/playbooks/copy {id}` writes one into the
vault as the owner's own `note` page tagged `playbook`, through `vault.create_note`. A name
clash gets a number; a copy never overwrites. The template text is Keepfold's own.

"How I work" (About you): `GET /api/playbooks/how` lists, per kind of task, the owner's
confirmed procedure (its `## Tools` names) and what the logged runs show (procedures.dispatch);
`POST /api/playbooks/how {id, op, name?}` is the owner's click on one of their own playbook
pages: `confirm` (add the observed tools), `add` or `remove` one `## Tools` line. A name comes
from the fold or is checked as a tool name, never free text; the page is written through the
app's keepfold_patch path (a removal through `vault.update_text`)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from keepfold import lesson_health, procedures, render, starters
from keepfold.app.routes.host import AppHost
from keepfold.catalog import page_slug
from keepfold.events import EventLog
from keepfold.prime import PLAYBOOK_TAG, withheld_playbooks
from keepfold.skill_use import NAME_RE, is_plumbing
from keepfold.vault import ID_RE, Vault, VaultError, _section, is_private

DIR = Path(__file__).resolve().parents[2] / "assets" / "playbooks"
TOOLS, SEEN_SHOWN = "Tools", 6  # the page section; observed tools listed (and offered) per kind


def templates() -> dict[str, tuple[str, str, str]]:
    """{id: (title, summary, body)}: line 1 is `# Title`, the next text line the summary."""
    out = {}
    for p in sorted(DIR.glob("*.md")):
        head, _, rest = p.read_text(encoding="utf-8").partition("\n\n## Steps")
        title, _, summary = head.partition("\n\n")
        title = title.removeprefix("# ").strip()
        out[p.stem] = (title, summary.strip(), f"# {title}\n\n## Steps{rest}")
    return out


def _own_pages(v: Vault, evs: list[dict]) -> dict[str, tuple[str, str]]:
    """{id: (title, body)} of the owner's confirmed playbook pages: never a private one, an agent's
    until the owner confirms it, or one prime withholds as unsafe."""
    pages = [n for n in lesson_health._playbooks(v) if not is_private(n)]
    held = withheld_playbooks(v, {n.id for n in pages}, evs)
    return {
        n.id: (render.plain(str(n.fields.get("title") or n.id), 80), n.body)
        for n in sorted(pages, key=lambda n: n.id)
        if n.id not in held
    }


def _row(kid: str, title: str, proc: procedures.Procedure | None, kind) -> dict:
    """One panel row: `page` (a confirmed procedure), `tools` (its `## Tools` names), `seen`
    (what the runs used, most used first) and `offer` (the seen tools the page does not name
    yet, in the order they are usually used: what Confirm would write)."""
    seen = list(kind.seen[:SEEN_SHOWN]) if kind else []
    new = sorted((t for t in seen if not t.named), key=lambda t: (t.position or 0, t.name))
    return {
        "id": kid,
        "title": title,
        "task": render.plain(kind.task, 100) if kind and not proc else "",
        "page": proc is not None,
        "runs": kind.runs if kind else 0,
        "tools": list(proc.tools) if proc else [],
        "seen": [{"name": t.name, "uses": t.uses, "runs": t.runs} for t in seen],
        "offer": [t.name for t in new] if proc else [],
    }


def how_rows(v: Vault, evs: list[dict], today: str) -> list[dict]:
    """A row per confirmed playbook page, then one per kind of task with no page that the
    runs show."""
    pages = _own_pages(v, evs)
    procs = {i: procedures.procedure(i, body) for i, (_, body) in pages.items()}
    table = procedures.dispatch(evs, procs.values(), today)
    return [_row(i, t, procs[i], table.get(i)) for i, (t, _) in pages.items()] + [
        _row(kid, "", None, k) for kid, k in table.items() if kid not in pages
    ]


def tool_name(raw) -> str:
    """The checked name the owner typed: `skill:impeccable`, or a bare word taken as a skill."""
    name = raw.strip() if isinstance(raw, str) else ""
    name = name if ":" in name else f"skill:{name}"
    if not NAME_RE.fullmatch(name) or is_plumbing(name):
        raise ValueError("Write one name, like impeccable, skill:impeccable or mcp:figma.")
    return name


def _without(name: str) -> Callable[[str], str]:
    """A page edit that drops each `## Tools` line holding `name`, whatever its dash note."""

    def change(text: str) -> str:
        lines = text.splitlines(keepends=True)
        first, end = _section(lines, TOOLS)
        return "".join(
            ln
            for i, ln in enumerate(lines)
            if not (first <= i < end and procedures.tool_name(ln.rstrip("\r\n")) == name)
        )

    return change


def _write_tools(core, pid: str, op: str, names: list[str]) -> None:
    """The owner's own click, in one session (so `keepfold undo` takes it back): each of `names`
    appended to the page's `## Tools` through keepfold_patch (user-confirmed, so the page stays
    confirmed), or the one name removed through vault.update_text."""
    core.sessions.require("patch", "edit a playbook's tools")
    if op == "remove":
        core.vault.update_text(core.vault.path_for("note", pid), _without(names[0]))
        return
    core._ensure_section(pid, TOOLS, kind="note")
    for name in names:
        prefix, _, rest = name.partition(":")
        out = core._call(
            "keepfold_patch",
            core.keepfold_patch,
            {
                "id": f"{core.vault.KIND_DIRS['note']}/{pid}",
                "op": "append_to_section",
                "target": TOOLS,
                "text": f"- {prefix}: {rest}",
                "user_confirmed": True,
            },
        )
        if "error" in out:
            raise ValueError(out.get("message") or out["error"])


class PlaybooksRoutes(AppHost):
    GET = {"/api/playbooks/gallery": "playbooks_gallery", "/api/playbooks/how": "playbooks_how"}
    POST = {
        "/api/playbooks/copy": "playbooks_copy",
        "/api/playbooks/how": "playbooks_how_edit",
        "/api/starters/add": "starters_add",
        "/api/starters/remove": "starters_remove",
    }

    def _how(self) -> list[dict]:
        v = Vault(self.need_root())
        return how_rows(v, list(EventLog(v).iter_events()), self._today())

    def playbooks_how(self) -> dict:
        return {"how": self._how()}

    def playbooks_how_edit(self, body: dict) -> dict:
        pid, op = body.get("id"), body.get("op")
        row = next((r for r in self._how() if r["page"] and r["id"] == pid), None)
        if row is None:
            raise ValueError("That is not one of your playbooks.")
        if op == "confirm":
            names = row["offer"]
        elif op in ("add", "remove"):
            names = [tool_name(body.get("name"))]
            if (names[0] in row["tools"]) != (op == "remove"):
                raise ValueError(
                    "That tool is " + ("not on" if op == "remove" else "already on") + " the list."
                )
        else:
            raise ValueError("op must be confirm, add or remove.")
        if not names:
            raise ValueError("There is nothing new to confirm.")
        self._with_core(
            lambda core: _write_tools(core, pid, op, names), "How I work in the Keepfold app"
        )
        return {"how": self._how()}

    def starters_add(self, body: dict) -> dict:
        """Add a starter pack's pages (keepfold.starters); the answer holds the new preview."""
        v = Vault(self.need_root())
        done = starters.add(v, body.get("id"))
        return {**done, "starters": starters.listing(v)}

    def starters_remove(self, body: dict) -> dict:
        """Remove the pages of a starter pack that the owner has not changed."""
        v = Vault(self.need_root())
        done = starters.remove(v, body.get("id"))
        return {**done, "starters": starters.listing(v)}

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
