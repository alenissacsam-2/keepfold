"""NOT run by the test suite. Layer 2 fixture maker (R81 T22): real mem0ai 2.2.1 OSS.

Usage (own throwaway venv, never the repo's):
  uv venv m0 && uv pip install --only-binary :all: mem0ai==2.2.1
  set HOME/USERPROFILE=<empty dir> MEM0_TELEMETRY=False MEM0_DIR=<empty dir>
  python make_real.py <work dir> <out dir>
Real Memory + real local qdrant store + real SQLite history. Only the embedder and the LLM are
stubbed (no key, no network; add(..., infer=False) never calls the LLM). Synthetic data only.
Writes real_oss_list.json (get_all payload), real_with_history.json (results + history rows).
"""

import hashlib
import json
import os
import sys

work, out = sys.argv[1], sys.argv[2]
os.environ["MEM0_TELEMETRY"] = "False"
os.environ["MEM0_DIR"] = os.path.join(work, "mem0dir")

from mem0 import Memory  # noqa: E402
from mem0.embeddings.base import EmbeddingBase  # noqa: E402
from mem0.utils.factory import EmbedderFactory, LlmFactory  # noqa: E402

DIMS = 8


class Fake(EmbeddingBase):
    def embed(self, text, memory_action=None):
        h = hashlib.sha256(str(text).encode()).digest()
        return [b / 255 for b in h[:DIMS]]


EmbedderFactory.create = staticmethod(lambda *a, **k: Fake())
LlmFactory.create = staticmethod(lambda *a, **k: object())

m = Memory.from_config(
    {
        "vector_store": {
            "provider": "qdrant",
            "config": {
                "path": os.path.join(work, "qdrant"),
                "embedding_model_dims": DIMS,
                "collection_name": "t22",
                "on_disk": True,
            },
        },
        "history_db_path": os.path.join(work, "history.db"),
        "version": "v1.1",
    }
)
U = {"user_id": "asha"}
m.add("Asha likes strong filter coffee", infer=False, metadata={"source": "chat"}, **U)
a = m.add("Asha is learning Rust for the data pipeline", infer=False, **U)
m.add("Ravi prefers morning standups", infer=False, user_id="ravi", agent_id="planner")
mid = a["results"][0]["id"]
m.update(mid, "Asha is learning Rust and SQL for the data pipeline")
b = m.add("Asha has a cat named Mochi", infer=False, **U)
m.delete(b["results"][0]["id"])
got = m.get_all(filters={"user_id": "asha"})
asha = m.get_all(filters={"user_id": "asha"})
with open(os.path.join(out, "raw_asha.json"), "w") as f:
    json.dump(asha, f, indent=1, default=str)
ravi = m.get_all(filters={"user_id": "ravi"})
with open(os.path.join(out, "raw_ravi.json"), "w") as f:
    json.dump(ravi, f, indent=1, default=str)
hist = {r["id"]: m.history(r["id"]) for r in got["results"]}
hist[b["results"][0]["id"]] = m.history(b["results"][0]["id"])
with open(os.path.join(out, "raw_history.json"), "w") as f:
    json.dump(hist, f, indent=1, default=str)

# The two checked-in fixtures, from the raw dumps above.
res = got["results"] + m.get_all(filters={"user_id": "ravi"})["results"]
with open(os.path.join(out, "real_oss_list.json"), "w") as f:
    json.dump({"results": res}, f, indent=1)
with open(os.path.join(out, "real_with_history.json"), "w") as f:
    json.dump(
        {"results": res, "history": [h for rows in hist.values() for h in rows]},
        f,
        indent=1,
    )
