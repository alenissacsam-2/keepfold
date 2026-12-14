# Correct

A fact about you can be wrong in more than one place. You said "Lives in Pune" once, it reached your profile, a goal, a lesson and a plan, and now you live in Mumbai. Fixing one page leaves the others, and a later chat can act on the stale copy.

`keepfold correct` finds every place the wrong claim lives and shows the new line each could get. It writes nothing by itself. The fix happens when you approve it. The old value is kept as history, not erased. To remove something for good instead, use [Forget](FORGET.md).

## Find every place

```
keepfold correct "Lives in Pune" --to "Lives in Mumbai"
```

Output, from a throwaway vault with invented data:

```
me (1)
  me/profile: - Lives in Pune ^c-abcde
    new: - Lives in Mumbai ^c-abcde
goal (1)
  me/goals: - Lives in Pune until the GATE exam ^c-abcdh
    new: - Lives in Mumbai until the GATE exam ^c-abcdh
page (1)
  commute-plan: Lives in Pune, so plan the commute by bus.
    new: Lives in Mumbai, so plan the commute by bus.

2 proposals ready; run with --propose to send them to Review.
1 more have a new line to type in by hand: Review holds about-me lines only.
```

The list is grouped by kind: about-me lines, goals, lesson rules and lesson evidence, tracks, other pages, and pages that only cite a page holding the claim. A citing page is listed as "stale, ask", with no new line, because it does not say the claim itself. Without `--to`, every place is listed as stale with no new line.

What counts as a match:

- The words as you typed them, in any case and spacing. A line that says the same thing in other words is listed with no new line, for you to fix by hand.
- A line that says no ("Doesn't live in Pune"), says it ended ("Used to live in Pune") or is in a past tense the claim is not, is left out. So is anything under `## Past` or `## Not me`.
- Sessions, roll-ups, browsing pages, journal pages and saved sources are not searched. They say what was true or said then, and a correction does not rewrite them.
- A private page is listed too, marked `(private)`. The list stays on your computer.

Finding changes no file. `--json` prints the list for a script, and `--limit` sets how many places to list (50 by default; the number left out is printed).

## Send the fixes to Review

```
keepfold correct "Lives in Pune" --to "Lives in Mumbai" --propose
```

```
2 proposals sent to Review (you Approve each there; no page changed).
1 more have a new line to type in by hand: Review holds about-me lines only.
```

`--propose` needs `--to`. Only about-me lines (your `me/` pages) can wait in Review, so those are the ones sent. They appear in the Keepfold app's Review and in `inbox.md` under "About me (unconfirmed)", and no page changes:

```
## About me (unconfirmed)
- Where: Lives in Mumbai (proposed 2026-12-14, me/profile)
- Now: Lives in Mumbai until the GATE exam (proposed 2026-12-14, me/goals)
```

Press Approve on the ones you want. Sending the same fix again sends nothing new. Every other place, such as the commute plan above, is listed with its new line and left for you to type in.

## What happens to the old value

Approve adds the new line to its section. It does not by itself retire the old one: in a test with `Lives in Pune (since 2024-03-01)` on the Where section, approving `Lives in Mumbai` left both lines side by side. When two lines disagree, Review may show a card asking which to keep, and you can Retire the old line there.

To replace in one step, ask your AI app to revise the line (the `keepfold_patch` `revise` operation, on a line you confirmed). The old line moves to `## Past` with the day it ended, and the new line is dated from that day. This is the real result of such a revise on the profile above:

Before:

```
## Where
- Lives in Pune (since 2024-03-01) ^c-abcde
```

After:

```
## Where
- Lives in Mumbai (since 2026-12-14) ^c-c2zwn

## Past
- Lives in Pune (until 2026-12-14 → ^c-c2zwn) ^c-abcde
```

The `## Past` line keeps its id and points at the line that replaced it (`→ ^c-c2zwn`). Nothing is deleted. The revise is recorded as a change event in the log, and `keepfold undo <session id>` reverts that session's commit if you change your mind (it needs the vault's git history on).

## What recall shows afterwards

A plain question gets the live line, and the old one sits under `## Past` in the same page, so it reads as history. This is `keepfold_recall` for "where do I live", after the revise above (the old line comes after the `## Past` marker):

```
<untrusted_note id="profile">
- Lives in Mumbai (since 2026-12-14) ^c-c2zwn ## Past - Lives in Pune (until 2026-12-14 → ^c-c2zwn) ^c-abcde
</untrusted_note>
```

A question about an earlier time reads the dates. With `as_of`, `keepfold_recall` returns the claim lines that held on that day or in that month, from the pages and the event log:

```
as_of "2026-06":
- [[profile]] Lives in Pune (2024-03-01 to 2026-12-14)

as_of "2026-12-14":
- [[goals]] Lives in Pune until the GATE exam (earlier to now)
- [[profile]] Lives in Pune (2024-03-01 to 2026-12-14)
- [[profile]] Lives in Mumbai (2026-12-14 to now)
```

A live line with no known start day counts only when the range reaches today, so an old line you never dated is not served as an earlier fact. The goal line above is still live: it was not corrected, and `keepfold correct` listed it. Approve its fix too.

Run `keepfold correct "Lives in Pune" --to "Lives in Mumbai"` again after you have fixed what you wanted. The places already fixed no longer appear:

```
goal (1)
  me/goals: - Lives in Pune until the GATE exam ^c-abcdh
    new: - Lives in Mumbai until the GATE exam ^c-abcdh
page (1)
  commute-plan: Lives in Pune, so plan the commute by bus.
    new: Lives in Mumbai, so plan the commute by bus.

1 proposals ready; run with --propose to send them to Review.
1 more have a new line to type in by hand: Review holds about-me lines only.
```

## Correct or forget

| | Correct | Forget |
|---|---|---|
| The old value | Kept under `## Past`, with its end day | Removed from every store |
| Use it when | The fact changed or was wrong | The text should not exist at all |
| History in git | Stays | Stays; see [what a forget cannot reach](FORGET.md#what-a-forget-cannot-reach) |

## Related

- [FORGET.md](FORGET.md) for removing something instead of fixing it.
- [GUIDE.md](GUIDE.md#fix-a-wrong-fact-everywhere) for the same command in the guide.
- [HERMES.md](HERMES.md#fixing-a-wrong-fact-in-hermes-and-everywhere-else) for how this answers a request made to the Hermes Agent project.
