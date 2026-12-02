# Search bench fixture

- `docs.jsonl`: 312 made-up documents (notes, saved AI-chat excerpts, browsing visits) in English, Hindi and Malayalam.
- `questions.jsonl`: the 116 bench questions. 0.8.0's search settings were tuned on them.
- `heldout.jsonl`: 38 more questions over the same documents, in the same schema (`rel`: 2 = the answer, 1 = related; `{}` = a zero-hit question). Provenance: written by an AI agent on 30 Nov 2026, after 0.8.0's tuning; not used to choose a setting until 0.9.0's Hindi and Malayalam word list, whose held-out scores were read before a second version of it was dropped, and read again for the first-and-latest order, whose cut was chosen on the 116 (both 2 Dec 2026). The agent wrote them from the documents. It did not use the existing questions or any per-question result. `scripts/bench_search.py` reports them in their own section and never mixes them into the 116.
