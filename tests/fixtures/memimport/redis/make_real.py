# ruff: noqa: E501
"""NOT run by the test suite. Layer 2 fixture maker (real Redis Agent Memory Server, 14 Dec 2026).

Server: `redislabs/agent-memory-server` (digest in README) on `redis/redis-stack-server`, run in Docker with
`DISABLE_AUTH=true`, no API key. Stdlib only, no client package. Usage:
  python make_real.py http://127.0.0.1:18000 <out dir>
Writes two synthetic working memories (PUT /v1/working-memory/{id}), then exports the way
docs/import/redis.md says: GET the session list, GET each session, save `{"sessions": [...]}`.
Long-term memories are NOT covered: storing one needs an embedding call (OpenAI key); the server
answered `AuthenticationError` and the search returned nothing. Synthetic data only (Asha).
"""

import json
import sys
import urllib.parse
import urllib.request

base, out = sys.argv[1].rstrip("/"), sys.argv[2]


def call(method: str, path: str, body: object = None) -> object:
    req = urllib.request.Request(
        base + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def mem(i: str, text: str, kind: str, topics: list[str], **kw: object) -> dict:
    return {
        "id": i,
        "text": text,
        "memory_type": kind,
        "topics": topics,
        "entities": ["Asha"],
        "user_id": "asha",
        "namespace": "demo",
        **kw,
    }


sessions = {
    "asha-s1": {
        "messages": [
            {
                "role": "user",
                "content": "I am Asha, a second-year CS student. My databases exam is on 12 March.",
            },
            {"role": "assistant", "content": "Noted. Do you want revision reminders?"},
            {"role": "user", "content": "Yes, but only in the evening; I study best after 7 pm."},
        ],
        "memories": [
            mem(
                "mem-asha-pref",
                "Asha studies best after 7 pm.",
                "semantic",
                ["study", "preference"],
            ),
            mem(
                "mem-asha-exam",
                "Asha has a databases exam on 12 March.",
                "episodic",
                ["exam"],
                event_date="2027-03-12T09:00:00Z",
            ),
        ],
        "data": {"course": "CS201"},
    },
    "asha-s2": {
        "messages": [
            {
                "role": "user",
                "content": "Can you plan my week? The OS assignment is due on Friday.",
            },
            {
                "role": "assistant",
                "content": "Sure. Two evenings for the OS assignment, one for revision.",
            },
        ],
        "memories": [
            mem(
                "mem-asha-os",
                "The OS assignment is due on Friday.",
                "episodic",
                ["deadline"],
                pinned=True,
            )
        ],
        "data": {},
    },
}
for sid, wm in sessions.items():
    call(
        "PUT",
        f"/v1/working-memory/{sid}",
        {"session_id": sid, "user_id": "asha", "namespace": "demo", **wm},
    )
ids = sorted(call("GET", "/v1/working-memory/?user_id=asha")["sessions"])
q = "?user_id=asha&namespace=demo"
export = {"sessions": [call("GET", f"/v1/working-memory/{urllib.parse.quote(s)}{q}") for s in ids]}
with open(f"{out}/real_working_memory.json", "w", encoding="utf-8", newline="\n") as f:
    json.dump(export, f, indent=2)
    f.write("\n")
