# Ideas for 1.0: results

## L03 (ZH-3, ZH-4): Chinese title lookup and Chinese dates

Informational row, no bar. `Index.title_matches` read a Han word as `{hnames hbody} : ...` inside the `{title aliases}` column filter, so the two filters met and a Chinese title or alias never matched (`title_matches("数学作业")` was empty; the lookup behind duplicate-page warnings and chat's page pick). It now reads Han words by their bigrams in `hnames` through one outer filter `{title aliases hnames}`; a page that only mentions the words in its body is still no match. Test: `tests/test_unspaced_scripts.py::test_title_matches_reads_han_and_thai_titles_by_bigrams` (also a Thai title). ZH-4 (`3月5日`, `上周`) was already built and tested inside a long table; `tests/test_dates_indic_zh.py::test_chinese_day_week_and_month_day_in_a_question` names it, through `dates.when` and `query.parse`. Not built: `去年` (last year) is no date word in any language, so `去年3月` reads as March of this year (the same limit as the English "last year March", see `dates.py`).

Bench (bm25 and bge-small, weighted, 692 questions, `scripts/bench_search.py`, Idle): before and after nDCG@10 are identical on every slice (zh fit .947/.937, held-out .956/.956; hi .741/.783 fit; ml .789/.770 fit); the bench does not call `title_matches`.

## L04 (tomc, deer-flow): Hindi and Malayalam change cues

Informational row, no bar. English has "now", "anymore", "moved", "instead"; Han has 现在, 改成, 换成 (`implicit.UPDATE_*`). Hindi and Malayalam had only the bare "now" words (अब, अभी, ഇപ്പോൾ, ഇനി), which already make "अब नहीं" and "ഇനി ഇല്ല" cues. `src/keepfold/assets/change_cues.json` adds the "stopped, changed, instead, from now on" words in script and romanised (Hindi बदल, छोड़, बजाय, अबसे, chhod, badal ...; Malayalam നിർത്തി, മാറി, പകരം, ഇനിമുതൽ, nirthi, maari ...). `implicit.is_update` reads them and `cascade` never takes them as subject words. Machine draft: the file holds the native-review notes (which words are risky: बदला also "revenge", बंद also "closed"; English look-alikes `band`, `rok`, `mari` left out). Tests: `tests/test_cascade.py` (a script and a roman line of each language is a change; plain lines and English look-alikes are not).

Bench: same as above, no change (the cues act on chat-page change lines, which the search bench does not score).
