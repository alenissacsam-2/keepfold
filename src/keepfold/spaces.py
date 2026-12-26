"""Personal spaces: School, Work, Family, or the owner's own names.

A page belongs to a space by its own `space:` field, else by the longest folder rule that
holds its path. `.keepfold/spaces.json`, written only by the Keepfold app (never from MCP
input; no tool may set `space`), holds the folder rules and which spaces each AI app may read:

    {"folders": [{"folder": "notes/school", "space": "School"}],
     "apps": [{"match": "copilot", "spaces": ["Work"]}]}

An app is matched by name as keepfold.profiles matches it. A matched app reads only the pages
of its spaces: pages of other spaces and pages in none are left out. The me/ pages are in no
space (the app's profile scopes govern them) and a past AI chat is in none either, so such an
app gets no past chats. An app no rule names, and the owner's own clicks, read everything as
before. This only ever hides more, at read time, through
the index's withheld set (find, recall, read, context, prime and the graph all read it);
no note changes, and clearing a rule brings every page back."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping

from keepfold import profiles
from keepfold.vault import Vault, invalid
from keepfold.vault.handle import logical

PATH = ".keepfold/spaces.json"
MAX_FOLDERS, MAX_APPS, MAX_SPACES = 50, 30, 20  # rules, apps, spaces one app may read
NAME_MAX, FOLDER_MAX = 40, 200
EMPTY: dict = {"folders": [], "apps": []}


def key(name: str) -> str:
    """A space's name as compared: spaces and case do not matter ("work " is "Work")."""
    return " ".join(str(name).split()).casefold()


def _space(v, where: str) -> str:
    name = " ".join(v.split()) if isinstance(v, str) and v.isprintable() else ""
    if not name or len(name) > NAME_MAX:
        raise invalid(f"{where}: a space needs a name of 1 to {NAME_MAX} characters.")
    return name


def _folder(v) -> str:
    folder = (v if isinstance(v, str) else "").replace("\\", "/").strip("/ ")
    if not folder or len(folder) > FOLDER_MAX or ".." in folder.split("/"):
        raise invalid("A folder rule needs a folder inside the vault, such as notes/school.")
    if folder.split("/")[0].casefold() == ".keepfold":
        raise invalid("The .keepfold folder holds Keepfold's own files; it has no space.")
    return folder


def _rules(folders: list) -> list[dict]:
    """The folder rules as stored: each folder and space checked, a repeated folder dropped."""
    out, seen = [], set()
    for r in folders:
        r = r if isinstance(r, dict) else {}
        rule = {"folder": _folder(r.get("folder")), "space": _space(r.get("space"), "folder rule")}
        if (k := rule["folder"].casefold()) not in seen:
            seen.add(k)
            out.append(rule)
    return out


def _apps(apps: list) -> list[dict]:
    """The app rules as stored: each name to match and its spaces checked, a repeat dropped."""
    out = []
    for a in apps:
        a = a if isinstance(a, dict) else {}
        m, names = a.get("match"), a.get("spaces")
        if not isinstance(m, str) or not profiles.norm(m) or len(m) > 60:
            raise invalid("each app needs the name to match (letters or digits).")
        if not isinstance(names, list) or not 0 < len(names) <= MAX_SPACES:
            raise invalid(f"{m}: name 1 to {MAX_SPACES} spaces.")
        kept: dict[str, str] = {}
        for n in names:
            kept.setdefault(key(n), _space(n, m))  # a repeat keeps the first spelling
        out.append({"match": m.strip(), "spaces": list(kept.values())})
    return out


def check(data) -> dict:
    """`data` as stored ({"folders": [{"folder", "space"}], "apps": [{"match", "spaces"}]});
    VaultError when it is not that shape. Names are trimmed and a repeat is dropped."""
    lists = (data.get("folders"), data.get("apps")) if isinstance(data, dict) else (None, None)
    if not all(isinstance(x, list) for x in lists):
        raise invalid("spaces must hold a folders list and an apps list.")
    folders, apps = lists
    if len(folders) > MAX_FOLDERS or len(apps) > MAX_APPS:
        raise invalid(f"At most {MAX_FOLDERS} folder rules and {MAX_APPS} apps.")
    return {"folders": _rules(folders), "apps": _apps(apps)}


def load(vault: Vault) -> dict:
    """The owner's spaces; none (every app reads everything) when there is no file or it
    cannot be read."""
    p = vault.root / PATH
    try:
        return check(json.loads(p.read_bytes())) if p.is_file() else {**EMPTY}
    except (OSError, ValueError) as e:  # VaultError is a ValueError
        logging.getLogger(__name__).warning("%s ignored, no app is narrowed: %s", PATH, e)
        return {**EMPTY}


