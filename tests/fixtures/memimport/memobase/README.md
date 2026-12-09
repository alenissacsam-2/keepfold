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
