# Keepfold as a research instrument

## What Keepfold is

Keepfold is a local second brain: a folder of your notes plus a small program that AI apps read from and write to. Because every answer it gives and every page you use is recorded on your own computer, a personal memory can also be used to study how memory and recall work, with real use instead of a lab sample.

## Data and privacy

- Everything stays on your computer. Keepfold sends nothing about your use anywhere.
- The research rows are described in [GUIDE.md](GUIDE.md#what-keepfold-logs-for-research): `retrieval` (the page ids one answer showed, in order) and `cited` (a shown page you read or that a chat or taught summary linked). They hold ids and a random answer id only. Never a query, a note's text or an answer.
- The rows live in `.keepfold/research/`, one file a month. They are not events, so no level or search reads them.
- Exporting an anonymised bundle for a study is not built yet. Until it is, a study works on your own copy of the folder.

## What the rows let you measure

- **Which shown pages get used.** Each `cited` row points back to the `retrieval` row of the answer that showed it, so you can see the rank a used page was shown at.
- **How often a served page is read.** The share of answers after which a shown page was read or cited within 10 minutes or 6 hours.

Keepfold's own X-ray reads these rows for its read-after-prime rate. Nothing else reads them.

## Open questions

- Which shown pages help most, once a study has enough answers.
- Whether a page's rank, when it was shown, predicts whether it is used.

Each question needs a written method before it is answered here. Results will be added to this page with their method and their limits.

## Reproducing

To check the logging on your own vault, look at `.keepfold/research/retrieval-YYYY-MM.jsonl` after a few searches in an AI app. Each line is one JSON object with `ts`, `kind`, `client`, `tool` and `rid`, and a list of `ids`. Each `cited` line adds `id` and `how` (`read`, `link` or `taught`).

## Prior art

Not yet written. This section will say what is new here and mark each claim "not found" rather than "never done".

## Contributing a replication

Open an issue on the project's repository with the method you ran, the counts, and what you changed. Do not attach your vault or its research files: they hold your pages' ids and your reading history.
