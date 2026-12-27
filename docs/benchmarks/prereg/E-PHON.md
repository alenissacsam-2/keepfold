# E-PHON: per-page romanised spelling variants (pre-registration)

Written 27 Dec 2026 06:52 IST, before any score of this experiment was read. Branch `lead/phon`
(from origin/main `8fa25e56`). Spec: `docs/design/v12/SEARCH-SOTA-27DEC.md` section 2 item 2 and
the B-PHON brief. Nothing here is tuned to a result.

## Question

Does matching Latin spelling variants per page ("biryani" finds "biriyani") lift romanised recall
without English sound-alike harm (card / cart, sleep / slip)?

## What the code does today

`keyword_arm._phon_term` makes a Latin query word meet other Latin spellings by sound only when
the keyword arm has no page for the word (`index.fts_any` false, the df == 0 gate, the `unseen`
test): then it ORs `latin : "<skeleton>"` into the phon match and `"<skeleton>"` into the phw
match. So with "biryani" (1 page) and "biriyani" (9 pages) in a vault, "biryani" finds its one
page only, and "biriyani" finds nine and never the one. And with no page for "cart", the same
skeleton match returns every page that holds "card" (`translit.fold`: d -> t).

## Arms (all four run in one process behind `keepfold.semantic.variants.ARM`)

For an eligible Latin query word w (4+ letters, no digit or `_`, no camelCase in the typed query,
`translit.skeleton(w)` of `VARIANT_MIN` or more letters, never a word in a script) V is the vault's
Latin surface words with w's skeleton. Every surviving v != w is queried **exactly** (`"v"`, no
prefix) in `fts`, and the pages found that are not in w's own match set (`"w"*`, what the keyword
arm finds) are phonetic-arm hits. The phw/phon `latin` skeleton match (the df == 0 path) is **not**
used for a Latin word in B, C and D: "no `phw MATCH skeleton` in the variant path".

- **A**: today (the df == 0 skeleton match; the variant path off). The baseline of every pair.
- **B**: variant path with the symmetric English-pair gate: v is dropped when **both** w and v are
  in EN_CORE (card/cart, sleep/slip, man/men blocked; biryani/biriyani kept, as one of them is no
  English word, and chapati/chapatti kept, as both are in the loanword list below).
