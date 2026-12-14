# Zep and Graphiti adapter fixtures (R81 T8)

Hand-written and synthetic (invented names and facts, no real data). Each input has a checked-in
golden, `<case>.records.jsonl`, in `memrec.to_dict` form. The golden is the spec: read it against
`src/keepfold/mem_zep.py` before regenerating it with `KEEPFOLD_WRITE_GOLDEN=1`.

The shapes follow the lead's Zep and Graphiti research, which cites the code and docs:

- Graphiti `graphiti_core/nodes.py:245-259` (`EpisodicNode`: `source` of message, json or text,
  `source_description`, `content`, `valid_at`, `entity_edges`) and `nodes.py:499-504`
  (`CommunityNode`, label `Community`), at commit 736cc2a.
- Graphiti `graphiti_core/edges.py:78-83` (`EpisodicEdge`, no `fact`) and `edges.py:258-290`
  (`EntityEdge`: `name`, `fact`, `fact_embedding`, `episodes`, `expired_at`, `valid_at`,
  `invalid_at`, `attributes`, plus `uuid`, `group_id`, `source_node_uuid`, `target_node_uuid`,
  `created_at`), at commit 736cc2a.
- Zep Cloud list calls (https://help.getzep.com/v3/reading-data-from-the-graph): nodes with
  `uuid`, `name`, `summary`, `labels`, `attributes`, `created_at`; edges as above; episodes;
  threads with `messages` (`role`, `content`, `created_at`).

The user rule (a node labelled `User`, or the `user_node_uuid`) and the thread shape are not
checked against a real export.

- `user_graph.json`: a Zep Cloud user graph: user node, a person node, a concept node, a node with
  no summary, a community node; live, invalidated and created-only user facts; a contradiction
  pair; facts of the person node; structural, dangling and community edges; a text and a json
  episode, a message episode; two threads. `user_id`, `graph_id` and `user_node_uuid` at the top.
- `graphiti.json`: a plain Graphiti export: no threads, no user node; message episodes in two
  groups (one out of order), plus a text episode.
- `dump/`: `nodes.json` (an object), `edges.json` (a list), `episodes.json` (an object with a bad
  item), `meta.json`; no `threads.json`.
- `poisoned.json`: instructions in a fact, a summary, an entity name and attributes. They must come
  through as plain data.

## Real export (layer 2): skipped, 14 Dec 2026

No real-system fixture.
Zep and Graphiti need a graph database (Neo4j, FalkorDB) plus an LLM and an embedder to store
anything; there is no local OpenAI-compatible endpoint here and no key or cloud account may be used,
so nothing was pulled or run. The user-node rule (label `User` or `user_node_uuid`) stays unverified.
