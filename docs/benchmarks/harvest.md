# Chat-to-card harvest precision

This page measures one thing: how often the deterministic chat harvest turns a user message into a correct about-me card, and how often it misses one. It measures only the rule-based path, `fact_harvest.tier0`, which needs no model. The model pass that runs beside it when a local model is loaded is not measured here.

The test that guards these numbers is `tests/test_harvest_precision.py`. It reads `tests/fixtures/harvest_precision/harvest_precision.jsonl`, writes nothing, and gives the same answer on every run.

## What the harvest does

Each user turn goes through a set of first-person templates ("I live in X", "I'm a X", "I don't eat X", "I prefer X", style orders such as "always answer in bullets", and Hinglish and Manglish forms). Questions, hypotheticals, role-play setups, quoted text, code, sentences with a passing time word ("today", "right now"), and requests to the assistant are skipped. Each surviving line is saved under one about-me page: `profile`, `preferences`, `goals` or `personality`. That page is the card's kind.

## Method

- 79 labelled turns, all invented. The speaker is a fictional student, Anika, in Pune. No real person's data.
- Each turn lists its gold cards: the cards a careful reader would save. A turn with no gold card must produce nothing.
- 38 gold cards in total. 12 categories of turn, listed below.
- Gold was written before the harvest was run on the set. After the first run I corrected four gold items: three were wording differences for the same fact ("Moved to Chennai last month" lost its relative date, "No longer drinks coffee" became "Doesn't drink coffee anymore", and the style order was given as "Keep answers short" plus "Prefers concise replies"), and one turn ("I'm preparing for the GATE exam") gained a goals card I had left out. Those edits are a source of bias in the harvest's favour, so treat the numbers as an upper bound on what a blind set would give. The separate held-out set in `docs/benchmarks/harvest-holdout.md` is the blind measurement.

### Matching rule

An output card matches a gold card when:

1. the kind (the about-me page) is equal, and
2. the value has the same content words (`review._bag`: stop words dropped, crude stemming) and the same polarity (`review.negated`).

A matched card is a true positive. An output card with no gold match is a false positive. A gold card with no output match is a false negative. Precision is true positives over everything produced. Recall is true positives over all gold cards.

Because a wrong page on a right fact is arguably a smaller fault than a wrong fact, the page also reports a second score that ignores the kind (value and polarity only). The strict score is the one the test guards first.

## Results

| Score | Precision | Recall | True positives | False positives | False negatives |
|---|---|---|---|---|---|
| Strict (kind and value) | 0.778 | 0.718 | 28 | 8 | 11 |
| Kind ignored (value only) | 0.917 | 0.846 | 33 | 3 | 6 |

Strict, by category:

| Category | Turns | Gold cards | True positives | False positives | False negatives | Precision | Recall |
|---|---|---|---|---|---|---|---|
| fact | 16 | 18 | 14 | 3 | 4 | 0.824 | 0.778 |
| change (past fact replaced) | 5 | 5 | 3 | 0 | 2 | 1.000 | 0.600 |
| negation | 6 | 6 | 3 | 2 | 3 | 0.600 | 0.500 |
| style (orders to the assistant) | 4 | 3 | 3 | 0 | 0 | 1.000 | 1.000 |
| mixed (Hinglish, Manglish) | 9 | 6 | 4 | 1 | 2 | 0.800 | 0.667 |
| joke or sarcasm | 5 | 0 | 0 | 2 | 0 | 0.000 | n/a |
| other people's facts | 7 | 1 | 1 | 0 | 0 | 1.000 | 1.000 |
| question | 6 | 0 | 0 | 0 | 0 | n/a | n/a |
| hypothetical | 7 | 0 | 0 | 0 | 0 | n/a | n/a |
| quote | 4 | 0 | 0 | 0 | 0 | n/a | n/a |
| assistant's own suggestion | 5 | 0 | 0 | 0 | 0 | n/a | n/a |
| ephemeral state | 5 | 0 | 0 | 0 | 0 | n/a | n/a |

Where a category has no gold card, precision and recall have no denominator, so the cell reads n/a; the only thing that matters there is that nothing comes out. Questions, hypotheticals, quotes, assistant suggestions and ephemeral states produced no cards at all. Sarcasm is the weak spot.

The floors in the test are the strict and kind-ignored numbers rounded down to the nearest 0.05: precision 0.75 and recall 0.70 (strict), 0.90 and 0.80 (kind ignored).

## False positives (8)

| Turn | What came out | Why it is wrong |
|---|---|---|
| I'm vegetarian. | preferences: Is vegetarian | Right fact, filed under preferences; gold says profile. Counted wrong under the strict rule only. |
| I speak Marathi at home. | preferences: Speaks Marathi at home | Same: right fact, different page. |
| I'm left-handed. | preferences: Is left-handed | Same: right fact, different page. |
| Ha, I'm a professional napper, it's my only skill. | profile: Is a professional napper | A joke taken literally. |
| Sarcasm alert: I just love waking up at 5 am, such a joy. | preferences: Loves waking up at 5 am | Sarcasm taken literally; the turn says the opposite. |
| I don't live in Pune. | preferences: Doesn't live in Pune | Right polarity, but a residence fact is filed under preferences. |
| I can't eat gluten. | preferences: Can't eat gluten | Right fact, different page (gold: profile, since it is a medical limit). |
| njan veg aanu | profile: Is veg | The card keeps the source word "veg" and does not expand it to "vegetarian". |

## False negatives (11)

| Turn | Missing card | Why it was missed |
|---|---|---|
| I'm vegetarian. | profile: Is vegetarian | Came out under preferences (see above). |
| I speak Marathi at home. | profile: Speaks Marathi at home | Came out under preferences. |
| I'm left-handed. | profile: Is left-handed | Came out under preferences. |
| I have a younger brother. | profile: Has a younger brother | No template for "I have a <relative>" when the object is a relation. |
| I'm not vegetarian. | profile: Is not vegetarian | "I'm not a/an X" has no template. |
| I don't live in Pune. | profile: Doesn't live in Pune | Came out under preferences. |
| I can't eat gluten. | profile: Can't eat gluten | Came out under preferences. |
| I used to smoke, I quit two years ago. | profile: Quit smoking two years ago | The "I used to" clause is dropped and the "quit" clause has no template. |
| I lived in Nagpur until 2020. | profile: Lived in Nagpur until 2020 | Past-tense "lived in ... until <year>" has no template. |
| enikku chaya ishtamanu | preferences: Likes chaya | No Manglish "ishtam" like-form. |
| njan veg aanu | profile: Is vegetarian | The extracted line has the wrong wording ("Is veg"). |

Five of the 11 misses, and 5 of the 8 strict false positives, are page-routing disagreements, not wrong facts. That is why the kind-ignored row is 14 points higher on precision and 13 on recall. Whether diet, handedness and language belong in preferences or profile is a design choice and my gold may not agree with yours.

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
