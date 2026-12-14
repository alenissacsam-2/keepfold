# Memobase import fixtures (R81 T14)

Hand-written, invented data (Asha and friends); never a real export. Memobase has no export, so
the dump format is the adapter's own (see the module docstring); the row shapes follow
`models/response.py` and `models/blob.py` of `memodb-io/memobase` at 358c16b.

- `dump_users.json`: project dump with two users. u1 has profiles (name, an interest with two
  older `profile_delta` texts, a life_event, an unknown topic), three events (one tip, one delta
  equal to the live line), a gist, and chat, doc, summary, code and image blobs. u2 has one
  profile on an unknown topic.
- `unit_envelope.json`: one user unit whose lists are the API's own `{"data": ...}` responses.
- `users.jsonl`: one user unit per line, with a blank line and a bad line.
- `poisoned.json`: injection text, forbidden keys at every level, wrong types, a bad date. Only
  safe records and counted skips come out.

## Real export (layer 2): skipped, 14 Dec 2026

No real-system fixture.
Tried: `ghcr.io/memodb-io/memobase@sha256:1647d7c706434273f9b5738cadec767ff9b90af0010156198740a191a1e0262f`
with `pgvector/pgvector@sha256:5b07d56d9dff59b4dcfa6bb385f1870c9c4a2f30389bab4444e8d361e0739061` and
`redis@sha256:6b645a37f49b0546582468706b32e71a8b7fbb5ba4583d0f9e27a8004716b738` (vendor images). The server
asserts `llm_api_key` is set and then calls the model at startup (`llm_sanity_check`, no switch);
it exited with `LLM sanity check failed`. No local OpenAI-compatible endpoint was running and no key or
stub model was used, so no profile or blob could be written. Containers and volumes removed.
