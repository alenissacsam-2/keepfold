"""NOT run by the test suite. Layer 2 fixture maker (R81 T22 / EDGE B3 T1): real langmem 0.0.30.

Usage (own throwaway venv, never the repo's):
  uv venv --python 3.12 lm && uv pip install --only-binary :all: langmem==0.0.30
  python make_real.py <out dir>
Real langgraph InMemoryStore and the real langmem MemoryStoreManager. No LLM is called: the
items are written by manager.put and by store.put in the exact shape langmem's extractor uses
(`{"kind": schema.__repr_name__(), "content": schema.model_dump(mode="json")}`, extraction.py).
The dump is the three-line loop of the adapter's docstring. Synthetic data only (Asha).
"""
import json
import sys
import time

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langgraph.store.memory import InMemoryStore
from langmem import create_memory_store_manager
from langmem.knowledge.extraction import Memory

out = sys.argv[1]
store = InMemoryStore()
mgr = create_memory_store_manager(GenericFakeChatModel(messages=iter([])), store=store,
                                  namespace=("memories", "{user_id}"))
cfg = {"configurable": {"user_id": "asha"}}


def put(key: str, content: str) -> None:
    v = Memory(content=content)
    store.put(("memories", "asha"), key,
              {"kind": v.__repr_name__(), "content": v.model_dump(mode="json")})


put("m-coffee", "Asha likes strong filter coffee.")
put("m-rust", "Asha is learning Rust for the data pipeline.")
time.sleep(1.1)  # a later updated_at for the changed fact
put("m-rust", "Asha is learning Rust and SQL for the data pipeline.")
mgr.put("m-flat", {"memory": "Asha studies in the evening."}, config=cfg)
with open(f"{out}/real_store_items.jsonl", "w", encoding="utf-8", newline="\n") as f:
    for ns in store.list_namespaces():
        for i in store.search(ns, limit=100000):
            f.write(json.dumps(i.dict()) + "\n")
