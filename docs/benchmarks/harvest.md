# Chat-to-card harvest precision

This page measures one thing: how often the deterministic chat harvest turns a user message into a correct about-me card, and how often it misses one. It measures only the rule-based path, `fact_harvest.tier0`, which needs no model. The model pass that runs beside it when a local model is loaded is not measured here.

The test that guards these numbers is `tests/test_harvest_precision.py`. It reads `tests/fixtures/harvest_precision/harvest_precision.jsonl`, writes nothing, and gives the same answer on every run.

## What the harvest does

Each user turn goes through a set of first-person templates ("I live in X", "I'm a X", "I don't eat X", "I prefer X", style orders such as "always answer in bullets", and Hinglish and Manglish forms). Questions, hypotheticals, role-play setups, quoted text, code, sentences with a passing time word ("today", "right now"), and requests to the assistant are skipped. Each surviving line is saved under one about-me page: `profile`, `preferences`, `goals` or `personality`. That page is the card's kind.

## Method

- 79 labelled turns, all invented. The speaker is a fictional student, Anika, in Pune. No real person's data.
- Each turn lists its gold cards: the cards a careful reader would save. A turn with no gold card must produce nothing.
- 39 gold cards in total. 12 categories of turn, listed below.
- Gold was written before the harvest was run on the set. After the first run I corrected four gold items: three were wording differences for the same fact ("Moved to Chennai last month" lost its relative date, "No longer drinks coffee" became "Doesn't drink coffee anymore", and the style order was given as "Keep answers short" plus "Prefers concise replies"), and one turn ("I'm preparing for the GATE exam") gained a goals card I had left out. Those edits are a source of bias in the harvest's favour, so treat the numbers as an upper bound on what a blind set would give. The separate held-out set in `docs/benchmarks/harvest-holdout.md` is the blind measurement.

### Matching rule

An output card matches a gold card when:

1. the kind (the about-me page) is equal, and
2. the value has the same content words (`review._bag`: stop words dropped, crude stemming) and the same polarity (`review.negated`).

A matched card is a true positive. An output card with no gold match is a false positive. A gold card with no output match is a false negative. Precision is true positives over everything produced. Recall is true positives over all gold cards.

Because a wrong page on a right fact is arguably a smaller fault than a wrong fact, the page also reports a second score that ignores the kind (value and polarity only). The strict score is the one the test guards first.

## Results

Two runs of the same code path, before and after the B7 T3c fixes. The original set's gold was edited after its first run (see Method), so its numbers favour the harvest. The blind set (below) was written before the fixes and is the fairer check, though I read its misses before fixing, so it is no longer blind to the fixes either.

### Original set (79 turns, 39 gold cards)

| Score | Precision before | Recall before | Precision after | Recall after | TP / FP / FN before | TP / FP / FN after |
|---|---|---|---|---|---|---|
| Strict (kind and value) | 0.778 | 0.718 | 1.000 | 1.000 | 28 / 8 / 11 | 39 / 0 / 0 |
| Kind ignored (value only) | 0.917 | 0.846 | 1.000 | 1.000 | 33 / 3 / 6 | 39 / 0 / 0 |

Strict, by category, after the fixes (before in brackets):

| Category | Turns | Gold cards | TP | FP | FN |
|---|---|---|---|---|---|
| fact | 16 | 18 | 18 (14) | 0 (3) | 0 (4) |
| change (past fact replaced) | 5 | 5 | 5 (3) | 0 (0) | 0 (2) |
| negation | 6 | 6 | 6 (3) | 0 (2) | 0 (3) |
| style (orders to the assistant) | 4 | 3 | 3 (3) | 0 (0) | 0 (0) |
| mixed (Hinglish, Manglish) | 9 | 6 | 6 (4) | 0 (1) | 0 (2) |
| joke or sarcasm | 5 | 0 | 0 | 0 (2) | 0 |
| other people's facts | 7 | 1 | 1 (1) | 0 | 0 |
| question, hypothetical, quote, assistant's suggestion, ephemeral state | 27 | 0 | 0 | 0 | 0 |

A perfect score on this set means the rules now cover every miss that was listed here. It does not mean the harvest is perfect: see the blind set and the limits.

### Blind set (31 turns, 21 gold cards)

