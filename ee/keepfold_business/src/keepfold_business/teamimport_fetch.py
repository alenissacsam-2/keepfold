"""`keepfold business import fetch --from <tool> --namespace <ns> --out <folder>` saves
another memory tool's export into a folder that the tool's core reader (`keepfold.mem_supermemory`)
reads; the admin then runs the normal `keepfold business import <folder> --source <tool>`.

It runs in the admin's command line, never in the server. The API key is typed at a `getpass`
prompt (no flag, no environment variable, no credstore) and lives in one local variable: it is not
stored, logged, echoed, put in an exception, the cursor file, the output, the last-fetch file or the
audit. Every request goes through `egress.fetch_raw` to the vendor's one host. A status other than
200 stops the run with a reason word, never the answer. The run is resumable: a cursor file next
to `--out` holds the route and the vendor's page cursor, and the output files only ever change by
atomic replace, so no line is ever cut."""

from __future__ import annotations

import argparse
import getpass
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from keepfold import atomic
from keepfold_business import audit, egress, exports
from keepfold_business import config as cfgmod

MAX_PAGE = 16_000_000  # one answer: 100 documents with their text can pass the 1 MB default
MAX_PAGES = 100_000  # a vendor that never ends is a bug, not a long export
LAST = "last-fetch.json"
_WORD = re.compile(r"^[a-z_]{1,32}$")


@dataclass(frozen=True)
class Route:
    """One read-only list route of a vendor: its path, what it POSTs, and whether it pages."""

    name: str  # the output file is <name>.jsonl, and the answer's list is under this key
    path: str  # `{ns}` is the quoted namespace
    body: dict | None  # POSTed as JSON; None for a GET
    paged: bool = False
    method: str = "POST"


@dataclass(frozen=True)
class Vendor:
    """A memory tool whose export can be fetched: its one host and its routes."""

    host: str
    routes: tuple[Route, ...]


# One entry per vendor; a second (Mem0) is one more row. Only read-only list routes belong here.
VENDORS: dict[str, Vendor] = {
    "supermemory": Vendor(
        "api.supermemory.ai",
        (
            Route("memories", "/ns/{ns}/list/memories", {}),
            Route(
                "documents",
                "/ns/{ns}/list/documents?limit=100",
                {"include": {"content": True}},
                paged=True,
            ),
        ),
    ),
}


class FetchError(Exception):
    """A stop; the text is a reason word, never an answer, a URL or the key."""


_STATUS = {401: "unauthorized", 403: "unauthorized", 404: "not_found", 429: "rate_limited"}


def _page(vendor: Vendor, route: Route, ns: str, cursor: str | None, key: str):
    """One request: `(items, next cursor or None)`."""
    url = f"https://{vendor.host}" + route.path.format(ns=quote(ns, safe=""))
    if cursor:
        url += ("&" if "?" in url else "?") + "cursor=" + quote(cursor, safe="")
    return _parse_page(route, _request(vendor, route, url, key))


def _request(vendor: Vendor, route: Route, url: str, key: str) -> bytes:
    """The body of the vendor's 200 answer to `route`, through the egress checks; any other
    outcome is a FetchError with a reason word (never the key)."""
    body = None if route.body is None else json.dumps(route.body).encode()
    headers = {"Authorization": f"Bearer {key}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        status, _, raw = egress.fetch_raw(
            url,
            hosts=(vendor.host,),
            method=route.method,
            headers=headers,
            body=body,
            max_bytes=MAX_PAGE,
            zero_egress=False,
        )
    except egress.EgressError as e:  # a reason word by contract; anything odder is a type name
        raise FetchError(str(e) if _WORD.match(str(e)) else "egress_error") from None
    except Exception as e:  # noqa: BLE001  (a message could carry the key)
        raise FetchError(type(e).__name__) from None
    if status != 200:
        raise FetchError(_STATUS.get(status) or ("server_error" if status >= 500 else "http_error"))
    return raw


