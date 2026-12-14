# Chat-fact harvest: held-out measure

`tests/fixtures/harvest_holdout.json` (214 turns, a made-up Thrissur engineering student preparing for placements) scores `fact_harvest.tier0` with `uv run keepfold eval harvest-facts --file tests/fixtures/harvest_holdout.json`. It was written blind to the finder's patterns and is never to be tuned against: tune on `harvest_eval.json` and re-measure here.

| Split | Turns | Precision | Recall | Hypothetical FP | Reaction FP | Flips |
|---|---|---|---|---|---|---|
| English | 194 | 97.9% (46/47) | 54.1% (46/85) | 0% (0/24) | 0% (0/18) | 0 |
| Code-mixed (hi-Latn, ml-Latn) | 20 | 100% (0 extracted) | 0% (0/13) | 0% (0/1) | 0% (0/1) | 0 |
| All | 214 | 97.9% (46/47) | 46.9% (46/98) | 0% (0/25) | 0% (0/19) | 0 |

English meets `fact_harvest.TARGETS` (precision >= 90%). Recall is the gap: 98.6% / 84.7% on the tuned fixture against 97.9% / 54.1% here.

## Label fixes (my errors, fixed in the labels)
- "my exam is on 19 Dec": expected "19 December" but the turn says "19 Dec"; labels use the turn's words.
- "I mostly eat at the mess, i cook only maggi": the finder's "Cooks only maggi" is a true about-me fact I had not listed; added.
- "i cleared the aptitude round of Infosys!": a one-off event, inconsistent with "I bombed the Amazon OA" labelled empty; now empty.

## Real finder misses, by cause
- Verbs outside the closed list (eat/drink/like/play/cook...): code, enjoy, revise, learn, run, take, do/did, graduate, have (streak, projects, brother, interview).
- "My X is Y" for unlisted nouns: CGPA, branch, target, project, placement drive.
- Negations beyond don't/never + listed verb: can't, haven't, "do not have", "dont know" (typo), "never skip", "don't live".
- Style rules without "from now on": "always answer in...", "pls always show...", "never explain more than...".
- Fact after another clause: "I wear glasses and I'm left-handed...", "I'm weak at DP, always have been", "I'm targeting product companies, not...".
- Self-descriptions in casual wording: "tbh i'm kind of an introvert", "I'm in the third row of every class", "I'm the placement coordinator".
- Changed facts: "I used to live in Pune, now I'm in Thrissur" gives nothing.
- Code-mixed Latin script: all 13 expected facts missed (Hinglish and Manglish); no false positives.
- Missed: "I mostly eat at the mess, i cook only maggi" lost the first clause.

## Real finder false positives
- "Please make it shorter, I prefer concise." gives "Prefers concise" (a request-scoped preference; the tuned fixture has the "I prefer it shorter" form as empty).

Hypothetical, roleplay, reaction, quote, code, thinking, question and third-person turns: no false positives.
