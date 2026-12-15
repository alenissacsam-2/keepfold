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


def main() -> None:
    chan = os.fdopen(
        os.dup(1), "w", encoding="utf-8", newline="\n"
    )  # private channel: fd 1 may be redirected by the rival
    _guard()
    import mempalace.mcp_server as ms

    tools_read = tools_write = ms

    def reply(obj: dict) -> None:
        chan.write(json.dumps(obj, ensure_ascii=True) + "\n")
        chan.flush()

    sys.stdout = sys.stderr  # library prints must not corrupt the protocol channel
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
                        r = tools_write.tool_add_drawer(
                            wing="memlife",
                            room="chat",
                            content=f"[{req['date']}] {t['role']}: {t['text']}",
                            source_file=f"{req['sid']}#{i}",
                            added_by="memlife",
                        )
                        failed += not r.get("success")
                    except Exception:  # one bad turn is a lost memory, not a dead run
                        failed += 1
                reply({"ok": True, "failed": failed})
            elif op == "query":
                r = tools_read.tool_search(query=req["text"], limit=req["k"])
                if "error" in r:
                    reply({"ok": False, "error": str(r["error"])})
                    continue
                items = []
                for h in r.get("results") or []:
                    text = h.get("text") or h.get("content") or ""
                    it = {"text": text}
                    if m := _DATE.match(text):
                        it["date"] = m.group(1)
                    if isinstance(h.get("similarity"), int | float):
                        it["score"] = float(h["similarity"])
                    items.append(it)
                reply({"ok": True, "items": items})
            elif op == "forget":
                subj = _words(req["subject"])
                r = tools_read.tool_search(query=req["subject"], limit=10)
                hits = r.get("results") or []
                pick = [h for h in hits if all(w in (h.get("text") or "").casefold() for w in subj)]
                n = 0
                for h in pick or hits[:1]:
                    did = h.get("drawer_id") or h.get("id")
                    if did and tools_write.tool_delete_drawer(did).get("success"):
                        n += 1
                reply({"ok": True, "deleted": n})
            elif op == "export":
                out, off = [], 0
                while True:
                    page = tools_write.tool_list_drawers(limit=100, offset=off)
                    rows = page.get("drawers") or []
                    for d in rows:
                        full = tools_write.tool_get_drawer(d["drawer_id"])
                        out.append(full.get("content") or d.get("content_preview") or "")
                    if len(rows) < 100:
                        break
                    off += 100
                reply({"ok": True, "texts": out})
            elif op == "close":
                reply({"ok": True})
                return
            else:
                reply({"ok": False, "error": f"unknown op {op}"})
        except Exception as exc:  # reported to the adapter as an error miss
            reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})


if __name__ == "__main__":
    main()
