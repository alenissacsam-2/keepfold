# Search benchmark

How often does Keepfold's search put the right pages first? This page has the numbers, how they were measured, what they do not show, and how to run the benchmark yourself.

Everything here is in the repo: the documents and questions are in [`tests/fixtures/bench/`](../../tests/fixtures/bench/) and the script is [`scripts/bench_search.py`](../../scripts/bench_search.py). The data is made up, so you can read every document and question.

## The data

- **312 documents:** made-up notes, saved AI chat excerpts and YouTube or web visits, in English, Hindi and Malayalam (each Indian language in its own script and in English letters).
- **116 questions** with graded answers (2 = the answer, 1 = related): topics, titles, questions across languages, dates ("last week", "in May"), the first or latest time, "what did I watch", a few with two spellings, and some with no answer at all. 0.8.0's search settings were tuned on these.
- **38 held-out questions** over the same documents, written on 30 Nov 2026 after 0.8.0's tuning and never used to choose a setting (see the fixture's [README](../../tests/fixtures/bench/README.md)).

The score is nDCG@10: 1 means the right pages are at the top of the first 10 results, 0 means none of them is there.

## Search alone

Measured on 30 Nov 2026 on one Windows laptop, CPU only.

| Search | All 116 | Held-out 38 |
|---|---|---|
| Keepfold 0.7.0 | 0.638 | |
| Words only (BM25, no model) | 0.735 | 0.732 |
| 0.8.0 **Fast** (the default, bge-small-en-v1.5) | **0.743** | 0.735 |
| 0.8.0 **Best for meaning** (EmbeddingGemma) | **0.855** | 0.884 |

The held-out questions score about the same as the tuned ones, so the 0.8.0 settings do not look fitted to the 116.

## As an AI app or Chat gets it

Search alone scores the 15 date, first/latest and "what did I watch" questions without the date filter that reads them first in real use. `--paths` runs each question the way the product does: through `keepfold_recall` over MCP (10 results, with the date and site filters), through the Related pages of `keepfold_prime` (at most 3 pages, so its score is lower by design), and through Chat with no local chat model.

| All 116 questions | Search alone | keepfold_recall | prime's Related | Chat |
|---|---|---|---|---|
| Words only | 0.735 | 0.756 | 0.676 | |
| Fast | 0.743 | 0.760 | 0.700 | 0.564 |
| Best for meaning | 0.855 | 0.874 | 0.781 | 0.845 |

On the held-out questions, `keepfold_recall` scores 0.776 with Fast and 0.888 with Best for meaning.

Chat with the Fast model scores lowest. It shows 5 passages rather than 10, and with Fast some questions typed in Hindi or Malayalam script bring back unrelated pages. Improving this is on the plan for 0.9.0.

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

If you build a memory or search tool for AI apps, you are welcome to run your tool on the same questions and open an issue with the numbers. The questions are in a simple JSONL format: `q`, `lang`, `script`, `type`, and `rel` (page id to grade).
