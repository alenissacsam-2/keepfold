# Search benchmark

How often does Keepfold's search put the right pages first? This page has the numbers, how they were measured, what they do not show, and how to run the benchmark yourself.

Everything here is in the repo: the documents and questions are in [`tests/fixtures/bench/`](../../tests/fixtures/bench/) and the script is [`scripts/bench_search.py`](../../scripts/bench_search.py). The data is made up, so you can read every document and question.

## The data

- **470 documents:** made-up notes, saved AI chat excerpts and YouTube or web visits, in English, Hindi, Malayalam, Chinese, Bengali, Urdu, Marathi, Telugu, Tamil and Nepali (each Indian language in its own script and in English letters). Of the 229 questions and 70 held-out ones, 56 have no answer at all.
- **116 questions** with graded answers (2 = the answer, 1 = related): topics, titles, questions across languages, dates ("last week", "in May"), the first or latest time, "what did I watch", a few with two spellings, and some with no answer at all. 0.8.0's search settings were tuned on these.
- **38 held-out questions** over the same documents, written on 30 Nov 2026 after 0.8.0's tuning (see the fixture's [README](../../tests/fixtures/bench/README.md)). They were not used to choose a setting until 0.9.0's Hindi and Malayalam word list (see below).
- **Six languages added on 17 Dec 2026:** 127 documents, 90 questions (15 a language), 30 held-out questions and 24 no-answer ones in Bengali, Urdu, Marathi, Telugu, Tamil and Nepali. They add questions typed in the native script and in romanised letters, questions that cross script (romanised to script, script to romanised, Urdu with Hindi) or language (with English notes), dates, watch questions and near-miss questions with no answer. An AI agent wrote them, and no native speaker has checked them.

The score is nDCG@10: 1 means the right pages are at the top of the first 10 results, 0 means none of them is there.

## Search alone

Measured on one Windows laptop, CPU only: the rows on main on 2 Dec 2026, the others on 30 Nov.

| Search | All 116 | Held-out 38 |
|---|---|---|
| Keepfold 0.7.0 | 0.638 | |
| Words only (BM25, no model) | 0.735 | 0.732 |
| 0.8.0 **Fast** (the default, bge-small-en-v1.5) | **0.743** | 0.735 |
| 0.8.0 **Best for meaning** (EmbeddingGemma) | **0.855** | 0.884 |
| On main on 2 Dec: words only | 0.758 | 0.737 |
| On main on 2 Dec: Fast | 0.788 | 0.771 |
| On main on 2 Dec: Best for meaning | 0.872 | 0.891 |

