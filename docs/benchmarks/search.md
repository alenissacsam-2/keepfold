# Search benchmark

How often does Keepfold's search put the right pages first? This page has the numbers, how they were measured, what they do not show, and how to run the benchmark yourself.

Everything here is in the repo: the documents and questions are in [`tests/fixtures/bench/`](../../tests/fixtures/bench/) and the script is [`scripts/bench_search.py`](../../scripts/bench_search.py). The data is made up, so you can read every document and question.

## The data

- **312 documents:** made-up notes, saved AI chat excerpts and YouTube or web visits, in English, Hindi and Malayalam (each Indian language in its own script and in English letters).
- **116 questions** with graded answers (2 = the answer, 1 = related): topics, titles, questions across languages, dates ("last week", "in May"), the first or latest time, "what did I watch", a few with two spellings, and some with no answer at all. 0.8.0's search settings were tuned on these.
- **38 held-out questions** over the same documents, written on 30 Nov 2026 after 0.8.0's tuning (see the fixture's [README](../../tests/fixtures/bench/README.md)). They were not used to choose a setting until 0.9.0's Hindi and Malayalam word list (see below).

The score is nDCG@10: 1 means the right pages are at the top of the first 10 results, 0 means none of them is there.

## Search alone

Measured on one Windows laptop, CPU only: the rows on main on 2 Dec 2026 (ba1bda6), the others on 30 Nov.

| Search | All 116 | Held-out 38 |
|---|---|---|
| Keepfold 0.7.0 | 0.638 | |
| Words only (BM25, no model) | 0.735 | 0.732 |
| 0.8.0 **Fast** (the default, bge-small-en-v1.5) | **0.743** | 0.735 |
| 0.8.0 **Best for meaning** (EmbeddingGemma) | **0.855** | 0.884 |
| On main, coming in 0.9.0: words only | 0.752 | 0.737 |
| On main, coming in 0.9.0: Fast | 0.780 | 0.771 |
| On main, coming in 0.9.0: Best for meaning | 0.873 | 0.891 |

The held-out questions score about the same as the tuned ones, so the 0.8.0 settings do not look fitted to the 116. The fusion settings on main were chosen on the even-numbered questions only, and the 38 held-out questions were read after choosing. The Hindi and Malayalam word list (words like "की" and "എന്തൊക്കെ" no longer count as search words) was chosen from the grammar, but its held-out scores were read before dropping a second version that also listed the romanised words, so the 38 are no longer fully held out. They were read again for the first-and-latest order below, whose cut was chosen on the 116.

## As an AI app or Chat gets it

Search alone scores the 15 date, first/latest and "what did I watch" questions without the date filter that reads them first in real use. `--paths` runs each question the way the product does: through `keepfold_recall` over MCP (10 results, with the date and site filters), through the Related pages of `keepfold_prime` (at most 3 pages, so its score is lower by design), and through Chat with no local chat model.

On main (coming in 0.9.0, not released yet):

| All 116 questions | Search alone | keepfold_recall | prime's Related | Chat |
|---|---|---|---|---|
| Words only | 0.752 | 0.784 | 0.706 | |
| Fast | 0.780 | 0.807 | 0.735 | 0.780 |
| Best for meaning | 0.873 | 0.901 | 0.815 | 0.889 |

On the held-out questions, `keepfold_recall` scores 0.822 with Fast and 0.928 with Best for meaning; Chat scores 0.808 and 0.913. In 0.8.0, `keepfold_recall` scored 0.760 with Fast and 0.874 with Best for meaning (held-out 0.776 and 0.888), and Chat 0.564 with Fast.

**First and latest.** "My most recent mock interview" used to sort every page the search found by its date, so a weak match from last week came before the answer from the week before. Now the pages scoring at least 0.75 of the best match come first, then the rest, each in date order. "The first show I watched on JioHotstar" now lists that service's pages oldest first, as a question with a date range already did. On the 5 first-or-latest questions, `keepfold_recall` went from 0.469 to 0.732 with words only, 0.366 to 0.681 with Fast and 0.710 to 0.872 with Best for meaning, and prime's Related went up on each model too. Any cut from 0.70 to 0.80 scores the same; 0.75 scores best on the 116 alone. One limit: when the answer is written in another script than the question, such as an English question about Onam whose answer is a Malayalam-script note, it can score under the cut and come after the other pages. Two questions went down for that reason. Chat sorts the same way, and on these questions it went from 0.263 to 0.378 with Fast and from 0.404 to 0.527 with Best for meaning. It stays lower than `keepfold_recall` here because Chat answers two of the five from its first-time and watch-list answers, which read the browsing store, and this benchmark does not build one.

Chat now ranks pages the way `keepfold_recall` does, with one difference: with Fast, `keepfold_recall`'s own list also takes near misses (pages a little under the meaning floor, once some page clears it), while Chat keeps the floor, because near misses cost Chat on the tuning questions. With no local chat model it shows 10 results, as `keepfold_recall` lists; a local model still reads 5 passages, because a small model has a small context. Before, Chat scored 0.564 with Fast: its private-browsing search, which has no meaning floor, also ranked ordinary browsing pages, so questions typed in Hindi or Malayalam script brought back unrelated pages.

## What this does not show

- The developer wrote the 116 questions and an AI agent wrote the 38 held-out ones. Neither set comes from real users.
- 312 documents is small. A real vault has thousands of pages, and more pages make ranking harder.
- One machine. The times per question in the script's report change with the CPU and with what else is running.
- Chat's "what did I watch" answers read your browsing history, which this fixture does not have, so those 3 questions score 0 in the Chat column.

## Run it yourself

```
uv run python scripts/bench_search.py --models bm25,bge-small --rerank none --modes weighted --paths
```

It downloads the models it needs into `.bench/models` (bge-small is about 65 MB, EmbeddingGemma about 200 MB) and writes a full report, every slice and metric, to `.bench/results/`. Add `gemma2` to `--models` for Best for meaning.

The manual GitHub Actions workflow "Meaning check" (`.github/workflows/meaning-check.yml`) runs Fast and Best for meaning on macOS and Ubuntu: it downloads both models with `keepfold model download`, runs the benchmark on them, fails if nDCG@10 over all questions is below 0.70 (Fast) or 0.80 (Best for meaning), and uploads the report.

If you build a memory or search tool for AI apps, you are welcome to run your tool on the same questions and open an issue with the numbers. The questions are in a simple JSONL format: `q`, `lang`, `script`, `type`, and `rel` (page id to grade).
