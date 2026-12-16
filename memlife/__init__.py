"""MemLife: a public, rerunnable memory benchmark.

The package holds the dataset generator (gen), the runner (run), the scorer (score), the
report writer (report) and the hash checker (verify), with one adapter per memory system under
`adapters/`. Everything except `run` and the Keepfold adapter uses the standard library only, so
a stranger can rerun the scoring without installing Keepfold. Start with `python -m memlife`.
"""
