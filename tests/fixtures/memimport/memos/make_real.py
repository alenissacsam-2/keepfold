"""NOT run by the test suite. Layer 2 fixture maker (R81 T22 / EDGE B3 T1): real MemoryOS 2.0.33.

Usage (own throwaway venv, never the repo's):
  uv venv --python 3.12 mo && uv pip install --only-binary :all: MemoryOS==2.0.33
  python make_real.py <work dir> <out dir>
Real `NaiveTextMemory` and real `TextualMemoryItem` models: add, update, dump (the dump is the
list of `item.model_dump()` the adapter calls a bare list). The extractor LLM is never used, so
its factory is replaced by a stub (no key, no network, no server). The tree and general memories
need Neo4j or a vector store and an embedder, so they are not covered. Synthetic data only.
Writes <out dir>/real_naive.json.
"""

import os
import sys

work, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
os.environ.update(HOME=work, USERPROFILE=work, MEMOS_BASE_PATH=work)

from memos.configs.memory import NaiveTextMemoryConfig  # noqa: E402
from memos.llms.factory import LLMFactory  # noqa: E402
from memos.memories.textual.item import TextualMemoryItem  # noqa: E402
from memos.memories.textual.naive import NaiveTextMemory  # noqa: E402

LLMFactory.from_config = staticmethod(lambda *a, **k: object())
cfg = NaiveTextMemoryConfig.model_validate(
    {"extractor_llm": {"backend": "ollama", "config": {"model_name_or_path": "unused"}}}
)
mem = NaiveTextMemory(cfg)


def item(text: str, **meta) -> TextualMemoryItem:
    return TextualMemoryItem(memory=text, metadata={"user_id": "asha", "session_id": "s1", **meta})


mem.add(
    [
        item(
            "Asha lives in Kochi.",
            type="fact",
            memory_type="LongTermMemory",
            key="home",
            tags=["profile"],
            status="archived",
            created_at="2026-03-01T08:00:00",
            updated_at="2026-04-10T08:00:00",
        ),
        item(
            "Asha moved to Bengaluru in April 2026.",
            type="fact",
            memory_type="LongTermMemory",
            key="home",
            tags=["profile"],
            created_at="2026-04-10T08:00:00",
            updated_at="2026-04-10T08:00:00",
        ),
        item(
            "Asha is preparing for the GATE exam.",
            type="opinion",
            memory_type="UserMemory",
            key="goal",
            tags=["study", "exam"],
            created_at="2026-03-15T08:00:00",
            updated_at="2026-03-15T08:00:00",
        ),
    ]
)
first = mem.memories[2]["id"]
mem.update(
    first,
    item(
        "Asha is preparing for the GATE exam in February.",
        type="opinion",
        memory_type="UserMemory",
        key="goal",
        tags=["study", "exam"],
        created_at="2026-03-15T08:00:00",
        updated_at="2026-05-02T08:00:00",
    ),
)
dump_dir = os.path.join(work, "dump")
mem.dump(dump_dir)
with open(os.path.join(dump_dir, cfg.memory_filename), encoding="utf-8") as f:
    text = f.read()
with open(os.path.join(out, "real_naive.json"), "w", encoding="utf-8", newline="\n") as f:
    f.write(text)  # LF line endings in the checked-in file