- **C**: B plus the homograph gate: v is dropped too when w or v is in HOMOGRAPH = EN_CORE words
  that are also a word of a pack's romanised stopword list (`langpack.merged("stopwords",
  "roman")`) or of `keyword_arm._HINDUSTANI`, `_FINGLISH` or `_ARABIZI_WORDS`, 4+ letters
  (computed, not hand-picked; its size is reported in the results; the spec's "about 40 words").
- **D**: query-side loanword subtraction only: v is dropped when w is in EN_CORE (v is not tested).
  The simplest rival.

### Score of a variant hit

`_phonetic` today returns the phon terms' summed BM25 scaled to its best hit (`_top_one`), and
`rank` weights it by `W_PHON x w_kw` (0.6). A variant hit is the BM25 of the exact `fts` match of
v (`index.fts_scores`), summed over the variants of all the query's words, scaled to its own best
hit, times `w_var`, and added to the page's phonetic value; the arm is then divided by its maximum
when that is above 1. So a page found only by a variant scores `w_var x W_PHON` in the fusion, and
a query with no variant hit returns exactly today's arm (the rank dumps do not move for it). The
phonetic cover (`_cover(phon=True)`, which the floor reads under an embedder) counts a variant page
for the term of its word.

### Surface map, no new store (shipped unless a threshold below fails)

skeleton -> words, derived in RAM from the main table's `fts5vocab` (term, doc count), cached per
index generation (`store.gen`), built lazily at the first query and kept level by the scan thread
(`IndexStore._scan_steps`, beside the hot postings step). term -> skeleton is kept across
generations; only terms new since the last read are folded; a term the vocab no longer lists leaves
the map. FTS5's secure-delete and `optimize` (run by `IndexStore.scrub`) drop a forgotten page's
terms, and `scrub` refreshes the map. Only ASCII-letter terms of 4+ letters whose skeleton has
`VARIANT_MIN`+ letters are kept.

**Rival**: a `phw_vocab(skel, word, doc_count)` table maintained on write and purged in
`IndexStore.scrub`. It is built and benched **only if** the vocab-derived map breaches a
threshold: an incremental update (a refresh after one page's write) costs more than 50 ms, or the
first build costs more than 2 s, at 50,000 pages with about 200,000 distinct terms (a synthetic
vault of random words on D:, committed generator). Otherwise the rival is reported as not run.

### EN_CORE

SCOWL / ESDB from `github.com/en-wl/wordlist`, tag `rel-2026.02.25`, the tag's source archive
`wordlist-rel-2026.02.25.zip` (2,439,318 bytes), SHA-256
`98c973dd3326bbc7aa3373a7e6460065d04ed1f9a57b66dc362f80298fbf6fec`, downloaded to
a scratch folder on the build machine. The release has no plain list asset: the hunspell and aspell packages carry
the Kuenning affix notice, so the source tag's `data/scowl-pre.txt` (plain text, never executed;
nothing from the archive was run) is read directly. Licence: `Copyright` of the archive, the
HPND-family notice ("Copyright 2000-2026 by Kevin Atkinson ... Permission to use, copy, modify,
distribute, and sell any part of the English Speller Database ... or word lists created from it, is
hereby granted without fee"): for a plain word list that does not include Australian English, the
notice before the `===` is enough. Words kept: a line whose smallest SCOWL size (the numbers before
the first `: `) is 60 or less; its lemma and the derived forms after the next `: `; ASCII letters
only (no apostrophe, hyphen, dot or digit), lowercased, 4+ letters (91,087 words, zlib 247,657
bytes). The size-60 cut is the spec's ("SCOWL size <= 60"); it is large, which blocks more pairs,
never fewer.

EN_CORE is that list minus the dual-spelling Indic loanwords below, listed now, explicitly, from
general knowledge (not from any pair of the variant set), so both spellings of such a word can meet:

```
anna ashram ashrams avatar avatars ayurveda bandana bandanas bandanna bangle bangles bazaar
bazaars bhaji bungalow bungalows cardamom cardamoms cardamon caroms chapati chapatti cheetah
cheetahs chutney coolie coolies coriander cumin curries curry dharma dhoti diwali ghee gunny
gurkha guru gurus henna hennaed hennas idly kabob kabobs karma karmic kebab kebabs kedgeree kohl
korma ladyfinger mahal maharaja maharajah maharanee maharani mahatma mahout mahouts mandala
mantra mantras memsahib naan naans nabob nans nirvana pajama pajamas pariah pilaf pilaff pilau
pilaw poppadom poppadoms pundit pundits purdah pyjama pyjamas raga ragas raja rajah rajas ranee
rani rupee rupees sadhu sadhus sahib sahibs samosa samosas saree sarees sari saris sepoy sitar
sitars swami swamis tabla tablas tandoori tantra turmeric veranda verandah verandas yoga yogi
```

(118 words, all in the list; the list does not change after a score is read.) Diagnostic only,
read before any score: of the 40 dev pairs, none has both spellings in EN_CORE.

## Data

All generated and committed in 8fa25e56 (`scripts/abstain_power/MANIFEST.json`); verified by
`uv run python scripts/gen_abstain_power.py --check --lme .bench/longmemeval/longmemeval_s_cleaned.json`.

| Set | File | SHA-256 | n |
|---|---|---|---|
| Spelling variants | `scripts/abstain_power/variants.jsonl` | `03717400a68b75a9f5c60921852a0d75bfcd3a20b2cd3f8d918b84b4a1e4b5f6` | 80 pairs: 40 dev, 40 held-out |
| Sound-alike traps | `scripts/abstain_power/sound_alikes.jsonl` | `800aea74c0684c74054af86a971019d18f7d0a79126c3081c169446f1e6a1948` | 40 |
| Homograph probes | `scripts/abstain_power/homographs.jsonl` | `68ee6b507c809833be359debe247df96e085f150cd9d64b5ec23f08f2aad96cb` | 20 |
| Bench documents | `tests/fixtures/bench/docs.jsonl` | `9b1b5abc69a4bfb08e88c3077f91440184d863fa9448898bf0e5e2911d69f3ee` | 1,018 lines |
| Bench questions | `tests/fixtures/bench/questions.jsonl` | `52165fc1dcc33151c2071655468537396f060895f8d5ab21661dfe4a6f166dec` | 692 |
| Bench held-out | `tests/fixtures/bench/heldout.jsonl` | `6bfdb3969e472a06128b0f4933659cdab37fff4eb8574649ad388a4dc992eb80` | 220 |
| Bench no-answer | `tests/fixtures/bench/negatives-5dec.jsonl` | `dd3d1bbaabb432b7d1ed790614a40ba84e38de2fe815ed6309e9f38f3bdeaa8e` | 170 |
| Pair/trap sources | `scripts/abstain_power/sources.json` | `05b2ef1711edeabc71a7a16a0511fad355e0eebebb239b60d809ff693ca57034` | |

The spec's "229 + 70 + 56" is the count of an older fixture; the files above are what the bench
loads on 8fa25e56 and are used whole.

## Measures

- **Variant R@5.** One vault per pair (its pages as notes, `tests/fixtures`-style files in a temp
  dir on D:). Two queries per pair, `query_a` and `query_b`. Gold = every page of the pair (both
  spellings). R@5 = |top 5 ∩ gold| / min(5, |gold|). Variant R@5 of an arm is the mean over a
  split's queries (dev: 80, held-out: 80). A query whose own spelling has 5+ pages is already at
  1.0 in every arm, so the headroom is the other direction.
- **Trap false-hit.** One vault per trap (its pages hold the sound-alike word only); the query
  holds the other word. False hit = recall returns at least one page. Rate over the 40 traps.
- **Homograph.** One vault per probe; R@5 over the relevant page; reported, not a bar.
- **Bench nDCG@10** over `questions.jsonl` + `heldout.jsonl` (the 912 questions, per question
  from `bench_search.scores`), and **Empty** over the no-answer file, for bm25 and, if a Fast
  model is already on this machine (read-only), Fast (the product's `weighted` mode, limit 10).
- **Intervals.** Paired bootstrap, 10,000 draws, seed 0 (`bench_compare.compare`), each arm
  against A on the same queries.
- **Per-language guards** (spec section 1, Reply 4.8): (a) pooled non-target (all bench
  questions) paired nDCG@10 LB >= -0.005; (b) per-language point guard: no language slice with 20
  or more questions is down more than 0.005 nDCG (a smaller slice is listed, not a guard); (c)
  Holm-Bonferroni over the languages with 20+ questions: one-sided bootstrap p (the share of the
  10,000 draws whose mean paired difference is >= 0) per language, ordered, tested at
  0.05 / (k - rank + 1); a rejection (an arm significantly **worse** in a language) fails the arm.
  "Non-variant" is every bench question: the bench holds no variant pair.

## Fitting rule

`w_var in {0.5, 0.7, 1.0}`, one value for all of B, C and D, chosen on the 40 dev pairs only: the
highest mean dev variant R@5 of arm B; a tie goes to the smallest w_var (the safest for English).
Nothing is fitted on the held-out pairs, the sound-alike traps, the homographs or the bench; they
are read once, with the chosen w_var, after the choice is written to the results.

## Kill bar (copied from the spec)

Held-out variant R@5 paired gain LB >= +0.15; pooled non-variant bench nDCG LB >= -0.005 with the
per-language point guard and Holm tests (section 1); trap false-hit increase UB <= 0.02; no-answer
Empty point not down. Keep C over B only if its trap UB is lower by >= 0.02.

Ship rule: the default arm is the arm that clears every line of the bar, bm25 and Fast (when a
Fast model is present), and among those B unless C's trap UB is lower by >= 0.02 (then C); D ships
only if it clears the bar and B does not. If none clears, the code stays in the tree with the
default arm A (off) and the experiment is reported as failed. The vocab-derived map ships unless a
rival threshold above is breached.

## Expected (written before measuring)

B: held-out variant R@5 +0.35 to +0.55 (the headroom is the one-page spelling's queries: 0.2 ->
1.0 on half of the queries is +0.40); the English bench change under 0.002 nDCG; C adds nothing
(the homograph gate is obsolete); D close to B on the variant set and worse on traps. Likeliest
failure: a vault word that shares a skeleton with an English query word and is no English word
(a jargon term, a name) pulls pages in at `w_var x W_PHON`; the bench's English slice and the
no-answer Empty would show it. Smallest test: the bench pooled and per-language rows above.

## Files

New `src/keepfold/semantic/variants.py`, `src/keepfold/assets/en_words.txt.z`,
`tests/test_variants.py`, `scripts/bench_phon.py`; changed `src/keepfold/semantic/keyword_arm.py`
(`_phon_term`, `_phonetic`, `_cover`), `src/keepfold/index_store/scanner.py` (the scan-thread
hook), `src/keepfold/index_store/maintenance.py` (the scrub refresh),
`THIRD_PARTY_NOTICES.md`.