`tests/fixtures/harvest_precision/harvest_blind.jsonl`: new wordings of the same patterns (vegan, ambidextrous, lactose intolerant, "I have two younger brothers", "I used to vape, I quit a year ago", "ishtamaanu", ...) plus near-miss negatives (jokes with "lol", "jk", "sarcasm", "such a joy" and "Ha,"; other people's facts; a question; two hypotheticals). It was committed before any code change ("tests: blind harvest set written before the fixes") and scored once on the unchanged code.

| Score | Precision before | Recall before | Precision after | Recall after | TP / FP / FN before | TP / FP / FN after |
|---|---|---|---|---|---|---|
| Strict (kind and value) | 0.438 | 0.333 | 1.000 | 1.000 | 7 / 9 / 14 | 21 / 0 / 0 |
| Kind ignored (value only) | 0.812 | 0.619 | 1.000 | 1.000 | 13 / 3 / 8 | 21 / 0 / 0 |

The blind set found one miss that the original set did not: "dislike" was not an open verb ("I dislike crowded places" gave nothing); it is now in the verb list. After seeing the before-numbers I fixed what they showed, so the after-numbers are tuned on this set too. Treat 1.000 as a regression floor, not as a claim about real chats.

### The other harvest sets (must not regress)

| Set | Precision before | Recall before | Precision after | Recall after | Flips |
|---|---|---|---|---|---|
| `harvest_eval.json`, all turns | 0.9949 | 0.9652 | 0.9949 | 0.9652 | 0 |
| `harvest_holdout.json`, English | 0.9583 | 0.8118 | 0.9583 | 0.8118 | 0 |
| `harvest_holdout.json`, all | 0.9367 | 0.7551 | 0.9367 | 0.7551 | 0 |

Unchanged: those two sets list facts, not pages, and none of their turns uses the new templates.

### Floors

The floors in the test are the measured values rounded down to the nearest 0.05, for each set: original strict 1.00 / 1.00 and kind ignored 1.00 / 1.00; blind the same. Before the fixes the original floors were 0.75 and 0.70 (strict), 0.90 and 0.80 (kind ignored).

## Page routing rule

One rule, in `fact_harvest._ROUTE`: about the person (identity, body, diet, health limits, handedness, languages spoken, where they live) goes to `profile`; likes, dislikes and style go to `preferences`. Each template has a default page; the table overrides it for facts of the first group:

| Fact starts with | Page |
|---|---|
| "Is / Is not" + vegetarian, vegan, pescatarian, left- or right-handed, ambidextrous, colour blind, lactose or gluten intolerant | profile |
| "Can't / Cannot / Hasn't" (a limit) | profile |
| "Speaks / Doesn't speak" | profile |
| "Doesn't / No longer / Never" + "live in" | profile |
| anything else from a like or dislike template ("Doesn't eat meat", "Likes chai") | preferences |

"Doesn't eat meat" stays in preferences and "Can't eat gluten" goes to profile: a refusal is a taste, an inability is the body. The existing eval and holdout files carry no page, so they neither agree nor disagree with the rule; the original set's gold already followed it, and the harvest now matches.

## Fixes behind the numbers

- "I'm not vegetarian" (no article): the negation template now also takes a diet word or a trait after "not". "I'm not sure" and "I'm not feeling well" still give nothing.
- "I have a <relative>" with an optional adjective (younger, elder, half, twin, ...) is a profile fact.
- "I used to smoke, I quit two years ago" (two clauses, matched on the whole sentence) gives "Quit smoking two years ago".
- "I lived in X until <year>" gives "Lived in X until <year>".
- A sentence with an explicit joke marker is skipped: "sarcasm", "/s" at the end, "jk", "lol" at the end, "Ha," at the start, "such a joy". A plain statement is never dropped for tone.
- Manglish "ishtamanu" and "ishtamaanu" give "Likes X"; "veg" in a code-mixed card becomes "vegetarian".

## False positives (0 on both sets now)

| Turn | What came out | Why it is wrong |
|---|---|---|
| none | | The 8 before (5 wrong page, 2 jokes or sarcasm taken literally, 1 "veg" not expanded) are fixed; the blind set's 9 before (6 wrong page, 3 jokes) are too. |

## False negatives (0 on both sets now)

| Turn | Missing card | Why it was missed |
|---|---|---|
| none | | The 11 before (5 wrong page, "I have a <relative>", "I'm not X", "quit", "lived until", "ishtamanu", "veg") are fixed; the blind set's 14 before (the same patterns plus "dislike") are too. |

Known gaps that no set here exercises: a joke with no marker, "I used to X" with a quit clause in another sentence, and relatives with an adjective not in the list.

## What the harvest does well

- It skips questions, hypotheticals ("if I moved to Mumbai", "suppose I live in Berlin"), role-play setups, quoted text and code. None of the 27 turns in those categories produced a card.
- It does not attribute other people's facts to the user ("my sister lives in Delhi", "my friend is allergic to peanuts"). The one gold card in that category (the user's own cat) was found.
- It ignores what the assistant suggested ("you said I should move to Hyderabad").
- It keeps only the current fact when a past one changed ("I used to live in Pune but now I live in Kochi" gives "Lives in Kochi").

## Limits

- Synthetic data: 79 turns written by one person for one fictional speaker. Real chats are longer, messier and more varied.
- Single-turn scoring: each turn is scored alone. Multi-turn context, such as an answer to the assistant's question, is not tested.
- English-heavy: 70 of the 79 turns are English. The 9 code-mixed turns (5 Hinglish, 4 Manglish) are too few to say anything firm about them.
- Deterministic path only: the model pass is not measured. In use, a loaded model adds cards and a check drops unsupported ones; this page says nothing about that.
- The gold labels include some judgement calls, mainly which page a fact belongs to. The matching rule is sensitive to wording because it compares content words.
- Per-category figures rest on very few cards (1 to 18). Do not read a decimal place into them.
- The gold file was written once, then edited after the first run in four places (see Method). A blind set would likely score lower.
- The blind set is 31 turns and 21 cards; it was scored once before the fixes, then its misses were read and fixed. A set written by someone else, on real chats, is still missing.
- The joke skip works per sentence and only on explicit markers; sarcasm with no marker is still taken literally.
