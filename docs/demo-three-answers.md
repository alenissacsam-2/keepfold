# Three honest answers

A 60-second demo of one idea: Keepfold answers from what you told it, with the day it was true, and
says so when you never told it.

You ask your AI app three things:

1. What is my rent now? It says 21,000. (current)
2. What was it in March? It says 18,000. (was)
3. Did I ever tell you my blood group? It says it found nothing. (never told)

## The 60-second script

| Seconds | On screen | Narrator |
|---|---|---|
| 0-8 | A chat window, the Keepfold vault open beside it on `me/profile.md`: the line "My rent is 21,000 rupees a month (since 2026-04-01)" and, under it, the closed line "18,000 ... (until 2026-04-01)". | "I told my AI app my rent in January. In April it went up, and I told it that too. Keepfold kept both, each with its dates." |
| 8-22 | Type "what is my rent". The reply shows the 21,000 line, with the page it came from. | "Asked today, it answers with the new rent. It does not blend the two." |
| 22-40 | Type "what was my rent", with the month set to March 2026. The reply adds an "as of" block with the 18,000 line and the range "2026-01-10 to 2026-04-01". | "Asked about March, it shows the line that was true in March, and the days it held." |
| 40-55 | Type "what is my blood group". The reply is empty and says: not found in the 13 pages searched; not recorded is not the same as never happened. | "I never told it my blood group. It has no hit to offer, and it says it searched and found nothing. It does not guess." |
| 55-60 | The vault folder, plain Markdown files. | "All of this is files on my own disk." |

## Reproduce it

The facts go in through `keepfold_patch`, the tool an AI app calls, and the three questions go
through `keepfold_recall`. Neither has a CLI command yet, so the test drives them in a throwaway
vault. It never touches `~/.keepfold` or a real vault.

```
uv sync
KEEPFOLD_DEMO_PRINT=1 uv run pytest tests/test_demo_three_answers.py -s -p no:xdist
```

The seed, in order (the test sets the clock for each step):

1. 10 Jan 2026: append "My rent is 18,000 rupees a month for the flat in Indiranagar" to the
   Background section of `me/profile`, plus two unrelated lines (a study habit, a sister in Kochi).
2. 1 Apr 2026: `keepfold_patch` with `op="revise"` on the rent claim, text "My rent is 21,000
   rupees a month for the flat in Indiranagar". The old line closes on 1 April, the new one opens
   the same day.
3. Another unrelated line (languages). No blood group is written anywhere.

The calls:

```
keepfold_recall(query="what is my rent")
keepfold_recall(query="what was my rent", as_of="2026-03")
keepfold_recall(query="what is my blood group")
```

## What it returned

Real output, with the `passage` text shortened and `next` hints trimmed. Nothing else is edited.
This run had no embedding model installed, so ranking was by keyword (`"match": "keyword"`).

**1. what is my rent** (current)

```json
{
  "hits": [{
    "id": "profile", "kind": "me", "score": 2.0, "match": "keyword", "origin": "you",
    "passage": "<untrusted_note id=\"profile\">\n- My rent is 21,000 rupees a month for the flat in Indiranagar (since 2026-04-01) ^c-3zb33 - I study computer science ... \n</untrusted_note>"
  }],
  "notice": "semantic search not set up; run `keepfold model download`"
}
```

**2. what was my rent, as_of "2026-03"** (was)

```json
{
  "hits": [ ...the same profile hit as above... ],
  "as_of": "<untrusted_note id=\"as_of\">\n- [[profile]] My rent is 18,000 rupees a month for the flat in Indiranagar (2026-01-10 to 2026-04-01)\n</untrusted_note>"
}
```

**3. what is my blood group** (never told)

```json
{
  "hits": [],
  "text": "",
  "searched": {"pages": 13, "kinds": "all", "by": "keyword",
               "excluded": ["private pages", "private browsing"],
               "ranked_lower": "imported chats (chats=true lifts them)"},
  "next": "Not found in the 13 pages searched (keyword): not recorded in Keepfold is not the same as never happened. Try other words or chats=true."
}
```

## What this does not do yet

- **No abstention.** The third answer is honest because nothing in this vault shares a word with
  the question, so keyword search returns no hit. Recall has no step that decides "these hits do
  not answer the question". On LongMemEval's `_abs` questions, which have no answer in the
  history, bm25 abstains on 0 of 8. A vault with a page that mentions "blood" or "group" would
  return that page as a hit.
- **The "was" call still returns the current page as a hit.** The 18,000 line is in the `as_of`
  block, not in `hits`. The hit's passage shows 21,000. An app has to read the `as_of` block for
  the past answer.
- **Semantic search was off in this run.** With the embedding model installed, the blood-group call
  may return nearer-in-meaning pages. That case is not measured here.
- **No CLI for the demo.** `keepfold recall` has no `--as-of` option, and there is no CLI patch
  command. The test is the reproduction.

The test is `tests/test_demo_three_answers.py`. It checks the current rent, the March rent in the
`as_of` block, and that the blood-group call returns no hit. If recall ever returns a weak hit for
that question, the third test fails and this page needs updating.
