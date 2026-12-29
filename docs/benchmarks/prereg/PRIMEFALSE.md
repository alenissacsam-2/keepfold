# PRIMEFALSE: false Related pages on small talk and absent topics

Written 29 Dec 2026, branch `lead/primefalse` (off `9f49f7808`), **before any fix is written**.
Finding (L18, `docs/benchmarks/ideas-1.0.md`): on a copy of a real 7k-page vault, `keepfold_prime`
put 13 false pages (10 imported chats, 3 journal days) in Related for 6 of 9 no-topic prompts; 3
of the chats are titled with the greeting itself. Topic prompts were fine (8 of 9).

## Root cause (fixtures, before the fix)
Synthetic vault (`tests/test_prime_smalltalk.py`: chats titled "hi", "thanks", "hello there",
journal days with greeting words, two topic pages, fake embedder). Shipped result:
`hi` -> [chat "hi", journal day]; `hello there` -> 2 pages; `thanks a lot` -> 2 pages; the other
2 small-talk prompts and the 3 absent-topic prompts -> none; topic prompts -> their page (2 of 2).
Trace: the words lane (`semantic.search`, `tools/prime_blocks.py` `search`) matches `hi`, `hello`,
`thanks` as ordinary query words (`index.STOPWORDS` holds none of them) against titles and bodies.
`tools/prime.py` `_gated_ids` would drop them, but the familiarity gate skips every prompt with
fewer than `familiarity.MIN_WORDS` (4) content words (a short prompt scores low without being new
ground), and nothing else asks `delta.trivial` (a greeting or ack), which only the hook consults.
So a greeting is never gated and its echoes are served.

## Arms
- **shipped**: `9f49f7808`.
- **fix**: `_gated_ids` serves only the X-ray pins when `delta.trivial(prompt)`; `delta.ACKS` gains
  the filler of a thanks or a how-are-you (`there`, `a`, `lot`, `much`, `very`, `how`, `are`,
  `doing`, `today`). No config option, no other prompt changes.

## Metrics and bar
1. No-topic false pages (a page in Related of a no-topic prompt): fixtures (the 5 small-talk and 3
   absent prompts above; shipped 6 pages) and a COPY of the owner's vault (9 no-topic prompts
   written in generic words: 5 small talk, 4 absent topics; shipped counts are measured in the
   same run). **Bar: false pages cut by at least 50% in each.**
2. Topic hits must not drop: the Related ids of each topic prompt (fixtures 2, vault copy 9) are
   identical between arms, and the prime golden snapshots (`tests/test_prime_golden.py`, 66 byte
   comparisons on the base commit), `tests/test_prime_working_set.py` and the other prime/hook
   tests pass unchanged.
3. **Kill rule: any topic prompt that loses a Related page, or any golden snapshot that changes,
   means the fix is not merged.**

## Expected residual (stated now)
A no-topic prompt with fewer than 4 content words that is not a greeting or ack (a joke request, a
dinner question, a 3-word absent topic) is still ungated, so its word echoes can remain. The fix
does not touch them; the vault-copy count will say how many of the 13 they were.

## Privacy
The vault is private. COPY only (`robocopy`, deleted at the end); `Path.home` patched to a
throwaway home in that process, `~/.keepfold/config.yaml` and `D:\LearnerVault` never touched.
The prompt file and per-prompt ids stay outside the repo; the results here are counts only.

## Addendum 1 (written after the **fix** arm was run on the vault copy, before the next arm)
Result of arm `fix` on the copy: no-topic Related pages 14 (6 of 9 prompts) -> 8 (4 of 9), a cut of
43%: below the 50% bar; topic Related lists identical (9 of 9). Hence a second arm, declared now:
- **fix2**: `fix`, plus `familiarity.MIN_WORDS` 4 -> 3, so the gate also judges a prompt of 3
  content words (a 3-word absent topic, "how do I knit a scarf", is judged new ground by the
  cosine and the keyword vote, as a 4-word one is). A 1 or 2-word prompt stays ungated.
- Added topic prompts, because the risk of fix2 is a real 3-word topic prompt gated away: 3
  generic ones of exactly 3 content words (virtual memory paging, recursion basics, normalization
  forms), run in `shipped` and `fix2`; the same bar and kill rule apply (any topic prompt of the 12
  that loses a Related page, or any golden snapshot that changes, kills fix2 and `fix` alone ships).
- The `fix` arm's no-topic numbers above are not revised.
