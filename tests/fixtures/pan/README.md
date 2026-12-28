# Pan-phonemic fixture (E2.12)

Made-up data for the cross-script experiment in `docs/benchmarks/prereg/E-PAN.md`. No owner data.

- `docs.jsonl`: 150 notes. `pn-*` hold one target word each (Devanagari, Malayalam, Bengali, Tamil,
  Urdu, Latin); `pd-*` are sound-alike decoys for the traps; `px-*` are distractors.
- `queries.jsonl`: 100 queries (`p-*`) in another script or a loose romanisation of the target word.
  `rel` holds the one target at gain 2. `cat` is the category A to G from the prereg.
- `traps.jsonl`: 20 sound-alike queries (`t-*`) with no target. `decoy` names the page that must
  NOT reach the top 5.

Split for fitting: even ids are fit data; odd ids are read once.
