"""JSON-lines driver for Graphiti (graphiti-core 0.31.2) on embedded Kuzu. Runs in Graphiti's own
venv, never in Keepfold's.

One request per stdin line, one reply per stdout line. All stores live under the `root` the
adapter passes via env `MEMLIFE_ROOT`; the driver aborts if a resolved path is outside it.

Graphiti needs an LLM to build its graph (`add_episode`). The LLM is an OpenAI-compatible
endpoint named by env `MEMLIFE_GRAPHITI_LLM_BASE_URL` and `MEMLIFE_GRAPHITI_LLM_MODEL` (key in
`MEMLIFE_GRAPHITI_LLM_KEY`, if any). The embedder is local fastembed, so the only paid surface is
that LLM. Env `MEMLIFE_GRAPHITI_STUB=1` swaps in a stub LLM that extracts nothing: it exists only
to test this protocol and the deletion byte scan with no key; its results are not Graphiti's.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(os.environ["MEMLIFE_ROOT"]).resolve()
_WORD = re.compile(r"\w+", re.UNICODE)
GID = "memlife"
MODEL = os.environ.get("MEMLIFE_GRAPHITI_EMBED_MODEL") or "BAAI/bge-small-en-v1.5"
STUB = os.environ.get("MEMLIFE_GRAPHITI_STUB") == "1"
WARM = os.environ.get("MEMLIFE_GRAPHITI_WARM") == "1"  # model download only, no LLM call ever
DIM = 384


def _inside(p: str | Path) -> bool:
    try:
        Path(p).resolve().relative_to(ROOT)
        return True
    except ValueError:
        return False


def _guard() -> None:
    """Abort unless every path Graphiti would touch is under the temp root (never ~/.cache)."""
    for p in (Path.home(), Path(os.environ["MEMLIFE_KUZU"])):
        if not _inside(p):
            sys.stderr.write(f"path escape: {p} not under {ROOT}\n")
            sys.exit(3)


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.casefold()) if len(w) > 2]


def _build():
    from fastembed import TextEmbedding
    from graphiti_core import Graphiti
    from graphiti_core.cross_encoder.client import CrossEncoderClient
    from graphiti_core.driver.kuzu_driver import KuzuDriver
    from graphiti_core.embedder.client import EmbedderClient
    from graphiti_core.llm_client.config import LLMConfig
    from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient

    te = TextEmbedding(model_name=MODEL)

    class LocalEmbedder(EmbedderClient):
        async def create(self, input_data):
            text = input_data if isinstance(input_data, str) else " ".join(map(str, input_data))
            return next(iter(te.embed([text]))).tolist()

        async def create_batch(self, input_data_list):
            return [v.tolist() for v in te.embed(list(input_data_list))]

    class NoRerank(CrossEncoderClient):  # default search is RRF; never reached, never an LLM call
        async def rank(self, query, passages):
            return [(p, 1.0) for p in passages]

    if STUB:
        llm = _stub_llm()
    else:
        llm = OpenAIGenericClient(
            config=LLMConfig(
                api_key=os.environ.get("MEMLIFE_GRAPHITI_LLM_KEY") or "none",
                model=os.environ.get("MEMLIFE_GRAPHITI_LLM_MODEL") or "unset",
                base_url=os.environ.get("MEMLIFE_GRAPHITI_LLM_BASE_URL") or "http://127.0.0.1:9/v1",
            )
        )
    return Graphiti(
        graph_driver=KuzuDriver(db=os.environ["MEMLIFE_KUZU"]),
        llm_client=llm,
        embedder=LocalEmbedder(),
        cross_encoder=NoRerank(),
    )


def _stub_llm():
    """An LLM that extracts nothing: every structured field is its empty value."""
    from graphiti_core.llm_client.client import LLMClient
    from graphiti_core.llm_client.config import LLMConfig

    class Stub(LLMClient):
        def __init__(self):
            super().__init__(LLMConfig(api_key="stub", model="stub"), cache=False)

        async def _generate_response(self, messages, response_model=None, *_a, **_kw):
            if response_model is None:
                return {}
            out = {}
            for name, f in response_model.model_fields.items():
                if f.is_required():
                    out[name] = [] if "list" in str(f.annotation) else ""
            return out

    return Stub()


class _Graph:
    """The Graphiti instance and the event loop that runs its coroutines."""

    def __init__(self) -> None:
        self.run = asyncio.new_event_loop().run_until_complete
        self.g = _build()
        # 0.31.2: KuzuDriver never sets `_database`, which add_episode reads
        self.g.driver._database = GID
        # 0.31.2: KuzuDriver.build_indices_and_constraints is a no-op, so the FTS indexes that
        # search needs are made through the maintenance ops (Kuzu ships FTS statically)
        self.run(self.g.driver.graph_ops.build_indices_and_constraints(self.g.driver))

    def episodes(self) -> list:
        """Every episode stored for the group."""
        when = datetime(2100, 1, 1, tzinfo=UTC)
        return self.run(self.g.retrieve_episodes(when, 1_000_000, [GID]))


def _op_warm(graph: _Graph, req: dict) -> dict:
    """Embed once so the model is cached; never calls the LLM."""
    graph.run(graph.g.embedder.create("warm up the model"))
    return {"ok": True}


def _op_ingest(graph: _Graph, req: dict) -> dict:
    """Add each chat turn as one episode; count the turns that failed."""
    failed = 0
    when = datetime.fromisoformat(req["date"]).replace(tzinfo=UTC)
    for i, t in enumerate(req["turns"]):
        try:
            graph.run(
                graph.g.add_episode(
                    name=f"{req['sid']}#{i}",
                    episode_body=f"{t['role']}: {t['text']}",
                    source_description="memlife chat turn",
                    reference_time=when,
                    group_id=GID,
                )
            )
        except Exception as exc:  # one bad turn is a lost memory, not a dead run
            sys.stderr.write(f"ingest failed: {type(exc).__name__}: {exc}\n")
            failed += 1
    return {"ok": True, "failed": failed}


def _op_query(graph: _Graph, req: dict) -> dict:
    """Search the graph and return the matching facts as items."""
    edges = graph.run(graph.g.search(req["text"], group_ids=[GID], num_results=req["k"]))
    items = []
    for e in edges:
        item = {"text": e.fact}
        if e.valid_at:
            item["date"] = e.valid_at.date().isoformat()
        items.append(item)
    return {"ok": True, "items": items}


def _op_forget(graph: _Graph, req: dict) -> dict:
    """Remove the episodes that hold every subject word (the one behind the top fact if none)."""
    subj = _words(req["subject"])
    eps = graph.episodes()
    pick = [e for e in eps if all(w in e.content.casefold() for w in subj)]
    if not pick:
        edges = graph.run(graph.g.search(req["subject"], group_ids=[GID], num_results=1))
        by_id = {e.uuid: e for e in eps}
        pick = [by_id[u] for e in edges for u in e.episodes[:1] if u in by_id]
    for e in pick:
        graph.run(graph.g.remove_episode(e.uuid))
    return {"ok": True, "deleted": len(pick)}


def _op_export(graph: _Graph, req: dict) -> dict:
    """Return the text of every episode and every fact."""
    from graphiti_core.edges import EntityEdge
    from graphiti_core.errors import GroupsEdgesNotFoundError

    texts = [e.content for e in graph.episodes()]
    # no facts yet is an empty list, not an error
    with contextlib.suppress(GroupsEdgesNotFoundError):
        texts += [x.fact for x in graph.run(EntityEdge.get_by_group_ids(graph.g.driver, [GID]))]
    return {"ok": True, "texts": texts}


_HANDLERS = {
    "warm": _op_warm,
    "ingest": _op_ingest,
    "query": _op_query,
    "forget": _op_forget,
    "export": _op_export,
}


def _handle(graph: _Graph, req: dict) -> dict:
    """The reply to one request."""
    op = req["op"]
    if op == "ping":
        return {"ok": True}
    if op in _HANDLERS:
        return _HANDLERS[op](graph, req)
    return {"ok": False, "error": f"unknown op {op}"}


def main() -> None:
    """Answer one JSON request per stdin line until `close`."""
    os.environ["MEMLIFE_KUZU"] = str(ROOT / "kuzu" / "graph.kuzu")
    (ROOT / "kuzu").mkdir(parents=True, exist_ok=True)
    chan = os.fdopen(
        os.dup(1), "w", encoding="utf-8", newline="\n"
    )  # private channel: fd 1 may be redirected by the rival
    _guard()
    graph = _Graph()

    def reply(obj: dict) -> None:
        chan.write(json.dumps(obj, ensure_ascii=True) + "\n")
        chan.flush()

    sys.stdout = sys.stderr  # library prints must not corrupt the protocol channel
    for line in sys.__stdin__:
        req = json.loads(line)
        try:
            if req["op"] == "close":
                graph.run(graph.g.close())
                reply({"ok": True})
                return
            reply(_handle(graph, req))
        except Exception as exc:  # reported to the adapter as an error miss
            reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})


if __name__ == "__main__":
    main()