def _parse_page(route: Route, raw: bytes):
    """`(items, next cursor or None)` from an answer body; FetchError("bad_answer") if it is not
    a list of objects (and, for a paged route, a text cursor)."""
    try:
        got = json.loads(raw)
        items = got[route.name]
        nxt = (got.get("pagination") or {}).get("nextCursor") if route.paged else None
    except ValueError, KeyError, TypeError, AttributeError, RecursionError:
        raise FetchError("bad_answer") from None
    if (
        not isinstance(items, list)
        or not all(isinstance(i, dict) for i in items)
        or not (nxt is None or isinstance(nxt, str))
    ):
        raise FetchError("bad_answer")
    try:  # a lone surrogate would stop quote() on the next page, on every rerun
        (nxt or "").encode("utf-8")
    except UnicodeEncodeError:
        raise FetchError("bad_answer") from None
    return items, nxt or None


def _jsonl(items: list[dict]) -> str:
    """ASCII lines (a lone surrogate in a text is escaped, never written raw)."""
    try:
        return "".join(json.dumps(i, separators=(",", ":")) + "\n" for i in items)
    except ValueError, RecursionError:
        raise FetchError("bad_answer") from None


def _key(i: dict) -> str:
    """An item's id, or its whole line when it has none, so a resume never adds it twice."""
    return i["id"] if isinstance(i.get("id"), str) else _jsonl([i])


def _count(p: Path) -> int:
    return atomic.read_text(p).count("\n")


def _keys(p: Path) -> set[str]:
    out = set()
    for line in atomic.read_text(p).splitlines():
        try:
            i = json.loads(line)
        except ValueError, RecursionError:
            continue
        if isinstance(i, dict):
            out.add(_key(i))
    return out


def _state(cur: Path, ns: str, out: Path, vendor: Vendor) -> tuple[str, str | None]:
    """Where to start: the cursor file's (route, cursor), else the first route."""
    first = vendor.routes[0].name
    if not cur.exists():
        if any((out / f"{r.name}.jsonl").exists() for r in vendor.routes):
            raise FetchError("out_not_empty")  # a finished or foreign export: not overwritten
        return first, None
    try:
        s = json.loads(cur.read_text("utf-8"))
        route, cursor, was = s["route"], s["cursor"], s["namespace"]
    except OSError, ValueError, KeyError, TypeError:
        raise FetchError("bad_cursor_file") from None
    if was != ns:
        raise FetchError("other_namespace")
    if (
        not isinstance(route, str)
        or route not in {r.name for r in vendor.routes}
        or not (cursor is None or isinstance(cursor, str))
    ):
        raise FetchError("bad_cursor_file")
    return route, cursor


def fetch(root: Path, source: str, ns: str, out: Path, ask_key, *, allow_host: str = "") -> dict:
    """Save `source`'s export of `ns` into `out`; counts of what is there. Raises FetchError. Every
    refusal comes before `ask_key()`, so a refused run never asks for a key."""
    vendor = VENDORS[source]
    if not ns:
        raise FetchError("empty_namespace")
    if cfgmod.load(root).zero_egress and allow_host != vendor.host:
        raise FetchError("zero_egress")  # the host is public: the admin must name it
    cur = out.with_name(out.name + ".cursor.json")
    route, cursor = _state(cur, ns, out, vendor)
    key = ask_key()
    out.mkdir(parents=True, exist_ok=True)
    run = _Run(vendor, ns, out, cur)
    for r in vendor.routes[[x.name for x in vendor.routes].index(route) :]:
        _fetch_route(run, r, cursor if r.name == route else None, key)
    cur.unlink(missing_ok=True)
    return _counts(vendor, out, run.pages)


@dataclass
class _Run:
    """One fetch run: where it saves, and how many pages it has fetched so far (the cap counts
    all routes). The key is never kept here."""

    vendor: Vendor
    ns: str
    out: Path
    cur: Path
    pages: int = 0

    def save(self, route: str, cursor: str | None) -> None:
        """Write the cursor file, so a stop can be resumed."""
        atomic.replace(
            self.cur, json.dumps({"route": route, "cursor": cursor, "namespace": self.ns})
        )


