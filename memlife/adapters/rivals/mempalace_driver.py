"""JSON-lines driver for MemPalace 3.12.0. Runs in MemPalace's own venv, never in Keepfold's.

One request per stdin line, one reply per stdout line. All stores live under the `root` the
adapter passes via env `MEMLIFE_ROOT`; the driver aborts if the resolved palace path is outside it.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(os.environ["MEMLIFE_ROOT"]).resolve()
_DATE = re.compile(r"^\[(\d{4}-\d{2}-\d{2})\]")
_WORD = re.compile(r"\w+", re.UNICODE)


def _inside(p: str | Path) -> bool:
    try:
        Path(p).resolve().relative_to(ROOT)
        return True
    except ValueError:
        return False


def _guard() -> None:
    """Abort unless every path MemPalace would touch is under the temp root (never ~/.mempalace)."""
    from mempalace.config import MempalaceConfig

    cfg = MempalaceConfig()
    for p in (cfg.palace_path, Path.home(), cfg._config_dir):
        if not _inside(p):
            sys.stderr.write(f"path escape: {p} not under {ROOT}\n")
            sys.exit(3)


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.casefold()) if len(w) > 2]


def _op_ingest(ms, req: dict) -> dict:
    """Store each chat turn as one drawer; count the turns that failed."""
    failed = 0
    for i, t in enumerate(req["turns"]):
        try:
            r = ms.tool_add_drawer(
                wing="memlife",
                room="chat",
                content=f"[{req['date']}] {t['role']}: {t['text']}",
                source_file=f"{req['sid']}#{i}",
                added_by="memlife",
            )
            failed += not r.get("success")
        except Exception:  # one bad turn is a lost memory, not a dead run
            failed += 1
    return {"ok": True, "failed": failed}


def _search_item(hit: dict) -> dict:
    """One search hit as an adapter item: text, the `[date]` it opens with, the similarity."""
    text = hit.get("text") or hit.get("content") or ""
    item = {"text": text}
    if m := _DATE.match(text):
        item["date"] = m.group(1)
    if isinstance(hit.get("similarity"), int | float):
        item["score"] = float(hit["similarity"])
    return item


def _op_query(ms, req: dict) -> dict:
    """Search the palace and return the hits as items."""
    r = ms.tool_search(query=req["text"], limit=req["k"])
    if "error" in r:
        return {"ok": False, "error": str(r["error"])}
    return {"ok": True, "items": [_search_item(h) for h in r.get("results") or []]}


def _op_forget(ms, req: dict) -> dict:
    """Delete the drawers that hold every subject word (the best hit when none does)."""
    subj = _words(req["subject"])
    r = ms.tool_search(query=req["subject"], limit=10)
    hits = r.get("results") or []
    pick = [h for h in hits if all(w in (h.get("text") or "").casefold() for w in subj)]
    n = 0
    for h in pick or hits[:1]:
        did = h.get("drawer_id") or h.get("id")
        if did and ms.tool_delete_drawer(did).get("success"):
            n += 1
    return {"ok": True, "deleted": n}


def _op_export(ms, req: dict) -> dict:
    """Return the full text of every drawer, 100 per page."""
    out, off = [], 0
    while True:
        page = ms.tool_list_drawers(limit=100, offset=off)
        rows = page.get("drawers") or []
        for d in rows:
            full = ms.tool_get_drawer(d["drawer_id"])
            out.append(full.get("content") or d.get("content_preview") or "")
        if len(rows) < 100:
            break
        off += 100
    return {"ok": True, "texts": out}


_HANDLERS = {"ingest": _op_ingest, "query": _op_query, "forget": _op_forget, "export": _op_export}


def _handle(ms, req: dict) -> dict:
    """The reply to one request."""
    op = req["op"]
    if op == "ping":
        return {"ok": True}
    if op in _HANDLERS:
        return _HANDLERS[op](ms, req)
    return {"ok": False, "error": f"unknown op {op}"}


def main() -> None:
    """Answer one JSON request per stdin line until `close`."""
    chan = os.fdopen(
        os.dup(1), "w", encoding="utf-8", newline="\n"
    )  # private channel: fd 1 may be redirected by the rival
    _guard()
    import mempalace.mcp_server as ms

    def reply(obj: dict) -> None:
        chan.write(json.dumps(obj, ensure_ascii=True) + "\n")
        chan.flush()

    sys.stdout = sys.stderr  # library prints must not corrupt the protocol channel
    for line in sys.__stdin__:
        req = json.loads(line)
        try:
            if req["op"] == "close":
                reply({"ok": True})
                return
            reply(_handle(ms, req))
        except Exception as exc:  # reported to the adapter as an error miss
            reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})


if __name__ == "__main__":
    main()
