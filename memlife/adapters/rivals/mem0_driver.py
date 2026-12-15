"""JSON-lines driver for Mem0 OSS 2.2.1. Runs in Mem0's own venv, never in Keepfold's.

One request per stdin line, one reply per stdout line. All stores live under the `root` the
adapter passes via env `MEMLIFE_ROOT`; the driver aborts if a resolved path is outside it.

Mode: `infer=False` unless env `MEMLIFE_MEM0_INFER=1`. With `infer=False` every turn is stored
raw with its embedding and no LLM is called (the LLM config holds a dummy key that is never
used). With `infer=1` the LLM is an OpenAI-compatible endpoint named by env
`MEMLIFE_MEM0_LLM_BASE_URL` and `MEMLIFE_MEM0_LLM_MODEL` (key in `MEMLIFE_MEM0_LLM_KEY`, if any).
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
INFER = os.environ.get("MEMLIFE_MEM0_INFER") == "1"
MODEL = os.environ.get("MEMLIFE_MEM0_EMBED_MODEL") or "BAAI/bge-small-en-v1.5"
USER = "memlife"


def _inside(p: str | Path) -> bool:
    try:
        Path(p).resolve().relative_to(ROOT)
        return True
    except ValueError:
        return False


def _guard() -> None:
    """Abort unless every path Mem0 would touch is under the temp root (never ~/.mem0)."""
    from mem0.configs.base import mem0_dir

    for p in (mem0_dir, Path.home()):
        if not _inside(p):
            sys.stderr.write(f"path escape: {p} not under {ROOT}\n")
            sys.exit(3)


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.casefold()) if len(w) > 2]


def _config() -> dict:
    llm_cfg: dict = {"api_key": "unused-when-infer-is-false"}
    if INFER:
        llm_cfg = {
            "api_key": os.environ.get("MEMLIFE_MEM0_LLM_KEY") or "none",
            "openai_base_url": os.environ["MEMLIFE_MEM0_LLM_BASE_URL"],
            "model": os.environ["MEMLIFE_MEM0_LLM_MODEL"],
        }
    return {
        "vector_store": {
            "provider": "qdrant",  # embedded local mode: a folder, no server
            "config": {
                "collection_name": "memlife",
                "path": str(ROOT / "qdrant"),
                "embedding_model_dims": 384,
                "on_disk": True,
            },
        },
        "embedder": {"provider": "fastembed", "config": {"model": MODEL, "embedding_dims": 384}},
        "llm": {"provider": "openai", "config": llm_cfg},
        "history_db_path": str(ROOT / "mem0" / "history.db"),
    }


def main() -> None:
    chan = os.fdopen(
        os.dup(1), "w", encoding="utf-8", newline="\n"
    )  # private channel: fd 1 may be redirected by the rival
    _guard()
    from mem0 import Memory

    mem = Memory.from_config(_config())
    flt = {"user_id": USER}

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
                if INFER:  # the LLM decides which facts to keep; one call per session
                    msgs = [
                        {"role": t["role"], "content": f"[{req['date']}] {t['text']}"}
                        for t in req["turns"]
                        if t["text"].strip()
                    ]
                    try:
                        mem.add(msgs, user_id=USER, metadata={"sid": req["sid"]}, infer=True)
                    except Exception:
                        failed += len(msgs)
                else:
                    for i, t in enumerate(req["turns"]):
                        try:
                            body = f"[{req['date']}] {t['role']}: {t['text']}"
                            mem.add(
                                [{"role": t["role"], "content": body}],
                                user_id=USER,
                                metadata={"sid": f"{req['sid']}#{i}", "date": req["date"]},
                                infer=False,
                            )
                        except Exception:  # one bad turn is a lost memory, not a dead run
                            failed += 1
                reply({"ok": True, "failed": failed})
            elif op == "query":
                r = mem.search(req["text"], top_k=req["k"], filters=flt, threshold=0.0)
                items = []
                for h in r.get("results") or []:
                    text = h.get("memory") or ""
                    it = {"text": text}
                    if m := _DATE.match(text):
                        it["date"] = m.group(1)
                    if isinstance(h.get("score"), int | float):
                        it["score"] = float(h["score"])
                    items.append(it)
                reply({"ok": True, "items": items})
            elif op == "forget":
                subj = _words(req["subject"])
                r = mem.search(req["subject"], top_k=10, filters=flt, threshold=0.0)
                hits = r.get("results") or []
                pick = [h for h in hits if all(w in h.get("memory", "").casefold() for w in subj)]
                n = 0
                for h in pick or hits[:1]:
                    mem.delete(h["id"])
                    n += 1
                reply({"ok": True, "deleted": n})
            elif op == "export":
                r = mem.get_all(filters=flt, top_k=1_000_000)
                rows = r.get("results") or []
                reply({"ok": True, "texts": [h.get("memory") or "" for h in rows]})
            elif op == "close":
                mem.close()
                reply({"ok": True})
                return
            else:
                reply({"ok": False, "error": f"unknown op {op}"})
        except Exception as exc:  # reported to the adapter as an error miss
            reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})


if __name__ == "__main__":
    main()