def save(vault: Vault, data) -> dict:
    """Check and store the spaces (the app's own click only); returns them as stored."""
    data = check(data)
    with vault.lock():
        vault.write_text(vault.root / PATH, json.dumps(data, indent=2) + "\n")
    return data


def names(data: dict, marks: Mapping[str, tuple[str, str | None]] | None = None) -> list[str]:
    """Every space the owner has made: in a folder rule, an app's list or a page's own field
    (`marks`: Index.space_marks), first spelling kept, sorted."""
    found = [r["space"] for r in data["folders"]] + [s for a in data["apps"] for s in a["spaces"]]
    found += [f for _, f in (marks or {}).values() if f]
    return sorted({key(n): n for n in found}.values(), key=str.casefold)


def space_of(rel: str, own: str | None, rules: list[tuple[str, str]]) -> str | None:
    """The space (compared form) of the page at `rel`: its own `space:` ("" if malformed),
    else the longest folder rule of `rules` ((folder, space) pairs, as `key`s) holding it."""
    if own is not None:
        return key(own)
    # a rule names a folder as the user sees it: the legacy name (`notes`) also holds the rooms
    # layout's `4-knowledge/notes/`, so both forms of the page's path are tried
    paths = {rel.casefold(), logical(rel).casefold()}
    best = max(
        (r for r in rules if any(p.startswith(r[0] + "/") for p in paths)),
        key=lambda r: len(r[0]),
        default=None,
    )
    return best[1] if best else None


def allowed(data: dict, client: str | None) -> frozenset[str] | None:
    """The spaces (as `key`s) `client` may read; None when no rule names it (everything)."""
    i = profiles.match({"profiles": data["apps"]}, client or "")
    return None if i is None else frozenset(key(s) for s in data["apps"][i]["spaces"])


def first(vault: Vault, client: str | None) -> str | None:
    """The first space of the list the app named `client` is narrowed to (a page it creates is
    put there); None when no rule names it."""
    data = load(vault)
    i = profiles.match({"profiles": data["apps"]}, client or "")
    return None if i is None else data["apps"][i]["spaces"][0]


def _rule_keys(data: dict) -> list[tuple[str, str]]:
    return [(key(r["folder"]), key(r["space"])) for r in data["folders"]]


def _hidden(rel: str, own: str | None, rules: list[tuple[str, str]], ok: frozenset[str]) -> bool:
    """Is the page at `rel` outside the spaces `ok`? A me/ page is never (see the module)."""
    return not logical(rel).startswith("me/") and space_of(rel, own, rules) not in ok


def narrowed(vault: Vault, client: str | None) -> bool:
    """Is the MCP app named `client` narrowed to some spaces?"""
    return allowed(load(vault), client) is not None


def may_read(vault: Vault, client: str | None, rel: str, own: str | None) -> bool:
    """May `client` get the page at `rel` with `space:` field `own`? For the readers that do
    not go through the index (a people page, a raw source)."""
    data = load(vault)
    ok = allowed(data, client)
    return ok is None or not _hidden(rel, own, _rule_keys(data), ok)


_MEMO: list = [None, "", None, frozenset()]  # the last (marks, config, spaces) and its answer


def withheld(
    vault: Vault, marks: Mapping[str, tuple[str, str | None]], client: str | None
) -> frozenset[str]:
    """Ids of the pages an MCP app named `client` may not get: the ones outside its spaces.
    `marks`: Index.space_marks. Nothing when no rule names the app."""
    data = load(vault)
    ok = allowed(data, client)
    if ok is None:
        return frozenset()
    config = json.dumps(data, sort_keys=True)
    if _MEMO[0] is marks and _MEMO[1] == config and _MEMO[2] == ok:  # `marks`: one dict per gen
        return _MEMO[3]
    rules = _rule_keys(data)
    out = frozenset(i for i, (rel, own) in marks.items() if _hidden(rel, own, rules, ok))
    _MEMO[:] = [marks, config, ok, out]
    return out


def withheld_stored(vault: Vault, client: str | None) -> frozenset[str]:
    """`withheld` for a caller with no index of its own (the Claude Code prime hook): the
    marks come from a read-only look at the store (keepfold.index_ro), read only for a
    narrowed app. No store, no marks."""
    if not narrowed(vault, client):
        return frozenset()
    from keepfold import index_ro

    return withheld(vault, index_ro.space_marks(vault.root), client)
