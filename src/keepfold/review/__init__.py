"""Plan 5a: the Keepfold app's Review view, read-only. What waits for the user's own click:

- pending: the lines under `## About me (unconfirmed)` in inbox.md (about-me lines and
  teaching-contract rules), each with Approve and Dismiss;
- expired: live claim lines past their own `(until …)` day (Retire);
- stale: confirmed lines not reconfirmed or rewritten in STALE_DAYS (Still true or Retire),
  at most STALE_PER_MONTH a month, oldest first;
- conflicts: pairs of live lines that clash (Keep both, Keep first, Keep second):
  two lines that say opposite things (`opposed`), both the owner's or both inferred; two lines
  on one page that may clash (close, exactly one negated, not `opposed`); a guessed
  update pair `settle` left alone. Everything else `settle` resolves itself: lines that
  say the same facts (`same_facts`), recorded `possible_update_of` / `supersedes`
  pairs and an owner's line against an inferred one; tools.keepfold.Keepfold._tidy retires the
  loser through the retire path;
- rules: a correction the user typed in two or more imported chats, offered as a
  me/core line (keepfold.corrections; Approve or Dismiss);
- decisions (RR-9): decision-like commit subjects of imported git repos
  (more_sources.decision_proposals); Approve makes a decision page, Dismiss drops it;
- forget: a `//forget:` the user typed that matched no line or several, with its
  candidate lines (keepfold.tags.forget_cards; Retire a line, or Dismiss);
- imports (RR-18): an imported page edited by hand whose file changed, so the re-import wrote
  a newer page beside it (keepfold.sources.edited_pages; Dismiss);
- unsafe: a live claim line that reads as an instruction to an AI or holds invisible
  characters (`unsafe_lines`); it is not served until Keep it (Keep it out retires it);
- outside: a line on me/core, me/setup or the teaching contract that Keepfold did not write
  and that was not there at the baseline (`outside_lines`); not served until Keep (Remove
  retires a claim line, deletes any other);
- crowded: lines the X-ray shows cut for space in most of the latest primes that offered
  them (`crowded`; Keep pins it, Retire, Skip), and unused playbooks: no X-ray call served
  them and their file is UNUSED_DAYS old (`unused`; Keep asks again in UNUSED_DAYS, Open);
  together at most STALE_PER_MONTH a month (`_spare_left`);
- unhealthy: a playbook prime no longer serves, because hurt outweighs helped or its
  evidence was forgotten or undone (`unhealthy`: lesson_health.withheld; Retire, Keep (hurt
  only), Open), in the same monthly cap and never also an `unused` card;
- promote: a preferences line that keeps coming back (`reinforced`) or that prime
  serves near the top, offered for me/core (`promote`; Pin to Core, Not now), one a month.

Similarity (`scorer`): cosine with the bge embedder when this process has it loaded already
(never loaded or downloaded here), else word overlap: the Jaccard of the crudely stemmed words,
stop words and negation words left out.

The app's handlers (app/server.py) write through `tools.keepfold.Keepfold` with `app_clicks` set,
so every write is keepfold_patch's or keepfold_log's own code path.

The code lives in the submodules; this package re-exports every name the old single module had,
so `review.X` keeps working for callers and for tests that patch it (see `keepfold.pkgforward`).
Layout: `limits` (numbers and tables), `facts` and `similarity` (what two lines say, how close
they are), `changes` and `claim_rows` (reading the log and the rows), `near_copies` (what is
retired or asked about), `repeats`, `aging` and `pin_core` (lines that came back or went stale),
`monthly_cap` (crowded, unused and unhealthy), `guarded` (unsafe and outside lines), `siblings`
(what else a flagged line's chat wrote), `inbox` and `producers` (waiting lines and the
accept/reject ledger), `contra_flags` and `board` (the view), `sync_card` (the sync copies card,
which the app's Review adds), `cached` (the fold memos).
"""

from keepfold import pkgforward

from . import (
    aging,
    board,
    cached,
    changes,
    claim_rows,
    contra_flags,
    facts,
    guarded,
    inbox,
    limits,
    monthly_cap,
    near_copies,
    pin_core,
    producers,
    repeats,
    siblings,
    similarity,
    sync_card,
)

# Lowest layer first. A module reads its siblings by module name, at call time.
_SUBMODULES = (
    limits,
    facts,
    similarity,
    changes,
    claim_rows,
    near_copies,
    repeats,
    aging,
    pin_core,
    monthly_cap,
    guarded,
    siblings,
    inbox,
    producers,
    contra_flags,
    sync_card,
    board,
    cached,
)
pkgforward.install(__name__, _SUBMODULES)