def _fetch_route(run: _Run, r: Route, cursor: str | None, key: str) -> None:
    """Fetch every page of route `r` from `cursor` into its file, saving the cursor as it goes."""
    path = run.out / f"{r.name}.jsonl"
    run.save(r.name, cursor)
    seen = _keys(path) if cursor else set()
    if not cursor:
        atomic.replace(path, "")  # a first page starts the file over
    while True:
        items, nxt = _page(run.vendor, r, run.ns, cursor, key)
        run.pages += 1
        new = [i for i in items if _key(i) not in seen]
        seen |= {_key(i) for i in new}
        if new:  # atomic replace, so a stop never leaves half a line
            atomic.replace(path, atomic.read_text(path) + _jsonl(new))
        if nxt is None or not r.paged:
            return
        if nxt == cursor or run.pages > MAX_PAGES:
            raise FetchError("bad_answer")
        cursor = nxt
        run.save(r.name, cursor)


def _counts(vendor: Vendor, out: Path, pages: int | None = None) -> dict:
    got = {r.name: _count(out / f"{r.name}.jsonl") for r in vendor.routes}
    return got if pages is None else {**got, "pages": pages}


def cli(args: list[str]) -> int:
    """`keepfold business import fetch --from supermemory --namespace NS --out FOLDER
    [--allow-host api.supermemory.ai] [--root DIR]`; the key is asked for at a prompt."""
    import typer

    from keepfold_business.tokens import ROOT, cli_store

    a = _parse(args, ROOT)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    root, out, vendor = store.root.resolve(), a.out.resolve(), VENDORS[a.source]
    who = {"actor": (op := exports.operator(root)).view.user_id, "via": op.principal.via}
    try:
        counts = fetch(root, a.source, a.namespace, out, _ask_key, allow_host=a.allow_host)
    except FetchError as e:
        why = str(e)
    except (OSError, ValueError, cfgmod.ConfigError) as e:
        why = type(e).__name__
    else:
        return _saved(root, typer, counts, source=a.source, vendor=vendor, out=out, who=who)
    try:
        audit.record(root, "import.fetch", result="failed", meta=_counts(vendor, out), **who)
    except OSError, ValueError:
        why += "; its audit record failed too"
    resume = (
        " Run it again to carry on from where it stopped."
        if out.with_name(out.name + ".cursor.json").exists()
        else ""
    )
    typer.echo(f"Not fetched: {why}.{resume}", err=True)
    return 1


def _parse(args: list[str], root_parent) -> argparse.Namespace:
    """The arguments of `import fetch`."""
    ap = argparse.ArgumentParser(
        parents=[root_parent],
        prog="keepfold business import fetch",
        description="Save a memory tool's export into a folder with the "
        "admin's API key (typed at a prompt, never kept).",
    )
    ap.add_argument(
        "--from", dest="source", required=True, choices=tuple(VENDORS), help="The tool."
    )
    ap.add_argument("--namespace", required=True, help="The tool's namespace to save.")
    ap.add_argument("--out", type=Path, required=True, help="The folder to fill.")
    ap.add_argument(
        "--allow-host",
        default="",
        help="Needed while zero_egress is on: the "
        "tool's host, spelled exactly (the call goes to the public internet).",
    )
    return ap.parse_args(args)


def _saved(
    root: Path, typer, counts: dict, *, source: str, vendor: Vendor, out: Path, who: dict
) -> int:
    """Say the export is saved, audit it and note it as the last fetch; the exit code."""
    items = sum(v for k, v in counts.items() if k != "pages")
    typer.echo(
        f"Saved {items} items to {out}. Next: keepfold business import {out} --source {source}"
    )
    try:
        audit.record(root, "import.fetch", meta=counts, **who)
        d = root / "server" / "imports"
        d.mkdir(parents=True, exist_ok=True)
        atomic.replace(
            d / LAST,
            json.dumps(
                {
                    "tool": source,
                    "host": vendor.host,
                    "date": datetime.now(UTC).date().isoformat(),
                    "items": items,
                }
            ),
        )
    except (OSError, ValueError) as e:  # AuditError is a ValueError
        typer.echo(
            f"The export is saved, but its audit record failed: {type(e).__name__}.", err=True
        )
        return 1
    return 0


def _ask_key() -> str:
    try:
        key = getpass.getpass("API key (not shown, not kept): ").strip()
    except EOFError, KeyboardInterrupt:
        key = ""
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise FetchError("no_valid_key")  # also keeps a newline out of the header
    return key
