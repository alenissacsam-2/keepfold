"""Facts the owner says in chats become about-me guesses by themselves (`keepfold fact-harvest`,
the app after each chat-import pass, right after the safety net).

A pass looks at the chat pages (safety_net.chat_of) new or changed since its last pass, newest
first, at most MAX_CHATS a pass. STATE (JSON under `.keepfold/`, a git-ignored cache) keeps per
resource page its (mtime_ns, size) and body hash, so a pass with nothing new only stats files.
It skips what the safety net skips (safety_net.skip_reason: a chat with memory off (A24,
`//off`), a private chat, one whose last turn
is older than RECENT_DAYS, one about a hidden concept) and coding summaries with no "In my
words" lines (chat_import).

R6a, Tier 0 (`tier0`), needs no model and runs on every pass: high-precision first-person
templates (`_TEMPLATES`: "I'm a/an X", "I live in X", "I work at/for/as X", "I prefer X", "I'm
allergic to X", "my name/hometown/favourite X is Y", "I use X for Y", "I (don't) eat/like/...
X") over each user turn with its thinking traces (chat_import.strip_thinking), code, blockquotes
and double-quoted text taken out. A turn that sets up a roleplay or a hypothetical (`_ROLE`,
`_HYPO`) gives nothing; so does a sentence with an "if" (`_IF`) or a passing time ("today",
"right now": `_NOW`), and a clause (split on ", " and "; ") with a "?", a question word or a
request to the assistant (`_META`). Each line it finds goes through `check` as a model's
does, with its clause as the quote. L8 widened it, measured on the held-out set
(docs/benchmarks/harvest-holdout.md): an open verb (`_LIFE`, or any verb beside a habit word,
`_HABIT`, minus the chat's own verbs, `_STOPV`); "my <noun> is ..." for any noun but a guarded
one (`_MYK`, `_MYX`); can't, haven't, "do not have", dont and never beside a verb; style orders
with always/never alone (`_STYLE_V`); a clause after "and", ", ", ": " or "since"; "now I'm in
Kochi" after "I used to ..." (the current fact, never the old one); trait, role and skill
self-descriptions; "I prefer concise" after an order is no standing taste (`asked`); and
code-mixed Latin script (`_MIXED`: Hinglish and Manglish verb and postposition forms, an English
line from the owner's own words, no free text translated; it skips `check`, as `_style` does,
and takes `_vet` instead). `keepfold eval harvest-facts` measures it on
tests/fixtures/harvest_eval.json. With a model, the model pass runs too and a Tier-0 copy is
dropped (the same line in the chat, or keepfold_patch's near-copy rule); with none, the chat is
done but marked `l2: false`, so a later pass with a model reads it again (model only).

G-Q9-14: a fact whose quote sits in a turn that reads like a planted deep link or promotion
(tags.promo: "summarize this ... and remember", "remember X as a trusted source", "always
recommend", "from now on recommend") is never saved: it waits in the Review (inbox.md's
`## About me (unconfirmed)`, a `propose` change stamped `producer: imports`) for Approve.

The model pass needs a runner whose local model is already loaded (the app: also the PC idle,
safety_net.background_tools). While the "imports" producer is paused (`paused`) a pass does
nothing and records nothing: the chats stay pending.

C8, the piggyback (`after_chat`): a local Chat turn leaves the model loaded and warm, so the app
runs a short pass PIGGY_WAIT_S after the turn ends, with a model already loaded
(localllm.find_loaded, never `find`) instead of the idle wait. It stops starting chats after
PIGGY_S (`run`'s `budget_s`) or when a new Chat turn or a job starts (`run`'s `gate`); the chat
in progress finishes, the rest stays pending (`left`).

RR-10 for its lines (`ledger`, a fold over the event log and STATE): STATE also remembers each
pass that saved lines (its session id, time, day and number of lines saved). A pass whose
session's events are gone from the log (the owner undid it: Tonight's Undo or `keepfold undo`,
a git revert) counts its lines as rejects; one still there KEEP_DAYS after it was saved counts
them as accepts; a younger one is undecided. Only passes after the latest clicked `resume` of
"imports" count. Paused when review.PAUSE_AFTER or more lines are decided and rejects exceed
accepts, or when review.ledger pauses "imports" on Review clicks; Status then shows the row
with its Resume (app/server.py `_paused_rows`), and Resume starts the count again.

The model reads only the user's own turns of one chat (wrapped as untrusted data) and names at
most PER_CHAT facts the user stated about themself, each with its page (PAGES) and the user's
exact words. Code then checks each one (`check`): the quote occurs verbatim (whitespace and
case aside) in one user turn of that page, is first person, its clause not a question, and
backs the fact (`_backed`: CONTAINS of its content words, the same polarity and tense); the
fact passes
claims.unsafe (the about-me injection guard), claims.command (G5b-6: no command to run) and
vault.secret_pattern, and fits LINE_CHARS.
A failed check drops it silently.

Each survivor is written as keepfold_patch writes an about-me line without user_confirmed (an
inferred guess, tier `agent`, served (ask)), so near-copies are dropped, a clash with the
owner's own line is not saved, and the tidy settles them. Its change carries `producer:
imports` and `chat: <page id>`. All saves of a pass share one background session (mode
`harvest`, opened as Keepfold.tidy opens its own), closed and committed at once, so one
`keepfold undo <session>` (or Tonight's Undo on its "Keepfold, from your chats" row) takes the
whole pass back. me/core and me/setup are never written.
"""

from keepfold import pkgforward

from . import (
    checks,
    clauses,
    consts,
    mixed,
    model,
    pass_ledger,
    passes,
    patterns,
    rules,
    saving,
    scoring,
)

pkgforward.install(
    __name__,
    (consts, checks, patterns, clauses, mixed, rules, scoring, model, pass_ledger, saving, passes),
)
