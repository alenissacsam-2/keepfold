"""JSON-lines driver for Basic Memory 1.0.0. Runs in its own venv, never in Keepfold's.

One request per stdin line, one reply per stdout line. All state lives under env `MEMLIFE_ROOT`;
the driver aborts if the resolved config dir, project home or user home leave it. Uses the same
`bm_*` tool functions `bm tool ...` calls, in one process (a CLI spawn per call is seconds).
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
    """Abort unless every path Basic Memory touches is under the temp root (not ~/basic-memory)."""
    from basic_memory.config import ConfigManager
    from basic_memory.config_models import resolve_data_dir

    cfg = ConfigManager().config
    paths = [resolve_data_dir(), Path.home(), *(Path(e.path) for e in cfg.projects.values())]
    for p in paths:
        if not _inside(p):
            sys.stderr.write(f"path escape: {p} not under {ROOT}\n")
            sys.exit(3)


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.casefold()) if len(w) > 2]


def main() -> None:
    chan = os.fdopen(
        os.dup(1), "w", encoding="utf-8", newline="\n"
    )  # private channel: fd 1 may be redirected by the rival
    _guard()
    import asyncio

    from basic_memory import db
    from basic_memory.cli.commands.command_utils import project_or_default
    from basic_memory.cli.commands.routing import force_routing
    from basic_memory.index.local_schedulers import drain_background_tasks
    from basic_memory.index.note_content_materialization import drain_pending_materializations
    from basic_memory.mcp.tools.delete import bm_delete
    from basic_memory.mcp.tools.ranked_search import bm_search
    from basic_memory.mcp.tools.write import bm_write
    from pydantic import validate_call

    loop = (
        asyncio.new_event_loop()
    )  # one loop and one DB for the whole run: a call per `bm` spawn costs seconds
    project = project_or_default(None)
    checked: dict = {}

    def tool(fn, **kw):
        v = checked.setdefault(fn, validate_call(fn))
        with force_routing(local=True, cloud=False):
            return loop.run_until_complete(
                v(**kw, project=project, output_format="json", context=None)
            )

    def settle() -> None:
        """What `bm tool` does at exit: drain queued file writes and vector sync."""
        loop.run_until_complete(drain_pending_materializations())
        loop.run_until_complete(drain_background_tasks())

    def reply(obj: dict) -> None:
        chan.write(json.dumps(obj, ensure_ascii=True) + "\n")
        chan.flush()

    sys.stdout = sys.stderr  # tool prints must not corrupt the channel
    for line in sys.__stdin__:
        req = json.loads(line)
        op = req["op"]
        try:
            if op == "ping":
                reply({"ok": True})
            elif op == "ingest":
                failed = 0
                for i, t in enumerate(req["turns"]):
                    try:
                        tool(
                            bm_write,
                            title=f"{req['sid']}-{i}",
                            directory="chat",
                            content=f"[{req['date']}] {t['role']}: {t['text']}",
                        )
                    except Exception:  # one bad turn is a lost memory, not a dead run
                        failed += 1
                settle()
                reply({"ok": True, "failed": failed})
            elif op == "query":
                r = tool(bm_search, query=req["text"], page_size=req["k"])
                reply(
                    {
                        "ok": True,
                        "items": [{k: v for k, v in i.items() if k != "_id"} for i in _items(r)],
                    }
                )
            elif op == "forget":
                subj = _words(req["subject"])
                hits = _items(tool(bm_search, query=req["subject"], page_size=10))
                pick = [h for h in hits if all(w in h["text"].casefold() for w in subj)]
                n = 0
                for h in pick or hits[:1]:
                    tool(bm_delete, identifier=h["_id"])
                    n += 1
                settle()
                reply({"ok": True, "deleted": n})
            elif op == "export":
                reply({"ok": True, "texts": _export()})
            elif op == "close":
                settle()
                loop.run_until_complete(db.shutdown_db())
                reply({"ok": True})
                return
            else:
                reply({"ok": False, "error": f"unknown op {op}"})
        except Exception as exc:  # reported to the adapter as an error miss
            reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})


def _items(r: dict) -> list[dict]:
    out = []
    for h in r.get("results") or []:
        text = str(h.get("content") or h.get("matched_chunk") or "")
        it = {"text": text, "_id": h.get("permalink") or h.get("file_path")}
        if m := _DATE.match(text):
            it["date"] = m.group(1)
        if isinstance(h.get("score"), int | float):
            it["score"] = float(h["score"])
        out.append(it)
    return out


def _export() -> list[str]:
    return [
        p.read_text("utf-8", errors="replace")
        for p in sorted(Path(os.environ["BASIC_MEMORY_HOME"]).rglob("*.md"))
    ]


if __name__ == "__main__":
    main()