The 0.9.0 release, measured on 4 and 5 Dec after the Chinese pages joined the fixture, scores 0.757 with words only, 0.785 with Fast and 0.870 with Best for meaning on the 116 (the README's [Search quality](../../README.md#search-quality) table).

The held-out questions score about the same as the tuned ones, so the 0.8.0 settings do not look fitted to the 116. The fusion settings on main were chosen on the even-numbered questions only, and the 38 held-out questions were read after choosing. The Hindi and Malayalam word list (words like "की" and "എന്തൊക്കെ" no longer count as search words) was chosen from the grammar, but its held-out scores were read before dropping a second version that also listed the romanised words, so the 38 are no longer fully held out. They were read again for the first-and-latest order below, whose cut was chosen on the 116.

2 Dec 2026: the opt-in English reranker (ms-marco-MiniLM-L-6-v2, off by default since 0.8.0) was removed by this benchmark. On all 154 questions it moved nDCG@10 by about ±0.003 with Fast and with Best for meaning, ran on only 37 of them (the others had a clear top hit), skipped every question in Hindi or Malayalam script, and added noticeable time to the questions it ran on.

## As an AI app or Chat gets it

Search alone scores the 15 date, first/latest and "what did I watch" questions without the date filter that reads them first in real use. `--paths` runs each question the way the product does: through `keepfold_recall` over MCP (10 results, with the date and site filters), through the Related pages of `keepfold_prime` (at most 3 pages, so its score is lower by design), and through Chat with no local chat model.

On main on 2 Dec, before the 0.9.0 release:

| All 116 questions | Search alone | keepfold_recall | prime's Related | Chat |
|---|---|---|---|---|
| Words only | 0.758 | 0.820 | 0.731 | |
| Fast | 0.788 | 0.843 | 0.763 | 0.830 |
| Best for meaning | 0.872 | 0.928 | 0.838 | 0.924 |

On the held-out questions, `keepfold_recall` scores 0.822 with Fast and 0.933 with Best for meaning; Chat scores 0.839 and 0.947. Chat scores higher than `keepfold_recall` on the held-out questions because it answers "what did I watch" and "when did I first..." from your browsing history by code, while an AI app gets search results for them. In 0.8.0, `keepfold_recall` scored 0.760 with Fast and 0.874 with Best for meaning (held-out 0.776 and 0.888).

**First and latest.** "My most recent mock interview" used to sort every page the search found by its date, so a weak match from last week came before the answer from the week before. Now the pages scoring at least 0.75 of the best match come first, then the rest, each in date order. "The first show I watched on JioHotstar" now lists that service's pages oldest first, as a question with a date range already did. On the 5 first-or-latest questions, `keepfold_recall` went from 0.469 to 0.732 with words only, 0.366 to 0.681 with Fast and 0.710 to 0.872 with Best for meaning, and prime's Related went up on each model too. Any cut from 0.70 to 0.80 scores the same; 0.75 scores best on the 116 alone. One limit: when the answer is written in another script than the question, such as an English question about Onam whose answer is a Malayalam-script note, it can score under the cut and come after the other pages. Two questions went down for that reason. Chat sorts the same way. It answers two of the five from your browsing history instead, and the benchmark now builds that history (see below), so on these questions Chat went from 0.263 to 0.681 with Fast and from 0.404 to 0.830 with Best for meaning.

**What did I watch, in Hindi and Malayalam.** Chat answers "what did I watch yesterday" by listing the videos in your browsing history, with no model. It understood that question only in English, so "kal raat maine kya dekha" and "innale njan enthokke kandu" got a page search instead. Now it reads both languages, romanised or in script, and the "I" can be left out, as people often do in both. "Which videos did I watch last week" typed in Devanagari is one of them. On the 3 such questions, Chat went from 0.733, 0.733 and 0.573 to 1.000, 1.000 and 0.931 with Fast (with Best for meaning, 0.733, 1.000 and 0.832 to 1.000, 1.000 and 0.931). Questions typed in Devanagari or Malayalam script also searched for broken pieces of their words in Chat, such as "म" and "न" for मैंने. They now search whole words, and two held-out date questions in script went up on both models. A language the question names now filters the watch list by the title: a title in that script, or one that names the language. So "Malayalam series I watched last week", typed in Malayalam script, lists that week's Malayalam videos instead of a page search, and went from 0.67 to 0.91 with Fast (0.77 to 0.91 with Best for meaning). A Hindi song titled only in English letters does not count as Hindi.

AI apps had the same gap. `keepfold_recall` lists a date range's pages when a question names nothing else ("what did I watch yesterday"), but it knew only the English words such a question holds, and it split script words the same way. So "kal raat maine kya dekha" found one chat, and "innale njan enthokke kandu" found nothing. Both now list the day's pages, as the English question does: 0 to 0.733 each, on every model. That took `keepfold_recall` on all 116 from 0.784 to 0.797 with words only, 0.807 to 0.820 with Fast and 0.901 to 0.914 with Best for meaning, and prime's Related up by about 0.01. A question that names a topic is still searched by its words.

**Videos first.** Such a list put the range's pages newest first, so "what did I watch yesterday" led with a chat from that day and the videos came after it. Now a question that says watched, and names no service, lists the pages on a video site first, then the rest. "Videos", "movies" and "episodes" in such a question are what is asked, in all three languages, so "which videos did I watch last week" in Devanagari lists that week instead of searching for the word "video" and finding nothing. "Cooking videos I watched" still searches for cooking. On the 4 such questions, `keepfold_recall` went from 0.733 to 1.000 on three and from 0 to 0.824 on the Devanagari one (0.439 to 0.866 with Best for meaning). That took it on all 116 from 0.797 to 0.812 with words only, 0.820 to 0.835 with Fast and 0.914 to 0.925 with Best for meaning, and prime's Related up by about 0.015. No question went down. The 38 held-out questions have none like these, so they did not move and do not confirm this change.

**Student words in script.** The hand-made list of English words people write in Hindi or Malayalam script (रेडियो, ഫോൺ) has 26 more: words students use, such as algorithm, interview, placement, internship, lecture, semester, resume and python, and series, serial, season, film, show and मलयालम. The sound rules alone keep these apart from the English word (इंटरव्यू sounds like "intarvyu"), so a question in script missed English notes on the same thing. With Fast, which reads only English, that took search alone on all 116 from 0.780 to 0.788, `keepfold_recall` from 0.835 to 0.843 and Chat from 0.820 to 0.828. With words only, 0.752 to 0.758 and 0.812 to 0.820. With Best for meaning, which already reads Hindi and Malayalam, every score went down by 0.001. The held-out questions did not move. The tables above include this change.

**Date filters over every page.** A date or site filter in `keepfold_recall` (since, until, source, or a range read from the question) used to pick from the search's best 20 pages, so a match ranked past them was missed. The filter now runs inside the ranking and picks from every page that matches. With Best for meaning, two Malayalam questions gained answers: "Malayalam series I watched last week" in Malayalam script found 1 of its 3 series and now finds all 3, and the held-out "recipes I saved in September" found one more. That took `keepfold_recall` from 0.924 to 0.928 on all 116 and from 0.928 to 0.933 on the held-out questions. Words only and Fast already ranked those pages in their best 20, so they did not move. One question is within the benchmark's noise (see "Is a change real?" below); the change is there because a filter should never miss a match.

**Chinese (3 Dec 2026).** The bench gained 26 Chinese documents, 17 questions and 2 held-out ones (see the fixture's README), so it now has 338 documents, 133 questions and 40 held-out. Before the change a run of Han characters was one search word, so a word inside a longer sentence ("疫苗" in "今天带小猫去打疫苗") was never found. Now the index also keeps each Han run as overlapping two-character pieces (plus the run's last character, and any Latin word glued to it, as in "学React框架"), and a query is cut the same way: an exact phrase of its pieces when every word must match, an OR of them for recall. English, Hindi and Malayalam are tokenized as before, and a vault without Chinese has empty Chinese columns. On the 17 Chinese questions (nDCG@10, search alone) words only went from 0.329 to 0.947, Fast from 0.380 to 0.940 and Best for meaning from 0.867 to 0.966; `keepfold_recall` the same, to 0.947, 0.940 and 0.966. On all 133, paired bootstrap (`bench_compare.py`): +0.077 (words only), +0.071 (Fast) and +0.013 (Best), each with an interval that excludes 0. On the 40 held-out ones, words only went from 0.697 to 0.751 and Fast from 0.729 to 0.780 (intervals include 0: 2 Chinese questions), Best did not move. The other languages moved within noise: English with Fast 0.791 to 0.793 (search alone) but 0.774 to 0.770 in prime's Related (one question, `q-p-12`), Hindi and Malayalam unchanged on the 116 (on the held-out ones with Fast: -0.006 and -0.007, a reorder at the tail of a few lists). The small shifts come from the Chinese pages lengthening the average page in BM25, so they appear only in a vault that holds Chinese. Adding the whole run as one more search word, as two other projects do, changed no score and was left out. shortcut: no word list, so "学习机器" shares pieces with "机器学习"; a title search (`title_matches`) still matches whole Han words only.

**Chinese question words (5 Dec 2026).** A Han run in a query is one word, so a question word glued to the content ("怎么学习Python", "什么是闭包") left pieces such as "怎么" and "么学" among the terms of the keyword arm and of keyword cover. The query side now strips a short list from each Han word (为什么, 为何, 怎么样, 怎么, 怎样, 如何, 什么, 哪里, 哪儿, 哪个, 哪些, 多少 and the particles 吗 and 呢, with their Traditional forms), keeps the rest of the run whole, and keeps the word when nothing else is left; the index is unchanged. The idea is from textfold. 5 of the 23 Chinese questions carry one. On the bench with `--paths`, the Chinese slice (nDCG@10) did not move on BM25 and bge-small, or with Gemma 2 on any shipped path, and rose with Gemma 2 under `rrf@0` from .949 to .952 (held-out Chinese .931 to .937); no other slice moved by more than .001 and no paired bootstrap interval is below 0. Empty on the 8 Chinese no-answer questions did not change. The gain is small and the change is cheap, so it stays.

**Chat in other scripts (5 Dec 2026).** From 3 Dec (`8fde4e4`) until this fix, Chat with Fast and no local chat model answered "I couldn't find that in Keepfold" to almost every question typed in Devanagari, Malayalam, Arabic or Chinese script. That change leaves out a result whose meaning score is under the floor and that holds few of the question's words. Fast reads only English, so a question mostly in another script gets no meaning score and is ranked by its words alone, and Chat read that missing score as a low one, so it left out every result. `keepfold_recall` did not move, nor did Chat with Best for meaning, which reads those scripts. Now a result is left out this way only when the search's meaning score counted, and a page with no vector yet (right after an import) is not read as scoring low. Chat with Fast on all 139 questions went from 0.536 back to 0.845: Devanagari 0.062 to 0.830, Malayalam script 0.065 to 0.769 and Arabic 0 to 1.000, each as on 3 Dec, and Chinese 0.130 to 0.951. English and romanised Hindi and Malayalam did not move. Paired bootstrap against `search-20261205-015108`: +0.309, 95% interval [+0.236, +0.383], 48 questions up and none down; held-out 0.619 to 0.844. Every other model and surface scored exactly as before. Two no-answer questions in script ("piano class fees" in Malayalam) list pages again, as `keepfold_recall` and the 3 Dec Chat do. `keepfold ask` with no local model had the same fault and is fixed with it.

Until now the benchmark had no browsing history, so Chat's answers from it scored 0 there. It now builds one from the same 130 visits. Those answers cite whole days or nothing, so they are scored by the videos and pages they name. Most of Chat's rise in the table above comes from that change in measuring, not from a change in Chat.

Chat now ranks pages the way `keepfold_recall` does, with one difference: with Fast, `keepfold_recall`'s own list also takes near misses (pages a little under the meaning floor, once some page clears it), while Chat keeps the floor, because near misses cost Chat on the tuning questions. With no local chat model it shows 10 results, as `keepfold_recall` lists; a local model still reads 5 passages, because a small model has a small context. Before, Chat scored 0.564 with Fast: its private-browsing search, which has no meaning floor, also ranked ordinary browsing pages, so questions typed in Hindi or Malayalam script brought back unrelated pages.

**Ties and the rank dump (6 Dec 2026).** Every ranked query now breaks a tie by page id (the BM25 queries, the mentioned-by lookup and the near-miss pool), so two pages that score the same always come in the same order, whatever order they were indexed in. No list changed: on the current fixture (343 documents, 139 questions, 40 held-out, 32 no-answer) every top-50 list of every question matches the run just before the change, for words only, a fake embedder, Fast and Best for meaning, in the search runs and on all three `--paths` surfaces. The scores are unchanged to the last digit. nDCG@10 after the change, which is the same as before it:

| nDCG@10, all 139 questions | Search alone | keepfold_recall | prime's Related | Chat | Held-out search / recall |
|---|---|---|---|---|---|
| Words only | 0.789 | 0.842 | 0.765 | | 0.751 / 0.811 |
| Fast | 0.812 | 0.858 | 0.789 | 0.845 | 0.780 / 0.830 |
| Best for meaning | 0.888 | 0.935 | 0.853 | 0.931 | 0.896 / 0.936 |

(The tables above were measured on the 116 questions the fixture had then; the fixture has since grown, so this table is the one to compare with.) `bench_search.py --dump FILE` writes the top 50 ids and scores of every question, mode and model; `docs/benchmarks/ranks/` holds the dumps for words only and for the fake embedder (`--models fake`, a hash of the words, no download), and a change to search that moves them says so here. Since 30 Dec 2026 the dumps go through `semantic.recall`, the call the scored rows use, so query expansion (aliases, abbreviations) is covered; recall returns at most 20 hits, so a line holds up to 20 ids, not 50. **Regenerated 30 Dec 2026 at `46652e2a0`** (same command, one process, current fixture; the dumps are a snapshot of the shipped ranking for outside reruns, not a regression gate). Against the 11 Dec dumps, 208 of the 358 `bm25` lines (210 of 537 `fake`) that both files hold differ in the ids; the old files covered 211 questions, the fixture now has 1,082. On the 11 Dec fixture, top 1 is unchanged for `weighted`, and top 10 differs in 55 (`bm25`) and 28 (`fake`) of 211 lines. The cause cannot be bisected: the 11 Dec commit no longer runs on this SQLite. The regression check for the change is the [paired LongMemEval-S run](abstention.md#paired-longmemeval-s-v0220-against-current-code-30-dec-2026) (v0.22.0 against current code, identical on every metric).

## Long chats: LoCoMo (4 Dec 2026)

[`scripts/bench_locomo.py`](../../scripts/bench_locomo.py) imports each of LoCoMo's 10 long conversations as chat pages, one page per session, and checks whether `keepfold_recall` with `chats=true` puts a question's evidence sessions in its top 5 and top 10 (R@5 and R@10, 1,536 questions in categories 1 to 4, retrieval only). Fast returned fewer than 10 sessions on many questions. There were two causes.

- **The benchmark hid sessions.** The chat import judged 35 of the 272 sessions sensitive (22 health, 13 sexuality) and, under the default privacy settings, wrote them as private pages, which search never sees. So 273 questions had evidence in a session that no search could return, and in one conversation only 2 of 19 sessions could be found. These private sessions explain 280 of the 392 questions (all categories) where Fast search found no evidence session at all. The data is public and made up, so the benchmark now imports it with every category allowed. Keepfold's own privacy defaults did not change.
- **The meaning floor cut the lists.** A question rarely reaches Fast's floor (0.62) against a long dialog passage, so a search over chats often stopped at its one or two keyword hits. Now, when a search with `chats=true` has at least one hit, the free places in its list go to the best other pages, scored without the floors, after every hit and marked `near`. A question with no hit still gets none, and a search without `chats=true` is unchanged.

| `keepfold_recall`, R@5 / R@10 | Keyword only | Fast |
|---|---|---|
| Before (published) | 0.708 / 0.763 | 0.720 / 0.766 |
| Every session searchable | 0.824 / 0.892 | 0.838 / 0.898 |
| And the near places | 0.824 / 0.892 | **0.840 / 0.902** |

Search alone with Fast went from 0.808 / 0.876 to 0.814 / 0.895 with the near places. Keyword only has no meaning floor, so it did not move. A random order scores 0.185 / 0.371. Run files: `locomo-20261204-223006-df3ece3` (every session searchable) and `locomo-20261204-220409` (the near places), with the published run as the first row.

On this page's benchmark the default search (`chats=false`) did not change on any model or surface (`search-20261204-211556` and `search-20261204-220256`). Run with `--chats`, Fast search alone went from 0.814 to 0.818 on all 134 questions with an answer (+0.004, 95% interval [+0.001, +0.009], 4 up and none down), and the share of no-answer questions with no hits stayed the same (`search-20261204-211842` and `search-20261204-222603`). On the LongMemEval sample (150 questions, seed 1, `chats=true`), `keepfold_recall` with Fast now finds a chat holding the answer in its top 10 for 0.944 of the questions (0.930 before) and in its top 5 for 0.894 (0.887); keyword only stays at 0.923, and the share of unanswerable questions with no hits stays at 0.250 (`longmemeval-20261204-231335`, against the 4 Dec run behind the README's 0.930). That run imported with the default privacy settings, which wrote the answer session of 12 of the 142 answerable questions private, out of the index (38 of the 470 in the full set). The script now imports with every category searchable, as the LoCoMo script does. On the same sample the top 10 is 0.965 with Fast (top 5 0.908, R_all@10 0.930, nDCG@10 0.850) and 0.944 with keyword only (top 5 0.915, R_all@10 0.873, nDCG@10 0.822); `search` alone is 0.930 with bge-small and 0.951 with bm25 (`longmemeval-20261205-015056`). Most of the gain is in multi-session, knowledge-update and single-session-user questions.

## LongMemEval-S, all 500 questions (9 Dec 2026)

[`scripts/bench_longmemeval.py`](../../scripts/bench_longmemeval.py) ran on all 500 LongMemEval-S questions (470 with an answer, 30 with none) at commit `bab3ebff`, CPU only, with keyword only (bm25) and Fast (bge-small). Each haystack session is imported as a chat page (user turns only, as the import ships) with every category searchable, and "today" is the question's date. A hit is a page made from an answer session. R_any@k: an answer session in the top k; R_all@k: all of them. Empty is the share of the 30 no-answer questions that got no hits at all, where higher is better, since for them nothing is the right answer.

| Model | Surface | R_any@5 | R_all@5 | R_any@10 | R_all@10 | nDCG@10 | Empty | p50 ms | p95 ms |
|---|---|---|---|---|---|---|---|---|---|
| bm25 | search | 0.962 | 0.849 | 0.968 | 0.900 | 0.895 | 0.000 | 9 | 48 |
| bm25 | recall | 0.953 | 0.809 | 0.966 | 0.887 | 0.879 | 0.000 | 40 | 122 |
| bge-small | search | 0.921 | 0.874 | 0.923 | 0.911 | 0.877 | 0.200 | 37 | 277 |
| bge-small | recall | 0.934 | 0.843 | 0.960 | 0.906 | 0.880 | 0.200 | 77 | 324 |

- On the full set Fast's lead from the 150-question sample does not hold: `keepfold_recall` puts an answer session in its top 10 for 0.960 of the questions with Fast and 0.966 with keyword only (0.965 and 0.944 on the sample).
- Fast finds more of a question's answer sessions when there are several. On the 133 multi-session questions `keepfold_recall`'s R_all@10 is 0.934 with Fast and 0.777 with keyword only.
- Fast is weakest on the 133 temporal-reasoning questions: search alone has an answer session in its top 10 for 0.819 of them with Fast and 0.969 with keyword only (0.913 and 0.969 for `keepfold_recall`).
- Fast returned nothing for 6 of the 30 no-answer questions; keyword only always returned something.
- The run took 13,841 s, 27.7 s a question, most of it importing and embedding the haystack.

LongMemEval's own scoring (`scripts/lme_official.py`, which applies its metric code to the same run) leaves out 81 questions: the 30 with no answer and 51 whose answer is marked only in an assistant turn, which the import leaves out. On the 419 it scores, `keepfold_recall`'s recall_any@10 is 0.962 with keyword only and 0.959 with Fast, and search alone's is 0.964 and 0.921. The run file is `longmemeval-20261209-222621`.

## Embedder cold start (11 Dec 2026)

The first search in a new process waits for Fast's model to load. Before, `semantic` loaded it through `fastembed.TextEmbedding`, and importing fastembed alone took 3.4-3.9 s on the test box (it imports huggingface_hub, httpx, requests, tqdm and rich to fetch models, which a load from the pinned folder does not do). Now the Fast preset loads with `semantic._Light`: onnxruntime and tokenizers on the files `keepfold model download` already hashed (G11). An older download without the pin, a `download=True` call and Best for meaning still use fastembed.

Method (`scripts/bench_cold.py`): each run is a new Python process that imports `keepfold.semantic`, loads Fast with `semantic.embedder_for` and embeds one text. Variants alternate (A, B, C, A, B, C, ...) so load from other programs falls on all of them alike. n = 12 processes per variant, median / p95.

| variant | import `keepfold.semantic` ms | model load ms | first embed ms | total ms | peak working set MB |
|---|---|---|---|---|---|
| fastembed (before) | 2420 / 2548 | 4624 / 4889 | 11 / 15 | 7029 / 7327 | 258 / 259 |
| `_Light` (now) | 2433 / 2558 | 907 / 1004 | 12 / 20 | 3379 / 3524 | 237 / 237 |
| `_Light`, ENABLE_EXTENDED (not used) | 2421 / 2554 | 718 / 894 | 86 / 131 | 3247 / 3434 | 237 / 237 |

The box was busy (78% CPU over the run, 16 logical cores, other builds and tests running), so these are slow absolute numbers; the ratio is the result. The model load fell 80% (4.6 s to 0.9 s) and peak RAM by 21 MB. One single-process profile of the new path, same busy box: onnxruntime import 350-430 ms, tokenizers 30 ms, tokenizer files and session creation 390-490 ms, first embed 9 ms. What is left is onnxruntime's import and its graph optimisation at session creation, so the 0.47 s of FastEmbed's own number is not reached on this box; re-measure on a quiet one.

The vectors are the same. `bench_cold.py --diff` on 36 texts (a 3,000-character one, over 512 tokens, Chinese and emoji, an empty one, batch 16 and 256): max abs difference 0 against fastembed, bit for bit.

Tried and not kept:
- **ENABLE_EXTENDED** (`ORT_LEVEL`): the session is ~190 ms sooner but the first embed takes ~75 ms more, so the total is within noise, and the vectors move by up to 4.3e-4 (min cosine 0.9999994).
- **A saved optimised model** written at seal time: session creation 230-300 ms against 350-400 ms, but a 109 MB second file that onnxruntime says is only valid on the hardware it was made on. Not worth the disk and the risk.

`import keepfold.semantic` is now the larger part of a cold start (2.4 s here, of which numpy is 0.8 s and `keepfold.graph` with `cascade`, `claims` and `events` 1.6 s); a test keeps it from importing onnxruntime, tokenizers or fastembed (`tests/test_embedder_cold.py`).

Rerun: `USERPROFILE=<dir> uv run keepfold model download` (a throwaway home, never the real one), then `uv run python scripts/bench_cold.py --home <dir> --runs 12`.

## GPU embedding (14 Dec 2026)

The optional GPU speed-up (see [INSTALL.md](../INSTALL.md#optional-gpu-speed-up)) runs bulk embedding on an NVIDIA card. Queries stay on the CPU, so this table covers only chunk throughput and VRAM.

Box: RTX 4050 Laptop GPU, 6 GB, driver 610.62, about 1.4 GB in use before the run. Method: 512 synthetic chunks (60 to 380 words, seed 64), embedded with the same prefixes as the CPU path, GPU batch 32. Cosine is between each GPU row and the CPU row for the same chunk.

| preset | CPU chunks/s | GPU chunks/s | ratio | cosine min / mean | VRAM over idle |
|---|---|---|---|---|---|
| Fast | 3.5 (batch 256) | 268.8 | about 77x | 0.999998 / 0.999999 | +621 MB |
| Best (meaning) | 0.9 (batch 8) | 18.2 | about 20x | 1.0 / 1.0 | +3,445 MB |

The CPU ran at 100% from four other builds during this run, so the CPU numbers are low and the ratios are high. A quiet CPU would show smaller ratios. The GPU would stop being at least 3x faster only if the CPU reached about 90 chunks/s on Fast or 6 chunks/s on Best.

The real build check is not run yet: a synthetic 2,000-page vault built end to end with and without the GPU, with wall time and VRAM. Until it is, these numbers are per-chunk throughput only, not build time.

## Six more languages (18 Dec 2026)

The fixture gained Bengali, Urdu, Marathi, Telugu, Tamil and Nepali (see the fixture's [README](../../tests/fixtures/bench/README.md)), and nothing else changed: the search code is the same. This is a measurement and tunes nothing. Two runs of `bench_search.py --models bm25,bge-small,gemma2 --paths`, on the same laptop and the same models: `search-20261218-004651` on the commit before the fixture grew (343 documents, 139 questions, 40 held-out, 32 no-answer; 6 min 6 s) and `search-20261218-005301` after it (470 documents, 229 questions, 70 held-out, 56 no-answer; 11 min 43 s). The corpus is 37% larger and the questions 65% more.

**The six new languages**, nDCG@10 over all their questions (words only / Fast / Best for meaning), search alone and `keepfold_recall`. "Words only" is BM25 with no model, Fast is bge-small and Best is EmbeddingGemma.

| Language | n | Search alone | `keepfold_recall` |
|---|---|---|---|
| Bengali | 14 | 0.500 / 0.527 / 0.887 | 0.500 / 0.527 / 0.887 |
| Urdu | 13 | 0.385 / 0.385 / 0.702 | 0.385 / 0.385 / 0.696 |
| Marathi | 14 | 0.585 / 0.566 / 0.938 | 0.585 / 0.566 / 0.897 |
| Telugu | 14 | 0.500 / 0.500 / 0.851 | 0.500 / 0.500 / 0.823 |
| Tamil | 14 | 0.571 / 0.571 / 0.852 | 0.571 / 0.571 / 0.852 |
| Nepali | 14 | 0.640 / 0.665 / 0.964 | 0.640 / 0.665 / 0.938 |
| The six together | 83 | 0.532 / 0.538 / 0.868 | 0.532 / 0.538 / 0.851 |
| Native script only | 59 | 0.699 / 0.699 / 0.919 | 0.699 / 0.699 / 0.912 |
| Romanised only | 24 | 0.121 / 0.141 / 0.743 | 0.121 / 0.141 / 0.700 |

Each language has 15 questions, but the fixture tags 7 of them by the language they are typed in: one English question a language (`q-<code>-07`) and Urdu's Hindi one (`q-ur-09`) count under English and Hindi, so the rows above hold 14 (Urdu 13). Those 7 cross-language questions score 0.000 with words only and Fast and 0.673 with Best for meaning (search alone), 0.726 in `keepfold_recall`. The 30 held-out ones (5 a language) score 0.730 / 0.713 / 0.944 together with search alone. Words only and Fast read the same on native script because Fast reads only English: a question in Bengali script gets no meaning score from bge-small, so Fast ranks it by its words, as it does in Hindi and Malayalam. A question typed in romanised letters against a note in script shares no word with it, so words only and Fast score 0.121 and 0.141 there (words only 0.000 in Bengali, Urdu, Telugu and Tamil, 0.315 in Marathi and 0.411 in Nepali), and Best for meaning is the only setting that reaches the note (0.549 in Urdu to 1.000 in Marathi and Nepali, with 4 questions each). The no-answer set (24 new questions, 4 a language): an empty list is the right answer, and words only gave one in none of the new languages, Fast gave one for 2 of 4 in Marathi and Telugu and 1 of 4 in Tamil and Urdu, and Best for meaning for none (it did for 1 of 8 in English and 2 of 8 in Chinese). So every setting lists pages for a question that has no answer, Best for meaning almost always.

**English, Hindi, Malayalam and Chinese, before and after.** These questions did not change; only the other pages in the index did, so any move is the corpus growth alone (the new pages lengthen the average page for BM25 and add neighbours). nDCG@10, search alone, the questions that have an answer in both runs; difference and the 95% paired bootstrap interval from `bench_compare.py`'s method (10,000 draws, seed 0), per language:

| Language | n | Words only | Fast | Best for meaning |
|---|---|---|---|---|
| English | 51 | 0.741 to 0.737, -0.004 [-0.010, -0.000] | 0.794 to 0.794, -0.001 [-0.002, +0.000] | 0.871 to 0.870, -0.000 [-0.001, +0.000] |
| Hindi | 29 | 0.755 to 0.750, -0.005 [-0.011, -0.000] | 0.787 to 0.785, -0.002 [-0.005, +0.000] | 0.872 to 0.870, -0.002 [-0.006, +0.000] |
| Malayalam | 30 | 0.784 to 0.783, -0.001 [-0.005, +0.003] | 0.770 to 0.768, -0.002 [-0.006, +0.000] | 0.862 to 0.861, -0.001 [-0.008, +0.005] |
| Chinese | 22 | 0.952 to 0.952, 0 | 0.947 to 0.947, 0 | 0.975 to 0.975, 0 |
| These four and Arabic | 134 | 0.792 to 0.789, -0.003 [-0.006, -0.001] | 0.815 to 0.814, -0.001 [-0.002, -0.000] | 0.888 to 0.887, -0.001 [-0.003, +0.001] |

`keepfold_recall` moved the same way: -0.002 (words only, [-0.005, -0.000]), -0.001 (Fast, [-0.002, -0.000]) and -0.001 (Best for meaning, [-0.003, +0.001]) over the 134. Split by script, Hindi and Malayalam in script moved by -0.004 to -0.006 with Words only, Fast and Best for meaning (every interval reaches 0 or touches it), and the romanised ones by -0.005 to +0.003. On the held-out questions the 37 that have an answer moved by -0.000 (words only, [-0.003, +0.003]), +0.001 (Fast, [-0.004, +0.010]) and -0.004 (Best for meaning, [-0.015, +0.003]), all with intervals that hold 0. The largest single drops are small: `q-en-33` in prime's Related with Fast (0.752 to 0.532, one question) and, with Best for meaning, Hindi romanised held-out in search alone (0.998 to 0.953, 4 questions).

**What these numbers do not show.** The six languages' items were written by an AI agent, with no native check and before any score was read, and this is the first measurement of them, so a label can be wrong in a way no score flags. There are 14 questions a language (5 held-out), so one question moves a language by about 0.07 and every per-language figure above is a rough size, not a ranking of the languages; Urdu's low score may be a harder fixture as much as a weaker search. Fast reads only English, so its figures for these languages are the words-only ones plus noise and say nothing about what a multilingual small model would do. Nothing was tuned on these questions, so they could later guide a fix, and then they would no longer be held out. The en, hi, ml and zh differences are below 0.01, mostly inside their intervals; a few intervals just exclude 0 (English and Hindi words only), and the code did not change, so the likely cause is the longer average page in BM25 (the Chinese change of 3 Dec had the same effect); this run does not test that.

### After romanised search and the six language packs (18 Dec 2026)

Two code changes landed after the run above, and the fixture did not change. Romanised search now reads Bengali, Tamil and Telugu (and Gurmukhi, Gujarati, Odia and Kannada, which the fixture does not test): a question typed in Latin letters also matches a note written in the script. Romanised search for Devanagari and Malayalam works exactly as before. The packs for the six languages now give search their stopwords, question frames, negators and date words. The new run is `search-20261218-073126`, on the same laptop with the same models and flags, and it is compared with `search-20261218-005301` above.

**The six languages, before and after**, nDCG@10 (words only / Fast / Best for meaning):

| Language | n | Search alone | `keepfold_recall` |
|---|---|---|---|
| Bengali | 14 | 0.737 / 0.747 / 0.969 | 0.737 / 0.747 / 0.969 |
| Urdu | 13 | 0.385 / 0.385 / 0.776 | 0.385 / 0.385 / 0.770 |
| Marathi | 14 | 0.599 / 0.652 / 0.897 | 0.599 / 0.652 / 0.897 |
| Telugu | 14 | 0.632 / 0.581 / 0.903 | 0.651 / 0.581 / 0.876 |
| Tamil | 14 | 0.742 / 0.665 / 0.866 | 0.742 / 0.665 / 0.866 |
| Nepali | 14 | 0.665 / 0.655 / 0.964 | 0.665 / 0.655 / 0.938 |
| The six together | 83 | 0.630 / 0.617 / 0.897 | 0.633 / 0.617 / 0.887 |
| Native script only | 59 | 0.771 / 0.771 / 0.935 | 0.771 / 0.771 / 0.929 |
| Romanised only | 24 | 0.281 / 0.238 / 0.806 | 0.292 / 0.238 / 0.787 |

Differences over the six together, search alone, with the 95% paired bootstrap interval (10,000 draws, seed 0):

| Setting | Before to after | Difference | Questions up / down |
|---|---|---|---|
| Words only | 0.532 to 0.630 | +0.098 [+0.048, +0.155] | 14 / 1 |
| Fast | 0.538 to 0.617 | +0.079 [+0.031, +0.135] | 11 / 1 |
| Best for meaning | 0.868 to 0.897 | +0.030 [+0.002, +0.060] | 9 / 1 |

The romanised questions gained the most: words only went from 0.121 to 0.281 (+0.160 [+0.057, +0.286]) and Best for meaning from 0.743 to 0.806 (+0.063 [-0.024, +0.157]). In `keepfold_recall` Best for meaning gained +0.037 [+0.014, +0.064] over the six, with 9 questions up and none down. On the 30 held-out questions no question went down: words only +0.072 [+0.014, +0.144] and Fast +0.068 [+0.001, +0.154], with romanised held-out words only rising from 0.118 to 0.383 (8 questions). Urdu words only and Fast did not move: romanised search does not read Urdu script yet. Two questions went down, three drops in all. With Best for meaning, `q-mr-10` (romanised Marathi) fell from 1.000 to 0.431 in search alone, which is the whole Marathi drop of -0.041; it did not move in `keepfold_recall`. With words only, `q-ne-10` (romanised Nepali) fell from 0.301 to 0.289. With Fast, `q-ne-10` fell from 0.500 to 0.356, which is the whole Nepali drop of -0.010.

**English, Hindi, Malayalam, Chinese and Arabic** (141 questions) barely moved: words only 0.750 to 0.749 (-0.001 [-0.003, -0.000], 3 up and 10 down, the largest 0.815 to 0.765 on `q-hi-15`, romanised Hindi), Fast 0.774 to 0.774 and Best for meaning 0.876 to 0.877. Chinese and Arabic did not change at all. The held-out 37 moved by +0.001, +0.000 and -0.002. The no-answer set (56 questions) gave the same Empty share as before in every language and setting. Overall nDCG@10 over all retrieval questions rose from 0.677 to 0.716 (words only), 0.691 to 0.723 (Fast) and 0.895 to 0.908 (Best for meaning).

**What these numbers do not show.** The caveats above still hold: an AI agent wrote these questions and no native speaker checked them, and one question moves a language by about 0.07. Both code changes were built while these questions were known. The packs were not tuned on them, but this is no longer a held-out test of the six languages, so expect smaller gains on real notes. The words-only interval for those 141 just excludes 0, and each of the 10 drops is 0.05 or less. The likely cause is that the pack stopwords and frames apply to every text today, whatever its language, so a short word in a pack can also drop out of an English or romanised Hindi question; this run does not test that. The four builds running on the laptop made the times per question noisy, so this run says nothing about speed.

## E-PHON: per-page romanised spelling variants (27 Dec 2026)

Pre-registered in `docs/benchmarks/prereg/E-PHON.md` (commit `22ac76cf`, before any score was read). Code on the branch `exp/e-phon` (commits after `22ac76cf`; not merged); `scripts/bench_phon.py run --models bm25,bge-small` (raw rows: `results-main.json` on the build machine, SHA-256 `4a1fe90d0726a391b75d49a56c547270d8ba19f8ee558176384d221cb9edd324`, not committed). Arms A (today), B (symmetric English-pair gate), C (B plus homograph gate), D (query-side only) ran in one process behind `variants.ARM`. Fast is the bench's `bge-small` (fastembed's BAAI/bge-small-en-v1.5, read from the shared model folder, nothing downloaded). Bench: the 692 + 220 questions and 170 no-answer (the fixture on 8fa25e56, larger than the "229 + 70 + 56" of the older text above); power sets: 80 variant pairs (40 dev, 40 held-out; two queries each), 40 sound-alike traps, 20 homograph probes. Paired bootstrap 10,000 draws, seed 0, each arm against A.

**Fit (dev pairs only).** Arm B's mean dev R@5: A 0.600; `w_var` 0.5, 0.7 and 1.0 all 0.850. A three-way tie, so the rule picks the smallest, `w_var` = 0.5.

| Model | Arm | Held-out variant R@5 gain | Trap false-hit change | Pooled bench nDCG@10 | No-answer Empty (A -> arm) | Kill bar |
|---|---|---|---|---|---|---|
| bm25 | B = C = D | +0.210 [+0.140, +0.290] | -0.075 [-0.175, 0.000] | -0.000 [-0.001, +0.000] | 0.012 -> 0.012 | fails: variant R@5 LB +0.140 < +0.15 |
| Fast | B = C = D | +0.083 [+0.035, +0.135] | -0.050 [-0.125, 0.000] | -0.000 [-0.000, +0.000] | 0.065 -> 0.065 | fails: variant R@5 LB +0.035 < +0.15 |

- B, C and D are identical on every set: nothing in the variant, trap or homograph sets or the bench is decided by the homograph gate or by the symmetric-versus-query-side difference. (C's trap UB is not lower than B's by 0.02, so C is not kept over B either.)
- The gain is all in the a-queries (the one-page spelling's queries: bm25 +0.420 [+0.300, +0.540], Fast +0.165); the b-queries start at R@5 1.0 and stay there. Arm A's held-out variant R@5 is 0.630 on bm25 and 0.855 on Fast (Fast's embedding already links most spellings), against the 0.2 the pre-registration's expected figure assumed, so there was less headroom than written. Diagnostic read after the fact, used for no choice: 18 of the 40 held-out pairs (15 of the 40 dev pairs) have two spellings whose skeletons differ (naukri/naukari, njan/nyan, bhai/vai), so no skeleton arm can reach them; the arm reaches the 22 held-out pairs that share a skeleton.
- Traps: the false-hit rate falls (-0.075 on bm25), since today's df == 0 path lets "cart" meet "card" and the variant path does not. No trap becomes a hit.
- English and the rest: pooled nDCG@10 change -0.000 on both models. Largest language moves: Urdu -0.004 [-0.012, 0.000] (bm25), Hindi -0.004 [-0.011, 0.000] (Fast), Malayalam +0.001. The per-language point guard (no language down more than 0.005) and the Holm tests (no language significantly worse) hold. 35 bm25 questions change their top ten under B; none moves nDCG by more than noise.
- Homograph probes: R@5 unchanged (bm25 1.000, Fast 0.450).

**Map cost (the pre-registered rival thresholds).** `bench_phon.py timing --pages 10000` on a synthetic vault of seeded random words (184,448 word types, 121,356 indexed terms, on D:): the first build of the skeleton map from `fts5vocab` took 1,166 ms and a one-page refresh 418-472 ms (median 422 ms). The pre-registered lines are a refresh over 50 ms or a first build over 2 s at 50,000 pages. At 10,000 pages the refresh is already 8 times the line (`fts5vocab` reads the whole index to count documents; folding the one new term costs microseconds), so the vocab-derived map breaches at 50,000. The 50k vault was not built (the 10k breach is decisive and the machine was shared). The `phw_vocab` rival was not built, because the arm does not clear the bar.

**Verdict.** Not shipped: the held-out variant R@5 lower bound is +0.140 on bm25 (bar +0.15) and +0.035 on Fast; every other line of the bar holds. `variants.ARM` stays "A", so the rank dumps are unchanged. The code, tests and bench are kept on the branch `exp/e-phon` and not merged: an off-by-default arm would still carry a 250 KB word list and the map refresh cost above.

## E-NOSTOP' step 1: shared-script stopword overlap (27 Dec 2026)

A measurement, no product code: `uv run python scripts/nostop_check.py`. It lists the words of one pack's ungated list that the language sharing its script reads as content words, and runs the search's own `query_words._words` on every question twice: as today, and with the other packs' lists taken out of the shared tables (in-process; no config is read or written). Judgements of meaning below are mine (an AI's), not a native speaker's.

Function words of the target: Hindi has no pack, so they are its Devanagari `QUESTION_WORDS`; English is `STOPWORDS` plus `QUESTION_WORDS`; Bengali and Assamese are their own pack's stopwords and frame words. A frame-only word leaves a query only inside its whole frame, so it is not dropped alone.

**Overlap (words that are not the target's own function words).**

| Pack acting on the target | Stopwords | Frame-only | Content words by meaning |
|---|---|---|---|
| mr -> Hindi | 34 | 8 | 1 borderline: कसे ("tightened"; Marathi "how") |
| ne -> Hindi | 34 | 6 | 3: मलाई (cream), हामी ("हामी भरना", assent), लाई (brought, fem.; puffed rice). Borderline: उनी (a spelling of ऊनी, woollen) |
| as -> Bengali | 31 | 5 | 3: মই (ladder), তাত (heat), সি (the letter C, as in the C language) |
| bn -> Assamese | 47 | 5 | 0 clear. Borderline: হল (hall, or "became"), যা ("go") |
| si roman -> English | 23 | 4 | 3: mama (the word, or a name), mage (fantasy), oya (a name). Borderline: eka |

The rest are pronouns, postpositions, copulas, "how many" and "remember" frames that both languages use as function words (mr: मला, माझे, साठी, आणि; ne: म, पनि, भयो, यो; as: মোক, লগত, হৈছে; bn: আমি, এবং, থেকে, কোথায়; si: mata, oyata, meka, kohomada). Full lists are the script's output.

**Questions run** (lang is the question's `lang` field; roman and script forms both count; Assamese and Bengali here are bench `as` and `bn`): bench dev 73 en / 34 hi / 20 bn / 20 as, held-out 19 / 10 / 7 / 7, no-answer 8 / 8 / 5 / 5, H1 indic no-answer 15 hi, 15 bn, H1 name traps 30 en.

**Questions that lose a content word to another language's list.**

| Set | Hindi | Bengali | Assamese | English |
|---|---|---|---|---|
| bench dev | 0 | 0 | 0 | 0 |
| bench held-out | 0 | 0 | 0 | 0 |
| bench no-answer | 0 | 0 | 0 | 0 |
| H1 indic no-answer | 0 | 0 | not in set | not in set |
| H1 name traps | not in set | not in set | not in set | 3 of 30 |

The three are `nam-018` ("What did Oya lend me?", lost `oya`), `nam-019` ("What did Mama explain at the study group?", lost `mama`) and `nam-029` ("What did Mage lend me?", lost `mage`); each is dropped by Sinhala's romanised list, which every query reads. Another check with the shared lists out confirms the other words act as listed: "मलाई कोफ्ता की रेसिपी" keeps `मलाई` only when the Nepali list is out, "মই বাঁশের" keeps `মই` only when the Assamese list is out; a lone word is saved by the existing "keep the words if nothing else is left" fallback, so these cost recall only when the query holds another content word.

**Verdict: harm found: build arms B/C.** No bench question loses a content word, so the effect on the 229 + held-out bench is 0 by this check. But the lists do hold Hindi and Bengali content words (मलाई, हामी, लाई; মই, তাত, সি), and three English name-trap questions lose their name to the Sinhala romanised list, which is the one list on main that still acts on every query. The spec's close condition (no loss and no Hindi / Bengali content word in the lists) is not met. Arms B (gate by the picker's `languages`) and C (intersection) are for the build step; the Sinhala romanised gate (as `ROMAN_MIN`) is the part with measured harm. Not shown: any bench loss for Hindi, Bengali or Assamese, so a build's kill bar on those slices will see no gain, only the name-trap fix and the removal of known content-word drops.

## E-RARE: pinning the pages of a rare query word (27 Dec 2026)

Pre-registered in `docs/benchmarks/prereg/E-RARE.md` at commit `f9be7cc1` (the rule, the tagged bench slice `E-RARE-slice.json`, the arms, the kill bar, written before any score was read). A word of the query is **rare** when it is no stopword, has 4 letters or a digit, and 1 to max(5, the df of the vault's top-decile IDF) pages hold it. Arm B: each rare word's top 3 pages (exact BM25, or the phonetic arm's) pass the cosine floor's cover rule, if the page holds one more query word or the query has at most 2 words. Arm C: B, and the best of those pages takes a place in the top `limit`. Both sit behind `semantic.rank.RARE_ARM` (default `"off"`); with no embedder there is no floor, so words-only search is bit-identical in all three (rank dump `bm25` and `fake` with the arm off are byte-equal to origin/main `8fa25e56`; `fake` moves only on queries holding a rare word: `docs/benchmarks/ranks/E-RARE-moved.txt`). The committed dumps in `docs/benchmarks/ranks/` are older than the fixture (211 of its 692 questions; 16 of 211 words-only lines reproduce even on main), so the check was main against this tree. Paired bootstrap, 10,000 draws, seed 0 (`scripts/bench_rare.py`, which calls `bench_compare.compare`). Run files: bench `search-20261227-070137`, `longmemeval-20261227-102808`, `locomo-20261227-105329`.

**The bench fixture** (692 + 220 held-out + 170 no-answer questions as the tree has them now; the rare slice is 548, 179 and 131 of them, 79%, so the non-rare group is small). Kill bar read on the odd + held-out half (nDCG@10, shipped floor):

| Model | Rare slice, A | Arm B | Change, 95% interval | Questions up / down |
|---|---|---|---|---|
| Fast (bge-small) | 0.766 | 0.765 | -0.001 [-0.002, +0.000] | 0 / 1 |
| Fast, arm C | 0.766 | 0.765 | -0.001 [-0.002, +0.001] | 1 / 1 |
| Best (EmbeddingGemma) | 0.887 | 0.887 | +0.000 | 0 / 0 |
| fake embedder (harness check) | 0.754 | 0.777 | +0.023 [+0.000, +0.051] | 14 / 12 |

On Fast arm B moved the top 10 of 11 questions and arm C of 41, almost all among pages that were not relevant; the non-rare group did not move. Lowering the floor alone (even-numbered questions, 0.15, 0.25 or 0.35) changes Fast rare / non-rare from 0.696 / 0.510 to 0.712 / 0.573 and Best from 0.822 / 0.747 to 0.770 / 0.693, with or without the arms; it is a rival that costs the no-answer questions, and was not shipped. Fast's no-hit share of answerable held-out questions is 1.84% (A) and 1.38% (B, C); its no-answer Empty is 11 and 10 of 170. Words only is 0.46% no-hit (1 of 217, upper bound 1.38% from 217 questions, which fails the absolute 1.0% bar for arm A itself; the arms change nothing there). Per language, one Punjabi question (17 in the half) moves -0.0217, over the 0.5-point guard, with Holm rejecting nothing.

**LongMemEval-S, 470 + 30 `_abs`** (`chats=true`, limit 10; 467 of the 470 questions hold a rare word in their own vault):

| Fast, surface | A: nDCG@10 / R_any@10 | B and C: nDCG@10 / R_any@10 | Change in nDCG@10, 95% interval | No-hit, answerable | Official-30 `_abs` Empty |
|---|---|---|---|---|---|
| search | 0.876 / 0.926 | 0.915 / 0.970 | +0.039 [+0.024, +0.057] (33 up, 5 down) | 31 (6.60%) to 7 (1.49%) | 6 to 1 |
| recall | 0.875 / 0.951 | 0.902 / 0.981 | +0.027 [+0.014, +0.041] (27 up, 10 down) | 15 (3.19%) to 2 (0.43%) | 7 to 1 |

Arms B and C give the same lists on LongMemEval. Words only does not move on either surface. The pooled non-rare bar cannot be read: 3 questions.

**LoCoMo, 1,536 questions**, Fast: R@10 `search` 0.892 to 0.901 with B (+0.009 [+0.005, +0.014], 18 up, 1 down) and to 0.902 with C (+0.010); `keepfold_recall` 0.918 to 0.922 (B, +0.004 [+0.002, +0.007]) and 0.925 (C, +0.007 [+0.004, +0.011]); the 210 non-rare questions do not move.

**Verdict: neither arm ships; `RARE_ARM` stays `"off"`.** The pre-registered bar fails on three lines: the bench rare-slice gain on Fast is -0.001 (bar +0.02, LB > 0), a one-question Punjabi loss breaks the per-language point guard, and on LongMemEval Fast's official-30 `_abs` Empty falls from 6 to 1 (the bar allows one). The same change that finds the answer session for 24 more LongMemEval questions (no-hit 31 to 7) makes 5 of the 6 unanswerable questions return something, so it needs an abstention gate (E-ABS) before it can ship. Fast's answerable no-hit on this run is 6.60% (31 of 470), not the 6.81% (32) of the spec; the bar line "not up" passes. The expected +0.025 to +0.05 on the bench did not appear: most fixture questions are natural sentences whose rare-word pages already pass the floor or the cover rule (a guess: not measured), and the effect is in long chat haystacks, where the answer page matches a name or a number and little else. Not run: Best on LongMemEval and LoCoMo (CPU cost).

## E-NOSTOP': stopword lists gated by language (27 Dec 2026)

Pre-registered in `docs/benchmarks/prereg/E-NOSTOP.md` (commit `4643c557` on the builder's branch, `cd9136f6` on main, before any score was read). `uv run python scripts/nostop_bench.py` ran main's code and the new code on the bench fixture (692 + 220 questions and 170 no-answer) with bm25 and Fast (bge-small, read offline), each target slice under its own picker answer, set in-process only; paired bootstrap 10,000 draws, seed 0.

- **Sinhala gate** (its romanised words act only on a query engaged in Sinhala): no bench question changes on either model (904 of 904 tied), and the H1 name traps go from 27 to 30 of 30 keeping the name (`nam-018` oya, `nam-019` mama, `nam-029` mage); none lost.
- **Arm B** (the mr, ne, bn and as script lists act only when that language is picked; no picker answer is today's behaviour, checked equal to A on every question) and **arm C** (intersection) leave every target slice and the pooled non-target questions unchanged on both models: Hindi 0.708 (bm25) and 0.743 (Fast), mr, ne, bn and as slices tied, pooled 0.745 / 0.729 over 4,524 picker-question pairs. Both pass the bar (Hindi point >= 0 with LB > -0.005, per-language point guard and Holm tests, pooled LB >= -0.005).
- For information: Marathi and Nepali questions searched under a Hindi-only picker move -0.001 [-0.011, +0.008] (one win, one loss of 54), and 33 no-answer hit lists change across the six pickers under B; whether those make an empty answer more or less likely was not measured.
- **Shipped:** the Sinhala gate and arm B (C adds nothing over B here). The gain is the removal of known word drops the bench does not contain: with a Hindi-only picker "मलाई कोफ्ता की रेसिपी" keeps मलाई, and with a Bengali-only picker "মই" stays; the overlap judgements are an AI's, not a native speaker's.

## E-FAST: a multilingual small preset (27 Dec 2026)

Result: **no candidate clears the bar; no preset is added and `src/` is unchanged.** Pre-registration: `docs/benchmarks/prereg/E-FAST.md` (committed before any score). Models: bge-small (today's `fast`, shipped floor), blink-multilingual-64M (model2vec, loaded by a numpy and `tokenizers` reader in `bench_search.py`), bekko-embedding-v1-a8m (ONNX `onnx/model.onnx`, no prefixes), potion-multilingual-128M, multilingual-e5-small. EmbeddingGemma 2 was reference only and was not run (both quality slots stayed busy). The supply-chain check (`scripts/supply_check_models.py`) pins each repo's commit and LFS hashes; all three new repos are MIT with safetensors/ONNX only and no `auto_map`. None has a LICENSE file (the card tag says MIT), and bekko is from the author's own account, not an organisation.

Read: odd-id questions plus `heldout.jsonl`, answerable only; paired bootstrap, 10,000 draws, seed 0. TARGET = native Indic scripts (n = 234 here, because the fixture now has 692 questions; the spec's n = 118 was an older fixture). Floors were fitted on even ids only, by (dev nDCG@10 + dev Empty) / 2.

| Model | Floor (fitted) | TARGET gain, LB | Non-target LB | English LB |
|---|---|---|---|---|
| blink-ml | own (0.62) | -0.110, -0.152 | -0.069 | -0.157 |
| bekko-a8m | 0.60 | -0.122, -0.164 | -0.043 | -0.106 |
| potion-ml | 0.60 | -0.078, -0.120 | -0.038 | -0.176 |
| e5-small | own | +0.001, -0.010 | +0.015 | -0.059 |

The fitting rule picked floors that empty many answerable questions (dev Empty 0.48 to 0.58 against bge-small's 0.08), so I also read, as an **exploratory** arm not in the pre-registration, every model with no floor (`weighted@0.00`):

| Model | TARGET gain, LB | Non-target LB | English gain, LB |
|---|---|---|---|
| blink-ml | +0.012, -0.007 | +0.034 | +0.079, +0.017 |
| bekko-a8m | +0.027, +0.012 | +0.082 | +0.110, +0.052 |
| potion-ml | -0.005, -0.026 | +0.010 | +0.011, -0.041 |
| e5-small | +0.001, -0.010 | +0.015 | -0.009, -0.059 |

bge-small already scores 0.859 on TARGET (the keyword arm carries those questions), so the +0.08 lower bound is out of reach: the best arm, bekko with no floor, gains +0.027. Every candidate fails the TARGET bar in both readings, so LongMemEval no-hit was not run. Bekko is the one to look at again: with no floor it is up +0.11 on non-target and English questions, but only if the floor is re-fitted for it (a separate question, outside this bar). Provisional timing on a loaded box: p95 160 ms (blink), 234 ms (bekko), 391 ms (potion), 439 ms (e5) with no floor, against 427 ms for bge-small; RAM peaks 168, 830, 1,275 and 1,022 MB against 647 (the bar is under 900 MB); a 5k-page build projects to 0.7, 8.9, 1.9 and 9.9 minutes against 20. Rerun timing on a quiet box before quoting any of it.

## E-WHIT, 27 Dec 2026: whitening of the Fast embedder's vectors (fails, script removed)

Pre-registered in [prereg/E-WHIT.md](prereg/E-WHIT.md) (35070983) before any score was read. Model
`bge-small` (Fast) only. Corpus, dev questions, held-out questions and the no-answer set are those
of the search bench. Readings as in the prereg: first-difference local whitening (rank 16 or 32,
ridge 0.05, 0.1 or 0.2, fitted on the raw corpus vectors only, chosen on dev nDCG@10) and
all-but-the-top with k = 2. Paired bootstrap over questions, 10,000 draws, seed 0.

| arm | dev nDCG@10 (687) | held nDCG@10 (217) | held nDCG diff vs raw (LB) | held R@10 diff (LB) | no-answer AUC diff (LB) |
|---|---|---|---|---|---|
| raw cosine | 0.651 | 0.798 | | | AUC 0.541 |
| fd rank 16 (ridges 0.05 to 0.2) | 0.355 to 0.358 | 0.417 to 0.424 | not chosen | not chosen | not chosen |
| fd rank 32, ridge 0.1 (chosen on dev) | 0.493 | 0.613 | -0.185 (-0.236) | -0.118 (-0.168) | +0.009 (-0.004) |
| all-but-the-top k = 2 | 0.577 | 0.776 | -0.022 (-0.058) | -0.050 (-0.089) | +0.023 (+0.007) |

Kill bar: held-out nDCG LB >= +0.015, or no-answer AUC LB >= +0.04 with answerable R@10 LB >= -0.005.
Neither arm clears it. The chosen fd arm is worse than raw on every measure; all-but-the-top is worse
on nDCG and R@10, and its AUC gain stops short of the +0.04 bar (LB +0.007). The spec expected
-0.01 to +0.008 on held-out nDCG; the fd arm was far below that, and the rank-16 arms lose more.

Whitening on the first-difference covariance keeps the directions where neighbouring chunks differ
most, so the rank-limited projection drops much of the topical signal; that is the prereg's reading,
not a tuned one, and the dev scores say the same. The result is for these readings only.

Decision: the bench script is deleted and this section is the record, as the prereg says. The
script was fixed twice before this run, with no change to its questions, arms or bars: the store was
sized from the raw width (the rank-16 and rank-32 arms write narrower vectors), and the dev mean
read zero-hit questions, which score only Empty. The script is at commit dd8ab268 on `lead/pack`.

## E-TIME, 28 Dec 2026: time-scoped questions (scored; arms B, C, D removed, default A)

Pre-registered in [prereg/E-TIME.md](prereg/E-TIME.md) (7b13b608, note 14505fb6) before any arm was
scored. Arms B, C, D were added in fb3382ea behind `query.TIME_ARM` (default A) and are removed again
(see Removal below). Runs: 2aa4f160 (`--half`) and 90a97b99 (`--noans`); the arm runs were made with
`--time` from those commits. Scorer: `scripts/bench_etime_score.py`, in commit 290828ca9.
Fast (`bge-small`) only; no Best; no MemLife.

**Status: scored, all three arms fail.** The LongMemEval temporal line fails for B, C and D. The MemLife
S2 line, the non-temporal answerable guard and the wrong-date rate were not run, so no bar is read as
passed. Nothing is flipped to default.

Arm B (no score cut for held dated pages), run after the C and D runs with the same queue, same flags
(dev, then held, then the dated no-answer slice; bench.lock3):

| arm B | dev R_any@10 gain vs A (63) | held R_any@10 gain vs A (64) |
|---|---|---|
| B minus A | +0.000 [+0.000, +0.000] | -0.016 [-0.047, +0.000] |

Arm B's dated no-answer slice keeps the recall Abstain share at 0.700 (28 of 40), the same as A, C
and D. B's temporal numbers equal C's and D's on both halves.

LongMemEval-S temporal, answerable questions only (dev 63, held 64; the `_abs` items have no gold),
recall surface, R_any@10, Fast. Paired bootstrap over questions, 10,000 draws, seed 0:

| arm | dev R_any@10 (63) | dev gain vs A (95%) | held R_any@10 (64) | held gain vs A (95%) |
|---|---|---|---|---|
| A (today) | 0.921 | | 0.906 | |
| B | 0.921 | +0.000 [+0.000, +0.000] | 0.891 | -0.016 [-0.047, +0.000] |
| C | 0.921 | +0.000 [+0.000, +0.000] | 0.891 | -0.016 [-0.047, +0.000] |
| D | 0.921 | +0.000 [+0.000, +0.000] | 0.891 | -0.016 [-0.047, +0.000] |

The search surface is identical under A, C and D (dev 0.794, held 0.875). The prereg expected C to
reach 0.945 to 0.965 on the temporal set; on held it fell from 0.906 to 0.891 and on dev it did not
move. The expected lift did not show up on either half.

No-answer slice (40 dated items, Fast):

| arm | recall Abstain share | recall Empty | search Abstain |
|---|---|---|---|
| A | 0.700 (28 of 40) | 0.000 | 0.175 |
| B | 0.700 (28 of 40) | 0.000 | 0.175 |
| C | 0.700 (28 of 40) | 0.000 | 0.175 |
| D | 0.700 (28 of 40) | 0.000 | 0.175 |

Bar lines as written (prereg kill bar):

| line | B | C | D | status |
|---|---|---|---|---|
| S2 held-out paired gain LB >= +0.05, or LongMemEval held-out gain LB >= +0.025 | LME LB -0.047 (point -0.016) fails; S2 not run | LME LB -0.047 (point -0.016) fails; S2 not run | same as C | not met for B, C and D |
| non-temporal answerable R@10 pooled LB >= -0.005 | not run | not run | not run | not measured |
| no-answer abstain share point not down (A 0.700) | 0.700 | 0.700 | 0.700 | holds for B, C and D |
| no-answer false-absent point <= 0.5%, UB <= 1.0% | not measured on this slice | not measured on this slice | not measured on this slice | not measured |
| wrong-date rate increase UB <= 1 pt | not run | not run | not run | not measured |
| held-out false-absent point <= 0.5% | not measured | not measured | not measured | not measured |

The false-absent lines are the abstention gate's budget (docs/benchmarks/abstention.md), which these
arms do not change; these runs do not compute it. Held answerable questions flagged by recall: 26.6%
under A, 28.1% under C and D (one more flagged question).

Decision: no arm clears its bar, so nothing is flipped to default. B, C and D all fail the LongMemEval
sub-line (held point -1.6 pts, LB -4.7 pts, bar +2.5). The MemLife S2 disjunct is not measured; the 28 Dec
status puts held-out S2 at ceiling, so it cannot carry the bar. Per the kill rule, the three arms are
removed: the code paths for B, C and D, the `--time` flag of `bench_longmemeval.py`, the `timed` plumbing
of the search and the `test_time_arms.py` tests. A stays the default with unchanged behaviour.

Removal (the commits are the record):
- fb3382ea: the arms B, C and D and the `--time` flag. Removed by the commit "E-TIME: remove arms B, C, D" (this section's
  update rides in the same commit).
- Kept: `--half` (2aa4f160) and `--noans` (90a97b99) in `scripts/bench_longmemeval.py`, the scorer
  `scripts/bench_etime_score.py` (commit 290828ca9), the prereg. The run files (dev, held and noans for A, C, D and B) are
  session files outside the repo, not tracked.
- `index_store/consts.py` `FOLDS_SAME` gains the stamp `6da4762de5b28765` (the stamp with the arms);
  `tests/test_folds_stamp.py` records `6a467bce86d79d05` and AST `42784edec81943ce`. Derived rows do not change.

## E-S18: closing the multi-hop gap (27 Dec 2026)

Pre-registered in `docs/benchmarks/prereg/E-S18.md` (commit `811d4fa7`: the Fast diagnosis, three arm families, the fit rule and the kill bar; `26be21b8`: the Best diagnosis, before any Best arm score was read). MemLife S18: two facts share a bridge name, in sessions at least 5 apart, and a hit needs both pages in the top 10. On the 36 held-out worlds Fast scored 72.9 and Best 72.2, bm25 94.4.

**Why they miss (the 12 fit worlds, 48 questions).** Fast: 11 misses at page level, Best: 14. In 8 of 11 and 10 of 14 the page is found by the keyword arm (score 0.3 to 1.0) and then dropped by the cover rule: under the cosine floor a keyword hit must hold half of the query's terms (`MIN_KW_COVER` 0.5), and each of the two facts holds only part of them (cover 0.09 to 0.55). 5 (Fast) and 6 (Best) questions get an empty list. Three misses per model are pages scored 0.003 to 0.031 under the 10th hit. The top 10 of Fast's misses held no cosine-only pages (Best's: 10 of 71), so no fusion weight was changed. bm25 has no floor and no cover rule, which is why it scores 94.

**Arms** (each behind a module constant in `semantic/rank.py`, default off before this experiment; bm25 is identical in all by construction, and the bench's bm25 row confirms it). A: `MIN_KW_COVER` 0.34 or 0.40. B (`PAIR_ARM="top"`): of the `PAIR_TOP` best keyword pages, two that jointly hold half of the query's terms, each with a term the other lacks, both pass the cover rule; `PAIR_LIFT` counts such a page's cosine as the floor. C (`PAIR_ARM="entity"`): the same, the partner a page that shares a rare name with it (the graph's entity bridge). Fit on the 12 dev worlds `-1`, `-2`, S18 pass % and the worst change of any other stratum (point):

| arm | Fast S18 | Fast worst other | Best S18 | Best worst other |
|---|---|---|---|---|
| default | 72.9 | | 64.6 | |
| A cov34 / cov40 | 77.1 / 75.0 | 0 / 0 | 68.8 / 66.7 | 0 / 0 |
| B pair2 / pair4 | 81.2 / 83.3 | 0 / 0 | 75.0 / 72.9 | 0 / 0 |
| B pair2l / pair4l (lift) | 81.2 / 83.3 | 0 / 0 | 77.1 / 72.9 | 0 / 0 |
| C ent4 | 89.6 | 0 | 77.1 | 0 |
| C ent4l (lift) | 87.5 | -4.2 | 81.2 | -2.1 |

`ent4l` breaks the guard (no other stratum down more than 1 point). The pre-registered choice per family (most S18 passes summed over both models, guard held): A `cov34`, B `pair2l`, C `ent4`.

**Held-out (36 worlds: dev `-3`, `-4` and the 24 generated; 144 S18 questions).** One ingest per world, each question asked once (the 5 runs of a question gave the same items in the 27 Dec files). The `default` arm reproduces the 27 Dec rows of Fast and Best in every stratum. Paired world-cluster bootstrap within form, 10,000 draws, seed 0:

| config | arm | S18 pass | gain vs default [95% interval] | other strata |
|---|---|---|---|---|
| Fast | default | 72.9 | | |
| Fast | A cov34 | 81.2 | +8.3 [+5.6, +11.1] | none down; S1 +2.1 |
| Fast | B pair2l | 84.7 | +11.8 [+8.3, +15.3] | none down; S1 +2.8, S3 +1.4 |
| Fast | **C ent4** | **88.2** | **+15.3 [+11.8, +18.1]** | none down; S1 +2.1 |
| Best | default | 72.2 | | |
| Best | **C ent4** | **86.1** | **+13.9 [+10.4, +17.4]** | none down; S1 +0.7, S3 +2.5 |

On Best, cov34 and pair2l were run on the 12 dev held-out worlds only (S18 gain +6.2 [+2.1, +10.4] and +12.5 [+6.2, +18.8], 48 questions): they fail the Fast bar, so the 24 generated worlds were not run for them. Bar line 1 needs a lower bound of +10 points on both models: **C ent4 passes (+11.8 Fast, +10.4 Best); A and B fail on Fast.**

**Bench** (`scripts/bench_search.py`, all 692 + 220 questions, nDCG@10, words only and Fast): bm25 unchanged for every arm. Fast: cov34 +0.0009 [+0.0000, +0.0028], pair2l -0.0010 [-0.0028, -0.0000] (5 down), **ent4 +0.0000 (no question moves)**. The bar (lower bound >= -0.005) holds for all.

**LongMemEval-S** (Fast, a stratified sample of 150 questions, seed 0, 143 answerable, the other 7 `_abs`; the sample, not the 500, because the box was shared and a question took 70 to 120 s): R_any@10 of `search` 0.916 to 0.937 with ent4, **+0.021 [+0.000, +0.049]** (3 up, 0 down); `keepfold_recall` 0.937 to 0.944, +0.007 [+0.000, +0.021] (1 up, 0 down). None of the 7 `_abs` questions returns an empty list in either arm, so this sample says nothing about the E-RARE abstention cost: the cover rule is relaxed only for two pages that jointly cover the question, which E-RARE's pins did not require. Paired bootstrap, 10,000 draws, seed 0.

**Not measured:** the rivals; the sealed split; timing (the box was shared, and in each question the `default` arm is asked first, so its latencies carry the cold caches); Best on the bench and LongMemEval; the effect on a real vault. S18's bridge is a rare capitalised name that both facts hold, which is what the entity partner reads; a multi-hop question whose facts share no rare name is not helped by C. 11 to 14 fit questions miss for other reasons (a fact B with no query word in it, a page 0.01 under the 10th hit) and stay missed.

**Verdict: C ent4 clears all four lines of the bar and is the default** (`PAIR_ARM = "entity"`, `PAIR_TOP = 4`, `PAIR_LIFT` off); A and B are rejected (their S18 lower bounds on Fast are +5.6 and +8.3 points, under +10) and stay behind the flags. What the bar did not read: Best on the bench and LongMemEval; the 150-question LongMemEval sample has 0 `_abs` empties to lose, so the abstention side of the cover rule is untested here (the 30 official `_abs` questions and E-ABS are the place); the `bench/none` rank golden (`tests/fixtures/index_parity/bench-none.json`, the fake embedder) was recorded again because 3 of its recall lists change. The pair arm reads the terms' page sets once per query (`keyword_arm.term_sets` keeps the last query's), shared with the cover; no timing was taken.

Provenance: code on branch `lead/s18`; driver `scripts/s18_arms.py`, arms `scripts/s18_consts.py`, scoring `scripts/s18_score.py`. Models read from the local bench cache, nothing downloaded; 0 failed calls. Held-out dataset hashes: dev `bc60dc47...`, generated `ee18e1c7...` (the `memlife/data/v5` manifests).

**Addendum 28 Dec 2026 (timing and the Best bench row; the bars were written first, in the prereg addendum, commit `f47af483`).**

- *Best (gemma2) bench, `scripts/bench_search.py --models gemma2 --rare off,default --modes weighted`, all 912 questions, nDCG@10 weighted search:* `PAIR_ARM="off"` 0.8227, entity (the default) 0.8227, paired change entity minus off **+0.0000 [+0.0000, +0.0000], 0 up / 0 down** (no question moves). The bar (lower bound >= -0.005) holds.
- *Timing, 50,000-page E-LAT vault (a copy), Fast on with random vectors (cosine under the floor, the case the pair works on), 50 validation queries, one process, off against entity interleaved per query, the order flipped each round, 3 rounds (150 samples per cell), an untimed filler query before each timed call. The box was shared and loaded: relative numbers only, and the rounds drift (mean of off 2.8 s, 1.4 s, 1.0 s for prime).* Bar: p95(entity) minus p95(off) <= max(10 ms, 3% of off), and the query-bootstrap (10,000 draws, seed 0) upper bound under it too.

| call | p50 off / entity | p95 off / entity | p95 difference | bootstrap upper (lower) | bar | mean paired per query |
|---|---|---|---|---|---|---|
| `keepfold_prime` | 1277 / 1265 ms | 4563 / 3796 ms | -767 ms | +1290 (-570) ms | 137 ms | -12.9 ms |
| `keepfold_recall` | 716 / 736 ms | 2375 / 2737 ms | +363 ms | +924 (-233) ms | 71 ms | +123 ms |

  **Timing FAILS the bar as written:** `recall` on both parts, `prime` on the bootstrap part (the point difference is negative). The spread of one call on this box (seconds) is far above the bar, so these numbers cannot show a 10 ms cost either way; entity was slower in 32 of 50 queries for `recall` (median per-query +76 ms, mean +123 ms; rounds 1 to 3 of the mean: +269, +83, +16 ms) and in 26 of 50 for `prime` (median -18 ms). The default is not changed.
- *Cold first query* (the first `recall` after opening, fresh process, 3 per arm, after the vectors are loaded): off 14.4, 15.6, 9.7 s; entity 46.2 (the one-time fill of the name keys of the copy, `graph.ensure`, kept in the store afterwards), 14.4, 16.0 s. After the fill the cold cost is the same within the spread; the 46 s happens once per vault.
- *Where the extra per-query work is* (a profile of 40 `recall` calls, same vault; `_pair_pins`): p50 5.3, p95 61.6, max 142 ms, of which `graph.ensure` (a pending-pages `SELECT` under the store lock, called twice per query: by the pair, then by the entity slot) p50 3.3, p95 34.9 ms (its tail is lock waits on the loaded box); the four `_entities` calls p50 0.1, p95 0.2 ms.
- *The cheapest fix, behind no flag* (`graph.ensure_once`: `ensure` once per index generation through `Index.memo`; a page added makes a new generation): the same profile gives `_pair_pins` p50 **1.3**, p95 **2.9**, max 72.9 ms (sum over 40 calls 674 to 131 ms), and `ensure` ran once for the 40 queries. Measured as a profile on the loaded box, not as a repeat of the interleaved A/B (about 30 minutes a run); the rankings are unchanged (the pair reads the same rows), `tests/test_pair_cover.py`, `test_index_parity.py`, `test_rank_prune.py`, `test_graph.py`, `test_graph_rank.py`, `test_semantic_rank.py`: 100 passed.
- *The cold-start fill moved off the query path (28 Dec).* What the 46 s was: `graph.ensure` (the name-key fill, `cascade.names` per page into `ment`) that the entity pair called on the first query; the `off` arm never calls it (`recall` has no entity slot), so only the entity arm started the fill thread inside the query, which shares the GIL with the query. Now the pair asks `graph.ready(index)`: up to `INLINE` pending pages are filled inline (all of them with `FILL_LATER` off, so the tests are as before), otherwise it returns False at once and the pair runs without partners, which is exactly `PAIR_ARM = "top"` for that query; a store of `BG_SCAN_PAGES` or more gets its keys from the scan thread (`index_store/scanner.py`, `graph.step`: one batch per step, between scans, never while a tool call runs; incremental by page generation as before), a smaller store from `fill_later` as before. Once the table is ready the results are the entity arm's, unchanged (`tests/test_pair_cover.py`, `test_index_parity.py`, the bench-none golden). Cold first `recall`, 50,000 pages, fresh process, name keys unfilled, 3 per arm, interleaved, **the box heavily loaded (5x slower than the 9 s of an idle run), so relative only**: before (ensure on the query path) 38.3, 44.7, 55.9 s, median 44.7; after 30.4, 44.3, 45.9 s, median 44.3; `off` 43.1, 72.8, 36.1 s, median 43.1. After is within the spread of `off`; the earlier idle-box runs read before 11.9 to 13.1 s against off 7.5 to 8.9 s. In the harness the scan thread also fills while the vectors load (before the first query), which is the idle time it is meant for.
- Also fixed: `keyword_arm.term_sets` read its one-query slot twice, so a thread could get another query's sets; it reads once now (`tests/test_pair_cover.py`).

## E1.3, 28 Dec 2026: MDL topic-shift chunks, verdict: fails, today's chunker stays (script only)

Pre-registered in [prereg/E1-3.md](prereg/E1-3.md) (`7abf63ab`, amendment `30503285`, both before a
fit or held-out score was read). Script: `scripts/bench_mdl_chunks.py` (the chunker swap is in the
script; no product code was written, so nothing needs removing). Arm `mdl:<lam>`: chunk 0 as today;
the rest of the body is cut by a dynamic program that minimises the unigram code length of the
chunks plus a parameter cost plus `lam` bits per chunk, chunks of 400 to 1,400 characters, no
overlap.

The 116-question bench cannot test this: its longest document is 352 characters and chunk 0 holds
1,500, so no document has a second chunk and every chunker gives the same ranks. The test is
LongMemEval-S through its own flow (one vault per question, chats imported, every chunk embedded by
Fast, the shipped search), 16 questions per split (the `dev` and `held` halves by sha256 parity,
stratified sample, the 30 no-answer questions left out; 16 not 40 because one question-arm takes
about a minute), plus `lint --findability`'s probe (the first 20 words of a page's second chunk as
a recall query: is the page in the top 3?) over the pages that have a second chunk.

Fit (`dev`, 558 probe pages):

| arm | findable | chunks | chunk characters | R_any@10 diff | nDCG@10 diff |
|---|---|---|---|---|---|
| base | 0.987 (551/558) | 1,585 | 1,822,689 | | |
| mdl:20 | 0.989 (552/558) | 1,982 | 1,818,156 | 0.0000 [0.0000, 0.0000] | 0.0000 [0.0000, 0.0000] |
| mdl:60 | 0.989 (552/558) | 1,808 | 1,797,713 | 0.0000 [0.0000, 0.0000] | 0.0000 [0.0000, 0.0000] |
| mdl:150 | 0.987 (551/558) | 1,475 | 1,757,796 | 0.0000 [0.0000, 0.0000] | +0.0011 [0.0000, +0.0034] |

`mdl:20` and `mdl:60` tie on fit findability; the prereg did not say how to break a tie. I took
`mdl:60`, the cheaper one (fewer chunks, 1,808 against 1,982), and say so here. The embedding cost
(chunk characters) is 0.99 times today's, far under the 3x bar; the chunk count is 14% higher.

Held-out (`held`, 554 probe pages, read once, `base` and `mdl:60`):

| arm | findable | chunks | chunk characters | R_any@10 diff | nDCG@10 diff |
|---|---|---|---|---|---|
| base | 0.980 (543/554) | 1,575 | 1,825,016 | | |
| mdl:60 | 0.980 (543/554) | 1,801 | 1,795,526 | 0.0000 [0.0000, 0.0000] | -0.0020 [-0.0061, 0.0000] |

| bar (held-out, `mdl:60`) | result | pass |
|---|---|---|
| relative findability gain >= +5% | 0.0% (543 vs 543 found) | FAIL |
| chunk characters ratio <= 3 | 0.98 | pass |
| R_any@10 diff LB >= -0.01 | 0.0000 | pass |

Verdict: E1.3 fails its bar (the plan's kill: findability gain under 5%). The ceiling explains it:
today's chunker already finds 98.7% (fit) and 98.0% (held-out) of the probes, so even a perfect
chunker could gain at most about 1.3% to 2.0% relative, under the 5% bar, and the arm's measured gain
is 0.2% on fit and 0% on held-out. The question-level intervals on search quality are all 0 or
within 0.006 of it: the chunk boundaries do not change what the search returns. Timing: index
seconds were 756 against 625 to 633 on fit and 792 against 1,254 on held-out, which says only that
the box was loaded by other builders (relative figures, no claim). The
test is underpowered for a small gain (16 questions) but cannot be rescued by power: the base is at
the ceiling.

"Hub residuals" (the row's second half) has no definition in the plan or the design notes: not
built, not tested. Nothing is merged; the script stays so a harder corpus (pages where today's
chunker finds under 90% of the probes) can reuse it.

Limits: Fast (`bge-small`) only; the findability probe is defined by each arm's own second chunk,
so the two arms probe different text; LongMemEval pages hold the user's turns only; 16 questions per
split.

## E1.1, 28 Dec 2026: split-conformal cosine floors (fails, no product change)

Pre-registered in [prereg/E1-1-CONFORMAL.md](prereg/E1-1-CONFORMAL.md) (1b6d69f9) before any score of an
arm was read; script `scripts/bench_e1.py conformal` (4df63415, fixes a7d25833 and e742e8c6, before the
runs below). Fast = bge-small, Best = EmbeddingGemma 2, weighted fusion, `near`, limit 10, hops 1, as
`keepfold_recall`. Training = the 330 even-id questions of `questions.jsonl` (327 with an answer, 3 with
none); judge = the 577 answerable odd-id and held-out questions (plus 5 with no answer) read once;
no-answer = those 5 and the 170 of `negatives-5dec.jsonl`. Floors, `low` and `MIN_KW_COVER` were read off
the training cosines of the answering pages (242 pages for bge, 482 for gemma) at miscoverage 0.05, 0.10,
0.20 and 0.30, in the four arms of the prereg. Paired bootstrap, 10,000 draws, seed 0.

Training, 16 arms per model (the whole grid is in the script's report; A first):

| model | A R@5 / nDCG@10 | best arm by R@5 | zero-hit answered, A -> arms |
|---|---|---|---|
| bge-small | 0.665 / 0.658 | F1(0.05) 0.698 / 0.684 | 1 -> 2 for all 16 arms |
| gemma2 | 0.844 / 0.807 | F1c(0.20) 0.865 / 0.837 | 1 -> 0 or 1 for 14 arms, 3 for F1(0.05) / F1c(0.05) |

The conformal floors are lower than the hand floors for bge (0.47 to 0.55 against 0.62; `low` 0.56)
and around them for gemma (0.65 to 0.77 against 0.66).

Judge, the arm each model's selection rule gives, paired against A:

| model | arm | R@5 (A -> arm) | gain [95%] | nDCG@10 gain [95%] | no-answer answered (A -> arm) | verdict |
|---|---|---|---|---|---|---|
| bge-small | none kept: every arm answers a second zero-hit training question | not run | | | | FAIL |
| gemma2 | F1c(0.20): floor 0.711, `MIN_KW_COVER` 0.2 | 0.902 -> 0.900 | -0.0027 [-0.0210, +0.0156] | +0.0055 [-0.0083, +0.0192] | 171/175 -> 164/175 | FAIL |

Bar lines, gemma2 (the pre-registered pick): R@5 gain >= 0.01 FAIL (point -0.003); pooled slices FAIL
(Latin script -0.071 [-0.136, -0.017]; all, retrieval, path LB below -0.005; non-Latin +0.015 [+0.002,
+0.028] passes); per language FAIL (km -0.092, en -0.071, mni -0.063 down more than 0.005; Holm largest p
0.995); no-answer not above A PASS. bge-small fails line 1 for want of an arm; see the exploratory run.

Exploratory, not the verdict (added to the script after the bge-small run found no arm kept, and
read for bge-small only: the training best by R@5 with no false-present filter, F1(0.05)): R@5 0.752 ->
0.765, +0.0130 [-0.0046, +0.0312], nDCG@10 +0.0087 [-0.0052, +0.0226]. The point gain clears 0.01 but its
lower bound is below 0, Latin script is down 0.010, and answers to no-answer questions go from 161/175
to 174/175: the floor at 0.47 lets nearly every question have a hit. That is the likeliest failure the
prereg named: a coverage quantile of the answering pages knows nothing of the pages that do not answer.

Kill bar: R@5 gain under 0.01 on gemma2 (point -0.003), so the idea is killed on that line alone; bge-small
fails its false-present line in training and again in the exploratory run. No `FUSION` or `MIN_KW_COVER`
change. Two things stand for a later try: the bench has grown to 34 languages since the hand floors were
fitted on 116 questions, and on the training half the hand floor is not at the optimum (bge F1(0.05) +0.033,
gemma F1c(0.20) +0.021 R@5), which did not carry to the judge half; and the no-answer set is answered 92
to 98% of the time already (A, 161/175 and 171/175), so a floor is not what abstains here (E-ABS).
Deviations from the prereg: the first full run died in the judge step (an arm's context manager was
entered twice) and lost its output, so both models were rerun; the arms, grid, bars and rules did not
change. The exploratory arm is the only addition.

## E1.2, 28 Dec 2026: heat-kernel diffusion for the graph slots (fails, code removed)

Pre-registered in [prereg/E1-2-HEAT.md](prereg/E1-2-HEAT.md) (b68120c4) before any score of an arm was
read; the arm was `hit_slots.HEAT_T` (commit da64cbe6, removed after this result), run by
`scripts/bench_e1.py heat`. Fast = bge-small and Best = EmbeddingGemma 2, same questions, split and bars
as E1.1 (training 330, judge 582, no-answer 175). Arms: A, the flat 0.5 per hop, and H(t) for t in 0.1,
0.25, 0.4, 0.5, 0.75, 1.0, a neighbour weighing the seed's score x t^h / h! x the random-walk probability of
reaching it. `keepfold eval recall` replays one real vault's recall log, which is owner data, so it does
not apply; the bench is the replay.

Training, both models: **no t moved any of the 330 lists** (moved 0 for every t), so every arm equals A
(bge-small R@5 0.665, nDCG@10 0.658; gemma2 0.844, 0.807). The pre-registered tie rule picked H(0.5), the
control that must equal A, and the judge half confirms it: R@5 and nDCG@10 gain +0.0000 [+0.0000,
+0.0000] on both models, every slice and language +0.0000, no-answer 161/175 and 171/175 unchanged.

Why: on this bench the graph never feeds a slot. The vault's graph is 95 `mentions` pairs (190 pages with
one edge, 828 with none; no degree above 1, no two-hop path), and a keyword-only probe found no
question, of the 330 training and 752 judge and no-answer questions, whose top-8 seeds have a neighbour
that is not already a hit. The heat kernel's two effects, a hub sharing its weight and the shape over
several hops, cannot show here; the only thing t could change is the one-hop weight, and that moves no list.

Kill bar: R@5 and nDCG@10 gain under 0.01 on both models (both exactly 0), so the idea is killed on
this data; the other lines pass only because nothing moved. This is a fail of "this bench can show it",
not evidence that diffusion is worse than the flat decay on a graph with hubs. A test needs a labelled
corpus whose graph reaches the slots (a vault with `[[links]]` between relevant pages); none exists
offline today. The kernel's arithmetic was checked on a made-up graph (star and hub, two hops) before the
run. The code is removed (`hit_slots.py` is as before E1.2); `bench_e1.py heat` stays and needs commit
da64cbe6's `HEAT_T` to run.

## E2.12: a pan-phonemic index against the current sound rules (28 Dec 2026)

Pre-registration: [`prereg/E-PAN.md`](prereg/E-PAN.md). Script: [`scripts/bench_pan.py`](../../scripts/bench_pan.py). Fixture: [`tests/fixtures/pan/`](../../tests/fixtures/pan/) (made-up data: 100 cross-script queries, 20 sound-alike traps, 150 notes).

Arm A is `semantic.recall` as shipped. Arm B adds one phoneme key per word (aspirates, long and short vowels, doubled letters, e/o/y, v/w and z/j merged) and fuses the pages that share a key of 5 or more letters (fit on the even ids: k_min 5, w 0.5 for both bases). Nothing ships: arm B is a bench-side fusion, and the bar failed.

| Bar line (read on the 50 odd queries; traps on all 20) | words only (bm25) | Fast (bge-small) |
|---|---|---|
| A recall@5 (odd) | 0.740 | 0.740 |
| B recall@5 (odd) | 0.740 | 0.740 |
| Gain B - A, paired bootstrap 10,000 draws, seed 0 (95%) | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] |
| Line 1: gain lower bound > 0 | **FAIL** | **FAIL** |
| Trap false matches A / B (of 20) | 10 / 10 | 9 / 9 |
| Line 2: B minus A <= 2 | PASS (diff 0) | PASS (diff 0) |
| **Verdict** | **FAIL** | **FAIL** |

- All 100 queries: A 0.730 (bm25), 0.740 (Fast); B the same. Per category (A to G, of 100): Devanagari note, Latin query 21/25; Malayalam 20/20; Bengali 10/15; Tamil 10/10; Urdu note 1/15 (bm25), 2/15 (Fast); Latin note, Indic query 7/10; cross-Indic 4/5.
- Even ids (the fit): every grid cell (k_min 3, 4, 5; w 0.5, 1.0) has a gain of 0.000 for both bases, so the fitted cell was chosen by the tie rule, not by a gain.
- Trap false match means the decoy is in the top 5 for a query whose word has no note; A matches 10 of 20 (words only) and 9 of 20 (Fast), so the current sound rules already let sound-alikes through (card/cart, sleep, man/maan, kaal, sat, ban, dhan, bhar, ghor, vaal).
- Urdu-script notes are nearly invisible to both arms: the key reader does not read Urdu script, so B has no keys for them. Vowel-only differences (zindagi/ज़िंदगी) also miss.

**Decision: FAIL on line 1 for both bases.** Per the kill bar the arm is removed; nothing was wired into the index, so there is no flag and no product code to remove. The fixture and the script stay as reusable data.

Two things happened that the reader should know:

1. The first read used a trap set with six defective decoys (`pd-05`..`pd-10` held the query word itself, or were unrelated). Those traps read A 15/20 and 14/20 false matches. The decoys were fixed (Amendment 1 in the pre-registration), and the traps were read again: the table above is the corrected read. The gain line is unchanged between reads (both 0.000), because it uses only the queries.
2. The arm is narrower than a full pan-phonemic index: it has no q-to-k rule, no ai/ay class, no Urdu reader, and no final-vowel rule. A broader reduction would be a new arm, with a new pre-registration and held-out data, because the odd half is now spent.

Not run: the held-out MemLife and LongMemEval splits (not part of this row), timing (quality only), and product tests beyond the gates in the commit.

## E-URDU, 28 Dec 2026: Urdu-script notes find Hindi and Roman queries (passes, ships as default)

Pre-registration: [`prereg/E-URDU.md`](prereg/E-URDU.md). Script: `scripts/bench_urdu.py`. Fixture: `tests/fixtures/urdu/` (made-up data, written by a model that did not see the code: 60 Urdu-script note/query pairs, 20 traps, 120 notes). Cause found on the even half: a Latin query word never met an Urdu key unless the query had two Hindustani function words, and a Devanagari word's 3-letter key was ignored (only 4+ letters met Urdu pages).

Two rule changes, both in `semantic/keyword_arm.py`: a single typed Latin word may be Hindustani (its 3-letter key still needs a word no page has), and a Devanagari word's 3-letter key meets Urdu pages. Not done: words whose consonant key has 2 letters (`kitab` works, `dil`, `ghar`, `roti` do not), and Urdu query against a Latin note (needs a stored key per Latin name: a measured +0.13 on the even half, dropped because it changes every page's phw row and the recorded phonetic hashes).

| Bar line | words only (bm25) | Fast (bge-small) |
|---|---|---|
| Odd half recall@5 before / after (30 queries) | 0.033 / 0.400 | 0.033 / 0.400 |
| Gain, paired bootstrap 10,000 draws, seed 0 (95%) | +0.367 [+0.200, +0.533] | +0.367 [+0.200, +0.533] |
| Line 1: gain LB > 0 | PASS | PASS |
| Existing bench recall@5, every script slice, LB >= -0.005 | PASS (no slice moved; all 687 questions 0.701 / 0.690 unchanged) | PASS |
| Line 3: trap false matches after minus before (of 20) | 0 / 0, +0 PASS | 0 / 0, +0 PASS |

Disclosed: the odd half was read twice, first with a third rule (Latin-name keys, odd gain +0.567) and then without it; the rule was dropped for index churn, not for a score. The shipped rule set is the second read. The baseline already had 0 of 20 trap false matches, so line 3 has little power. `translit.py` is unchanged, so the folds stamp does not move. The rank-dump goldens `bench-none/me/playbook` changed (Devanagari queries now also reach Urdu and Kashmiri pages by 3-letter keys); `test_phonetic_search.py` now expects the lone word "nihari" to carry a key.

## What this does not show

- The developer wrote the 116 questions and an AI agent wrote the 38 held-out ones. Neither set comes from real users.
- 470 documents is small. A real vault has thousands of pages, and more pages make ranking harder.
- One machine. The times per question in the script's report change with the CPU and with what else is running.
- The browsing history Chat reads here is the fixture's 130 visits, with every title marked as fine to show. A real history has thousands of visits, and Keepfold keeps some titles private.

## Run it yourself

```
uv run python scripts/bench_search.py --models bm25,bge-small --modes weighted --paths
```

It downloads the models it needs into `.bench/models` (bge-small is about 65 MB, EmbeddingGemma about 200 MB) and writes a full report, every slice and metric, to `.bench/results/`. Add `gemma2` to `--models` for Best for meaning.

The manual GitHub Actions workflow "Meaning check" (`.github/workflows/meaning-check.yml`) runs Fast and Best for meaning on macOS and Ubuntu: it downloads both models with `keepfold model download`, runs the benchmark on them, fails if nDCG@10 over all questions is below 0.70 (Fast) or 0.80 (Best for meaning), and uploads the report.

If you build a memory or search tool for AI apps, you are welcome to run your tool on the same questions and open an issue with the numbers. The questions are in a simple JSONL format: `q`, `lang`, `script`, `type`, and `rel` (page id to grade).

## Is a change real?

A difference of 0.002 between two runs may be noise: the 116 questions are a small sample. `scripts/bench_compare.py` compares two result files (`.bench/results/search-<stamp>.json`) with a paired bootstrap. For each model and surface it prints the mean before and after, the difference, a 95% interval for the difference (the questions are resampled with replacement, the same draw for both runs) and how many questions went up, went down or stayed the same. A `*` marks an interval that excludes 0. The questions that went down are listed below the table.

```
uv run python scripts/bench_compare.py OLD.json NEW.json [--metric ndcg] [--split all|heldout] [--n 10000] [--seed 0]
```

On the two runs around the Chat change that took Chat from 0.828 to 0.830 with Fast (bge-small) (nDCG@10, all 116 questions; the 112 that have an answer page):

| Model | Surface | Before | After | Difference | 95% interval | Up / down / same |
|---|---|---|---|---|---|---|
| bge-small | chat | 0.828 | 0.830 | +0.002 | [+0.000, +0.006] | 1 / 0 / 111 |
| gemma2 | chat | 0.923 | 0.924 | +0.001 | [+0.000, +0.004] | 1 / 0 / 111 |

One question (`q-p-11`) moved, and no other row of any model changed. The interval holds 0, so that rise is not shown to be more than noise: it is one question out of 112, and resampling leaves that question out of about a third of the draws. A change is worth believing when its interval is above 0 (or below it, for a loss) or when it moves many questions the same way.

### E-RARE arms B and C removed (28 Dec 2026)

The joint run (RARE-B + the best abstention gate, full LongMemEval, 500 haystacks) failed the pre-registered joint reading: official-30 absent 1.2 to 1.4 of 30 against a floor of 5, held-out false-absent 0.64% to 0.91% [UB 1.34% to 1.67%] against 0.5% [1.0%]; numbers in `docs/benchmarks/abstention.md` ("E-ABS full LongMemEval run"). Arms B and C (`semantic.rank.RARE_ARM`, `keyword_arm.rare_pages`, `_reserve_rare`) are removed from the product code; `keyword_arm.rare_terms` stays (the abstention features read it). The code is in commit `566b9c6b` and earlier.

## Boosts

Every multiplicative factor on a hit's score, read from the code. Factors below 1 lower a page, factors above 1 raise it. Each is a product of `page_weights._factors` (`semantic/page_weights.py`) unless noted.

| Boost | Value | When it applies | File |
|---|---|---|---|
| Recency, recent | 1 + 0.12 x exp(-age / 180 days) | a dated journal page, or an imported chat page, unless the query is `is_current` | `semantic/page_weights.py:60`, `:215` (`_recency`) |
| Recency, current | 1 + 0.3 x exp(-age / 90 days) | any dated page, when the query asks how things are now (`is_current`) | `semantic/page_weights.py:62`, `:215` |
| Chat | 0.8 (bge-small, and the default), 0.9 (EmbeddingGemma) | an imported chat page, unless `chats` is set or a `quiet` weight applies | `semantic/fusion_table.py:103`, `:112`, `:115`; `semantic/page_weights.py:_factors` |
| Quiet | 0 (hidden) or 0.4 (`QUIET_WEIGHT`), replaces the chat factor | a harvested or empty chat page, per `harvest.quiet` | `harvest.py:32`; `semantic/page_weights.py:_factors` |
| Stale status | 0.5 (`STALE_WEIGHT`) | decision superseded or retired, project archived, loop dropped | `semantic/page_weights.py:47`, `:48` |
| Older version | 0.5 (`STALE_WEIGHT`) | an imported file that a newer import of the same file replaced | `semantic/page_weights.py:47`, `:_replaced` |
| Faded decision | 0.8 (`FADED_WEIGHT`) | a decision a revise in the user's chat faded | `semantic/page_weights.py:59` |
| Topic hub | 0.6 (`HUB_WEIGHT`) | a note tagged `topic` (`is_hub`) | `semantic/page_weights.py:55`; `topics/hub_tree.py:60` |
| Overdue | 0.8 (`OVERDUE_WEIGHT`) | a proposed decision whose `review_on` day has passed | `semantic/page_weights.py:56` |
| Graph hop | 0.5 per hop (`DECAY`) | a page reached through a link, scored from its seed (not a page factor) | `semantic/hit_slots.py:32` |

The own-page boost (`semantic/rank.py:_boost_own`) adds the top score to the user's own page. That is addition, not a product, so it is not in the range below.

Range of the page-factor product (`page_weights._w_max` gives the same top): the largest is 1.30, a dated page with no lowering factor under an `is_current` query. The smallest single non-zero factor is `quiet` 0.4; factors multiply when one page meets several conditions, and the recency factors only raise a page. A `quiet` weight of 0 drops the hit (product 0). Some factors cannot meet: a proposed decision is never superseded, and a topic hub is a note, not a decision, so no two of them stack.

## Per-language table

nDCG@10 from search alone, unless the row says otherwise. `bm25` is words only (no model), `Fast` is bge-small. A `-` means no number is committed for that cell. The Malayalam and Hindi romanised cells have no per-language figure in these sections, only the six-language total. Figures from the sections above; read the source for the run and the interval.

| Language | Script form | Model | Metric | Value | Source |
|---|---|---|---|---|---|
| English | Latin | bm25 | nDCG@10 | 0.737 | `docs/benchmarks/search.md`, "Six more languages", run `search-20261218-005301` |
| English | Latin | Fast | nDCG@10 | 0.794 | same |
| Hindi | Devanagari | bm25 | nDCG@10 | 0.750 | same |
| Hindi | Devanagari | Fast | nDCG@10 | 0.785 | same |
| Hindi | romanised | bm25 | nDCG@10 | - | - |
| Hindi | romanised | Fast | nDCG@10 | - | - |
| Malayalam | Malayalam | bm25 | nDCG@10 | 0.783 | same, run `search-20261218-005301` |
| Malayalam | Malayalam | Fast | nDCG@10 | 0.768 | same |
| Malayalam | romanised | bm25 | nDCG@10 | - | - |
| Malayalam | romanised | Fast | nDCG@10 | - | - |
| Chinese | Han | bm25 | nDCG@10 | 0.952 | same, run `search-20261218-005301` |
| Chinese | Han | Fast | nDCG@10 | 0.947 | same |
| Bengali | Bengali | bm25 | nDCG@10 | 0.737 | "After romanised search and the six language packs", run `search-20261218-073126` |
| Bengali | Bengali | Fast | nDCG@10 | 0.747 | same |
| Urdu | Perso-Arabic | bm25 | nDCG@10 | 0.385 | same |
| Urdu | Perso-Arabic | Fast | nDCG@10 | 0.385 | same |
| Urdu | Perso-Arabic | bm25 | recall@5 (odd half, 30 queries, fixture) | 0.400 | "E-URDU", `tests/fixtures/urdu/` |
| Urdu | Perso-Arabic | Fast | recall@5 (odd half, 30 queries, fixture) | 0.400 | same |
| Marathi | Devanagari | bm25 | nDCG@10 | 0.599 | "After romanised search", run `search-20261218-073126` |
| Marathi | Devanagari | Fast | nDCG@10 | 0.652 | same |
| Telugu | Telugu | bm25 | nDCG@10 | 0.632 | same |
| Telugu | Telugu | Fast | nDCG@10 | 0.581 | same |
| Tamil | Tamil | bm25 | nDCG@10 | 0.742 | same |
| Tamil | Tamil | Fast | nDCG@10 | 0.665 | same |
| Nepali | Devanagari | bm25 | nDCG@10 | 0.665 | same |
| Nepali | Devanagari | Fast | nDCG@10 | 0.655 | same |
| Six new languages together | romanised only | bm25 | nDCG@10 | 0.281 | same, run `search-20261218-073126` |
| Six new languages together | romanised only | Fast | nDCG@10 | 0.238 | same |

Row count: 28 (the Urdu row appears twice because the recall@5 figure is a different metric).

**Re-measure on 29 Dec 2026 (evening, box loaded: whole-PC load 46.5% mean).** The same `scripts/bench_cold.py` with 12 processes per variant, a copy of the pinned snapshot in a throwaway home: import `keepfold.semantic` 795 ms, model load 1,093 ms (p95 1,166), first embed 10 ms, total 1,899 ms, peak 236 MB for `_Light`; the `fastembed` variant 3,523 ms to load and 262 MB. FastEmbed's 0.47 s is not reached (ledger L42; see `ideas-1.0.md`, "L42"). Still not a quiet-box figure.

## Clean paired baseline for Fast, v0.22.0 against main (30 Dec 2026)

The 29 Dec `bench_search` run (`search-20261229-105834`) read Fast (bge-small) at -0.007 [-0.016, +0.001] against a baseline from a dirty tree, so it stood as a candidate fail. This is the clean rerun: the same script, flags and fixture on two clean checkouts, scored per question.

**Command** (both trees, same machine, same local model folder, one process at a time):
`KEEPFOLD_BENCH_MODELS=<local bench model folder> uv run python scripts/bench_search.py --models bge-small --paths`
(default modes `weighted,rrf@0`). Old: tag `v0.22.0` (`a11ffd410`). New: `origin/main` at `46652e2a0`. Scored with `scripts/bench_compare.py OLD.json NEW.json --metric <m> --split all|heldout`: paired bootstrap, 10,000 draws, seed 0, the same questions resampled for old and new. Runs: `search-20261230-100216` (old, 6 min) and `search-20261230-100827` (new, 6 min). The new run labels its modes `weighted+off`; that suffix was removed from a scratch copy of its JSON so the two files pair (nothing else was changed).

**n:** 687 questions with a judged answer (692 in the run; 5 have none, so no nDCG), of which 217 are held-out. The fixture is the same for both runs: `tests/fixtures/bench/` gained only `also.jsonl` and `traps/` between the two commits, and `bench_search.py` reads neither.

**Bar:** the 1.0 gate in `docs/design/v12/SEARCH-SOTA-27DEC.md` (section 12): no pooled slice down, 95% lower bound >= -0.005. Read at the looser -0.01 as well.

Shipped search (`weighted`, search alone), old to new, difference [95% interval]:

| metric | all (687) | held-out (217) |
|---|---|---|
| R@5 | 0.689 to 0.690, +0.001 [+0.000, +0.002] | 0.822 to 0.822, +0.000 [+0.000, +0.000] |
| R@10 | 0.728 to 0.730, +0.002 [+0.000, +0.006] | 0.851 to 0.851, +0.000 [+0.000, +0.000] |
| MRR@10 | 0.691 to 0.691, +0.000 [+0.000, +0.001] | 0.831 to 0.828, -0.002 [-0.007, +0.000] |
| nDCG@10 | 0.679 to 0.680, +0.001 [-0.000, +0.002] | 0.825 to 0.823, -0.002 [-0.006, +0.000] |

`keepfold_recall` nDCG@10: all 0.683 to 0.685, +0.001 [-0.000, +0.003]; held-out 0.820 to 0.817, -0.002 [-0.006, +0.000] (3 down: `h-01`, `h-02`, `h-sw-03` 1.000 to 0.631; none up). Prime's Related and Chat on all 687 moved by +0.000 and +0.001 (intervals reach -0.000).

`rrf@0` (the other mode the script runs; not the shipped fusion): all 687 R@5 -0.000 [-0.002, +0.001], R@10 +0.000, MRR@10 +0.000, nDCG@10 +0.001 [-0.000, +0.002]; held-out R@5 -0.014 [-0.032, +0.000], MRR@10 -0.004 [-0.011, -0.001], nDCG@10 -0.003 [-0.007, -0.001] (5 questions down, none up).

**Verdict.** The pooled headline metrics of the shipped mode pass the bar: every lower bound on all 687 questions is >= -0.000 (bar -0.005), so the -0.007 of 29 Dec came from the dirty baseline. Not a clean pass on every slice: on the 217 held-out questions the shipped mode's MRR@10 and nDCG@10 lower bounds are -0.007 and -0.006, below -0.005 and above -0.01, with 3 questions down and none up (`h-01` 1.000 to 0.920, `h-02` 0.924 to 0.913, `h-sw-03` 1.000 to 0.631); and `rrf@0` held-out R@5 and MRR@10 lower bounds (-0.032, -0.011) are below -0.01. Read the held-out half as a small drift worth a look (3 questions of 217), not as a regression of the pooled score; no change was tuned on it.

**Limits.** One run per side on a shared machine (the order of ranks does not depend on timing, so the scores are deterministic; latency and RAM columns were not used). bge-small only: bm25 and Best for meaning (gemma2) were not rerun. The 5 no-answer-in-fixture questions and the no-answer set (Empty) are not scored here. The scores are recomputed from each run's ranked ids and the fixture (see `bench_compare.py`).

**Follow-up (30 Dec 2026).** The three held-out questions that went down all moved with the abbreviation aliases of X2.6: their Hindi and Malayalam expansions were added to every query. Those expansions now go only to a query in that language; the paired rerun on the same 687 questions has every lower bound at -0.001 or above, held-out included. Numbers: [ideas-1.0.md, X2.6 follow-up](ideas-1.0.md).

## E-RIV-1: gates of the search rerun (31 Dec 2026)

Code at `721d57243` (before 1.0.0). Script `scripts/riv1_run.sh`, gates `scripts/riv1_gates.py`; 5 of 7 gates pass. The MemLife rows of the same run are in `rivals.md` (E-RIV-1).

- **Warm 50k prime, keyword arm: passes.** 50,000 synthetic pages (`bench_elat.py gen`, bytecode compiled first, one warm `build`), 50 validation queries, three fresh-process rounds on an otherwise idle machine (CPU 9 to 12% before each round). r1 p50 36.0 ms, p95 56.1 ms; r2 p50 36.7 ms, p95 51.5 ms; r3 p50 38.7 ms, p95 56.5 ms. Per-query median of the rounds: p95 56.1 ms (bar 200), 95% upper bound 67.9 ms (bar 230; 10,000 bootstrap draws over the queries, seed 0).
- **Rank dumps: pass.** `bm25` 2,906 of 2,906 committed lines and `fake` 3,818 of 3,818 reproduce id for id. The run also wrote 1,082 `rrf@0+off` lines for `fake` because its dump step used the default `--modes weighted,rrf@0`; the dump steps now pass `--modes weighted`, the command in `graph.md`.
- **No pooled slice down: passes.** nDCG@10 on all 687 questions, paired against `search-20261228-103406` (10,000 draws, seed 0): bge-small +0.000 [-0.000, +0.001], 2 up 1 down; bm25 -0.000 [-0.002, +0.000], 1 up 1 down (floor -0.005). On the 217 held-out questions: bge-small +0.001 [-0.001, +0.005], bm25 -0.000 [-0.001, +0.000]. Only these two rows appear: the baseline has no gemma2 and no `--paths` surfaces.
- **Held-out false-absent on LoCoMo with frozen abstention gates: fails, kept as a kill.** 10 gates; worst point 3.12% (bar 0.5), worst 95% upper bound 4.04% (bar 1.0), on bm25 tier 0 (446 questions with no answer, 1,536 in all; R_any@10 -1.76 [-2.41, -1.11]). The best line, bge-small tier 0, has 1.69% [1.04, 2.34]. Thresholds were fitted on dev and not tuned after; abstention stays off, as after E-ABS (`abstention.md`).
- **Docs carry the rows:** this section and the one in `rivals.md`.
